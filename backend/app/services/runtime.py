"""Runtime-tunable agent settings (admin-editable, stored in system_settings).

Environment variables provide defaults; admins can override a safe subset at
runtime from the Settings page without a redeploy.
"""
from __future__ import annotations

import time

from app.core.config import get_settings
from app.db import session_scope
from app.models import SystemSetting

EDITABLE = {
    "agent_tool_budget": (int, 1, 40),
    "agent_max_iterations": (int, 1, 20),
    "tool_timeout_seconds": (float, 0.5, 60.0),
    "tool_max_retries": (int, 0, 6),
    "tool_failure_injection_rate": (float, 0.0, 0.9),
}
_cache: tuple[float, dict] | None = None


def defaults() -> dict:
    s = get_settings()
    return {k: getattr(s, k) for k in EDITABLE}


def get_runtime(max_age: float = 3.0) -> dict:
    global _cache
    if _cache and time.monotonic() - _cache[0] < max_age:
        return _cache[1]
    values = defaults()
    try:
        with session_scope() as db:
            row = db.get(SystemSetting, "agent")
            if row:
                values.update({k: v for k, v in row.value.items() if k in EDITABLE})
    except Exception:  # noqa: BLE001 - DB unavailable: fall back to env defaults
        pass
    _cache = (time.monotonic(), values)
    return values


def validate_update(update: dict) -> dict:
    clean = {}
    for k, v in update.items():
        if k not in EDITABLE:
            raise ValueError(f"Setting '{k}' is not editable")
        typ, lo, hi = EDITABLE[k]
        v = typ(v)
        if not lo <= v <= hi:
            raise ValueError(f"{k} must be between {lo} and {hi}")
        clean[k] = v
    return clean


def invalidate() -> None:
    global _cache
    _cache = None
