"""Test fixtures. Requires PostgreSQL with pgvector and (optionally) Redis.

Uses a separate database (default ``opspulse_test``) that is recreated per session.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone

TEST_DB = os.environ.get("TEST_DATABASE_NAME", "opspulse_test")
PG_BASE = os.environ.get("TEST_PG_BASE", "postgresql+psycopg://postgres:postgres@localhost:5432")
os.environ["DATABASE_URL"] = f"{PG_BASE}/{TEST_DB}"
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/15")
os.environ["INLINE_WORKER"] = "true"
os.environ["SEED_ON_STARTUP"] = "false"
os.environ["AGENT_MODE"] = "demo"
os.environ["LOG_JSON"] = "false"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["TOOL_BACKOFF_BASE_SECONDS"] = "0.01"
os.environ["ENVIRONMENT"] = "test"

import psycopg  # noqa: E402
import pytest  # noqa: E402

ANCHOR = datetime(2026, 12, 1, 12, 0, tzinfo=timezone.utc)


def _recreate_db() -> None:
    admin_url = PG_BASE.replace("postgresql+psycopg://", "postgresql://") + "/postgres"
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{TEST_DB}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{TEST_DB}"')


@pytest.fixture(scope="session", autouse=True)
def database():
    _recreate_db()
    from alembic.config import Config

    from alembic import command

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.upgrade(cfg, "head")
    from app.simulation.seed import seed_all

    seed_all(anchor=ANCHOR)
    yield
    from app.db import engine

    engine.dispose()


@pytest.fixture(scope="session")
def client(database):
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


def _token(client, email: str, password: str) -> dict:
    r = client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="session")
def admin_h(client):
    return _token(client, "admin@opspulse.dev", "admin123")


@pytest.fixture(scope="session")
def engineer_h(client):
    return _token(client, "engineer@opspulse.dev", "engineer123")


@pytest.fixture(scope="session")
def viewer_h(client):
    return _token(client, "viewer@opspulse.dev", "viewer123")


def seeded_incident(scenario_key: str) -> str:
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import Incident

    with session_scope() as db:
        return db.scalars(select(Incident.id).where(Incident.scenario_key == scenario_key, Incident.source == "alert")).first()


def new_investigation(scenario_key: str, mode: str = "agent", budget: int = 14) -> str:
    from app.db import session_scope
    from app.models import Investigation

    with session_scope() as db:
        inv = Investigation(incident_id=seeded_incident(scenario_key), mode=mode, llm_provider="simulated",
                            model_name="opspulse-sim-reasoner-v1", tool_budget=budget)
        db.add(inv)
        db.flush()
        return inv.id
