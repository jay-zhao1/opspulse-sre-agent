"""Runs investigations (agent graph or baseline) with checkpointing and recovery."""
from __future__ import annotations

import time
from contextlib import contextmanager
from datetime import datetime, timezone

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import Connection
from psycopg.rows import dict_row

from app.agent.graph import CancelledError, InvestigationAgent, SimulatedCrash
from app.agent.llm.base import AgentLLM
from app.agent.llm.factory import get_llm
from app.agent.report import validate_report
from app.agent.tracer import Tracer
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import session_scope
from app.models import Incident, IncidentEvent, Investigation
from app.services import events

log = get_logger("runner")
TERMINAL = {"completed", "failed", "cancelled"}
_checkpointer_ready = False


@contextmanager
def checkpointer():
    global _checkpointer_ready
    conn = Connection.connect(get_settings().sync_psycopg_url, autocommit=True, prepare_threshold=0, row_factory=dict_row)
    try:
        saver = PostgresSaver(conn)
        if not _checkpointer_ready:
            saver.setup()
            _checkpointer_ready = True
        yield saver
    finally:
        conn.close()


def incident_context(incident: Incident) -> dict:
    """What the agent is allowed to know: no scenario key / ground truth / resolution."""
    return {"id": incident.id, "title": incident.title, "description": incident.description, "service": incident.service,
            "affected_services": incident.affected_services, "severity": incident.severity, "status": incident.status,
            "started_at": incident.started_at.isoformat(),
            "detected_at": incident.detected_at.isoformat() if incident.detected_at else None}


def _finish(investigation_id: str, *, status: str, report: dict | None = None, error: str | None = None,
            termination_reason: str | None = None, usage: dict | None = None, t0: float | None = None) -> None:
    with session_scope() as db:
        inv = db.get(Investigation, investigation_id)
        inv.status = status
        inv.completed_at = datetime.now(timezone.utc)
        if report is not None:
            inv.report = report
        if error:
            inv.error = error
        if termination_reason:
            inv.termination_reason = termination_reason
        if usage:
            inv.input_tokens = usage.get("input_tokens", 0)
            inv.output_tokens = usage.get("output_tokens", 0)
            inv.cost_usd = usage.get("cost_usd", 0.0)
        if inv.started_at:
            inv.latency_ms = int((inv.completed_at - inv.started_at).total_seconds() * 1000)
        if status == "completed" and report:
            rc = report["probable_root_cause"]
            db.add(IncidentEvent(incident_id=inv.incident_id, event_type="investigation",
                                 message=f"AI investigation ({inv.mode}, {inv.llm_provider}) completed: {rc['title']} "
                                         f"[{report['confidence_level']} confidence]",
                                 actor="opspulse-agent", data={"investigation_id": inv.id}))
        elif status in ("failed", "cancelled", "interrupted"):
            db.add(IncidentEvent(incident_id=inv.incident_id, event_type="investigation",
                                 message=f"AI investigation {status}" + (f": {error[:200]}" if error else ""),
                                 actor="opspulse-agent", data={"investigation_id": inv.id}))
    events.publish(investigation_id, {"kind": "status", "status": status, "error": error})


