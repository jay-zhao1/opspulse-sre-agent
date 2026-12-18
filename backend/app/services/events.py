"""Redis pub/sub for live investigation progress, plus the job queue."""
from __future__ import annotations

import json
import threading
from typing import Any

import redis

from app.core.config import get_settings
from app.core.logging import get_logger

log = get_logger("events")
JOB_QUEUE = "opspulse:jobs"
_client: redis.Redis | None = None


def redis_client() -> redis.Redis:
    global _client
    if _client is None:
        _client = redis.Redis.from_url(get_settings().redis_url, decode_responses=True, socket_timeout=5,
                                       socket_connect_timeout=2)
    return _client


def channel(investigation_id: str) -> str:
    return f"opspulse:investigation:{investigation_id}"


def publish(investigation_id: str, event: dict[str, Any]) -> None:
    try:
        redis_client().publish(channel(investigation_id), json.dumps(event, default=str))
    except redis.RedisError as exc:  # progress is also persisted in the DB; SSE falls back to polling
        log.warning("events.publish_failed", error=str(exc))


def enqueue(job: dict[str, Any]) -> str:
    """Queue a job for the worker. Returns 'inline' or 'queued'."""
    settings = get_settings()
    if not settings.inline_worker:
        try:
            redis_client().rpush(JOB_QUEUE, json.dumps(job))
            return "queued"
        except redis.RedisError as exc:
            log.warning("jobs.enqueue_failed_fallback_inline", error=str(exc))
    from app.worker import handle_job

    threading.Thread(target=handle_job, args=(job,), daemon=True, name=f"job-{job.get('type')}").start()
    return "inline"


def redis_healthy() -> bool:
    try:
        return bool(redis_client().ping())
    except redis.RedisError:
        return False
