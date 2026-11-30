"""Application settings, loaded from environment variables / `.env`.

Every variable is documented in the repository's `.env.example`. Settings are
read once and cached; tests override them with `get_settings.cache_clear()`.
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProviderName = Literal["gemini", "groq", "openai", "anthropic", "fake"]
EmbeddingProviderName = Literal["gemini", "openai", "local", "fake"]

# pgvector's HNSW index needs a fixed-width column, so every embedding model we
# support is configured to emit vectors of this size. See docs/DESIGN_DECISIONS.md.
EMBEDDING_DIM = 768


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env", "../../.env"),
        env_file_encoding="utf-8",
        env_ignore_empty=True,  # `KEY=` in .env means "use the default"
        extra="ignore",
    )

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: str = "INFO"

    database_url: str = "postgresql+asyncpg://postgres:postgres@localhost:5432/strata"

    # --- LLM -----------------------------------------------------------------
    llm_provider: LLMProviderName = "gemini"
    llm_model: str | None = None  # None -> provider default
    # Optional second provider tried when the primary fails after retries.
    llm_fallback_provider: LLMProviderName | None = None
    llm_fallback_model: str | None = None
    llm_timeout_s: float = 60.0
    llm_max_retries: int = 3

    # --- Embeddings ----------------------------------------------------------
    # None -> follow the LLM provider, or "local" if it has no embedding API.
    embedding_provider: EmbeddingProviderName | None = None
    embedding_model: str | None = None
    embedding_batch_size: int = 64

    # --- Provider credentials --------------------------------------------------
    gemini_api_key: SecretStr | None = None
    groq_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None

    # --- Web -------------------------------------------------------------------
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])


@lru_cache
def get_settings() -> Settings:
    return Settings()
