"""Second-stage reranking.

First-stage search embeds the query and each chunk *separately* (a
bi-encoder), so it can be precomputed and indexed but can't look at how query
and passage words interact. A cross-encoder reads the (query, passage) pair
together and scores relevance directly: much more accurate, far too slow for
a whole corpus, fine for the top 20-50 candidates. That's the classic
retrieve-then-rerank split.

Implementations:
- `local`:  cross-encoder/ms-marco-MiniLM-L-6-v2 via sentence-transformers
            (free, 22M params). Any sentence-transformers CrossEncoder works,
            e.g. RERANKER_MODEL=BAAI/bge-reranker-base
- `cohere`, `jina`: hosted rerank APIs, if a key is configured
- `none`:   keep the fused order
"""

from __future__ import annotations

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from functools import lru_cache
from typing import Any

import httpx

from strata.config import RerankerName, Settings, get_settings
from strata.providers.base import with_retries
from strata.providers.errors import to_provider_error
from strata.providers.gateway import BASE_URL, gateway_token
from strata.providers.types import ProviderError

logger = logging.getLogger(__name__)


class Reranker(ABC):
    name: str
    model: str

    async def score(self, query: str, passages: list[str]) -> list[float]:
        """One relevance score per passage (higher is better), in input order."""
        if not passages:
            return []
        started = time.perf_counter()
        scores = await self._score(query, passages)
        if len(scores) != len(passages):
            raise ProviderError(self.name, "reranker returned the wrong number of scores")
        logger.debug(
            "rerank %s: %d passages in %.0fms",
            self.model,
            len(passages),
            (time.perf_counter() - started) * 1000,
        )
        return scores

    @abstractmethod
    async def _score(self, query: str, passages: list[str]) -> list[float]: ...


class NoopReranker(Reranker):
    name = "none"
    model = "none"

    async def _score(self, query: str, passages: list[str]) -> list[float]:
        # Descending scores preserve the incoming order.
        return [float(len(passages) - i) for i in range(len(passages))]


class CrossEncoderReranker(Reranker):
    name = "local"

    def __init__(self, model: str = "cross-encoder/ms-marco-MiniLM-L-6-v2") -> None:
        self.model = model
        self._encoder: Any = None

    def _load(self) -> Any:
        if self._encoder is None:
            try:
                from sentence_transformers import CrossEncoder
            except ImportError as exc:
                raise ProviderError(
                    self.name, "install the 'local' extra for the local reranker"
                ) from exc
            self._encoder = CrossEncoder(self.model, max_length=512)
        return self._encoder

    async def _score(self, query: str, passages: list[str]) -> list[float]:
        def run() -> list[float]:
            scores = self._load().predict([(query, p) for p in passages], batch_size=16)
            return [float(s) for s in scores]

        return await asyncio.to_thread(run)


class OnnxReranker(Reranker):
    """The MiniLM cross-encoder again, quantised and without PyTorch."""

    name = "onnx"

    def __init__(self, model: str = "Xenova/ms-marco-MiniLM-L-6-v2") -> None:
        from strata.providers.onnx import OnnxModel

        self.model = model
        self._onnx = OnnxModel(model)

    async def _score(self, query: str, passages: list[str]) -> list[float]:
        logits = await asyncio.to_thread(self._onnx.run, [(query, p) for p in passages])
        return [float(score) for score in logits.reshape(-1)]


class _HostedReranker(Reranker):
    url: str

    def __init__(self, model: str, api_key: str, timeout_s: float = 20.0) -> None:
        self.model = model
        self._api_key = api_key
        self._client = httpx.AsyncClient(timeout=timeout_s)

    def _token(self) -> str:
        return self._api_key

    async def _score(self, query: str, passages: list[str]) -> list[float]:
        async def call() -> list[float]:
            try:
                response = await self._client.post(
                    self.url,
                    headers={"Authorization": f"Bearer {self._token()}"},
                    json={
                        "model": self.model,
                        "query": query,
                        "documents": passages,
                        "top_n": len(passages),
                    },
                )
                response.raise_for_status()
            except httpx.HTTPStatusError as exc:
                raise ProviderError(
                    self.name,
                    f"HTTP {exc.response.status_code}",
                    transient=exc.response.status_code in (429, 500, 502, 503, 504),
                ) from exc
            except httpx.HTTPError as exc:
                raise to_provider_error(self.name, exc) from exc
            scores = [0.0] * len(passages)
            for item in response.json()["results"]:
                scores[item["index"]] = float(item["relevance_score"])
            return scores

        return await with_retries(call, max_attempts=2)


class CohereReranker(_HostedReranker):
    name = "cohere"
    url = "https://api.cohere.com/v2/rerank"


class JinaReranker(_HostedReranker):
    name = "jina"
    url = "https://api.jina.ai/v1/rerank"


class GatewayReranker(_HostedReranker):
    """Vercel AI Gateway's Cohere-compatible endpoint."""

    name = "gateway"
    url = f"{BASE_URL}/v2/rerank"

    def _token(self) -> str:
        return gateway_token()


DEFAULT_MODELS: dict[RerankerName, str] = {
    # Measured on the golden set (evals/reports/reranker-*.md): MiniLM-L-6 is
    # Compact CPU default. Compare alternatives with --reranker-model.
    "local": "cross-encoder/ms-marco-MiniLM-L-6-v2",
    "cohere": "rerank-v3.5",
    "jina": "jina-reranker-v2-base-multilingual",
    "onnx": "Xenova/ms-marco-MiniLM-L-6-v2",
    "gateway": "cohere/rerank-v3.5",
    "none": "none",
}


def build_reranker(settings: Settings) -> Reranker:
    name = settings.reranker
    model = settings.reranker_model or DEFAULT_MODELS[name]
    if name == "local":
        return CrossEncoderReranker(model)
    if name == "onnx":
        return OnnxReranker(model)
    if name == "gateway":
        return GatewayReranker(model, api_key="")
    if name in ("cohere", "jina"):
        secret = settings.cohere_api_key if name == "cohere" else settings.jina_api_key
        if secret is None:
            raise ProviderError(name, f"{name.upper()}_API_KEY is not set")
        cls = CohereReranker if name == "cohere" else JinaReranker
        return cls(model, secret.get_secret_value())
    return NoopReranker()


@lru_cache
def get_reranker() -> Reranker:
    return build_reranker(get_settings())
