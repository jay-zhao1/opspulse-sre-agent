from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.deps import (
    audit,
    get_current_user,
    get_db,
    get_visible_incident,
    incident_visibility_filter,
    require_role,
)
from app.models import Incident, IncidentEvent, Investigation, Service, User
from app.schemas import (
    IncidentCreate,
    IncidentDetail,
    IncidentNote,
    IncidentOut,
    IncidentUpdate,
    Page,
)
from app.simulation.seed import next_incident_id

router = APIRouter(prefix="/api/incidents", tags=["incidents"])
SORTS = {"started_at": Incident.started_at, "severity": Incident.severity, "status": Incident.status,
         "created_at": Incident.created_at, "id": Incident.id}


def incident_out(db: Session, inc: Incident, detail: bool = False) -> dict:
    invs = db.scalars(select(Investigation).where(Investigation.incident_id == inc.id, Investigation.evaluation_run_id.is_(None))
                      .order_by(Investigation.created_at.desc())).all()
    latest = None
    if invs:
        i = invs[0]
        rc = (i.report or {}).get("probable_root_cause") or {}
        latest = {"id": i.id, "status": i.status, "mode": i.mode, "root_cause": rc.get("title"),
                  "confidence": (i.report or {}).get("confidence_level"), "created_at": i.created_at.isoformat()}
    model = IncidentDetail if detail else IncidentOut
    data = model.model_validate(inc, from_attributes=True).model_dump()
    data.update(investigation_count=len(invs), latest_investigation=latest)
    if detail:
        data["events"] = [e for e in data["events"]]
    return data


@router.get("", response_model=Page, summary="List incidents with filtering, search and pagination")
def list_incidents(
    status_: list[str] | None = Query(default=None, alias="status"),
    severity: list[str] | None = Query(default=None),
    service: str | None = None,
    source: list[str] | None = Query(default=None),
    q: str | None = Query(default=None, max_length=200),
    start: datetime | None = None,
    end: datetime | None = None,
    include_evaluation: bool = False,
    sort: str = "started_at",
    order: str = Query(default="desc", pattern="^(asc|desc)$"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(Incident).where(incident_visibility_filter(user))
    if not include_evaluation:
        stmt = stmt.where(Incident.source != "evaluation")
    if status_:
        stmt = stmt.where(Incident.status.in_(status_))
    if severity:
        stmt = stmt.where(Incident.severity.in_(severity))
    if source:
        stmt = stmt.where(Incident.source.in_(source))
    if service:
        stmt = stmt.where(or_(Incident.service == service, Incident.affected_services.contains([service])))
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(Incident.title.ilike(like), Incident.description.ilike(like), Incident.id.ilike(like)))
    if start:
        stmt = stmt.where(Incident.started_at >= start)
    if end:
        stmt = stmt.where(Incident.started_at <= end)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    col = SORTS.get(sort, Incident.started_at)
    stmt = stmt.order_by(col.desc() if order == "desc" else col.asc()).offset((page - 1) * page_size).limit(page_size)
    items = [incident_out(db, i) for i in db.scalars(stmt).all()]
    return Page(items=items, total=total or 0, page=page, page_size=page_size)


@router.post("", response_model=IncidentDetail, status_code=status.HTTP_201_CREATED)
def create_incident(body: IncidentCreate, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_role("engineer"))):
    known = set(db.scalars(select(Service.name)).all())
    unknown = [s for s in [body.service, *body.affected_services] if s not in known]
    if unknown:
        raise HTTPException(422, f"Unknown service(s): {', '.join(unknown)}")
    now = datetime.now(timezone.utc)
    inc = Incident(id=next_incident_id(db), title=body.title, description=body.description, service=body.service,
                   affected_services=body.affected_services or [body.service], severity=body.severity, status="open",
                   source="manual", started_at=body.started_at or now, detected_at=now, created_by=user.id,
                   labels={"restricted": True} if body.restricted else {})
    db.add(inc)
    db.flush()
    db.add(IncidentEvent(incident_id=inc.id, event_type="created", message=f"Incident created manually ({inc.severity})",
                         actor=user.email))
    audit(db, user, "incident.create", "incident", inc.id, {"severity": inc.severity, "service": inc.service}, request)
    db.flush()
    db.refresh(inc)
    return incident_out(db, inc, detail=True)


@router.get("/{incident_id}", response_model=IncidentDetail)
def get_incident(incident_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return incident_out(db, get_visible_incident(db, incident_id, user), detail=True)


@router.patch("/{incident_id}", response_model=IncidentDetail)
def update_incident(incident_id: str, body: IncidentUpdate, request: Request, db: Session = Depends(get_db),
                    user: User = Depends(require_role("engineer"))):
    inc = get_visible_incident(db, incident_id, user)
    changes = body.model_dump(exclude_unset=True)
    for field, value in changes.items():
        old = getattr(inc, field)
        if old != value:
            setattr(inc, field, value)
            if field == "status":
                db.add(IncidentEvent(incident_id=inc.id, event_type="status_change",
                                     message=f"Status changed {old} -> {value}", actor=user.email))
                if value in ("resolved", "closed") and not inc.resolved_at:
                    inc.resolved_at = datetime.now(timezone.utc)
            elif field == "severity":
                db.add(IncidentEvent(incident_id=inc.id, event_type="severity_change",
                                     message=f"Severity changed {old} -> {value}", actor=user.email))
            elif field in ("root_cause", "resolution_summary"):
                db.add(IncidentEvent(incident_id=inc.id, event_type="resolution",
                                     message=f"{field.replace('_', ' ').capitalize()} updated", actor=user.email))
    audit(db, user, "incident.update", "incident", inc.id, changes, request)
    db.flush()
    db.refresh(inc)
    return incident_out(db, inc, detail=True)


@router.post("/{incident_id}/notes", response_model=IncidentDetail)
def add_note(incident_id: str, body: IncidentNote, db: Session = Depends(get_db),
             user: User = Depends(require_role("engineer"))):
    inc = get_visible_incident(db, incident_id, user)
    db.add(IncidentEvent(incident_id=inc.id, event_type="note", message=body.message, actor=user.email))
    db.flush()
    db.refresh(inc)
    return incident_out(db, inc, detail=True)
