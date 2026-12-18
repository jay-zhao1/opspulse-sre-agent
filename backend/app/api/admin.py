from __future__ import annotations

from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import hash_password
from app.deps import audit, get_current_user, get_db, require_role
from app.models import (
    AuditLog,
    Incident,
    IncidentEvent,
    MetricPoint,
    SystemSetting,
    User,
)
from app.rag.embeddings import get_embedder
from app.schemas import (
    AlertWebhook,
    Page,
    SimulatedAlert,
    UserCreate,
    UserOut,
    UserUpdate,
)
from app.services import runtime
from app.services.events import redis_healthy
from app.simulation.scenarios import SCENARIO_BY_KEY, SCENARIOS
from app.simulation.seed import next_incident_id

router = APIRouter(prefix="/api", tags=["system"])
VERSION = "1.0.0"


@router.get("/health", tags=["system"], summary="Liveness/readiness probe")
def health(db: Session = Depends(get_db)):
    db_ok = True
    try:
        db.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001
        db_ok = False
    return {"status": "ok" if db_ok else "degraded", "database": db_ok, "redis": redis_healthy(), "version": VERSION}


@router.get("/system/info", summary="Active mode and configuration (no secrets)")
def system_info(db: Session = Depends(get_db)):
    s = get_settings()
    as_of = db.scalar(select(func.max(MetricPoint.ts)))
    mode = s.effective_mode
    return {
        "app": s.app_name, "version": VERSION, "environment": s.environment, "mode": mode,
        "mode_label": "AI Mode (Gemini)" if mode == "ai" else "Demo Mode (simulated agent)",
        "requested_mode": s.agent_mode, "ai_key_configured": bool(s.gemini_api_key),
        "llm_provider": "gemini" if mode == "ai" else "simulated",
        "model": s.gemini_model if mode == "ai" else "opspulse-sim-reasoner-v1",
        "pricing_model": s.gemini_model, "embedding_model": get_embedder().model_name,
        "agent": runtime.get_runtime(), "queue": "inline" if s.inline_worker else "redis",
        "data_as_of": as_of.isoformat() if as_of else None,
    }


# ---------------------------------------------------------------- settings
@router.get("/admin/settings")
def get_runtime_settings(_: User = Depends(require_role("admin"))):
    return {"values": runtime.get_runtime(max_age=0), "defaults": runtime.defaults(),
            "editable": {k: {"type": t.__name__, "min": lo, "max": hi} for k, (t, lo, hi) in runtime.EDITABLE.items()}}


@router.put("/admin/settings")
def put_runtime_settings(body: dict, request: Request, db: Session = Depends(get_db), user: User = Depends(require_role("admin"))):
    try:
        clean = runtime.validate_update(body)
    except (ValueError, TypeError) as exc:
        raise HTTPException(422, str(exc)) from exc
    row = db.get(SystemSetting, "agent")
    merged = {**(row.value if row else {}), **clean}
    db.merge(SystemSetting(key="agent", value=merged))
    audit(db, user, "settings.update", "system_settings", "agent", clean, request)
    db.commit()
    runtime.invalidate()
    return {"values": runtime.get_runtime(max_age=0)}


