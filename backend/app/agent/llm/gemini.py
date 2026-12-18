"""Google Gemini client: real tool calling + structured JSON output.

Each graph step re-renders a compact, bounded summary of the investigation state
(evidence digests, tool history, hypotheses) instead of replaying an ever-growing
chat transcript. This keeps context size predictable and makes resumption from a
checkpoint trivial (the state *is* the prompt).
"""
from __future__ import annotations

import copy
import json
import random
import time
from typing import Any

from pydantic import BaseModel, ValidationError

from app.agent.llm.base import (
    AgentLLM,
    AnalysisResult,
    LLMError,
    PlanResult,
    ReportResult,
    Usage,
)
from app.agent.prompts import (
    SYSTEM_PROMPT,
    analyze_prompt,
    baseline_prompt,
    plan_prompt,
    report_prompt,
)
from app.agent.schemas import AnalysisOutput, InvestigationReport, ToolCallRequest
from app.agent.tools import TOOLS
from app.core.config import get_settings
from app.core.logging import get_logger
from app.services.pricing import estimate_tokens

log = get_logger("gemini")
FINISH_TOOL = "finish_investigation"
RETRYABLE_CODES = {408, 429, 500, 502, 503, 504}


def inline_refs(schema: dict) -> dict:
    """Inline ``$defs``/``$ref`` so the schema is accepted by every Gemini endpoint."""
    schema = copy.deepcopy(schema)
    defs = schema.pop("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                name = node["$ref"].split("/")[-1]
                return walk(copy.deepcopy(defs[name]))
            return {k: walk(v) for k, v in node.items() if k not in ("title",)}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


class GeminiLLM(AgentLLM):
    provider = "gemini"

    def __init__(self, api_key: str, model: str, client: Any | None = None) -> None:
        from google import genai

        self.model = model
        self.pricing_model = model
        self.settings = get_settings()
        self._client = client or genai.Client(
            api_key=api_key, http_options={"timeout": int(self.settings.llm_timeout_seconds * 1000)}
        )

    # ------------------------------------------------------------ transport
    def _generate(self, prompt: str, config: Any) -> Any:
        from google.genai import errors

        attempt = 0
        while True:
            attempt += 1
            try:
                return self._client.models.generate_content(model=self.model, contents=prompt, config=config)
            except errors.APIError as exc:
                code = getattr(exc, "code", None)
                if code not in RETRYABLE_CODES or attempt > self.settings.llm_max_retries:
                    raise LLMError(f"Gemini API error {code}: {exc}") from exc
            except Exception as exc:  # network errors / timeouts
                if attempt > self.settings.llm_max_retries:
                    raise LLMError(f"Gemini request failed: {exc}") from exc
            delay = min(20.0, 1.0 * 2 ** (attempt - 1)) * (0.5 + random.random())
            log.warning("gemini.retry", attempt=attempt, delay=round(delay, 2))
            time.sleep(delay)

    def _usage(self, resp: Any, prompt: str) -> Usage:
        um = getattr(resp, "usage_metadata", None)
        if um and um.prompt_token_count:
            out = (um.candidates_token_count or 0) + (um.thoughts_token_count or 0)
            return Usage(um.prompt_token_count, out, estimated=False, model=self.model)
        return Usage(estimate_tokens(SYSTEM_PROMPT + prompt), estimate_tokens(getattr(resp, "text", "") or ""), True, self.model)

    def _structured(self, prompt: str, model_cls: type[BaseModel]) -> tuple[BaseModel, Usage]:
        from google.genai import types

        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT, temperature=0.2, response_mime_type="application/json",
            response_json_schema=inline_refs(model_cls.model_json_schema()),
        )
        last_err: Exception | None = None
        total = Usage(model=self.model)
        for _ in range(2):  # one repair attempt on invalid JSON
            resp = self._generate(prompt, config)
            u = self._usage(resp, prompt)
            total.input_tokens += u.input_tokens
            total.output_tokens += u.output_tokens
            total.estimated = total.estimated or u.estimated
            try:
                return model_cls.model_validate_json(resp.text or ""), total
            except ValidationError as exc:
                last_err = exc
                prompt = prompt + f"\n\nYour previous output was invalid JSON for the schema: {str(exc)[:800]}. Return valid JSON only."
        raise LLMError(f"Structured output validation failed: {last_err}")

    # ----------------------------------------------------------------- tools
    def _declarations(self) -> list[Any]:
        from google.genai import types

        decls = [types.FunctionDeclaration(name=spec.name, description=spec.description,
                                           parameters_json_schema=inline_refs(spec.input_model.model_json_schema()))
                 for spec in TOOLS.values()]
        decls.append(types.FunctionDeclaration(
            name=FINISH_TOOL, description="Stop investigating and write the final report.",
            parameters_json_schema={"type": "object", "properties": {"reason": {"type": "string"}}, "required": ["reason"]},
        ))
        return decls

    def plan(self, view: dict, max_parallel: int) -> PlanResult:
        from google.genai import types

        prompt = plan_prompt(view, max_parallel)
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT, temperature=0.2,
            tools=[types.Tool(function_declarations=self._declarations())],
            tool_config=types.ToolConfig(function_calling_config=types.FunctionCallingConfig(mode="ANY")),
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )
        resp = self._generate(prompt, config)
        usage = self._usage(resp, prompt)
        calls: list[ToolCallRequest] = []
        conclude, rationale = False, ""
        for fc in resp.function_calls or []:
            args = dict(fc.args or {})
            if fc.name == FINISH_TOOL:
                conclude, rationale = True, str(args.get("reason", "Model chose to finish"))
                continue
            calls.append(ToolCallRequest(tool=fc.name, arguments=args, rationale=f"Gemini selected {fc.name}"))
        if not calls and not conclude:
            conclude, rationale = True, (resp.text or "Model returned no tool calls")[:500]
        if calls and conclude:  # prefer gathering evidence when both are requested
            conclude = False
        calls = calls[:max_parallel]
        if not rationale:
            rationale = "Model selected: " + ", ".join(f"{c.tool}({json.dumps(c.arguments, default=str)[:120]})" for c in calls)
        return PlanResult(tool_calls=calls, conclude=conclude, rationale=rationale, usage=usage)

    def analyze(self, view: dict) -> AnalysisResult:
        out, usage = self._structured(analyze_prompt(view), AnalysisOutput)
        return AnalysisResult(output=out, usage=usage)  # type: ignore[arg-type]

    def report(self, view: dict) -> ReportResult:
        out, usage = self._structured(report_prompt(view), InvestigationReport)
        return ReportResult(report=out, usage=usage)  # type: ignore[arg-type]

    def baseline(self, incident: dict) -> ReportResult:
        out, usage = self._structured(baseline_prompt(incident), InvestigationReport)
        return ReportResult(report=out, usage=usage)  # type: ignore[arg-type]
