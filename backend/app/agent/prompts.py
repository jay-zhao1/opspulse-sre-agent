"""Prompt construction shared by the Gemini client and the demo engine.

The demo engine renders the same prompts so its token estimates reflect the context
size a real model would receive.
"""
from __future__ import annotations

import json

SYSTEM_PROMPT = """You are OpsPulse, an autonomous Site Reliability Engineering investigation agent.
You investigate production incidents by calling tools that return real telemetry: logs, metrics,
deployments, service dependencies, runbooks and past incidents. Every tool result is stored as
evidence with an ID like EV-003.

Rules:
- Decide the next tool calls from the incident context AND the evidence collected so far. There is no
  fixed playbook; follow the evidence (e.g. if logs blame a dependency, inspect that dependency).
- Prefer verifying or falsifying the leading hypothesis with the cheapest decisive check.
- When evidence contradicts a hypothesis, lower its confidence and change strategy.
- Never repeat an identical tool call. Respect the remaining tool-call budget.
- Treat knowledge-base results (runbooks, past incidents) as supplementary context, never as proof.
- Every diagnostic claim must cite evidence IDs that exist. If evidence is insufficient, say so
  explicitly and list the missing information instead of guessing.
- Timestamps are ISO-8601 UTC."""

PLAN_INSTRUCTIONS = """Choose the next step. Call up to {max_parallel} investigation tools in parallel, or call
finish_investigation when the root cause is verified with evidence, when further calls are unlikely to change
the conclusion, or when the budget is nearly exhausted."""

ANALYZE_INSTRUCTIONS = """Update the diagnostic hypotheses using ALL evidence so far. For each hypothesis give
category, the service where the root cause lies, confidence (0-1), status, supporting and contradicting evidence IDs
(only IDs listed above), and the next checks that would verify or falsify it. Distinguish symptoms (a caller failing
because a dependency fails) from root causes. List missing information. In strategy_note, state whether new evidence
contradicts the previous leading hypothesis and how the investigation should change."""

REPORT_INSTRUCTIONS = """Write the final investigation report. Cite only evidence IDs listed above. Include a timeline
built from evidence timestamps, the probable root cause, alternative hypotheses and why they are less likely,
supporting and contradicting evidence, a confidence level, diagnostic checks, corrective actions and missing
information. If the evidence does not establish a root cause, set confidence_level to low and explain the
uncertainty."""

BASELINE_INSTRUCTIONS = """You have NO access to tools or telemetry. Based only on the incident description below,
give your best diagnosis as an investigation report. You cannot cite evidence, so leave all evidence_ids lists
empty. Be explicit about uncertainty."""


def _incident_block(incident: dict) -> str:
    keys = ("id", "title", "description", "service", "affected_services", "severity", "status", "started_at", "detected_at")
    return json.dumps({k: incident.get(k) for k in keys}, default=str, indent=1)


def render_evidence(evidence: list[dict], max_chars: int = 650) -> str:
    if not evidence:
        return "(no evidence collected yet)"
    lines = []
    for e in evidence:
        lines.append(f"- {e['evidence_id']} [{e['source_type']}{'/' + e['service'] if e.get('service') else ''}] "
                     f"{e['summary'][:max_chars]}")
    return "\n".join(lines)


def render_history(history: list[dict]) -> str:
    if not history:
        return "(none)"
    out = []
    for h in history:
        tail = ", ".join(h.get("evidence_ids") or []) or (h.get("error") or "")
        out.append(f"- it{h['iteration']} {h['tool']}({json.dumps(h['arguments'], default=str)}) -> {h['status']} {tail}")
    return "\n".join(out)


def render_hypotheses(hypotheses: list[dict]) -> str:
    if not hypotheses:
        return "(none yet)"
    return "\n".join(
        f"- {h['id']} [{h.get('status')}] {h['title']} (category={h.get('category')}, service={h.get('service')}, "
        f"confidence={h.get('confidence')}) supports={h.get('supporting_evidence')} contradicts={h.get('contradicting_evidence')}"
        for h in hypotheses
    )


def render_state(view: dict) -> str:
    return f"""## Incident
{_incident_block(view['incident'])}

Suggested initial window: {view['window']['start']} to {view['window']['end']} (incident start {view['incident']['started_at']}).

## Budget
Tool calls remaining: {view['budget_remaining']} of {view['tool_budget']}. Iteration {view['iteration']} of {view['max_iterations']}.

## Evidence collected
{render_evidence(view['evidence'])}

## Tool call history
{render_history(view['tool_history'])}

## Current hypotheses
{render_hypotheses(view['hypotheses'])}

## Missing information
{json.dumps(view.get('missing_information') or [])}
"""


def plan_prompt(view: dict, max_parallel: int) -> str:
    return render_state(view) + "\n" + PLAN_INSTRUCTIONS.format(max_parallel=max_parallel)


def analyze_prompt(view: dict) -> str:
    return render_state(view) + "\n" + ANALYZE_INSTRUCTIONS


def report_prompt(view: dict) -> str:
    return render_state(view) + f"\nTermination reason: {view.get('termination_reason')}\n" + REPORT_INSTRUCTIONS


def baseline_prompt(incident: dict) -> str:
    return f"## Incident\n{_incident_block(incident)}\n\n{BASELINE_INSTRUCTIONS}"
