"""API request/response schemas."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

Severity = Literal["P1", "P2", "P3", "P4"]
IncidentStatus = Literal["open", "investigating", "mitigated", "resolved", "closed"]
Role = Literal["admin", "engineer", "viewer"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- auth -------------------------------------------------------------------
class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=1, max_length=200)


class UserOut(ORM):
    id: int
    email: str
    full_name: str
    role: Role
    is_active: bool
    created_at: datetime


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserOut


class UserCreate(BaseModel):
    email: EmailStr
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=8, max_length=200)
    role: Role = "viewer"


class UserUpdate(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    role: Role | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=8, max_length=200)


# ---- incidents --------------------------------------------------------------
class IncidentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    description: str = Field(default="", max_length=10000)
    service: str = Field(min_length=1, max_length=100)
    affected_services: list[str] = Field(default_factory=list, max_length=30)
    severity: Severity = "P3"
    started_at: datetime | None = None
    restricted: bool = False

    @field_validator("affected_services")
    @classmethod
    def _dedupe(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(s.strip() for s in v if s.strip()))


class IncidentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=300)
    description: str | None = Field(default=None, max_length=10000)
    severity: Severity | None = None
    status: IncidentStatus | None = None
    affected_services: list[str] | None = None
    root_cause: str | None = Field(default=None, max_length=5000)
    resolution_summary: str | None = Field(default=None, max_length=5000)


class IncidentNote(BaseModel):
    message: str = Field(min_length=1, max_length=5000)


class IncidentEventOut(ORM):
    id: int
    ts: datetime
    event_type: str
    message: str
    actor: str
    data: dict


class IncidentOut(ORM):
    id: str
    title: str
    description: str
    service: str
    affected_services: list[str]
    severity: str
    status: str
    source: str
    started_at: datetime
    detected_at: datetime | None
    resolved_at: datetime | None
    root_cause: str | None
    resolution_summary: str | None
    labels: dict
    created_by: int | None
    created_at: datetime
    updated_at: datetime
    investigation_count: int = 0
    latest_investigation: dict | None = None


class IncidentDetail(IncidentOut):
    events: list[IncidentEventOut] = []


class Page(BaseModel):
    items: list
    total: int
    page: int
    page_size: int


# ---- investigations ---------------------------------------------------------
class InvestigationCreate(BaseModel):
    mode: Literal["agent", "baseline"] = "agent"
    tool_budget: int | None = Field(default=None, ge=1, le=40)
    simulate_crash_after: Literal["plan", "execute_tools", "analyze"] | None = Field(
        default=None, description="Admin-only demo: crash the worker after this node to exercise checkpoint recovery")


class InvestigationOut(ORM):
    id: str
    incident_id: str
    mode: str
    llm_provider: str
    model_name: str
    status: str
    termination_reason: str | None
    created_by: int | None
    created_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    tool_budget: int
    tool_calls_used: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    latency_ms: int | None
    attempts: int
    cancel_requested: bool
    error: str | None
    hypotheses: list
    missing_information: list
    report: dict | None
    evaluation_run_id: str | None


class AgentStepOut(ORM):
    id: int
    seq: int
    node: str
    step_type: str
    summary: str
    details: dict
    input_tokens: int
    output_tokens: int
    cost_usd: float
    duration_ms: int
    created_at: datetime


class ToolExecutionOut(ORM):
    id: int
    iteration: int
    tool_name: str
    arguments: dict
    status: str
    result: dict | None
    error: str | None
    attempts: int
    duration_ms: int
    evidence_ids: list
    rationale: str
    started_at: datetime
    finished_at: datetime | None


class EvidenceOut(ORM):
    id: int
    evidence_id: str
    tool_execution_id: int | None
    source_type: str
    service: str | None
    title: str
    summary: str
    signals: list
    data: dict
    created_at: datetime


# ---- knowledge --------------------------------------------------------------
class DocumentCreate(BaseModel):
    title: str = Field(min_length=3, max_length=300)
    content: str = Field(min_length=10, max_length=500_000)
    doc_type: Literal["service_doc", "runbook", "incident_report", "postmortem", "failure_pattern"]
    service: str | None = None
    tags: list[str] = Field(default_factory=list, max_length=20)
    source_uri: str = ""


class DocumentOut(ORM):
    id: int
    title: str
    doc_type: str
    service: str | None
    source_uri: str
    tags: list
    created_at: datetime
    chunk_count: int = 0


# ---- evaluation -------------------------------------------------------------
class EvaluationCreate(BaseModel):
    name: str = Field(default="Baseline vs agent", max_length=200)
    scenarios: list[str] | None = None
    modes: list[Literal["baseline", "agent"]] = ["baseline", "agent"]
    repetitions: int = Field(default=1, ge=1, le=10)
    tool_budget: int = Field(default=14, ge=1, le=40)
    tool_failure_injection_rate: float = Field(default=0.0, ge=0.0, le=0.9)


class EvaluationRunOut(ORM):
    id: str
    name: str
    status: str
    llm_provider: str
    model_name: str
    config: dict
    summary: dict
    progress: int
    total: int
    error: str | None
    created_at: datetime
    completed_at: datetime | None


class AlertWebhook(BaseModel):
    """Minimal Alertmanager-compatible payload."""

    alerts: list[dict] = Field(min_length=1, max_length=50)


class SimulatedAlert(BaseModel):
    scenario_key: str
