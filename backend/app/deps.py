"""FastAPI dependencies: DB session, authentication, RBAC, audit."""
from __future__ import annotations

from collections.abc import Iterator

import jwt
from fastapi import Depends, HTTPException, Query, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.core.security import decode_access_token
from app.db import SessionLocal
from app.models import AuditLog, Incident, Investigation, User

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/token", auto_error=False)
ROLE_RANK = {"viewer": 0, "engineer": 1, "admin": 2}


def get_db() -> Iterator[Session]:
    db = SessionLocal()
    try:
        yield db
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _user_from_token(db: Session, token: str | None) -> User:
    if not token:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Token expired") from None
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token") from None
    user = db.get(User, int(payload["sub"]))
    if not user or not user.is_active:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User inactive or not found")
    return user


def get_current_user(token: str | None = Depends(oauth2_scheme), db: Session = Depends(get_db)) -> User:
    return _user_from_token(db, token)


def get_user_header_or_query(
    token: str | None = Depends(oauth2_scheme),
    access_token: str | None = Query(default=None, description="JWT for EventSource clients that cannot set headers"),
    db: Session = Depends(get_db),
) -> User:
    return _user_from_token(db, token or access_token)


def require_role(min_role: str):
    def checker(user: User = Depends(get_current_user)) -> User:
        if ROLE_RANK.get(user.role, -1) < ROLE_RANK[min_role]:
            raise HTTPException(status.HTTP_403_FORBIDDEN, f"Requires role '{min_role}' or higher")
        return user

    return checker


def incident_visibility_filter(user: User):
    """Restricted incidents are visible only to admins and their creator."""
    if user.role == "admin":
        return True
    return or_(Incident.labels["restricted"].as_boolean().is_not(True), Incident.created_by == user.id)


def can_view_incident(user: User, incident: Incident) -> bool:
    restricted = bool((incident.labels or {}).get("restricted"))
    return user.role == "admin" or not restricted or incident.created_by == user.id


def get_visible_incident(db: Session, incident_id: str, user: User) -> Incident:
    inc = db.get(Incident, incident_id)
    if not inc or not can_view_incident(user, inc):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Incident not found")
    return inc


def get_visible_investigation(db: Session, investigation_id: str, user: User) -> Investigation:
    inv = db.get(Investigation, investigation_id)
    if not inv or not can_view_incident(user, inv.incident):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Investigation not found")
    return inv


def can_control_investigation(user: User, inv: Investigation) -> bool:
    """Cancel/resume: admins, or engineers who started the investigation."""
    return user.role == "admin" or (user.role == "engineer" and inv.created_by in (None, user.id))


def audit(db: Session, user: User | None, action: str, resource_type: str, resource_id: str | None = None,
          details: dict | None = None, request: Request | None = None) -> None:
    db.add(AuditLog(user_id=user.id if user else None, user_email=user.email if user else None, action=action,
                    resource_type=resource_type, resource_id=resource_id, details=details or {},
                    ip_address=request.client.host if request and request.client else None))
