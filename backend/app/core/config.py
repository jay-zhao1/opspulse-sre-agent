"""Environment-based configuration.

All secrets (JWT secret, Gemini API key, DB password) live only on the backend and
are read from environment variables (or a local .env file in development).
"""
from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "OpsPulse"
    environment: Literal["development", "test", "production"] = "development"
    log_level: str = "INFO"
    log_json: bool = True

    # --- Infrastructure -------------------------------------------------------
    database_url: str = "postgresql+psycopg://postgres:postgres@localhost:5432/opspulse"
    redis_url: str = "redis://localhost:6379/0"
    # When true the API runs jobs in a background thread instead of handing them to
    # the separate worker process (used by tests and single-process dev setups).
    inline_worker: bool = False

    # --- Security -------------------------------------------------------------
    jwt_secret: str = "change-me-in-production-please-32b"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 12
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:3000", "http://localhost:8080"]

    # --- Agent mode -----------------------------------------------------------
    # demo: deterministic simulated reasoning engine, no external API keys
    # ai:   Google Gemini with real tool calling
    agent_mode: Literal["demo", "ai"] = "demo"
    gemini_api_key: str | None = Field(default=None, repr=False)
    gemini_model: str = "gemini-2.5-flash"
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_dim: int = 768

    # --- Agent guard rails ----------------------------------------------------
    agent_tool_budget: int = 14
    agent_max_iterations: int = 8
    agent_max_parallel_tools: int = 3
    tool_timeout_seconds: float = 10.0
    tool_max_retries: int = 3
    tool_backoff_base_seconds: float = 0.2
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 3
    # Probability that a tool call fails with an injected transient error. Used to
    # exercise retries during evaluation (chaos testing). 0 disables.
    tool_failure_injection_rate: float = 0.0

    # --- Simulation -----------------------------------------------------------
    simulation_seed: int = 42
    seed_on_startup: bool = True

    @property
    def effective_mode(self) -> Literal["demo", "ai"]:
        """AI mode requires a key; without one the platform falls back to demo."""
        if self.agent_mode == "ai" and self.gemini_api_key:
            return "ai"
        return "demo"

    @property
    def sync_psycopg_url(self) -> str:
        """Plain libpq URL used by the LangGraph Postgres checkpointer."""
        return self.database_url.replace("postgresql+psycopg://", "postgresql://")


@lru_cache
def get_settings() -> Settings:
    return Settings()
