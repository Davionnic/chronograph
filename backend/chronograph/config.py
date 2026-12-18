"""Application configuration loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed runtime settings for ChronoGraph."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    database_url: str = Field(
        default="sqlite+aiosqlite:///./chronograph.db",
        alias="CHRONOGRAPH_DATABASE_URL",
    )
    auto_seed: bool = Field(
        default=True,
        alias="CHRONOGRAPH_AUTO_SEED",
    )
    max_retries: int = Field(
        default=3,
        ge=0,
        le=10,
        alias="CHRONOGRAPH_MAX_RETRIES",
    )
    base_backoff_ms: int = Field(
        default=40,
        ge=0,
        le=10_000,
        alias="CHRONOGRAPH_BASE_BACKOFF_MS",
    )

    # Optional live LLM providers
    openai_api_key: str | None = Field(default=None, alias="OPENAI_API_KEY")
    openai_model: str = Field(default="gpt-4o-mini", alias="OPENAI_MODEL")
    groq_api_key: str | None = Field(default=None, alias="GROQ_API_KEY")
    groq_model: str = Field(default="llama-3.1-8b-instant", alias="GROQ_MODEL")
    ollama_base_url: str | None = Field(default=None, alias="OLLAMA_BASE_URL")
    ollama_model: str = Field(default="llama3.2", alias="OLLAMA_MODEL")

    @property
    def active_llm_provider(self) -> str:
        """Return the highest-priority configured LLM backend name."""
        if self.openai_api_key:
            return f"openai:{self.openai_model}"
        if self.groq_api_key:
            return f"groq:{self.groq_model}"
        if self.ollama_base_url:
            return f"ollama:{self.ollama_model}"
        return "deterministic-local"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()


def clear_settings_cache() -> None:
    """Clear settings cache (used by tests after mutating environment)."""
    get_settings.cache_clear()
