"""LLM cost estimation (USD per 1M tokens, standard paid tier list prices).

Source: https://ai.google.dev/gemini-api/docs/pricing (checked 2026-12-18). Prices change;
override via the PRICING table if needed. Costs are *estimates* from token counts.
"""
from __future__ import annotations

PRICING: dict[str, tuple[float, float]] = {
    "gemini-2.5-flash": (0.30, 2.50),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-3.1-flash-lite": (0.25, 1.50),
    "gemini-3.1-pro-preview": (2.00, 12.00),
    "gemini-3.5-flash": (1.50, 9.00),
}
DEFAULT_PRICE = (0.30, 2.50)


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> float:
    p_in, p_out = PRICING.get(model, DEFAULT_PRICE)
    return round(input_tokens / 1e6 * p_in + output_tokens / 1e6 * p_out, 6)


def estimate_tokens(text: str) -> int:
    """~4 characters per token heuristic (used when the provider reports no usage)."""
    return max(1, len(text) // 4)
