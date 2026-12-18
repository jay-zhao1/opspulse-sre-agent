"""Tool executor: validation, de-duplication, budget, timeout, retries, evidence.

Guarantees per call:
* arguments validated against the tool's Pydantic schema (invalid -> ``rejected``)
* identical (tool, args) already executed successfully -> ``duplicate`` (reuses evidence,
  consumes no budget). This also makes node re-execution after a crash idempotent.
* each attempt bounded by ``tool_timeout_seconds`` (thread + Postgres statement_timeout)
* transient errors retried with exponential backoff + jitter
* every call recorded in ``tool_executions`` with args, duration, attempts, result, error
"""
from __future__ import annotations

import hashlib
import json
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from datetime import datetime, timezone

from pydantic import ValidationError
from sqlalchemy import func, select, text
from sqlalchemy.exc import OperationalError

from app.agent.tools import TOOLS, ToolInputError, ToolOutput, TransientToolError
from app.core.config import get_settings
from app.core.logging import get_logger
from app.db import SessionLocal, session_scope
from app.models import Evidence, ToolExecution
from app.services.runtime import get_runtime

log = get_logger("executor")
_pool = ThreadPoolExecutor(max_workers=16, thread_name_prefix="tool")
_evidence_lock = threading.Lock()
# Per-investigation chaos overrides (used by evaluation runs).
FAILURE_RATE_OVERRIDES: dict[str, float] = {}