def run_investigation(investigation_id: str, *, llm: AgentLLM | None = None, crash_after: str | None = None) -> str:
    """Run or resume an investigation. Returns the final status.

    ``crash_after`` simulates a worker crash right after the given node has been
    checkpointed (used by recovery tests and the demo "interrupt" button).
    """
    settings = get_settings()
    t0 = time.perf_counter()
    with session_scope() as db:
        inv = db.get(Investigation, investigation_id)
        if inv is None or inv.status in TERMINAL:
            return inv.status if inv else "missing"
        if inv.cancel_requested:
            inv.status = "cancelled"
            return "cancelled"
        resuming = inv.attempts > 0
        inv.status = "running"
        inv.attempts += 1
        inv.started_at = inv.started_at or datetime.now(timezone.utc)
        inv.heartbeat_at = datetime.now(timezone.utc)
        incident = incident_context(inv.incident)
        mode, budget = inv.mode, inv.tool_budget
    events.publish(investigation_id, {"kind": "status", "status": "running", "resumed": resuming})
    tracer = Tracer(investigation_id)
    llm = llm or get_llm()

    if mode == "baseline":
        try:
            tracer.step("baseline", "status", "Direct LLM baseline: diagnosing from the incident description only", {})
            t1 = time.perf_counter()
            res = llm.baseline(incident)
            report = validate_report(res.report, set())
            report["termination_reason"] = "baseline_single_call"
            tracer.step("baseline", "report", f"Baseline diagnosis: {report['probable_root_cause']['title']}",
                        {"root_cause": report["probable_root_cause"]}, input_tokens=res.usage.input_tokens,
                        output_tokens=res.usage.output_tokens, cost_usd=res.usage.cost_usd,
                        duration_ms=int((time.perf_counter() - t1) * 1000))
            _finish(investigation_id, status="completed", report=report, termination_reason="baseline_single_call",
                    usage=res.usage.as_dict())
            return "completed"
        except Exception as exc:  # noqa: BLE001
            log.exception("baseline.failed", investigation_id=investigation_id)
            tracer.step("baseline", "error", f"Baseline failed: {exc}", {"error": str(exc)})
            _finish(investigation_id, status="failed", error=str(exc))
            return "failed"

    agent = InvestigationAgent(llm, tracer)
    config = {"configurable": {"thread_id": investigation_id}, "recursion_limit": 4 * settings.agent_max_iterations + 10}
    final_state: dict = {}
    try:
        with checkpointer() as saver:
            graph = agent.build(saver)
            snapshot = graph.get_state(config)
            if snapshot and snapshot.values and snapshot.next:
                tracer.step("resume", "status", f"Resuming from checkpoint; next node(s): {', '.join(snapshot.next)}",
                            {"next": list(snapshot.next), "iteration": snapshot.values.get("iteration")})
                stream_input = None
            elif snapshot and snapshot.values and not snapshot.next:
                stream_input = None  # already finished; fall through and finalize from state
            else:
                stream_input = {"investigation_id": investigation_id, "incident": incident, "tool_budget": budget,
                                "budget_remaining": budget, "max_iterations": settings.agent_max_iterations}
            if stream_input is not None or (snapshot and snapshot.next):
                for update in graph.stream(stream_input, config, stream_mode="updates"):
                    node = next(iter(update))
                    with session_scope() as db:
                        db.get(Investigation, investigation_id).heartbeat_at = datetime.now(timezone.utc)
                    if crash_after and node == crash_after:
                        raise SimulatedCrash(f"Simulated worker crash after node '{node}' (state checkpointed)")
            final_state = graph.get_state(config).values
    except SimulatedCrash as exc:
        tracer.step("runner", "error", str(exc), {"recoverable": True})
        _finish(investigation_id, status="interrupted", error=str(exc))
        return "interrupted"
    except CancelledError:
        _finish(investigation_id, status="cancelled", termination_reason="cancelled")
        return "cancelled"
    except Exception as exc:  # noqa: BLE001 - structured failure record
        log.exception("investigation.failed", investigation_id=investigation_id)
        tracer.step("runner", "error", f"Investigation failed: {type(exc).__name__}: {exc}",
                    {"error_type": type(exc).__name__, "recoverable": True})
        _finish(investigation_id, status="failed", error=f"{type(exc).__name__}: {exc}")
        return "failed"

    status = final_state.get("status")
    usage = final_state.get("token_usage")
    if status == "cancelled":
        _finish(investigation_id, status="cancelled", termination_reason="cancelled", usage=usage)
        return "cancelled"
    _finish(investigation_id, status="completed", report=final_state.get("report"),
            termination_reason=final_state.get("termination_reason"), usage=usage)
    log.info("investigation.completed", investigation_id=investigation_id, ms=int((time.perf_counter() - t0) * 1000))
    return "completed"
