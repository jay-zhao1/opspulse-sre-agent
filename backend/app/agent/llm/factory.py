from __future__ import annotations

from app.agent.llm.base import AgentLLM
from app.agent.llm.simulated import SimulatedLLM
from app.core.config import get_settings


def get_llm() -> AgentLLM:
    s = get_settings()
    if s.effective_mode == "ai":
        from app.agent.llm.gemini import GeminiLLM

        return GeminiLLM(api_key=s.gemini_api_key or "", model=s.gemini_model)
    return SimulatedLLM(pricing_model=s.gemini_model)