def args_hash(tool: str, arguments: dict) -> str:
    canonical = json.dumps({"tool": tool, "args": arguments}, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


@dataclass
class ExecutionResult:
    tool: str
    arguments: dict
    status: str  # success | error | timeout | duplicate | rejected
    evidence_ids: list[str] = field(default_factory=list)
    summary: str = ""
    error: str | None = None
    attempts: int = 0
    duration_ms: int = 0
    tool_execution_id: int | None = None
    evidence: list[dict] = field(default_factory=list)
    counts_against_budget: bool = False

    def history_entry(self, iteration: int, rationale: str = "") -> dict:
        return {"tool": self.tool, "arguments": self.arguments, "status": self.status, "evidence_ids": self.evidence_ids,
                "summary": self.summary[:400], "error": self.error, "attempts": self.attempts,
                "duration_ms": self.duration_ms, "iteration": iteration, "rationale": rationale,
                "args_hash": args_hash(self.tool, self.arguments)}


def _run_tool_once(tool_name: str, validated, timeout_s: float) -> ToolOutput:
    db = SessionLocal()
    try:
        db.execute(text(f"SET LOCAL statement_timeout = {int(timeout_s * 1000)}"))
        return TOOLS[tool_name].fn(db, validated)
    finally:
        db.rollback()  # tools are read-only
        db.close()


def _next_evidence_id(db, investigation_id: str) -> str:
    n = db.scalar(select(func.count()).select_from(Evidence).where(Evidence.investigation_id == investigation_id)) or 0
    return f"EV-{n + 1:03d}"


def _evidence_dict(e: Evidence) -> dict:
    return {"evidence_id": e.evidence_id, "source_type": e.source_type, "service": e.service, "title": e.title,
            "summary": e.summary, "signals": e.signals, "data": e.data}


def execute_tool_call(investigation_id: str, tool: str, arguments: dict, iteration: int, *, rationale: str = "",
                      budget_remaining: int = 1, chaos_seed: str = "") -> ExecutionResult:
    rt = get_runtime()
    timeout_s, max_retries = float(rt["tool_timeout_seconds"]), int(rt["tool_max_retries"])
    failure_rate = FAILURE_RATE_OVERRIDES.get(investigation_id, float(rt["tool_failure_injection_rate"]))
    backoff = get_settings().tool_backoff_base_seconds
    started = datetime.now(timezone.utc)
    t0 = time.perf_counter()
    spec = TOOLS.get(tool)

    def record(result: ExecutionResult, payload: dict | None = None) -> ExecutionResult:
        with session_scope() as db:
            row = ToolExecution(investigation_id=investigation_id, iteration=iteration, tool_name=tool,
                                arguments=arguments, args_hash=args_hash(tool, arguments), status=result.status,
                                result=payload, error=result.error, attempts=result.attempts,
                                duration_ms=result.duration_ms, evidence_ids=result.evidence_ids, rationale=rationale,
                                started_at=started, finished_at=datetime.now(timezone.utc))
            db.add(row)
            db.flush()
            result.tool_execution_id = row.id
            if payload is not None and result.status == "success":
                for e in db.scalars(select(Evidence).where(Evidence.investigation_id == investigation_id,
                                                           Evidence.evidence_id.in_(result.evidence_ids))).all():
                    e.tool_execution_id = row.id
        return result

    if spec is None:
        return record(ExecutionResult(tool, arguments, "rejected", error=f"Unknown tool '{tool}'. Available: {', '.join(TOOLS)}"))
    try:
        validated = spec.input_model.model_validate(arguments)
    except ValidationError as exc:
        errs = "; ".join(f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors())
        return record(ExecutionResult(tool, arguments, "rejected", error=f"Invalid arguments: {errs}"))

    h = args_hash(tool, arguments)
    with session_scope() as db:
        prior = db.scalars(select(ToolExecution).where(ToolExecution.investigation_id == investigation_id,
                                                       ToolExecution.args_hash == h,
                                                       ToolExecution.status == "success")
                           .order_by(ToolExecution.id)).first()
        if prior is not None:
            ev = db.scalars(select(Evidence).where(Evidence.investigation_id == investigation_id,
                                                   Evidence.evidence_id.in_(prior.evidence_ids))).all()
            res = ExecutionResult(tool, arguments, "duplicate", evidence_ids=list(prior.evidence_ids),
                                  summary=f"Duplicate call skipped; reusing {', '.join(prior.evidence_ids)}",
                                  evidence=[_evidence_dict(e) for e in ev])
    if prior is not None:
        return record(res)

    if budget_remaining <= 0:
        return record(ExecutionResult(tool, arguments, "rejected", error="Tool-call budget exhausted"))

    rng = random.Random(f"{chaos_seed}:{h}")
    attempts, last_error, status = 0, None, "error"
    output: ToolOutput | None = None
    while attempts <= max_retries:
        attempts += 1
        try:
            if failure_rate > 0 and rng.random() < failure_rate:
                raise TransientToolError("Injected transient failure (chaos testing)")
            fut = _pool.submit(_run_tool_once, tool, validated, timeout_s)
            output = fut.result(timeout=timeout_s)
            status = "success"
            break
        except ToolInputError as exc:  # not retryable: the agent must change its arguments
            last_error, status = str(exc), "error"
            break
        except FutureTimeout:
            last_error, status = f"Tool timed out after {timeout_s}s", "timeout"
        except (TransientToolError, OperationalError) as exc:
            last_error, status = f"{type(exc).__name__}: {str(exc)[:300]}", "error"
        except Exception as exc:  # noqa: BLE001 - unexpected errors are reported, not raised
            last_error, status = f"{type(exc).__name__}: {str(exc)[:300]}", "error"
            log.exception("tool.unexpected_error", tool=tool)
            break
        if attempts <= max_retries:
            delay = backoff * (2 ** (attempts - 1)) * (0.5 + rng.random())
            time.sleep(delay)

    duration_ms = int((time.perf_counter() - t0) * 1000)
    if status != "success" or output is None:
        return record(ExecutionResult(tool, arguments, status, error=last_error, attempts=attempts,
                                      duration_ms=duration_ms, counts_against_budget=True))

    with _evidence_lock, session_scope() as db:
        eid = _next_evidence_id(db, investigation_id)
        ev = Evidence(investigation_id=investigation_id, evidence_id=eid, source_type=output.source_type,
                      service=output.service, title=output.title, summary=output.summary, signals=output.signals,
                      data=output.data)
        db.add(ev)
        db.flush()
        evd = _evidence_dict(ev)
    payload = {"summary": output.summary, "data": output.data, "signals": output.signals}
    return record(ExecutionResult(tool, arguments, "success", evidence_ids=[eid], summary=output.summary,
                                  attempts=attempts, duration_ms=duration_ms, evidence=[evd],
                                  counts_against_budget=True), payload)
