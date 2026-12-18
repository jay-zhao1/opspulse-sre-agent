from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db import SessionLocal
from app.deps import (
    audit,
    can_control_investigation,
    get_current_user,
    get_db,
    get_user_header_or_query,
    get_visible_incident,
    get_visible_investigation,
    incident_visibility_filter,
    require_role,
)
from app.models import (
    AgentStep,
    Evidence,
    Incident,
    IncidentEvent,
    Investigation,
    ToolExecution,
    User,
)
from app.schemas import (
    AgentStepOut,
    EvidenceOut,
    InvestigationCreate,
    InvestigationOut,
    Page,
    ToolExecutionOut,
)
from app.services import events
from app.services.runtime import get_runtime

router = APIRouter(tags=["investigations"])
TERMINAL = {"completed", "failed", "cancelled", "interrupted"}


def _provider_model() -> tuple[str, str]:
    s = get_settings()
    return ("gemini", s.gemini_model) if s.effective_mode == "ai" else ("simulated", "opspulse-sim-reasoner-v1")


@router.post("/api/incidents/{incident_id}/investigations", response_model=InvestigationOut,
             status_code=status.HTTP_202_ACCEPTED, summary="Start an AI investigation (agent or direct-LLM baseline)")
def start_investigation(incident_id: str, body: InvestigationCreate, request: Request, db: Session = Depends(get_db),
                        user: User = Depends(require_role("engineer"))):
    inc = get_visible_incident(db, incident_id, user)
    if body.simulate_crash_after and user.role != "admin":
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only admins can simulate worker crashes")
    running = db.scalar(select(func.count()).select_from(Investigation).where(
        Investigation.incident_id == inc.id, Investigation.status.in_(["queued", "running"]),
        Investigation.evaluation_run_id.is_(None)))
    if running:
        raise HTTPException(status.HTTP_409_CONFLICT, "An investigation is already running for this incident")
    provider, model = _provider_model()
    rt = get_runtime()
    inv = Investigation(incident_id=inc.id, mode=body.mode, llm_provider=provider, model_name=model,
                        tool_budget=body.tool_budget or int(rt["agent_tool_budget"]), created_by=user.id)
    db.add(inv)
    if inc.status == "open":
        inc.status = "investigating"
        db.add(IncidentEvent(incident_id=inc.id, event_type="status_change", message="Status changed open -> investigating",
                             actor=user.email))
    db.flush()
    db.add(IncidentEvent(incident_id=inc.id, event_type="investigation",
                         message=f"AI investigation started ({body.mode}, {provider}/{model})", actor=user.email,
                         data={"investigation_id": inv.id}))
    audit(db, user, "investigation.start", "investigation", inv.id, {"incident_id": inc.id, "mode": body.mode}, request)
    db.commit()
    events.enqueue({"type": "investigation", "id": inv.id, "crash_after": body.simulate_crash_after})
    db.refresh(inv)
    return inv


@router.get("/api/investigations", response_model=Page)
def list_investigations(
    incident_id: str | None = None,
    status_: list[str] | None = Query(default=None, alias="status"),
    mode: str | None = None,
    include_evaluation: bool = False,
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(Investigation).join(Incident).where(incident_visibility_filter(user))
    if not include_evaluation:
        stmt = stmt.where(Investigation.evaluation_run_id.is_(None))
    if incident_id:
        stmt = stmt.where(Investigation.incident_id == incident_id)
    if status_:
        stmt = stmt.where(Investigation.status.in_(status_))
    if mode:
        stmt = stmt.where(Investigation.mode == mode)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(Investigation.created_at.desc()).offset((page - 1) * page_size).limit(page_size)).all()
    items = []
    for r in rows:
        d = InvestigationOut.model_validate(r).model_dump()
        d["incident_title"] = r.incident.title
        d["incident_severity"] = r.incident.severity
        items.append(d)
    return Page(items=items, total=total or 0, page=page, page_size=page_size)


