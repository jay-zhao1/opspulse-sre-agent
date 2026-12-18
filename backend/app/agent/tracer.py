"""Execution tracing: persists AgentStep rows and streams them via Redis."""
from __future__ import annotations

import threading
from datetime import datetime, timezone

from sqlalchemy import func, select

from app.db import session_scope
from app.models import AgentStep
from app.services import events


class Tracer:
    def __init__(self, investigation_id: str) -> None:
        self.investigation_id = investigation_id
        self._lock = threading.Lock()

    def step(self, node: str, step_type: str, summary: str, details: dict | None = None, *,
             input_tokens: int = 0, output_tokens: int = 0, cost_usd: float = 0.0, duration_ms: int = 0) -> dict:
        with self._lock, session_scope() as db:
            seq = (db.scalar(select(func.max(AgentStep.seq)).where(AgentStep.investigation_id == self.investigation_id)) or 0) + 1
            row = AgentStep(investigation_id=self.investigation_id, seq=seq, node=node, step_type=step_type,
                            summary=summary, details=details or {}, input_tokens=input_tokens,
                            output_tokens=output_tokens, cost_usd=cost_usd, duration_ms=duration_ms,
                            created_at=datetime.now(timezone.utc))
            db.add(row)
            db.flush()
            payload = {"kind": "step", "seq": seq, "node": node, "step_type": step_type, "summary": summary,
                       "details": details or {}, "input_tokens": input_tokens, "output_tokens": output_tokens,
                       "cost_usd": cost_usd, "duration_ms": duration_ms, "created_at": row.created_at.isoformat()}
        events.publish(self.investigation_id, payload)
        return payload
