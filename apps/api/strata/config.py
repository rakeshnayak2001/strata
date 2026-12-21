"""Application settings, loaded from environment variables / `.env`.

Every variable is documented in the repository's `.env.example`. Settings are
read once and cached; tests override them with `get_settings.cache_clear()`.
"""

from __future__ import annotations

import uuid
from functools import lru_cache
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

LLMProviderName = Literal["gemini", "groq", "openai", "anthropic", "fake"]
EmbeddingProviderName = Literal["gemini", "openai", "local", "fake"]
RerankerName = Literal["local", "cohere", "jina", "none"]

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

    # --- Retrieval ---------------------------------------------------------------
    reranker: RerankerName = "local"
    reranker_model: str | None = None
    cohere_api_key: SecretStr | None = None
    jina_api_key: SecretStr | None = None
    # How many candidates each first-stage search returns before fusion/reranking.
    retrieval_candidates: int = 30
    rrf_k: int = 60

    # --- Agent -------------------------------------------------------------------
    agent_context_k: int = 6  # passages given to the generator
    agent_context_token_budget: int = 3000
    # Share of the answer's claims the critic must find supported.
    critic_threshold: float = 0.8
    # Extra retrieve-and-regenerate rounds the critic may trigger.
    agent_max_refinements: int = 1

    # --- Semantic cache ------------------------------------------------------------
    semantic_cache_enabled: bool = True
    # Cosine similarity a new question needs to reuse a cached answer. Calibrated
    # by `python -m strata.evals benchmark` (see evals/reports/benchmark.md).
    semantic_cache_threshold: float = Field(0.95, ge=0.95, le=1)
    # Also require the same numbers, ids and proper nouns in both questions.
    semantic_cache_key_term_guard: bool = True

    # --- Rate limits (per minute; 0 disables) ------------------------------------------
    # Keyed by API key / user for authenticated callers, by client IP otherwise.
    rate_limit_ask_per_min: int = 10
    rate_limit_search_per_min: int = 60
    rate_limit_ingest_per_min: int = 10
    # Honour X-Forwarded-For (only behind a proxy you trust, e.g. Render, Fly, Vercel).
    trust_proxy_headers: bool = False

    # --- Observability -----------------------------------------------------------------
    # Store a trace (every agent node, model call and retrieved chunk) per request.
    traces_enabled: bool = True
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_base_url: str = "https://cloud.langfuse.com"

    # --- Ingestion ---------------------------------------------------------------
    worker_enabled: bool = True  # run the ingestion worker inside the API process
    worker_concurrency: int = 2
    job_max_attempts: int = 3
    max_upload_mb: int = 20
    url_fetch_timeout_s: float = 15.0

    # --- Auth ------------------------------------------------------------------------
    # Supabase project URL: enables JWT verification against its JWKS endpoint.
    supabase_url: str | None = None
    # Legacy HS256 JWT secret (Supabase projects created before asymmetric keys).
    supabase_jwt_secret: SecretStr | None = None
    # Owner of the public demo collection, and of anonymous requests in dev.
    demo_user_id: uuid.UUID = uuid.UUID("00000000-0000-0000-0000-00000000d3e0")

    # --- Web -------------------------------------------------------------------
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000"])

    @property
    def asyncpg_dsn(self) -> str:
        """The DATABASE_URL without SQLAlchemy's driver suffix, for raw asyncpg."""
        return self.database_url.replace("postgresql+asyncpg://", "postgresql://", 1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
