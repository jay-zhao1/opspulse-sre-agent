from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.deps import audit, get_current_user, get_db, require_role
from app.evaluation.runner import export_csv, export_json, result_row
from app.models import EvaluationResult, EvaluationRun, User
from app.schemas import EvaluationCreate, EvaluationRunOut
from app.services import events
from app.simulation.scenarios import SCENARIO_BY_KEY, SCENARIOS

router = APIRouter(prefix="/api/evaluation", tags=["evaluation"])


@router.get("/scenarios", summary="Evaluation scenarios (names only; ground truth via /api/simulation/scenarios)")
def scenarios(_: User = Depends(get_current_user)):
    return [{"key": s.key, "name": s.name, "title": s.title, "severity": s.severity, "incident_service": s.incident_service}
            for s in SCENARIOS]


@router.get("/runs", response_model=list[EvaluationRunOut])
def list_runs(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return db.scalars(select(EvaluationRun).order_by(EvaluationRun.created_at.desc())).all()


@router.post("/runs", response_model=EvaluationRunOut, status_code=status.HTTP_202_ACCEPTED)
def create_run(body: EvaluationCreate, request: Request, db: Session = Depends(get_db),
               user: User = Depends(require_role("engineer"))):
    unknown = [k for k in (body.scenarios or []) if k not in SCENARIO_BY_KEY]
    if unknown:
        raise HTTPException(422, f"Unknown scenario(s): {', '.join(unknown)}")
    s = get_settings()
    provider, model = ("gemini", s.gemini_model) if s.effective_mode == "ai" else ("simulated", "opspulse-sim-reasoner-v1")
    run = EvaluationRun(name=body.name, llm_provider=provider, model_name=model, created_by=user.id,
                        config=body.model_dump(), total=len(body.scenarios or SCENARIOS) * len(body.modes) * body.repetitions)
    db.add(run)
    db.flush()
    audit(db, user, "evaluation.start", "evaluation_run", run.id, body.model_dump(), request)
    db.commit()
    events.enqueue({"type": "evaluation", "id": run.id})
    db.refresh(run)
    return run


@router.get("/runs/{run_id}")
def get_run(run_id: str, db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    run = db.get(EvaluationRun, run_id)
    if not run:
        raise HTTPException(404, "Evaluation run not found")
    results = db.scalars(select(EvaluationResult).where(EvaluationResult.run_id == run_id)
                         .order_by(EvaluationResult.repetition, EvaluationResult.scenario_key, EvaluationResult.mode)).all()
    return {**EvaluationRunOut.model_validate(run).model_dump(mode="json"),
            "results": [{**result_row(r), "predicted_root_cause": r.predicted_root_cause, "details": r.details} for r in results]}


@router.get("/runs/{run_id}/export", summary="Export results as CSV or JSON")
def export(run_id: str, format: str = Query(default="csv", pattern="^(csv|json)$"), db: Session = Depends(get_db),
           _: User = Depends(get_current_user)):
    run = db.get(EvaluationRun, run_id)
    if not run:
        raise HTTPException(404, "Evaluation run not found")
    if format == "csv":
        return Response(export_csv(run), media_type="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="evaluation-{run_id[:8]}.csv"'})
    return Response(export_json(run), media_type="application/json",
                    headers={"Content-Disposition": f'attachment; filename="evaluation-{run_id[:8]}.json"'})
