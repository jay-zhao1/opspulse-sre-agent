"""Background worker: consumes jobs from Redis and recovers interrupted runs.

Run with ``python -m app.worker``. On startup it marks investigations whose heartbeat
went stale (worker crashed mid-run) as interrupted and re-queues them; the LangGraph
checkpointer then resumes each from its last completed node.
"""
from __future__ import annotations

import json
import signal
import time
from datetime import datetime, timedelta, timezone

import redis
from sqlalchemy import or_, select

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.db import session_scope
from app.models import EvaluationRun, Investigation

log = get_logger("worker")
STALE_AFTER = timedelta(seconds=90)
_running = True


def handle_job(job: dict) -> None:
    from app.agent.runner import run_investigation
    from app.evaluation.runner import run_evaluation

    try:
        if job.get("type") == "investigation":
            run_investigation(job["id"], crash_after=job.get("crash_after"))
        elif job.get("type") == "evaluation":
            run_evaluation(job["id"])
        else:
            log.warning("worker.unknown_job", job=job)
    except Exception:  # noqa: BLE001 - never let one job kill the worker
        log.exception("worker.job_failed", job=job)


def recover_orphans(client: redis.Redis | None) -> list[str]:
    """Re-queue investigations left running/queued by a crashed worker."""
    now = datetime.now(timezone.utc)
    recovered = []
    with session_scope() as db:
        rows = db.scalars(select(Investigation).where(
            Investigation.evaluation_run_id.is_(None),
            or_(Investigation.status == "queued",
                (Investigation.status == "running") & (Investigation.heartbeat_at < now - STALE_AFTER)),
        )).all()
        for inv in rows:
            if inv.status == "running":
                inv.status = "interrupted"
                inv.error = "Worker stopped during execution; resuming from checkpoint"
            recovered.append(inv.id)
        for run in db.scalars(select(EvaluationRun).where(EvaluationRun.status == "running")).all():
            run.status = "failed"
            run.error = "Worker stopped during evaluation"
    for inv_id in recovered:
        with session_scope() as db:
            inv = db.get(Investigation, inv_id)
            if inv.status == "interrupted":
                inv.status = "queued"
        job = {"type": "investigation", "id": inv_id}
        if client:
            client.rpush("opspulse:jobs", json.dumps(job))
    if recovered:
        log.info("worker.recovered", count=len(recovered), ids=recovered)
    return recovered


def main() -> None:
    configure_logging()
    settings = get_settings()
    client = redis.Redis.from_url(settings.redis_url, decode_responses=True)
    for _ in range(30):
        try:
            client.ping()
            break
        except redis.RedisError:
            time.sleep(1)

    def stop(*_):
        global _running
        _running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    from app.agent.runner import checkpointer

    with checkpointer():
        pass  # ensures checkpoint tables exist
    recover_orphans(client)
    log.info("worker.started", mode=settings.effective_mode)
    while _running:
        try:
            item = client.blpop(["opspulse:jobs"], timeout=2)
        except redis.RedisError as exc:
            log.warning("worker.redis_error", error=str(exc))
            time.sleep(2)
            continue
        if item:
            handle_job(json.loads(item[1]))
    log.info("worker.stopped")


if __name__ == "__main__":
    main()
