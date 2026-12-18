"""Unit tests: pure functions (no database)."""
from __future__ import annotations

import math

from app.agent.executor import args_hash
from app.agent.llm.gemini import inline_refs
from app.agent.patterns import classify_text, match_log_message
from app.agent.report import validate_report
from app.agent.schemas import InvestigationReport, RootCause
from app.agent.tools import QueryMetricsInput, normalize_message
from app.evaluation.scoring import aggregate, score_investigation
from app.rag.chunking import chunk_text
from app.rag.embeddings import LocalHashEmbedder
from app.services.pricing import estimate_cost
from app.simulation.generator import generate
from app.simulation.scenarios import SCENARIO_BY_KEY, SCENARIOS


def test_log_signatures_map_to_categories():
    assert "db_connection_pool_exhaustion" in match_log_message("QueuePool limit of size 20 overflow 0 reached")
    assert "memory_leak" in match_log_message("Container x killed: OOMKilled (exit code 137)")
    assert "kafka_consumer_lag" in match_log_message("CommitFailedException: group has already rebalanced")
    assert match_log_message("GET /products 200 in 12ms") == []


def test_classify_text():
    assert classify_text("pods restarting with OOMKilled, heap growing")[0] == "memory_leak"
    assert classify_text("Redis timeout reading from socket")[0] == "redis_timeout"


def test_normalize_message_groups_variable_parts():
    a = normalize_message("checkout aborted cart_id=c_ab12cd34: failed after 120ms")
    b = normalize_message("checkout aborted cart_id=c_zz99yy88: failed after 9ms")
    assert a == b


def test_args_hash_is_order_independent():
    assert args_hash("t", {"a": 1, "b": 2}) == args_hash("t", {"b": 2, "a": 1})
    assert args_hash("t", {"a": 1}) != args_hash("t", {"a": 2})


def test_time_range_validation():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        QueryMetricsInput(service="x", metric_name="m", time_range={"start_time": "2026-01-02T00:00:00Z",
                                                                     "end_time": "2026-01-01T00:00:00Z"})


def test_chunking_keeps_headings_and_size():
    text = "# Title\n\nintro para\n\n## Symptoms\n\n" + ("word " * 400) + "\n\n## Fix\n\nrestart it"
    chunks = chunk_text(text, title="Doc", max_chars=500)
    assert len(chunks) >= 3
    assert all(len(c.content) < 700 for c in chunks)
    assert any("Symptoms" in c.content for c in chunks)


def test_local_embedder_similarity_ordering():
    e = LocalHashEmbedder(256)
    q, a, b = e.embed(["redis timeout sessions", "Runbook: Redis latency and client timeouts", "Kafka consumer lag"])
    cos = lambda x, y: sum(i * j for i, j in zip(x, y))  # noqa: E731 - vectors are normalised
    assert math.isclose(sum(v * v for v in q), 1.0, rel_tol=1e-6)
    assert cos(q, a) > cos(q, b)


def test_validate_report_strips_invalid_citations():
    rep = InvestigationReport(executive_summary="x", confidence_level="high",
                              probable_root_cause=RootCause(title="Bad", service="s", description="d",
                                                            evidence_ids=["EV-001", "EV-999"], confidence=0.9))
    out = validate_report(rep, {"EV-001"})
    assert out["probable_root_cause"]["evidence_ids"] == ["EV-001"]
    assert out["validation"]["invalid_evidence_ids"] == ["EV-999"]
    assert out["validation"]["evidence_validity"] == 0.5


def test_validate_report_downgrades_unsupported_claims():
    rep = InvestigationReport(executive_summary="x", confidence_level="high",
                              probable_root_cause=RootCause(title="Bad", service="s", description="d",
                                                            evidence_ids=["EV-404"], confidence=0.9))
    out = validate_report(rep, set())
    assert out["confidence_level"] == "low"
    assert out["probable_root_cause"]["confidence"] <= 0.3


def test_inline_refs_removes_defs():
    schema = inline_refs(InvestigationReport.model_json_schema())
    assert "$defs" not in schema and "$ref" not in str(schema)


def test_generator_is_deterministic():
    from datetime import datetime, timezone

    anchor = datetime(2026, 1, 1, tzinfo=timezone.utc)
    a, b = generate(7, anchor), generate(7, anchor)
    assert len(a.logs) == len(b.logs) and a.metrics[:50] == b.metrics[:50]
    assert len({i["scenario_key"] for i in a.incidents}) == len(SCENARIOS) >= 8


def test_scenarios_descriptions_do_not_leak_ground_truth():
    for s in SCENARIOS:
        if s.root_cause_service != s.incident_service:
            assert s.root_cause_service not in s.description or s.key == "network_packet_loss"


def test_scoring_and_aggregate():
    sc = SCENARIO_BY_KEY["bad_deployment"]
    report = {"probable_root_cause": {"title": "Bad deployment v2.14.0", "category": "bad_deployment",
                                      "service": "checkout-service", "description": "KeyError after deploy; rollback",
                                      "evidence_ids": ["EV-001"], "confidence": 0.9},
              "supporting_evidence": [], "timeline": [], "validation": {"evidence_validity": 1.0}}
    ev = [{"evidence_id": "EV-001", "source_type": "deployments", "service": "checkout-service",
           "summary": "checkout-service v2.14.0", "data": {"x": "v2.14.0"}}]
    s = score_investigation(sc, report, ev)
    assert s.root_cause_correct and s.diagnosis_score == 1.0
    assert s.evidence_coverage == round(1 / 3, 3)
    rows = [{"mode": "agent", "repetition": 1, "scenario_key": sc.key, "root_cause_correct": True, "diagnosis_score": 1.0,
             "evidence_validity": 1.0, "evidence_coverage": 0.33, "tool_success_rate": 1.0, "tool_calls": 5,
             "latency_ms": 100, "input_tokens": 10, "output_tokens": 5, "cost_usd": 0.01, "predicted_category": "x"}]
    agg = aggregate(rows)
    assert agg["by_mode"]["agent"]["root_cause_accuracy"] == 1.0


def test_cost_estimate():
    assert estimate_cost("gemini-2.5-flash", 1_000_000, 1_000_000) == 2.8
