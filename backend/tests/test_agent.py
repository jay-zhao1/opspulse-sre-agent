"""Agent workflow + agent evaluation tests (demo engine, real tools and DB)."""
from __future__ import annotations

import pytest
from sqlalchemy import select

from app.agent.runner import run_investigation
from app.db import session_scope
from app.models import AgentStep, Investigation, ToolExecution
from app.simulation.scenarios import SCENARIOS

from .conftest import new_investigation


@pytest.mark.parametrize("scenario", [s.key for s in SCENARIOS])
def test_agent_diagnoses_scenario(scenario):
    """Agent evaluation test: the tool-enabled agent should find the ground-truth category."""
    from app.simulation.scenarios import SCENARIO_BY_KEY

    sc = SCENARIO_BY_KEY[scenario]
    inv_id = new_investigation(scenario)
    assert run_investigation(inv_id) == "completed"
    with session_scope() as db:
        inv = db.get(Investigation, inv_id)
        rc = inv.report["probable_root_cause"]
        assert rc["category"] == sc.category
        assert rc["service"] in sc.accepted_services
        assert inv.report["validation"]["invalid_evidence_ids"] == []
        assert inv.tool_calls_used <= inv.tool_budget
        assert rc["evidence_ids"], "root cause must cite evidence"


def test_bounded_budget_terminates():
    inv_id = new_investigation("network_packet_loss", budget=3)
    assert run_investigation(inv_id) == "completed"
    with session_scope() as db:
        inv = db.get(Investigation, inv_id)
        n = len(db.scalars(select(ToolExecution).where(ToolExecution.investigation_id == inv_id,
                                                       ToolExecution.status != "duplicate")).all())
        assert n <= 3
        assert inv.termination_reason == "budget_exhausted"
        assert inv.report["missing_information"]


def test_crash_and_resume_from_checkpoint():
    inv_id = new_investigation("downstream_failure")
    assert run_investigation(inv_id, crash_after="execute_tools") == "interrupted"
    with session_scope() as db:
        calls_before = len(db.scalars(select(ToolExecution).where(ToolExecution.investigation_id == inv_id)).all())
    assert calls_before > 0
    assert run_investigation(inv_id) == "completed"
    with session_scope() as db:
        inv = db.get(Investigation, inv_id)
        assert inv.attempts == 2
        assert inv.report["probable_root_cause"]["service"] == "fraud-service"
        steps = db.scalars(select(AgentStep).where(AgentStep.investigation_id == inv_id)).all()
        assert any(s.node == "resume" for s in steps)
        # Tools executed before the crash were not re-executed after resumption.
        dup = db.scalars(select(ToolExecution).where(ToolExecution.investigation_id == inv_id,
                                                     ToolExecution.status == "success")).all()
        hashes = [t.args_hash for t in dup]
        assert len(hashes) == len(set(hashes))


def test_cancellation():
    inv_id = new_investigation("cpu_saturation")
    with session_scope() as db:
        db.get(Investigation, inv_id).cancel_requested = True
    assert run_investigation(inv_id) == "cancelled"


def test_cancel_mid_run(monkeypatch):
    from app.agent import graph

    inv_id = new_investigation("redis_timeout")
    original = graph.InvestigationAgent.analyze

    def analyze_then_cancel(self, state):
        with session_scope() as db:
            db.get(Investigation, inv_id).cancel_requested = True
        return original(self, state)

    monkeypatch.setattr(graph.InvestigationAgent, "analyze", analyze_then_cancel)
    assert run_investigation(inv_id) == "cancelled"


def test_strategy_change_recorded():
    inv_id = new_investigation("db_pool_exhaustion")
    run_investigation(inv_id)
    with session_scope() as db:
        steps = db.scalars(select(AgentStep).where(AgentStep.investigation_id == inv_id, AgentStep.node == "analyze")).all()
        assert any(s.details.get("strategy_change") for s in steps)


def test_baseline_uses_no_tools():
    inv_id = new_investigation("downstream_failure", mode="baseline")
    assert run_investigation(inv_id) == "completed"
    with session_scope() as db:
        assert not db.scalars(select(ToolExecution).where(ToolExecution.investigation_id == inv_id)).all()
        inv = db.get(Investigation, inv_id)
        assert inv.report["probable_root_cause"]["evidence_ids"] == []