# ------------------------------------------------------------------- users
@router.get("/admin/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require_role("admin"))):
    return db.scalars(select(User).order_by(User.id)).all()


@router.post("/admin/users", response_model=UserOut, status_code=status.HTTP_201_CREATED)
def create_user(body: UserCreate, request: Request, db: Session = Depends(get_db), admin: User = Depends(require_role("admin"))):
    if db.scalar(select(User).where(User.email == body.email.lower())):
        raise HTTPException(409, "Email already registered")
    u = User(email=body.email.lower(), full_name=body.full_name, role=body.role, hashed_password=hash_password(body.password))
    db.add(u)
    db.flush()
    audit(db, admin, "user.create", "user", str(u.id), {"email": u.email, "role": u.role}, request)
    return u


@router.patch("/admin/users/{user_id}", response_model=UserOut)
def update_user(user_id: int, body: UserUpdate, request: Request, db: Session = Depends(get_db),
                admin: User = Depends(require_role("admin"))):
    u = db.get(User, user_id)
    if not u:
        raise HTTPException(404, "User not found")
    changes = body.model_dump(exclude_unset=True)
    if u.id == admin.id and (changes.get("role", "admin") != "admin" or changes.get("is_active") is False):
        raise HTTPException(400, "You cannot demote or deactivate yourself")
    if "password" in changes:
        u.hashed_password = hash_password(changes.pop("password"))
        changes["password"] = "***"
    for k, v in changes.items():
        if k != "password":
            setattr(u, k, v)
    audit(db, admin, "user.update", "user", str(u.id), changes, request)
    return u


# ------------------------------------------------------------------- audit
@router.get("/admin/audit-logs", response_model=Page)
def audit_logs(action: str | None = None, user_email: str | None = None, page: int = Query(default=1, ge=1),
               page_size: int = Query(default=50, ge=1, le=200), db: Session = Depends(get_db),
               _: User = Depends(require_role("admin"))):
    stmt = select(AuditLog)
    if action:
        stmt = stmt.where(AuditLog.action.ilike(f"%{action}%"))
    if user_email:
        stmt = stmt.where(AuditLog.user_email.ilike(f"%{user_email}%"))
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(AuditLog.ts.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    return Page(items=[{"id": r.id, "ts": r.ts.isoformat(), "user_email": r.user_email, "action": r.action,
                        "resource_type": r.resource_type, "resource_id": r.resource_id, "details": r.details,
                        "ip_address": r.ip_address} for r in rows], total=total or 0, page=page, page_size=page_size)


# -------------------------------------------------------------- simulation
@router.get("/simulation/scenarios", tags=["simulation"], summary="Fault scenarios including ground truth (engineer+)")
def simulation_scenarios(db: Session = Depends(get_db), _: User = Depends(require_role("engineer"))):
    out = []
    for s in SCENARIOS:
        inc = db.scalars(select(Incident).where(Incident.scenario_key == s.key, Incident.source == "alert")
                         .order_by(Incident.started_at)).first()
        out.append({"key": s.key, "name": s.name, "category": s.category, "title": s.title, "description": s.description,
                    "incident_service": s.incident_service, "severity": s.severity,
                    "root_cause_service": s.root_cause_service, "root_cause": s.root_cause,
                    "key_signals": [k.__dict__ for k in s.key_signals], "distractors": s.distractors,
                    "started_at": inc.started_at.isoformat() if inc else None, "seed_incident_id": inc.id if inc else None})
    return out


@router.post("/simulation/alerts", tags=["simulation"], status_code=status.HTTP_201_CREATED,
             summary="Fire a simulated monitoring alert for a scenario (creates an incident)")
def fire_simulated_alert(body: SimulatedAlert, request: Request, db: Session = Depends(get_db),
                         user: User = Depends(require_role("engineer"))):
    sc = SCENARIO_BY_KEY.get(body.scenario_key)
    if not sc:
        raise HTTPException(404, "Unknown scenario")
    template = db.scalars(select(Incident).where(Incident.scenario_key == sc.key, Incident.source == "alert")
                          .order_by(Incident.started_at)).first()
    if not template:
        raise HTTPException(409, "Scenario telemetry not seeded")
    inc = Incident(id=next_incident_id(db), title=sc.title, description=sc.description, service=sc.incident_service,
                   affected_services=list(sc.affected_services), severity=sc.severity, status="open", source="alert",
                   started_at=template.started_at, detected_at=template.detected_at, scenario_key=sc.key,
                   labels={"alertname": "SLOBurnRate", "simulated": True}, created_by=user.id)
    db.add(inc)
    db.flush()
    db.add(IncidentEvent(incident_id=inc.id, event_type="alert", message=f"Simulated alert fired: {sc.title}",
                         actor="alertmanager (simulated)"))
    audit(db, user, "simulation.alert", "incident", inc.id, {"scenario": sc.key}, request)
    return {"incident_id": inc.id}


@router.post("/alerts/webhook", tags=["simulation"], status_code=status.HTTP_201_CREATED,
             summary="Alertmanager-compatible webhook: creates incidents from firing alerts")
def alert_webhook(body: AlertWebhook, request: Request, db: Session = Depends(get_db),
                  user: User = Depends(require_role("engineer"))):
    created = []
    now = datetime.now(timezone.utc)
    for a in body.alerts:
        if a.get("status", "firing") != "firing":
            continue
        labels, ann = a.get("labels", {}), a.get("annotations", {})
        service = labels.get("service") or labels.get("job") or "api-gateway"
        sev = labels.get("severity", "P3").upper()
        sev = sev if sev in ("P1", "P2", "P3", "P4") else {"CRITICAL": "P1", "WARNING": "P3"}.get(sev, "P3")
        started = a.get("startsAt")
        try:
            started_at = datetime.fromisoformat(started.replace("Z", "+00:00")) if started else now - timedelta(minutes=5)
        except ValueError:
            started_at = now
        inc = Incident(id=next_incident_id(db), title=ann.get("summary") or labels.get("alertname", "Alert"),
                       description=ann.get("description", ""), service=service, affected_services=[service], severity=sev,
                       status="open", source="alert", started_at=started_at, detected_at=now, labels=labels,
                       created_by=user.id)
        db.add(inc)
        db.flush()
        db.add(IncidentEvent(incident_id=inc.id, event_type="alert", message=f"Alert received: {inc.title}", actor="alertmanager"))
        created.append(inc.id)
    audit(db, user, "alerts.webhook", "incident", ",".join(created), {"count": len(created)}, request)
    return {"created": created}


@router.get("/me/permissions", tags=["auth"])
def permissions(user: User = Depends(get_current_user)):
    rank = {"viewer": 0, "engineer": 1, "admin": 2}[user.role]
    return {"role": user.role, "can_create_incident": rank >= 1, "can_investigate": rank >= 1,
            "can_run_evaluation": rank >= 1, "can_manage_users": rank >= 2, "can_edit_settings": rank >= 2,
            "can_view_audit": rank >= 2}
