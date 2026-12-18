"""Report validation: every cited evidence ID must exist in this investigation."""
from __future__ import annotations

from app.agent.schemas import InvestigationReport


def validate_report(report: InvestigationReport, valid_ids: set[str]) -> dict:
    data = report.model_dump()
    cited: list[str] = []
    invalid: set[str] = set()

    def clean(ids: list[str]) -> list[str]:
        out = []
        for i in ids:
            cited.append(i)
            if i in valid_ids:
                out.append(i)
            else:
                invalid.add(i)
        return out

    rc = data["probable_root_cause"]
    rc["evidence_ids"] = clean(rc["evidence_ids"])
    for t in data["timeline"]:
        t["evidence_ids"] = clean(t["evidence_ids"])
    for a in data["alternative_hypotheses"]:
        a["evidence_ids"] = clean(a["evidence_ids"])
    for key in ("supporting_evidence", "contradicting_evidence"):
        kept = []
        for ref in data[key]:
            cited.append(ref["evidence_id"])
            if ref["evidence_id"] in valid_ids:
                kept.append(ref)
            else:
                invalid.add(ref["evidence_id"])
        data[key] = kept

    warnings: list[str] = []
    if invalid:
        warnings.append(f"Removed {len(invalid)} citation(s) to non-existent evidence: {', '.join(sorted(invalid))}")
    if not rc["evidence_ids"] and rc["title"] != "Root cause not established":
        warnings.append("Root cause claim has no valid supporting evidence; confidence downgraded to low.")
        data["confidence_level"] = "low"
        rc["confidence"] = min(rc["confidence"], 0.3)
        if not data["uncertainty_statement"]:
            data["uncertainty_statement"] = "The root cause is not backed by collected evidence."
    data["validation"] = {
        "cited_evidence": len(cited),
        "valid_citations": len(cited) - sum(1 for c in cited if c in invalid),
        "invalid_evidence_ids": sorted(invalid),
        "evidence_validity": round((len(cited) - sum(1 for c in cited if c in invalid)) / len(cited), 3) if cited else None,
        "warnings": warnings,
    }
    return data
