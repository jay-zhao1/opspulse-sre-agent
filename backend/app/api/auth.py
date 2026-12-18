from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import create_access_token, verify_password
from app.deps import audit, get_current_user, get_db
from app.models import User
from app.schemas import LoginRequest, TokenResponse, UserOut

router = APIRouter(prefix="/api/auth", tags=["auth"])


def _login(db: Session, email: str, password: str, request: Request) -> TokenResponse:
    user = db.scalar(select(User).where(User.email == email.lower()))
    if not user or not user.is_active or not verify_password(password, user.hashed_password):
        audit(db, None, "auth.login_failed", "user", None, {"email": email}, request)
        db.commit()
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid email or password")
    audit(db, user, "auth.login", "user", str(user.id), {}, request)
    return TokenResponse(access_token=create_access_token(str(user.id), user.role), user=UserOut.model_validate(user))


@router.post("/login", response_model=TokenResponse, summary="Log in with email and password (JSON)")
def login(body: LoginRequest, request: Request, db: Session = Depends(get_db)):
    return _login(db, body.email, body.password, request)


@router.post("/token", response_model=TokenResponse, summary="OAuth2 password flow (used by Swagger UI)")
def token(request: Request, form: OAuth2PasswordRequestForm = Depends(), db: Session = Depends(get_db)):
    return _login(db, form.username, form.password, request)


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user
