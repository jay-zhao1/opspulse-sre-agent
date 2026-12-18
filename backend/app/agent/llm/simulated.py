"""Deterministic demo reasoning engine (no external API).

It plays the role of the LLM inside the same LangGraph workflow. It is *evidence
driven*: the next tool calls and hypotheses are computed from whatever the tools have
returned so far, using the generic failure-pattern library (``app.agent.patterns``).
It never sees scenario identifiers or ground truth, and there is no per-scenario
playbook. Its reasoning is shallower than a real LLM's (lexical signatures + metric
anomaly rules); see docs/agent.md for the tradeoffs.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timedelta

from app.agent.executor import args_hash
from app.agent.llm.base import AgentLLM, AnalysisResult, PlanResult, ReportResult, Usage
from app.agent.patterns import PATTERN_BY_CATEGORY, PATTERNS, classify_text
from app.agent.prompts import (
    SYSTEM_PROMPT,
    analyze_prompt,
    baseline_prompt,
    plan_prompt,
    report_prompt,
)
from app.agent.schemas import (
    AlternativeHypothesis,
    AnalysisOutput,
    EvidenceReference,
    Hypothesis,
    InvestigationReport,
    RootCause,
    TimelineEntry,
    ToolCallRequest,
)
from app.services.pricing import estimate_tokens

FAILURE_WORDS = re.compile(r"fail|error|timeout|timed out|unavailable|refused|reset|50[0-4]", re.IGNORECASE)
GENERIC_METRICS = {"error_rate", "latency_p99_ms", "request_rate"}
SERVER_HEALTH_METRICS = ["error_rate", "latency_p99_ms", "query_latency_ms", "cpu_utilization", "redis_latency_ms"]


def _dt(v: str | datetime) -> datetime:
    return v if isinstance(v, datetime) else datetime.fromisoformat(str(v).replace("Z", "+00:00"))


def _iso(d: datetime) -> str:
    return d.isoformat()


class _Scorer:
    """Turns the evidence list into scored (category, service) hypotheses."""

    def __init__(self, view: dict) -> None:
        self.view = view
        self.start = _dt(view["incident"]["started_at"])
        self.support: dict[tuple[str, str], float] = defaultdict(float)
        self.contra: dict[tuple[str, str], float] = defaultdict(float)
        self.sup_ev: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.con_ev: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.notes: dict[tuple[str, str], list[str]] = defaultdict(list)
        self.sup_types: dict[tuple[str, str], set[str]] = defaultdict(set)
        self.edges: set[tuple[str, str]] = set()
        self.metric_state: dict[tuple[str, str], tuple[str, str, dict]] = {}
        self.available: dict[str, list[str]] = {}
        self.deploys: list[tuple[dict, str]] = []
        self.deploy_checked: set[str] = set()
        self.kb: list[tuple[str, str | None]] = []
        self.log_examples: dict[tuple[str, str], list[str]] = defaultdict(list)
        self._run()

    # -- helpers -------------------------------------------------------------
    def add(self, key, w, eid, stype, note=None):
        self.support[key] += w
        if eid not in self.sup_ev[key]:
            self.sup_ev[key].append(eid)
        self.sup_types[key].add(stype)
        if note and note not in self.notes[key]:
            self.notes[key].append(note)

    def against(self, key, w, eid, note=None):
        self.contra[key] += w
        if eid not in self.con_ev[key]:
            self.con_ev[key].append(eid)
        if note and note not in self.notes[key]:
            self.notes[key].append(note)

    def confidence(self, key) -> float:
        raw = self.support[key] - 0.9 * self.contra[key]
        return round(max(0.0, min(0.97, raw)), 2)

    # -- scoring ------------------------------------------------------------
    def _run(self) -> None:
        ev = self.view["evidence"]
        for e in ev:
            if e["source_type"] == "logs":
                self._logs(e)
        for e in ev:
            st = e["source_type"]
            if st == "metrics":
                self._metric_record(e)
            elif st == "deployments":
                self.deploy_checked.add(e["data"].get("service"))
                self.deploys.extend((s, e["evidence_id"]) for s in e["signals"])
            elif st in ("runbook", "past_incident"):
                for r in e["data"].get("results", [])[:2]:
                    cat, score = classify_text(r["title"] + " " + r.get("excerpt", "")[:400])
                    self.kb.append((e["evidence_id"], cat if score >= 2 else None))
        self._metrics()
        self._deployments()
        for eid, cat in self.kb:
            if not cat:
                continue
            for key in list(self.support):
                if key[0] == cat:
                    self.add(key, 0.05, eid, "knowledge", "Consistent with runbook / past incident")

    def _logs(self, e: dict) -> None:
        s = e["service"]
        for sig in e["signals"]:
            if sig.get("type") != "log_pattern":
                continue
            w = (0.3 if sig["level"] == "ERROR" else 0.18) * min(1.0, 0.4 + sig["count"] / 15)
            mentions = sig.get("mentions") or []
            example = sig["template"]
            for cat in sig["categories"]:
                pat = PATTERN_BY_CATEGORY[cat]
                targets = [s]
                if not pat.intrinsic:
                    targets = mentions
                elif pat.attribute_to_mentioned:
                    preferred = [m for m in mentions if any(k in m for k in pat.keywords)]
                    targets = preferred or [s]
                for t in targets:
                    key = (cat, t)
                    self.add(key, w, e["evidence_id"], "logs")
                    self.log_examples[key].append(f"{s}: {example[:140]}")
                    if t != s:
                        self.edges.add((s, t))
            if sig["level"] == "ERROR" and mentions and FAILURE_WORDS.search(example) \
                    and "downstream_dependency_failure" not in sig["categories"]:
                for t in mentions:
                    key = ("downstream_dependency_failure", t)
                    self.add(key, w * 0.8, e["evidence_id"], "logs")
                    self.log_examples[key].append(f"{s}: {example[:140]}")
                    self.edges.add((s, t))

    def _metric_record(self, e: dict) -> None:
        sig = e["signals"][0] if e["signals"] else {}
        s = e["service"]
        self.available[s] = sig.get("available_metrics") or self.available.get(s, [])
        if sig.get("type") != "metric_anomaly":
            return
        self.metric_state[(s, sig["metric"])] = (sig["direction"], e["evidence_id"], sig)

    def _metrics(self) -> None:
        for (s, m), (direction, eid, sig) in self.metric_state.items():
            for pat in PATTERNS:
                for pm, pdir in pat.metric_signals:
                    if pm != m:
                        continue
                    key = (pat.category, s)
                    exists = key in self.support
                    if direction == pdir:
                        specific = m not in GENERIC_METRICS and not (m == "cpu_utilization" and pat.category != "cpu_saturation")
                        if specific or exists:
                            w = 0.32 if specific else 0.12
                            self.add(key, w, eid, "metrics", f"{m} {sig['change_pct']}% vs baseline")
                    elif direction == "flat" and exists:
                        self.against(key, 0.25, eid, f"{m} on {s} is normal")
            dkey = ("downstream_dependency_failure", s)
            if dkey in self.support and m in SERVER_HEALTH_METRICS:
                if direction == "up":
                    self.add(dkey, 0.2, eid, "metrics", f"{s} {m} elevated ({sig['change_pct']}%)")
                elif direction == "flat":
                    self.against(dkey, 0.22, eid, f"{s} {m} normal - the dependency itself looks healthy")

    def _deployments(self) -> None:
        suspects = {k[1] for k in self.support} | {self.view["incident"]["service"]}
        for svc in suspects:
            close = [(d, eid) for d, eid in self.deploys if d["service"] == svc
                     and self.start - timedelta(minutes=45) <= _dt(d["deployed_at"]) <= self.start + timedelta(minutes=5)]
            recent = [(d, eid) for d, eid in self.deploys if d["service"] == svc
                      and self.start - timedelta(hours=6) <= _dt(d["deployed_at"]) < self.start - timedelta(minutes=45)]
            key = ("bad_deployment", svc)
            for d, eid in close:
                mins = int((self.start - _dt(d["deployed_at"])).total_seconds() // 60)
                self.add(key, 0.45, eid, "deployments", f"{svc} {d['version']} deployed {mins} min before incident start")
            for d, eid in recent:
                for k in [k for k in self.support if k[1] == svc]:
                    self.add(k, 0.06, eid, "deployments", f"Recent change: {svc} {d['version']} ({d['change_summary']})")
            if (svc in self.deploy_checked or "*" in self.deploy_checked) and not close and key in self.support:
                did = next((eid for d, eid in self.deploys), None) or self._deploy_evidence_id(svc)
                if did:
                    self.against(key, 0.3, did, f"No deployment of {svc} shortly before the incident")

    def _deploy_evidence_id(self, svc: str) -> str | None:
        for e in self.view["evidence"]:
            if e["source_type"] == "deployments" and e["data"].get("service") in (svc, "*"):
                return e["evidence_id"]
        return None

    # -- final hypotheses ----------------------------------------------------
    def hypotheses(self, previous: list[dict]) -> list[Hypothesis]:
        conf = {k: self.confidence(k) for k in self.support if self.support[k] >= 0.15}
        status: dict[tuple[str, str], str] = {}
        # Symptom vs cause reasoning.
        for key in list(conf):
            cat, svc = key
            if cat == "downstream_dependency_failure":
                intrinsic = [k for k in conf if k[1] == svc and PATTERN_BY_CATEGORY[k[0]].intrinsic and self.support[k] >= 0.35]
                if intrinsic:
                    conf[key] = min(conf[key], 0.2)
                    status[key] = "refuted"
                    self.notes[key].append(f"{svc}'s failure is explained by its own {intrinsic[0][0].replace('_', ' ')}")
                    continue
                deeper = [t for (s, t) in self.edges if s == svc and ("downstream_dependency_failure", t) in conf
                          and self.support[("downstream_dependency_failure", t)] >= 0.25]
                if deeper:
                    conf[key] = round(conf[key] * 0.4, 2)
                    status[key] = "refuted"
                    self.notes[key].append(f"{svc} fails because its dependency {deeper[0]} fails (symptom, not cause)")
            elif key in conf:
                blamed = [t for (s, t) in self.edges if s == svc and (cat, t) in conf and self.support[(cat, t)] > self.support[key]]
                if blamed:
                    conf[key] = round(conf[key] * 0.5, 2)
                    self.notes[key].append(f"Likely a symptom of the same failure in {blamed[0]}")
        for key in conf:
            if key in status:
                continue
            if self.contra[key] > self.support[key] * 0.8:
                status[key] = "refuted"
            elif conf[key] >= 0.6 and {"logs", "metrics"} & self.sup_types[key] and len(self.sup_types[key]) >= 2:
                status[key] = "supported"
            elif conf[key] < 0.3:
                status[key] = "uncertain"
            else:
                status[key] = "active"

        prev_ids = {(h["category"], h["service"]): h["id"] for h in previous}
        next_n = max([int(h["id"][1:]) for h in previous if h["id"][1:].isdigit()] or [0]) + 1
        out: list[Hypothesis] = []
        for key in sorted(conf, key=lambda k: (-conf[k], k)):
            cat, svc = key
            if key not in prev_ids:
                prev_ids[key] = f"H{next_n}"
                next_n += 1
            pat = PATTERN_BY_CATEGORY[cat]
            desc_parts = self.notes[key][:4] + self.log_examples[key][:2]
            next_checks = [f"query_metrics {svc} {m}" for m, _ in pat.metric_signals
                           if (svc, m) not in self.metric_state and (not self.available.get(svc) or m in self.available[svc])][:2]
            out.append(Hypothesis(
                id=prev_ids[key], title=f"{pat.name} in {svc}", category=cat, service=svc,
                description="; ".join(desc_parts) or pat.name, confidence=conf[key], status=status[key],
                supporting_evidence=self.sup_ev[key][:8], contradicting_evidence=self.con_ev[key][:8],
                next_checks=next_checks,
            ))
        return out[:6]


class SimulatedLLM(AgentLLM):
    provider = "simulated"
    model = "opspulse-sim-reasoner-v1"

    def __init__(self, pricing_model: str = "gemini-2.5-flash") -> None:
        self.pricing_model = pricing_model

    def _usage(self, prompt: str, output: str) -> Usage:
        return Usage(estimate_tokens(SYSTEM_PROMPT + prompt), estimate_tokens(output), estimated=True, model=self.pricing_model)

    # ------------------------------------------------------------------ plan
    def plan(self, view: dict, max_parallel: int) -> PlanResult:
        inc = view["incident"]
        svc = inc["service"]
        start = _dt(inc["started_at"])
        win = {"start_time": _iso(start - timedelta(minutes=60)), "end_time": _iso(start + timedelta(minutes=30))}
        dwin = {"start_time": _iso(start - timedelta(hours=6)), "end_time": _iso(start + timedelta(minutes=15))}
        done = {h["args_hash"] for h in view["tool_history"]}
        scorer = _Scorer(view)
        hyps = [h for h in view["hypotheses"] if h["status"] != "refuted"]
        hyps.sort(key=lambda h: -h["confidence"])
        cands: list[tuple[float, str, dict, str]] = []

        def add(prio: float, tool: str, args: dict, why: str) -> None:
            if args_hash(tool, args) in done or any(args_hash(c[1], c[2]) == args_hash(tool, args) for c in cands):
                return
            cands.append((prio, tool, args, why))

        def metric(s: str, m: str) -> dict:
            return {"service": s, "metric_name": m, "time_range": win}

        def has_metric(s: str, m: str) -> bool:
            avail = scorer.available.get(s)
            return True if avail is None else m in avail

        add(1.0, "get_service_dependencies", {"service": svc}, f"Map dependencies of the affected service {svc}")
        add(1.1, "query_logs", {"service": svc, **win, "keyword": None}, f"Look for error patterns in {svc} around incident start")
        add(2.0, "query_metrics", metric(svc, "error_rate"), f"Quantify error rate change on {svc}")
        add(2.1, "query_metrics", metric(svc, "latency_p99_ms"), f"Quantify latency change on {svc}")
        add(3.0, "get_recent_deployments", {"service": svc, "time_range": dwin}, f"Check recent changes to {svc}")

        for rank, h in enumerate(hyps[:3]):
            s, cat, c = h["service"], h["category"], h["confidence"]
            pat = PATTERN_BY_CATEGORY.get(cat)
            base = 3.5 + rank - c
            if s != svc:
                add(base, "query_logs", {"service": s, **win, "keyword": None}, f"Inspect logs of suspected service {s} ({h['id']})")
            if pat:
                for i, (m, _) in enumerate(pat.metric_signals):
                    if (s, m) not in scorer.metric_state and has_metric(s, m):
                        add(base + 0.3 + i * 0.4, "query_metrics", metric(s, m), f"Verify {h['id']} ({pat.name}) via {m} on {s}")
            if cat == "downstream_dependency_failure":
                add(base + 0.2, "get_service_dependencies", {"service": s}, f"Follow the dependency chain below {s}")
                if s in scorer.available and "error_rate" not in scorer.available[s]:
                    for m in SERVER_HEALTH_METRICS:
                        if m in scorer.available[s] and (s, m) not in scorer.metric_state:
                            add(base + 0.4, "query_metrics", metric(s, m), f"Check server-side health of {s}")
                            break
            if pat and pat.intrinsic and s != svc:
                add(base + 1.5, "get_recent_deployments", {"service": s, "time_range": dwin}, f"Check recent changes to root-cause candidate {s}")

        top = hyps[0] if hyps else None
        kb_calls = [h for h in view["tool_history"] if h["tool"] in ("search_runbooks", "search_past_incidents")]
        if top and top["confidence"] >= 0.45:
            pat = PATTERN_BY_CATEGORY.get(top["category"])
            name = pat.name if pat else top["title"]
            if sum(1 for h in kb_calls if h["tool"] == "search_runbooks") < 2:
                add(7.0, "search_runbooks", {"query": f"{name} {top['service']} {' '.join(pat.keywords[:3]) if pat else ''}".strip()},
                    f"Retrieve runbook guidance for {top['id']}")
            if not any(h["tool"] == "search_past_incidents" for h in kb_calls):
                add(7.5, "search_past_incidents", {"query": f"{inc['title']} {name}"}, "Look for similar historical incidents")

        cands.sort(key=lambda c: c[0])
        runbook_done = any(h["tool"] == "search_runbooks" and h["status"] in ("success", "duplicate") for h in view["tool_history"])
        verified = bool(top) and top["confidence"] >= 0.75 and top["status"] == "supported"
        conclude = (verified and runbook_done) or not cands or view["budget_remaining"] <= 0
        chosen = [] if conclude else cands[: min(max_parallel, view["budget_remaining"])]
        calls = [ToolCallRequest(tool=t, arguments=a, rationale=w) for _, t, a, w in chosen]
        if conclude:
            rationale = ("Leading hypothesis verified with log and metric evidence; concluding." if verified
                         else "No further informative actions available; concluding with current evidence."
                         if not cands else "Budget exhausted; concluding.")
        else:
            rationale = " | ".join(c.rationale for c in calls)
        prompt = plan_prompt(view, max_parallel)
        out = json.dumps([c.model_dump() for c in calls])
        return PlanResult(tool_calls=calls, conclude=conclude, rationale=rationale, usage=self._usage(prompt, out))

    # --------------------------------------------------------------- analyze
    def analyze(self, view: dict) -> AnalysisResult:
        scorer = _Scorer(view)
        hyps = scorer.hypotheses(view["hypotheses"])
        prev_top = max(view["hypotheses"], key=lambda h: h["confidence"], default=None)
        new_top = next((h for h in hyps if h.status != "refuted"), None)
        note = ""
        if prev_top and new_top and (prev_top["category"], prev_top["service"]) != (new_top.category, new_top.service):
            prev_now = next((h for h in hyps if h.id == prev_top["id"]), None)
            why = (f"contradicted by {', '.join(prev_now.contradicting_evidence)}" if prev_now and prev_now.contradicting_evidence
                   else f"now {prev_now.status if prev_now else 'dropped'} ({'; '.join(scorer.notes.get((prev_top['category'], prev_top['service']), [])[-1:])})")
            note = (f"Strategy change: leading hypothesis {prev_top['id']} ({prev_top['title']}) {why}. "
                    f"Pivoting to {new_top.id} ({new_top.title}, confidence {new_top.confidence}).")
        elif new_top:
            note = f"Continuing to verify {new_top.id} ({new_top.title}, confidence {new_top.confidence})."
        missing: list[str] = []
        if not new_top or new_top.confidence < 0.5:
            missing.append("No hypothesis has reached medium confidence; additional telemetry is required.")
        if new_top:
            pat = PATTERN_BY_CATEGORY[new_top.category]
            types = scorer.sup_types[(new_top.category, new_top.service)]
            if "metrics" not in types:
                missing.append(f"Metric confirmation for {new_top.title}")
            if new_top.service not in scorer.deploy_checked and "*" not in scorer.deploy_checked:
                missing.append(f"Recent deployments of {new_top.service}")
            if len(pat.diagnostic_checks) > 1:
                missing.append(f"{pat.diagnostic_checks[1]} (not accessible through the available tools)")
        output = AnalysisOutput(hypotheses=hyps, missing_information=missing, strategy_note=note)
        return AnalysisResult(output=output, usage=self._usage(analyze_prompt(view), output.model_dump_json()))

    # ---------------------------------------------------------------- report
    def report(self, view: dict) -> ReportResult:
        inc = view["incident"]
        start = _dt(inc["started_at"])
        ev_by_id = {e["evidence_id"]: e for e in view["evidence"]}
        hyps = sorted(view["hypotheses"], key=lambda h: -h["confidence"])
        live = [h for h in hyps if h["status"] != "refuted"]
        top = live[0] if live else None
        timeline: list[TimelineEntry] = []
        relevant = {inc["service"]} | ({top["service"]} if top else set())
        for e in view["evidence"]:
            if e["source_type"] == "deployments":
                for s in e["signals"]:
                    t = _dt(s["deployed_at"])
                    if s["service"] in relevant and start - timedelta(hours=6) <= t <= start + timedelta(minutes=30):
                        timeline.append(TimelineEntry(time=_iso(t), event=f"{s['service']} {s['version']} deployed: {s['change_summary']}",
                                                      evidence_ids=[e["evidence_id"]]))
            elif e["source_type"] == "metrics" and e["signals"] and e["signals"][0].get("onset"):
                s = e["signals"][0]
                timeline.append(TimelineEntry(time=s["onset"], event=f"{e['service']} {s['metric']} anomaly begins ({s['change_pct']}% vs baseline)",
                                              evidence_ids=[e["evidence_id"]]))
            elif e["source_type"] == "logs":
                for s in e["signals"][:2]:
                    if s["level"] == "ERROR":
                        timeline.append(TimelineEntry(time=s["first_seen"], event=f"First {e['service']} error: {s['template'][:110]}",
                                                      evidence_ids=[e["evidence_id"]]))
        timeline.append(TimelineEntry(time=_iso(start), event="Incident start (alert window)", evidence_ids=[]))
        timeline.sort(key=lambda t: t.time)

        if not top or top["confidence"] < 0.35:
            rc = RootCause(title="Root cause not established", category=top["category"] if top else "other",
                           service=top["service"] if top else inc["service"],
                           description="The collected evidence does not support any hypothesis with sufficient confidence.",
                           evidence_ids=top["supporting_evidence"] if top else [], confidence=top["confidence"] if top else 0.1)
            level = "low"
        else:
            pat = PATTERN_BY_CATEGORY[top["category"]]
            facts = [ev_by_id[i]["summary"][:220] for i in top["supporting_evidence"][:3] if i in ev_by_id]
            rc = RootCause(title=top["title"], category=top["category"], service=top["service"],
                           description=f"{pat.name} in {top['service']}. {top['description']}. Key evidence: " + " | ".join(facts),
                           evidence_ids=top["supporting_evidence"], confidence=top["confidence"])
            level = "high" if top["confidence"] >= 0.75 else "medium" if top["confidence"] >= 0.5 else "low"

        alternatives = [AlternativeHypothesis(
            title=h["title"], category=h["category"], service=h["service"], confidence=h["confidence"],
            reason_less_likely=(f"Refuted: {h['description'][:240]}" if h["status"] == "refuted"
                                else f"Lower confidence ({h['confidence']}) than the leading hypothesis; {h['description'][:200]}"),
            evidence_ids=(h["contradicting_evidence"] or h["supporting_evidence"])[:4],
        ) for h in hyps if not top or h["id"] != top["id"]][:4]
        supporting = [EvidenceReference(evidence_id=i, explanation=ev_by_id[i]["title"]) for i in (top or {}).get("supporting_evidence", []) if i in ev_by_id]
        contradicting = [EvidenceReference(evidence_id=i, explanation=ev_by_id[i]["title"]) for i in (top or {}).get("contradicting_evidence", []) if i in ev_by_id]
        checks, actions = [], []
        if top:
            pat = PATTERN_BY_CATEGORY[top["category"]]
            checks = list(pat.diagnostic_checks)
            actions = list(pat.corrective_actions)
            for e in view["evidence"]:
                if e["source_type"] == "deployments":
                    for s in e["signals"]:
                        if s["service"] == top["service"] and start - timedelta(hours=6) <= _dt(s["deployed_at"]) <= start + timedelta(minutes=5):
                            actions.insert(0, f"Consider rolling back {s['service']} {s['version']} (deployed {s['deployed_at']}: {s['change_summary']})")
                            break
        uncertainty = ("" if level == "high" else
                       "Confidence is limited: " + ("; ".join(view.get("missing_information") or []) or "evidence is incomplete."))
        summary = (f"{inc['title']} ({inc['severity']}, {inc['service']}). "
                   + (f"Most likely root cause: {rc.title} (confidence {rc.confidence:.2f}, {level}). "
                      if top and level != "low" else "The investigation could not establish a root cause with confidence. ")
                   + f"{len(view['evidence'])} evidence items collected with {len(view['tool_history'])} tool calls; "
                   + f"terminated because: {view.get('termination_reason')}.")
        report = InvestigationReport(
            executive_summary=summary, timeline=timeline[:14], probable_root_cause=rc, alternative_hypotheses=alternatives,
            supporting_evidence=supporting, contradicting_evidence=contradicting, confidence_level=level,
            recommended_diagnostic_checks=checks, recommended_corrective_actions=actions,
            missing_information=list(view.get("missing_information") or []), uncertainty_statement=uncertainty,
        )
        return ReportResult(report=report, usage=self._usage(report_prompt(view), report.model_dump_json()))

    # -------------------------------------------------------------- baseline
    def baseline(self, incident: dict) -> ReportResult:
        text = f"{incident['title']}. {incident.get('description', '')}"
        cat, score = classify_text(text)
        pat = PATTERN_BY_CATEGORY.get(cat) if cat else None
        conf = round(min(0.6, 0.15 + 0.08 * score), 2) if pat else 0.1
        rc = RootCause(
            title=f"{pat.name} in {incident['service']}" if pat else "Unknown - insufficient information",
            category=cat if pat else "other", service=incident["service"],
            description=(f"Based only on the symptoms described, the most likely cause is {pat.name.lower()} affecting "
                         f"{incident['service']}." if pat else "The description does not indicate a specific failure mode."),
            evidence_ids=[], confidence=conf,
        )
        report = InvestigationReport(
            executive_summary=f"Diagnosis from the incident description only (no telemetry): {rc.title}.",
            probable_root_cause=rc, confidence_level="low" if conf < 0.5 else "medium",
            recommended_diagnostic_checks=list(pat.diagnostic_checks) if pat else ["Inspect logs and metrics of the affected service"],
            recommended_corrective_actions=list(pat.corrective_actions[:2]) if pat else [],
            missing_information=["Logs, metrics, deployments and dependency data were not inspected."],
            uncertainty_statement="No evidence was collected; this diagnosis is a guess from symptoms.",
        )
        return ReportResult(report=report, usage=self._usage(baseline_prompt(incident), report.model_dump_json()))
