"""Hosted embedding APIs, both asked for EMBEDDING_DIM-wide vectors."""

from __future__ import annotations

from typing import Any

from strata.providers.base import EmbeddingProvider, estimate_tokens
from strata.providers.errors import to_provider_error
from strata.providers.gateway import BASE_URL, gateway_token_async
from strata.providers.types import EmbeddingResult, EmbedKind, Usage


class GeminiEmbeddings(EmbeddingProvider):
    name = "gemini"
    # Gemini caps a batch request at 100 inputs.
    max_batch = 100

    def __init__(self, model: str, *, api_key: str, **kwargs: Any) -> None:
        super().__init__(model, **kwargs)
        self.batch_size = min(self.batch_size, self.max_batch)
        from google import genai

        self._client = genai.Client(api_key=api_key)

    async def _embed(self, texts: list[str], kind: EmbedKind) -> EmbeddingResult:
        from google.genai import types

        try:
            response = await self._client.aio.models.embed_content(
                model=self.model,
                contents=texts,
                config=types.EmbedContentConfig(
                    # Asymmetric retrieval: documents and queries are embedded
                    # with different task types for better matching.
                    task_type="RETRIEVAL_DOCUMENT" if kind == "document" else "RETRIEVAL_QUERY",
                    output_dimensionality=self.dim,
                ),
            )
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc
        vectors = [list(e.values or []) for e in response.embeddings or []]
        # The embed endpoint doesn't report token usage; estimate it for cost.
        return EmbeddingResult(vectors, Usage(estimate_tokens(texts), 0), self.model)


class OpenAIEmbeddings(EmbeddingProvider):
    name = "openai"

    def __init__(self, model: str, *, api_key: str, **kwargs: Any) -> None:
        super().__init__(model, **kwargs)
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key, max_retries=0)

    async def _embed(self, texts: list[str], kind: EmbedKind) -> EmbeddingResult:
        try:
            response = await self._client.embeddings.create(
                model=self.model, input=texts, dimensions=self.dim
            )
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc
        vectors = [d.embedding for d in sorted(response.data, key=lambda d: d.index)]
        return EmbeddingResult(vectors, Usage(response.usage.prompt_tokens, 0), self.model)


class GatewayEmbeddings(OpenAIEmbeddings):
    """An OpenAI embedding model through Vercel AI Gateway."""

    name = "gateway"

    def __init__(self, model: str, **kwargs: Any) -> None:
        EmbeddingProvider.__init__(self, model, **kwargs)
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(
            api_key=gateway_token_async, base_url=f"{BASE_URL}/v1", max_retries=0
        )
