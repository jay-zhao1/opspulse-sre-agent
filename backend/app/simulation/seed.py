"""Database seeding: users, topology, telemetry, incidents and knowledge base.

Run with ``python -m app.simulation.seed [--reset]``. Seeding is idempotent: it is
skipped when services already exist unless ``--reset`` is passed.
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging, get_logger
from app.core.security import hash_password
from app.db import engine, session_scope
from app.models import (
    Deployment,
    Incident,
    IncidentEvent,
    Service,
    ServiceDependency,
    SystemSetting,
    User,
)
from app.rag.store import ingest_document
from app.simulation.generator import generate
from app.simulation.knowledge_docs import HISTORICAL_INCIDENTS, all_documents
from app.simulation.topology import DEPENDENCIES, SERVICES

log = get_logger("seed")

DEMO_USERS = [
    ("admin@opspulse.dev", "Ada Admin", "admin", "admin123"),
    ("engineer@opspulse.dev", "Eli Engineer", "engineer", "engineer123"),
    ("viewer@opspulse.dev", "Vic Viewer", "viewer", "viewer123"),
]

TELEMETRY_TABLES = ["log_entries", "metric_points", "deployments"]


def next_incident_id(db: Session) -> str:
    n = db.scalar(select(func.count()).select_from(Incident)) or 0
    candidate = 1001 + n
    while db.get(Incident, f"INC-{candidate}"):
        candidate += 1
    return f"INC-{candidate}"


def _copy_rows(db: Session, table: str, columns: list[str], rows) -> None:
    raw = db.connection().connection.driver_connection
    with raw.cursor() as cur:
        with cur.copy(f"COPY {table} ({', '.join(columns)}) FROM STDIN") as copy:
            for row in rows:
                copy.write_row(row)


def seed_users(db: Session) -> None:
    for email, name, role, pw in DEMO_USERS:
        if not db.scalar(select(User).where(User.email == email)):
            db.add(User(email=email, full_name=name, role=role, hashed_password=hash_password(pw)))


def seed_all(reset: bool = False, anchor: datetime | None = None) -> dict:
    settings = get_settings()
    anchor = (anchor or datetime.now(timezone.utc)).replace(second=0, microsecond=0)
    with session_scope() as db:
        if reset:
            db.execute(text(
                "TRUNCATE evaluation_results, evaluation_runs, evidence, tool_executions, agent_steps, investigations, "
                "incident_events, incidents, log_entries, metric_points, deployments, knowledge_chunks, "
                "knowledge_documents, service_dependencies, services RESTART IDENTITY CASCADE"
            ))
            # LangGraph checkpoint tables (created lazily by the checkpointer)
            db.execute(text("DO $$ BEGIN IF to_regclass('checkpoints') IS NOT NULL THEN "
                            "TRUNCATE checkpoints, checkpoint_blobs, checkpoint_writes; END IF; END $$;"))
        seed_users(db)
        if db.scalar(select(func.count()).select_from(Service)):
            log.info("seed.skipped", reason="already seeded")
            return {"skipped": True}

        for s in SERVICES:
            db.add(Service(**s))
        for src, tgt, typ, crit in DEPENDENCIES:
            db.add(ServiceDependency(source=src, target=tgt, dep_type=typ, critical=crit))

        data = generate(settings.simulation_seed, anchor)
        _copy_rows(db, "metric_points", ["ts", "service", "metric_name", "value"], data.metrics)
        _copy_rows(db, "log_entries", ["ts", "service", "level", "message", "host", "trace_id", "attributes"],
                   ((r["ts"], r["service"], r["level"], r["message"], r["host"], r["trace_id"], json.dumps(r["attributes"]))
                    for r in data.logs))
        for d in data.deployments:
            db.add(Deployment(**d))

        # Active incidents raised by simulated monitoring alerts (one per scenario).
        for inc in sorted(data.incidents, key=lambda i: i["started_at"]):
            iid = next_incident_id(db)
            age_h = (anchor - inc["started_at"]).total_seconds() / 3600
            status = "open" if age_h < 30 else "resolved"
            incident = Incident(id=iid, source="alert", status=status, labels={"alertname": "SLOBurnRate"}, **inc)
            if status == "resolved":
                incident.resolved_at = inc["started_at"] + timedelta(minutes=55)
                incident.resolution_summary = "Mitigated by on-call; root cause analysis pending AI investigation."
            db.add(incident)
            db.flush()
            db.add(IncidentEvent(incident_id=iid, ts=inc["detected_at"], event_type="alert",
                                 message=f"Alert fired: {inc['title']} ({inc['severity']})", actor="alertmanager"))
            if status == "resolved":
                db.add(IncidentEvent(incident_id=iid, ts=incident.resolved_at, event_type="status_change",
                                     message="Status changed to resolved", actor="eli@opspulse.dev"))

        # Historical resolved incidents (searchable via postmortems).
        for h in HISTORICAL_INCIDENTS:
            started = anchor - timedelta(days=h["days_ago"])
            db.add(Incident(
                id=h["id"], title=h["title"], description=h["root_cause"], service=h["service"],
                affected_services=h["affected"], severity=h["severity"], status="closed", source="historical",
                started_at=started, detected_at=started + timedelta(minutes=4), resolved_at=started + timedelta(minutes=45),
                root_cause=h["root_cause"], resolution_summary=h["resolution"], labels={"category": h["category"]},
            ))

        docs = all_documents()
        for d in docs:
            ingest_document(db, **d)

        db.merge(SystemSetting(key="simulation", value={"seed": settings.simulation_seed, "anchor": anchor.isoformat()}))
        summary = {"metrics": len(data.metrics), "logs": len(data.logs), "deployments": len(data.deployments),
                   "incidents": len(data.incidents) + len(HISTORICAL_INCIDENTS), "documents": len(docs),
                   "anchor": anchor.isoformat()}
        log.info("seed.completed", **summary)
        return summary


def main() -> None:
    configure_logging()
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true", help="truncate data tables before seeding")
    args = parser.parse_args()
    print(seed_all(reset=args.reset))
    engine.dispose()


if __name__ == "__main__":
    main()
