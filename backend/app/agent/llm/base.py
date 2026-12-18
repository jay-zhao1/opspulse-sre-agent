"""LLM client interface used by the investigation graph."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.agent.schemas import AnalysisOutput, InvestigationReport, ToolCallRequest
from app.services.pricing import estimate_cost


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    estimated: bool = False
    model: str = ""

    @property
    def cost_usd(self) -> float:
        return estimate_cost(self.model, self.input_tokens, self.output_tokens)

    def as_dict(self) -> dict:
        return {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
                "cost_usd": self.cost_usd, "estimated": self.estimated}


@dataclass
class PlanResult:
    tool_calls: list[ToolCallRequest]
    conclude: bool
    rationale: str
    usage: Usage
    raw: dict = field(default_factory=dict)


@dataclass
class AnalysisResult:
    output: AnalysisOutput
    usage: Usage


@dataclass
class ReportResult:
    report: InvestigationReport
    usage: Usage


class LLMError(RuntimeError):
    pass


class AgentLLM(ABC):
    provider: str
    model: str
    # model used for cost estimation (for the demo engine: the configured Gemini model)
    pricing_model: str

    @abstractmethod
    def plan(self, view: dict, max_parallel: int) -> PlanResult: ...

    @abstractmethod
    def analyze(self, view: dict) -> AnalysisResult: ...

    @abstractmethod
    def report(self, view: dict) -> ReportResult: ...

    @abstractmethod
    def baseline(self, incident: dict) -> ReportResult: ...
