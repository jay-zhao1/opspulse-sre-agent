"""Typed schemas for agent outputs (structured output) and tool I/O."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.agent.patterns import CATEGORIES

Category = Literal[tuple(CATEGORIES + ["other"])]  # type: ignore[valid-type]


class Hypothesis(BaseModel):
    id: str = Field(description="Stable identifier, e.g. H1")
    title: str
    category: Category = "other"  # type: ignore[valid-type]
    service: str = Field(description="Service where the root cause is located")
    description: str
    confidence: float = Field(ge=0, le=1)
    status: Literal["active", "supported", "refuted", "uncertain"] = "active"
    supporting_evidence: list[str] = Field(default_factory=list, description="Evidence IDs, e.g. EV-003")
    contradicting_evidence: list[str] = Field(default_factory=list)
    next_checks: list[str] = Field(default_factory=list)


class AnalysisOutput(BaseModel):
    hypotheses: list[Hypothesis]
    missing_information: list[str] = Field(default_factory=list)
    strategy_note: str = Field(default="", description="How the investigation strategy should change, if at all")


class TimelineEntry(BaseModel):
    time: str = Field(description="ISO-8601 timestamp")
    event: str
    evidence_ids: list[str] = Field(default_factory=list)


class RootCause(BaseModel):
    title: str
    category: Category = "other"  # type: ignore[valid-type]
    service: str
    description: str
    evidence_ids: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1)


class AlternativeHypothesis(BaseModel):
    title: str
    category: Category = "other"  # type: ignore[valid-type]
    service: str = ""
    reason_less_likely: str
    confidence: float = Field(ge=0, le=1)
    evidence_ids: list[str] = Field(default_factory=list)


class EvidenceReference(BaseModel):
    evidence_id: str
    explanation: str


class InvestigationReport(BaseModel):
    executive_summary: str
    timeline: list[TimelineEntry] = Field(default_factory=list)
    probable_root_cause: RootCause
    alternative_hypotheses: list[AlternativeHypothesis] = Field(default_factory=list)
    supporting_evidence: list[EvidenceReference] = Field(default_factory=list)
    contradicting_evidence: list[EvidenceReference] = Field(default_factory=list)
    confidence_level: Literal["high", "medium", "low"]
    recommended_diagnostic_checks: list[str] = Field(default_factory=list)
    recommended_corrective_actions: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    uncertainty_statement: str = ""


class ToolCallRequest(BaseModel):
    tool: str
    arguments: dict
    rationale: str = ""
