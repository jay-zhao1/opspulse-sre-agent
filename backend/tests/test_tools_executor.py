"""Integration tests for tools and the executor (real Postgres data)."""
from __future__ import annotations

import time
from datetime import timedelta

import pytest

from app.agent import executor, tools
from app.agent.executor import execute_tool_call
from app.db import SessionLocal
from app.models import Incident

from .conftest import new_investigation, seeded_incident


def _window(scenario_key: str):
    db = SessionLocal()
    inc = db.get(Incident, seeded_incident(scenario_key))
    db.close()
    s = inc.started_at
    return (s - timedelta(minutes=60)).isoformat(), (s + timedelta(minutes=30)).isoformat()


def test_query_logs_finds_scenario_signature():
    start, end = _window("db_pool_exhaustion")
    db = SessionLocal()
    out = tools.query_logs(db, tools.QueryLogsInput(service="order-service", start_time=start, end_time=end))
    db.close()
    assert out.data["by_level"].get("ERROR", 0) > 50
    assert any("db_connection_pool_exhaustion" in s["categories"] for s in out.signals)


def test_query_metrics_detects_anomaly_and_missing_metric():
    start, end = _window("memory_leak")
    db = SessionLocal()
    out = tools.query_metrics(db, tools.QueryMetricsInput(service="recommendation-service", metric_name="memory_utilization",
                                                          time_range={"start_time": start, "end_time": end}))
    missing = tools.query_metrics(db, tools.QueryMetricsInput(service="kafka", metric_name="memory_utilization",
                                                              time_range={"start_time": start, "end_time": end}))
    db.close()
    assert out.data["anomaly"] in ("spike", "rising")
    assert missing.data["found"] is False and "messages_in_rate" in missing.data["available_metrics"]


def test_deployments_dependencies_and_kb():
    db = SessionLocal()
    start, end = _window("bad_deployment")
    deps = tools.get_recent_deployments(db, tools.RecentDeploymentsInput(service="checkout-service",
                                                                          time_range={"start_time": start, "end_time": end}))
    assert any(d["version"] == "v2.14.0" for d in deps.data["deployments"])
    graph = tools.get_service_dependencies(db, tools.ServiceDependenciesInput(service="payment-service"))
    assert any(d["service"] == "fraud-service" for d in graph.data["downstream"])
    rb = tools.search_runbooks(db, tools.SearchRunbooksInput(query="redis timeout maxclients KEYS"))
    assert any("redis" in (r["title"] + r["excerpt"]).lower() for r in rb.data["results"][:2])
    pi = tools.search_past_incidents(db, tools.SearchPastIncidentsInput(query="connection pool exhausted orders"))
    assert any(i["incident_id"] == "INC-0712" for i in pi.data["incidents"])
    with pytest.raises(tools.ToolInputError):
        tools.get_service_dependencies(db, tools.ServiceDependenciesInput(service="nope-service"))
    db.close()


def test_executor_dedup_budget_and_validation():
    inv = new_investigation("bad_deployment")
    args = {"service": "checkout-service"}
    r1 = execute_tool_call(inv, "get_service_dependencies", args, 1)
    r2 = execute_tool_call(inv, "get_service_dependencies", args, 2)
    assert r1.status == "success" and r1.evidence_ids == ["EV-001"]
    assert r2.status == "duplicate" and r2.evidence_ids == ["EV-001"] and not r2.counts_against_budget
    bad = execute_tool_call(inv, "query_metrics", {"service": "x"}, 1)
    assert bad.status == "rejected" and "Invalid arguments" in bad.error
    over = execute_tool_call(inv, "get_service_dependencies", {"service": "order-service"}, 1, budget_remaining=0)
    assert over.status == "rejected" and "budget" in over.error
    unknown = execute_tool_call(inv, "drop_tables", {}, 1)
    assert unknown.status == "rejected"


def test_executor_retries_transient_failures(monkeypatch):
    inv = new_investigation("bad_deployment")
    calls = {"n": 0}
    real = tools.TOOLS["get_service_dependencies"]

    def flaky(db, args):
        calls["n"] += 1
        if calls["n"] < 3:
            raise tools.TransientToolError("blip")
        return real.fn(db, args)

    monkeypatch.setitem(tools.TOOLS, "get_service_dependencies", tools.ToolSpec(real.name, real.description, real.input_model, flaky))
    r = execute_tool_call(inv, "get_service_dependencies", {"service": "user-service"}, 1)
    assert r.status == "success" and r.attempts == 3


def test_executor_timeout(monkeypatch):
    from app.services import runtime

    inv = new_investigation("bad_deployment")
    real = tools.TOOLS["get_service_dependencies"]

    def slow(db, args):
        time.sleep(1.5)
        return real.fn(db, args)

    monkeypatch.setitem(tools.TOOLS, "get_service_dependencies", tools.ToolSpec(real.name, real.description, real.input_model, slow))
    monkeypatch.setattr(executor, "get_runtime", lambda: {**runtime.defaults(), "tool_timeout_seconds": 0.3, "tool_max_retries": 1})
    r = execute_tool_call(inv, "get_service_dependencies", {"service": "kafka"}, 1)
    assert r.status == "timeout" and r.attempts == 2
