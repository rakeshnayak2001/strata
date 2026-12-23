"""Build providers from Settings. This is the only place that knows which
concrete class backs which `.env` value."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from pydantic import SecretStr

from strata.config import EmbeddingProviderName, LLMProviderName, Settings, get_settings
from strata.providers.base import EmbeddingProvider, LLMProvider
from strata.providers.types import ProviderError

DEFAULT_LLM_MODELS: dict[LLMProviderName, str] = {
    "gemini": "gemini-2.5-flash",
    "groq": "llama-3.3-70b-versatile",
    "openai": "gpt-4.1-mini",
    "anthropic": "claude-opus-5-5",
    "gateway": "google/gemini-2.5-flash",
    "fake": "fake-llm",
}

DEFAULT_EMBEDDING_MODELS: dict[EmbeddingProviderName, str] = {
    "gemini": "gemini-embedding-001",
    "openai": "text-embedding-3-small",
    "gateway": "openai/text-embedding-3-small",
    "onnx": "Xenova/bge-base-en-v1.5",
    "local": "BAAI/bge-base-en-v1.5",
    "fake": "fake-embedding",
}


def _key(provider: str, secret: SecretStr | None) -> str:
    if secret is None or not secret.get_secret_value():
        raise ProviderError(provider, f"{provider.upper()}_API_KEY is not set")
    return secret.get_secret_value()


def build_llm(
    settings: Settings, provider: LLMProviderName | None = None, model: str | None = None
) -> LLMProvider:
    provider = provider or settings.llm_provider
    model = model or (settings.llm_model if provider == settings.llm_provider else None)
    model = model or DEFAULT_LLM_MODELS[provider]
    common: dict[str, Any] = {
        "max_retries": settings.llm_max_retries,
        "timeout_s": settings.llm_timeout_s,
    }

    if provider == "gemini":
        from strata.providers.llm.gemini import GeminiLLM

        return GeminiLLM(model, api_key=_key("gemini", settings.gemini_api_key), **common)
    if provider == "groq":
        from strata.providers.llm.openai_compat import GroqLLM

        return GroqLLM(model, api_key=_key("groq", settings.groq_api_key), **common)
    if provider == "openai":
        from strata.providers.llm.openai_compat import OpenAILLM

        return OpenAILLM(model, api_key=_key("openai", settings.openai_api_key), **common)
    if provider == "anthropic":
        from strata.providers.llm.anthropic import AnthropicLLM

        return AnthropicLLM(model, api_key=_key("anthropic", settings.anthropic_api_key), **common)
    if provider == "gateway":
        from strata.providers.llm.openai_compat import GatewayLLM

        return GatewayLLM(model, **common)
    from strata.agent.offline import offline_brain
    from strata.providers.llm.fake import FakeLLM

    # Offline mode: a rule-based brain that answers the agent's prompts.
    return FakeLLM(model, handler=offline_brain, **common)


def resolve_embedding_provider(settings: Settings) -> EmbeddingProviderName:
    """Explicit setting wins; otherwise follow the LLM provider where it has an
    embedding API, and use the local model where it doesn't (Groq, Anthropic)."""
    if settings.embedding_provider is not None:
        return settings.embedding_provider
    match settings.llm_provider:
        case "gemini" | "openai" | "gateway" | "fake":
            return settings.llm_provider
        case _:
            return "local"


def build_embeddings(settings: Settings) -> EmbeddingProvider:
    provider = resolve_embedding_provider(settings)
    model = settings.embedding_model or DEFAULT_EMBEDDING_MODELS[provider]
    batch = settings.embedding_batch_size

    if provider == "gemini":
        from strata.providers.embeddings.remote import GeminiEmbeddings

        return GeminiEmbeddings(
            model, api_key=_key("gemini", settings.gemini_api_key), batch_size=batch
        )
    if provider == "openai":
        from strata.providers.embeddings.remote import OpenAIEmbeddings

        return OpenAIEmbeddings(
            model, api_key=_key("openai", settings.openai_api_key), batch_size=batch
        )
    if provider == "gateway":
        from strata.providers.embeddings.remote import GatewayEmbeddings

        return GatewayEmbeddings(model, batch_size=batch)
    if provider == "onnx":
        from strata.providers.onnx import OnnxEmbeddings

        return OnnxEmbeddings(model, batch_size=batch)
    from strata.providers.embeddings.local import HashEmbeddings, LocalEmbeddings

    if provider == "local":
        return LocalEmbeddings(model, batch_size=batch)
    return HashEmbeddings(model, batch_size=batch)


@lru_cache
def get_llm() -> LLMProvider:
    settings = get_settings()
    primary = build_llm(settings)
    if settings.llm_fallback_provider is None:
        return primary
    from strata.providers.llm.fallback import FallbackLLM

    secondary = build_llm(settings, settings.llm_fallback_provider, settings.llm_fallback_model)
    return FallbackLLM(primary, secondary)


@lru_cache
def get_embeddings() -> EmbeddingProvider:
    return build_embeddings(get_settings())
