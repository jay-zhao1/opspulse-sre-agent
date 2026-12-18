"""Scoring of an investigation against scenario ground truth."""
from __future__ import annotations

import json
import statistics
from dataclasses import dataclass

from app.agent.patterns import classify_text
from app.simulation.scenarios import Scenario


@dataclass
class Score:
    predicted_category: str | None
    predicted_service: str | None
    predicted_root_cause: str
    confidence: float | None
    root_cause_correct: bool
    diagnosis_score: float
    evidence_validity: float | None
    evidence_coverage: float | None
    details: dict


def _cited_ids(report: dict) -> set[str]:
    ids = set(report["probable_root_cause"].get("evidence_ids", []))
    ids |= {r["evidence_id"] for r in report.get("supporting_evidence", [])}
    for t in report.get("timeline", []):
        ids |= set(t.get("evidence_ids", []))
    return ids


def score_investigation(scenario: Scenario, report: dict | None, evidence: list[dict]) -> Score:
    if not report:
        return Score(None, None, "", None, False, 0.0, None, 0.0 if evidence is not None else None, {"error": "no report"})
    rc = report["probable_root_cause"]
    text = f"{rc.get('title', '')}. {rc.get('description', '')}"
    category = rc.get("category") or "other"
    mapped = False
    if category == "other":
        guess, s = classify_text(text)
        if guess and s >= 2:
            category, mapped = guess, True
    service = rc.get("service")
    cat_ok = category == scenario.category
    svc_ok = service in scenario.accepted_services
    lowered = text.lower()
    term_hits = [t for t in scenario.key_terms if t.lower() in lowered]
    term_frac = len(term_hits) / len(scenario.key_terms)
    diagnosis = round(0.5 * cat_ok + 0.25 * svc_ok + 0.25 * term_frac, 3)

    validation = report.get("validation") or {}
    validity = validation.get("evidence_validity")

    cited = _cited_ids(report)
    ev_by_id = {e["evidence_id"]: e for e in evidence}
    covered = []
    for sig in scenario.key_signals:
        hit = None
        for eid in cited:
            e = ev_by_id.get(eid)
            if not e or e["source_type"] != sig.source_type:
                continue
            blob = (e.get("summary") or "") + json.dumps(e.get("data") or {}, default=str)
            service_match = e.get("service") == sig.service or sig.service in blob
            if service_match and sig.marker.lower() in blob.lower():
                hit = eid
                break
        covered.append({"signal": f"{sig.source_type}:{sig.service}:{sig.marker}", "evidence_id": hit})
    coverage = round(sum(1 for c in covered if c["evidence_id"]) / len(covered), 3) if covered else None

    return Score(
        predicted_category=category, predicted_service=service, predicted_root_cause=text[:2000],
        confidence=rc.get("confidence"), root_cause_correct=bool(cat_ok and svc_ok), diagnosis_score=diagnosis,
        evidence_validity=validity, evidence_coverage=coverage,
        details={"category_match": cat_ok, "service_match": svc_ok, "key_terms_found": term_hits,
                 "category_inferred_from_text": mapped, "key_signal_coverage": covered,
                 "confidence_level": report.get("confidence_level")},
    )


def _mean(xs):
    xs = [x for x in xs if x is not None]
    return round(statistics.fmean(xs), 4) if xs else None


def _pct(xs, q):
    xs = sorted(x for x in xs if x is not None)
    if not xs:
        return None
    k = (len(xs) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(xs) - 1)
    return round(xs[lo] + (xs[hi] - xs[lo]) * (k - lo), 1)


def aggregate(rows: list[dict]) -> dict:
    """Aggregate result rows (dicts) by mode, and by (mode, scenario)."""
    out: dict = {"by_mode": {}, "by_scenario": {}}
    modes = sorted({r["mode"] for r in rows})
    for mode in modes:
        rs = [r for r in rows if r["mode"] == mode]
        ok = [r for r in rs if not r.get("error")]
        reps = sorted({r["repetition"] for r in rs})
        per_rep_acc = [statistics.fmean([1.0 if r["root_cause_correct"] else 0.0 for r in rs if r["repetition"] == rep]) for rep in reps]
        out["by_mode"][mode] = {
            "runs": len(rs), "errors": len(rs) - len(ok),
            "root_cause_accuracy": _mean([1.0 if r["root_cause_correct"] else 0.0 for r in rs]),
            "accuracy_std_across_repetitions": round(statistics.pstdev(per_rep_acc), 4) if len(per_rep_acc) > 1 else 0.0,
            "diagnosis_score": _mean([r["diagnosis_score"] for r in rs]),
            "evidence_validity": _mean([r["evidence_validity"] for r in rs]),
            "evidence_coverage": _mean([r["evidence_coverage"] for r in rs]),
            "tool_success_rate": _mean([r["tool_success_rate"] for r in rs]),
            "avg_tool_calls": _mean([r["tool_calls"] for r in rs]),
            "latency_ms_mean": _mean([r["latency_ms"] for r in rs]),
            "latency_ms_p50": _pct([r["latency_ms"] for r in rs], 0.5),
            "latency_ms_p95": _pct([r["latency_ms"] for r in rs], 0.95),
            "avg_input_tokens": _mean([r["input_tokens"] for r in rs]),
            "avg_output_tokens": _mean([r["output_tokens"] for r in rs]),
            "total_cost_usd": round(sum(r["cost_usd"] for r in rs), 6),
            "avg_cost_usd": _mean([r["cost_usd"] for r in rs]),
        }
        for sc in sorted({r["scenario_key"] for r in rs}):
            srs = [r for r in rs if r["scenario_key"] == sc]
            out["by_scenario"].setdefault(sc, {})[mode] = {
                "runs": len(srs),
                "accuracy": _mean([1.0 if r["root_cause_correct"] else 0.0 for r in srs]),
                "diagnosis_score": _mean([r["diagnosis_score"] for r in srs]),
                "evidence_coverage": _mean([r["evidence_coverage"] for r in srs]),
                "avg_tool_calls": _mean([r["tool_calls"] for r in srs]),
                "latency_ms_mean": _mean([r["latency_ms"] for r in srs]),
                "predicted_categories": sorted({r["predicted_category"] or "none" for r in srs}),
            }
    return out