@router.get("/api/investigations/{investigation_id}", response_model=InvestigationOut)
def get_investigation(investigation_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return get_visible_investigation(db, investigation_id, user)


@router.get("/api/investigations/{investigation_id}/steps", response_model=list[AgentStepOut])
def get_steps(investigation_id: str, after: int = 0, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    get_visible_investigation(db, investigation_id, user)
    return db.scalars(select(AgentStep).where(AgentStep.investigation_id == investigation_id, AgentStep.seq > after)
                      .order_by(AgentStep.seq)).all()


@router.get("/api/investigations/{investigation_id}/evidence", response_model=list[EvidenceOut])
def get_evidence(investigation_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    get_visible_investigation(db, investigation_id, user)
    return db.scalars(select(Evidence).where(Evidence.investigation_id == investigation_id).order_by(Evidence.id)).all()


@router.get("/api/investigations/{investigation_id}/tools", response_model=list[ToolExecutionOut])
def get_tool_executions(investigation_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    get_visible_investigation(db, investigation_id, user)
    return db.scalars(select(ToolExecution).where(ToolExecution.investigation_id == investigation_id)
                      .order_by(ToolExecution.id)).all()


@router.get("/api/investigations/{investigation_id}/trace", summary="Full execution trace (steps, tools, usage)")
def get_trace(investigation_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    inv = get_visible_investigation(db, investigation_id, user)
    steps = db.scalars(select(AgentStep).where(AgentStep.investigation_id == inv.id).order_by(AgentStep.seq)).all()
    tools = db.scalars(select(ToolExecution).where(ToolExecution.investigation_id == inv.id).order_by(ToolExecution.id)).all()
    return {
        "investigation": InvestigationOut.model_validate(inv).model_dump(mode="json"),
        "steps": [AgentStepOut.model_validate(s).model_dump(mode="json") for s in steps],
        "tool_executions": [ToolExecutionOut.model_validate(t).model_dump(mode="json") for t in tools],
        "totals": {
            "steps": len(steps), "tool_calls": len([t for t in tools if t.status != "duplicate"]),
            "tool_success": len([t for t in tools if t.status == "success"]),
            "retries": sum(max(0, t.attempts - 1) for t in tools),
            "input_tokens": inv.input_tokens, "output_tokens": inv.output_tokens, "cost_usd": inv.cost_usd,
            "latency_ms": inv.latency_ms,
        },
    }


@router.post("/api/investigations/{investigation_id}/cancel", response_model=InvestigationOut)
def cancel_investigation(investigation_id: str, request: Request, db: Session = Depends(get_db),
                         user: User = Depends(require_role("engineer"))):
    inv = get_visible_investigation(db, investigation_id, user)
    if not can_control_investigation(user, inv):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the investigation owner or an admin can cancel it")
    if inv.status in ("completed", "failed", "cancelled"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Investigation already {inv.status}")
    inv.cancel_requested = True
    if inv.status in ("queued", "interrupted"):
        inv.status = "cancelled"
        events.publish(inv.id, {"kind": "status", "status": "cancelled"})
    audit(db, user, "investigation.cancel", "investigation", inv.id, {}, request)
    db.flush()
    return inv


@router.post("/api/investigations/{investigation_id}/resume", response_model=InvestigationOut,
             summary="Resume an interrupted or failed investigation from its last checkpoint")
def resume_investigation(investigation_id: str, request: Request, db: Session = Depends(get_db),
                         user: User = Depends(require_role("engineer"))):
    inv = get_visible_investigation(db, investigation_id, user)
    if not can_control_investigation(user, inv):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Only the investigation owner or an admin can resume it")
    if inv.status not in ("interrupted", "failed"):
        raise HTTPException(status.HTTP_409_CONFLICT, f"Cannot resume an investigation in status '{inv.status}'")
    inv.status = "queued"
    inv.error = None
    inv.completed_at = None
    audit(db, user, "investigation.resume", "investigation", inv.id, {}, request)
    db.commit()
    events.enqueue({"type": "investigation", "id": inv.id})
    db.refresh(inv)
    return inv


def _snapshot(investigation_id: str, after: int) -> tuple[list[dict], dict]:
    db = SessionLocal()
    try:
        steps = db.scalars(select(AgentStep).where(AgentStep.investigation_id == investigation_id, AgentStep.seq > after)
                           .order_by(AgentStep.seq)).all()
        inv = db.get(Investigation, investigation_id)
        state = {"status": inv.status, "tool_calls_used": inv.tool_calls_used, "tool_budget": inv.tool_budget,
                 "input_tokens": inv.input_tokens, "output_tokens": inv.output_tokens, "cost_usd": inv.cost_usd}
        return [AgentStepOut.model_validate(s).model_dump(mode="json") for s in steps], state
    finally:
        db.close()


@router.get("/api/investigations/{investigation_id}/stream", summary="Server-Sent Events stream of investigation progress")
async def stream(investigation_id: str, after: int = 0, user: User = Depends(get_user_header_or_query),
                 db: Session = Depends(get_db)):
    get_visible_investigation(db, investigation_id, user)
    db.close()

    async def gen() -> AsyncIterator[str]:
        last = after
        pubsub = None
        try:
            client = aioredis.from_url(get_settings().redis_url, decode_responses=True)
            pubsub = client.pubsub()
            await pubsub.subscribe(events.channel(investigation_id))
        except Exception:  # noqa: BLE001 - fall back to DB polling
            pubsub = None
        idle = 0
        try:
            while True:
                steps, state = await asyncio.to_thread(_snapshot, investigation_id, last)
                for s in steps:
                    last = s["seq"]
                    yield f"id: {s['seq']}\nevent: step\ndata: {json.dumps(s)}\n\n"
                yield f"event: state\ndata: {json.dumps(state)}\n\n"
                if state["status"] in TERMINAL:
                    yield f"event: done\ndata: {json.dumps(state)}\n\n"
                    return
                if pubsub is not None:
                    try:
                        await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
                    except Exception:  # noqa: BLE001
                        pubsub = None
                        await asyncio.sleep(1.0)
                else:
                    await asyncio.sleep(1.0)
                idle += 1
                if idle % 15 == 0:
                    yield ": keep-alive\n\n"
        finally:
            if pubsub is not None:
                try:
                    await pubsub.unsubscribe()
                    await pubsub.aclose()
                except Exception:  # noqa: BLE001
                    pass

    return StreamingResponse(gen(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
