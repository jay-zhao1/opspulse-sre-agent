"""Evaluation runner: baseline vs tool-enabled agent on every scenario, N repetitions.

Both modes use the same LLM client (same provider/model) and the same initial
incident description. All numbers stored come from these actual runs.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timezone

from sqlalchemy import select

from app.agent import executor
from app.agent.runner import run_investigation
from app.core.logging import get_logger
from app.db import session_scope
from app.evaluation.scoring import aggregate, score_investigation
from app.models import (
    EvaluationResult,
    EvaluationRun,
    Evidence,
    Incident,
    Investigation,
    ToolExecution,
)
from app.simulation.scenarios import SCENARIO_BY_KEY, SCENARIOS
from app.simulation.seed import next_incident_id

log = get_logger("evaluation")

RESULT_FIELDS = ["run_id", "scenario_key", "mode", "repetition", "investigation_id", "ground_truth_category",
                 "ground_truth_service", "predicted_category", "predicted_service", "confidence", "root_cause_correct",
                 "diagnosis_score", "evidence_validity", "evidence_coverage", "tool_calls", "tool_success_rate",
                 "latency_ms", "input_tokens", "output_tokens", "cost_usd", "error"]


def result_row(r: EvaluationResult) -> dict:
    return {f: getattr(r, f) for f in RESULT_FIELDS}


def _eval_incident(db, run_id: str, scenario_key: str) -> str:
    sc = SCENARIO_BY_KEY[scenario_key]
    template = db.scalars(select(Incident).where(Incident.scenario_key == scenario_key, Incident.source == "alert")
                          .order_by(Incident.started_at)).first()
    if template is None:
        raise RuntimeError(f"Scenario '{scenario_key}' has not been seeded")
    iid = next_incident_id(db)
    db.add(Incident(id=iid, title=sc.title, description=sc.description, service=sc.incident_service,
                    affected_services=list(sc.affected_services), severity=sc.severity, status="open", source="evaluation",
                    started_at=template.started_at, detected_at=template.detected_at, scenario_key=scenario_key,
                    labels={"evaluation_run": run_id}))
    db.flush()
    return iid


def run_evaluation(run_id: str) -> None:
    with session_scope() as db:
        run = db.get(EvaluationRun, run_id)
        if run is None or run.status in ("completed", "failed"):
            return
        cfg = run.config
        scenarios = cfg.get("scenarios") or [s.key for s in SCENARIOS]
        modes = cfg.get("modes") or ["baseline", "agent"]
        reps = int(cfg.get("repetitions", 1))
        budget = int(cfg.get("tool_budget", 14))
        failure_rate = float(cfg.get("tool_failure_injection_rate", 0.0))
        run.status = "running"
        run.total = len(scenarios) * len(modes) * reps
        run.progress = 0
        incidents = {k: _eval_incident(db, run_id, k) for k in scenarios}
        provider, model = run.llm_provider, run.model_name
    try:
        for rep in range(1, reps + 1):
            for key in scenarios:
                for mode in modes:
                    _run_one(run_id, key, mode, rep, incidents[key], budget, failure_rate, provider, model)
                    with session_scope() as db:
                        db.get(EvaluationRun, run_id).progress += 1
        with session_scope() as db:
            run = db.get(EvaluationRun, run_id)
            rows = [result_row(r) for r in run.results]
            run.summary = aggregate(rows)
            run.status = "completed"
            run.completed_at = datetime.now(timezone.utc)
        log.info("evaluation.completed", run_id=run_id)
    except Exception as exc:  # noqa: BLE001
        log.exception("evaluation.failed", run_id=run_id)
        with session_scope() as db:
            run = db.get(EvaluationRun, run_id)
            run.status = "failed"
            run.error = f"{type(exc).__name__}: {exc}"
            run.summary = aggregate([result_row(r) for r in run.results]) if run.results else {}
            run.completed_at = datetime.now(timezone.utc)


def _run_one(run_id, key, mode, rep, incident_id, budget, failure_rate, provider, model) -> None:
    sc = SCENARIO_BY_KEY[key]
    with session_scope() as db:
        inv = Investigation(incident_id=incident_id, mode=mode, llm_provider=provider, model_name=model,
                            tool_budget=budget, evaluation_run_id=run_id)
        db.add(inv)
        db.flush()
        inv_id = inv.id
    if failure_rate > 0:
        executor.FAILURE_RATE_OVERRIDES[inv_id] = failure_rate
    try:
        run_investigation(inv_id)
    finally:
        executor.FAILURE_RATE_OVERRIDES.pop(inv_id, None)
    with session_scope() as db:
        inv = db.get(Investigation, inv_id)
        evidence = [{"evidence_id": e.evidence_id, "source_type": e.source_type, "service": e.service,
                     "summary": e.summary, "data": e.data}
                    for e in db.scalars(select(Evidence).where(Evidence.investigation_id == inv_id)).all()]
        execs = db.scalars(select(ToolExecution).where(ToolExecution.investigation_id == inv_id)).all()
        real = [t for t in execs if t.status != "duplicate"]
        score = score_investigation(sc, inv.report, evidence if mode == "agent" else [])
        db.add(EvaluationResult(
            run_id=run_id, scenario_key=key, mode=mode, repetition=rep, investigation_id=inv_id,
            ground_truth_category=sc.category, ground_truth_service=sc.root_cause_service,
            predicted_category=score.predicted_category, predicted_service=score.predicted_service,
            predicted_root_cause=score.predicted_root_cause, confidence=score.confidence,
            root_cause_correct=score.root_cause_correct, diagnosis_score=score.diagnosis_score,
            evidence_validity=score.evidence_validity if mode == "agent" else None,
            evidence_coverage=score.evidence_coverage,
            tool_calls=len(real), tool_success_rate=(round(sum(1 for t in real if t.status == "success") / len(real), 4) if real else None),
            latency_ms=inv.latency_ms or 0, input_tokens=inv.input_tokens, output_tokens=inv.output_tokens,
            cost_usd=inv.cost_usd, error=inv.error if inv.status != "completed" else None,
            details={**score.details, "status": inv.status, "termination_reason": inv.termination_reason,
                     "retries": sum(max(0, t.attempts - 1) for t in execs)},
        ))


def export_csv(run: EvaluationRun) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=RESULT_FIELDS)
    w.writeheader()
    for r in sorted(run.results, key=lambda r: (r.repetition, r.scenario_key, r.mode)):
        w.writerow(result_row(r))
    return buf.getvalue()


def export_json(run: EvaluationRun) -> str:
    return json.dumps({
        "run": {"id": run.id, "name": run.name, "status": run.status, "llm_provider": run.llm_provider,
                "model_name": run.model_name, "config": run.config, "created_at": run.created_at.isoformat(),
                "completed_at": run.completed_at.isoformat() if run.completed_at else None},
        "summary": run.summary,
        "results": [result_row(r) for r in sorted(run.results, key=lambda r: (r.repetition, r.scenario_key, r.mode))],
    }, indent=2, default=str)
