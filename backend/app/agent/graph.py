"""LangGraph investigation state machine.

    initialize -> plan --(tool calls)--> execute_tools -> analyze --(continue)--> plan
                    |                                      |
                    +--(conclude)--> report <--(budget / max iterations)--+
                    +--(cancelled)--> cancelled                           |
                                                     analyze --(cancelled)--> cancelled

State is checkpointed (PostgresSaver) after every node, keyed by investigation id,
so an interrupted run resumes from the last completed node.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from app.agent.executor import args_hash, execute_tool_call
from app.agent.llm.base import AgentLLM, Usage
from app.agent.report import validate_report
from app.agent.tracer import Tracer
from app.core.config import get_settings
from app.db import session_scope
from app.models import Investigation


class InvestigationState(TypedDict, total=False):
    investigation_id: str
    incident: dict
    window: dict
    messages: list[dict]
    evidence: list[dict]
    hypotheses: list[dict]
    tool_history: list[dict]
    pending_calls: list[dict]
    tool_budget: int
    budget_remaining: int
    iteration: int
    max_iterations: int
    missing_information: list[str]
    status: str  # running | concluding | completed | cancelled
    termination_reason: str | None
    strategy_notes: list[str]
    report: dict | None
    token_usage: dict


class CancelledError(Exception):
    pass


class SimulatedCrash(RuntimeError):
    """Raised in tests/demos to emulate a worker crash after a given node."""


def _view(state: InvestigationState) -> dict:
    return {
        "incident": state["incident"], "window": state["window"], "evidence": state.get("evidence", []),
        "hypotheses": state.get("hypotheses", []), "tool_history": state.get("tool_history", []),
        "budget_remaining": state["budget_remaining"], "tool_budget": state["tool_budget"],
        "iteration": state.get("iteration", 0), "max_iterations": state["max_iterations"],
        "missing_information": state.get("missing_information", []),
        "termination_reason": state.get("termination_reason"),
    }


def _add_usage(state: InvestigationState, usage: Usage) -> dict:
    tu = dict(state.get("token_usage") or {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "llm_calls": 0})
    tu["input_tokens"] += usage.input_tokens
    tu["output_tokens"] += usage.output_tokens
    tu["cost_usd"] = round(tu["cost_usd"] + usage.cost_usd, 6)
    tu["llm_calls"] = tu.get("llm_calls", 0) + 1
    tu["estimated"] = usage.estimated
    return tu


class InvestigationAgent:
    def __init__(self, llm: AgentLLM, tracer: Tracer) -> None:
        self.llm = llm
        self.tracer = tracer
        self.settings = get_settings()

    # ----------------------------------------------------------- utilities
    def _cancel_requested(self, investigation_id: str) -> bool:
        with session_scope() as db:
            inv = db.get(Investigation, investigation_id)
            if inv:
                inv.heartbeat_at = datetime.now(timezone.utc)
            return bool(inv and inv.cancel_requested)

    # --------------------------------------------------------------- nodes
    def initialize(self, state: InvestigationState) -> dict:
        start = datetime.fromisoformat(state["incident"]["started_at"])
        window = {"start": (start - timedelta(minutes=60)).isoformat(), "end": (start + timedelta(minutes=30)).isoformat()}
        self.tracer.step("initialize", "status", f"Investigation started for {state['incident']['id']}: {state['incident']['title']}",
                         {"budget": state["tool_budget"], "max_iterations": state["max_iterations"],
                          "provider": self.llm.provider, "model": self.llm.model})
        return {"window": window, "status": "running", "iteration": 0, "evidence": [], "hypotheses": [],
                "tool_history": [], "pending_calls": [], "missing_information": [], "strategy_notes": [],
                "messages": [{"role": "system", "content": f"Investigate incident {state['incident']['id']}"}],
                "token_usage": {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0, "llm_calls": 0}}

    def plan(self, state: InvestigationState) -> dict:
        if self._cancel_requested(state["investigation_id"]):
            return {"status": "cancelled", "termination_reason": "cancelled"}
        t0 = time.perf_counter()
        result = self.llm.plan(_view(state), self.settings.agent_max_parallel_tools)
        ms = int((time.perf_counter() - t0) * 1000)
        seen = {h["args_hash"] for h in state.get("tool_history", [])}
        calls = []
        for c in result.tool_calls:
            entry = {"tool": c.tool, "arguments": c.arguments, "rationale": c.rationale}
            if args_hash(c.tool, c.arguments) in seen:
                entry["duplicate_of_history"] = True
            calls.append(entry)
        conclude = result.conclude or not calls
        self.tracer.step("plan", "plan", ("Concluding: " if conclude else f"Selected {len(calls)} tool call(s): ") + result.rationale[:500],
                         {"tool_calls": calls, "conclude": conclude, "iteration": state.get("iteration", 0) + 1},
                         input_tokens=result.usage.input_tokens, output_tokens=result.usage.output_tokens,
                         cost_usd=result.usage.cost_usd, duration_ms=ms)
        msgs = list(state.get("messages", [])) + [{"role": "assistant", "content": result.rationale, "tool_calls": calls}]
        update: dict[str, Any] = {"pending_calls": [] if conclude else calls, "messages": msgs,
                                  "token_usage": _add_usage(state, result.usage)}
        if conclude:
            update["status"] = "concluding"
            update["termination_reason"] = ("budget_exhausted" if state["budget_remaining"] <= 0
                                            else "agent_concluded" if result.conclude else "no_further_actions")
        return update

    def execute_tools(self, state: InvestigationState) -> dict:
        inv_id = state["investigation_id"]
        iteration = state.get("iteration", 0) + 1
        budget = state["budget_remaining"]
        calls = state.get("pending_calls", [])
        results = []
        # Allocate budget up front: calls beyond the remaining budget are rejected.
        with ThreadPoolExecutor(max_workers=max(1, len(calls))) as pool:
            futures = []
            for i, c in enumerate(calls):
                if self._cancel_requested(inv_id):
                    break
                futures.append((c, pool.submit(execute_tool_call, inv_id, c["tool"], c["arguments"], iteration,
                                               rationale=c.get("rationale", ""), budget_remaining=budget - i,
                                               chaos_seed=inv_id)))
            for c, f in futures:
                results.append((c, f.result()))
        history = list(state.get("tool_history", []))
        evidence = list(state.get("evidence", []))
        known = {e["evidence_id"] for e in evidence}
        used = 0
        msgs = list(state.get("messages", []))
        for c, r in results:
            if r.counts_against_budget:
                used += 1
            history.append(r.history_entry(iteration, c.get("rationale", "")))
            for e in r.evidence:
                if e["evidence_id"] not in known:
                    evidence.append(e)
                    known.add(e["evidence_id"])
            self.tracer.step("execute_tools", "tool", f"{r.tool} -> {r.status}"
                             + (f" ({', '.join(r.evidence_ids)})" if r.evidence_ids else f": {r.error}" if r.error else ""),
                             {"tool": r.tool, "arguments": r.arguments, "status": r.status, "attempts": r.attempts,
                              "evidence_ids": r.evidence_ids, "error": r.error, "summary": r.summary[:1500],
                              "tool_execution_id": r.tool_execution_id, "rationale": c.get("rationale", "")},
                             duration_ms=r.duration_ms)
            msgs.append({"role": "tool", "name": r.tool, "content": (r.summary or r.error or "")[:600],
                         "evidence_ids": r.evidence_ids})
        remaining = max(0, budget - used)
        with session_scope() as db:
            inv = db.get(Investigation, inv_id)
            inv.tool_calls_used = state["tool_budget"] - remaining
        return {"tool_history": history, "evidence": evidence, "pending_calls": [], "budget_remaining": remaining,
                "messages": msgs}

    def analyze(self, state: InvestigationState) -> dict:
        t0 = time.perf_counter()
        result = self.llm.analyze(_view(state))
        ms = int((time.perf_counter() - t0) * 1000)
        valid = {e["evidence_id"] for e in state.get("evidence", [])}
        hyps = []
        for h in result.output.hypotheses:
            d = h.model_dump()
            d["supporting_evidence"] = [i for i in d["supporting_evidence"] if i in valid]
            d["contradicting_evidence"] = [i for i in d["contradicting_evidence"] if i in valid]
            hyps.append(d)
        iteration = state.get("iteration", 0) + 1
        notes = list(state.get("strategy_notes", []))
        if result.output.strategy_note:
            notes.append(result.output.strategy_note)
        top = max(hyps, key=lambda h: h["confidence"], default=None)
        self.tracer.step("analyze", "analysis",
                         (f"{len(hyps)} hypotheses; leading: {top['title']} ({top['confidence']:.2f})" if top else "No hypotheses yet")
                         + (f". {result.output.strategy_note}" if result.output.strategy_note else ""),
                         {"hypotheses": hyps, "missing_information": result.output.missing_information,
                          "strategy_note": result.output.strategy_note,
                          "strategy_change": result.output.strategy_note.lower().startswith("strategy change"),
                          "iteration": iteration},
                         input_tokens=result.usage.input_tokens, output_tokens=result.usage.output_tokens,
                         cost_usd=result.usage.cost_usd, duration_ms=ms)
        with session_scope() as db:
            inv = db.get(Investigation, state["investigation_id"])
            inv.hypotheses = hyps
            inv.missing_information = result.output.missing_information
        update: dict[str, Any] = {"hypotheses": hyps, "missing_information": result.output.missing_information,
                                  "iteration": iteration, "strategy_notes": notes,
                                  "token_usage": _add_usage(state, result.usage)}
        if self._cancel_requested(state["investigation_id"]):
            update.update(status="cancelled", termination_reason="cancelled")
        elif state["budget_remaining"] <= 0:
            update.update(status="concluding", termination_reason="budget_exhausted")
        elif iteration >= state["max_iterations"]:
            update.update(status="concluding", termination_reason="max_iterations")
        return update

    def report(self, state: InvestigationState) -> dict:
        t0 = time.perf_counter()
        result = self.llm.report(_view(state))
        ms = int((time.perf_counter() - t0) * 1000)
        valid = {e["evidence_id"] for e in state.get("evidence", [])}
        report = validate_report(result.report, valid)
        report["termination_reason"] = state.get("termination_reason")
        report["strategy_notes"] = state.get("strategy_notes", [])
        self.tracer.step("report", "report", f"Report generated: {report['probable_root_cause']['title']} "
                         f"(confidence {report['confidence_level']})",
                         {"validation": report["validation"], "root_cause": report["probable_root_cause"]},
                         input_tokens=result.usage.input_tokens, output_tokens=result.usage.output_tokens,
                         cost_usd=result.usage.cost_usd, duration_ms=ms)
        return {"report": report, "status": "completed", "token_usage": _add_usage(state, result.usage)}

    def cancelled(self, state: InvestigationState) -> dict:
        self.tracer.step("cancelled", "status", "Investigation cancelled by user", {"iteration": state.get("iteration", 0)})
        return {"status": "cancelled", "termination_reason": "cancelled"}

    # -------------------------------------------------------------- routing
    @staticmethod
    def route_after_plan(state: InvestigationState) -> str:
        if state.get("status") == "cancelled":
            return "cancelled"
        if state.get("status") == "concluding":
            return "report"
        return "execute_tools"

    @staticmethod
    def route_after_analyze(state: InvestigationState) -> str:
        if state.get("status") == "cancelled":
            return "cancelled"
        if state.get("status") == "concluding":
            return "report"
        return "plan"

    def build(self, checkpointer=None):
        g = StateGraph(InvestigationState)
        g.add_node("initialize", self.initialize)
        g.add_node("plan", self.plan)
        g.add_node("execute_tools", self.execute_tools)
        g.add_node("analyze", self.analyze)
        g.add_node("report", self.report)
        g.add_node("cancelled", self.cancelled)
        g.add_edge(START, "initialize")
        g.add_edge("initialize", "plan")
        g.add_conditional_edges("plan", self.route_after_plan, {"execute_tools": "execute_tools", "report": "report", "cancelled": "cancelled"})
        g.add_edge("execute_tools", "analyze")
        g.add_conditional_edges("analyze", self.route_after_analyze, {"plan": "plan", "report": "report", "cancelled": "cancelled"})
        g.add_edge("report", END)
        g.add_edge("cancelled", END)
        return g.compile(checkpointer=checkpointer)

