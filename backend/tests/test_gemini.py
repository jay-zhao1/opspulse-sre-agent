"""GeminiLLM against a fake google-genai client (no network)."""
from __future__ import annotations

import json
from types import SimpleNamespace

from app.agent.llm.gemini import GeminiLLM
from app.agent.schemas import AnalysisOutput, InvestigationReport, RootCause

VIEW = {"incident": {"id": "INC-1", "title": "t", "description": "d", "service": "checkout-service",
                     "started_at": "2026-01-01T00:00:00+00:00"},
        "window": {"start": "a", "end": "b"}, "evidence": [], "hypotheses": [], "tool_history": [],
        "budget_remaining": 5, "tool_budget": 5, "iteration": 0, "max_iterations": 4}


class FakeModels:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []

    def generate_content(self, model, contents, config):
        self.calls.append(config)
        return self.responses.pop(0)


def _usage(i, o):
    return SimpleNamespace(prompt_token_count=i, candidates_token_count=o, thoughts_token_count=None)


def test_plan_parses_function_calls():
    resp = SimpleNamespace(function_calls=[SimpleNamespace(name="query_logs", args={"service": "checkout-service",
                                                                                      "start_time": "a", "end_time": "b"})],
                           text=None, usage_metadata=_usage(1200, 40))
    llm = GeminiLLM("k", "gemini-2.5-flash", client=SimpleNamespace(models=FakeModels([resp])))
    out = llm.plan(VIEW, 3)
    assert not out.conclude and out.tool_calls[0].tool == "query_logs"
    assert out.usage.input_tokens == 1200 and not out.usage.estimated
    cfg = llm._client.models.calls[0]
    names = [d.name for d in cfg.tools[0].function_declarations]
    assert "finish_investigation" in names and "search_runbooks" in names


def test_plan_finish():
    resp = SimpleNamespace(function_calls=[SimpleNamespace(name="finish_investigation", args={"reason": "verified"})],
                           text=None, usage_metadata=_usage(10, 5))
    llm = GeminiLLM("k", "gemini-2.5-flash", client=SimpleNamespace(models=FakeModels([resp])))
    assert llm.plan(VIEW, 3).conclude


def test_structured_output_with_repair():
    good = InvestigationReport(executive_summary="s", confidence_level="low",
                               probable_root_cause=RootCause(title="x", service="s", description="d", confidence=0.2))
    bad = SimpleNamespace(text="{not json", usage_metadata=_usage(100, 10))
    ok = SimpleNamespace(text=good.model_dump_json(), usage_metadata=_usage(120, 50))
    llm = GeminiLLM("k", "gemini-2.5-flash", client=SimpleNamespace(models=FakeModels([bad, ok])))
    res = llm.report(VIEW)
    assert res.report.probable_root_cause.title == "x"
    assert res.usage.input_tokens == 220


def test_analyze():
    payload = AnalysisOutput(hypotheses=[], missing_information=["m"], strategy_note="")
    resp = SimpleNamespace(text=json.dumps(payload.model_dump()), usage_metadata=_usage(5, 5))
    llm = GeminiLLM("k", "gemini-2.5-flash", client=SimpleNamespace(models=FakeModels([resp])))
    assert llm.analyze(VIEW).output.missing_information == ["m"]
