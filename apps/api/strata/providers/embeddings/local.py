"""Embeddings computed on this machine.

`LocalEmbeddings` runs BAAI/bge-base-en-v1.5 (768-dim) through
sentence-transformers: free, offline, and the embedding fallback when the LLM
provider (Groq, Anthropic) has no embedding API.

`HashEmbeddings` is a deterministic feature-hashing embedder with no model
download. It only captures word overlap, but that is enough for tests and for
running the pipeline end to end without any keys.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
from itertools import pairwise
from typing import Any

from strata.providers.base import EmbeddingProvider, estimate_tokens
from strata.providers.types import EmbeddingResult, EmbedKind, ProviderError, Usage

# bge models are trained with this prefix on queries (not on passages).
_BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class LocalEmbeddings(EmbeddingProvider):
    name = "local"

    def __init__(self, model: str = "BAAI/bge-base-en-v1.5", **kwargs: Any) -> None:
        super().__init__(model, **kwargs)
        self._model: Any = None

    def _load(self) -> Any:
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError as exc:
                raise ProviderError(
                    self.name, "install the 'local' extra: uv sync --extra local"
                ) from exc
            self._model = SentenceTransformer(self.model)
        return self._model

    async def _embed(self, texts: list[str], kind: EmbedKind) -> EmbeddingResult:
        if kind == "query" and "bge" in self.model.lower():
            texts = [_BGE_QUERY_PREFIX + t for t in texts]

        def run() -> list[list[float]]:
            arr = self._load().encode(texts, batch_size=32, normalize_embeddings=True)
            return [list(map(float, row)) for row in arr]

        # Model inference is CPU-bound; keep it off the event loop.
        vectors = await asyncio.to_thread(run)
        return EmbeddingResult(vectors, Usage(estimate_tokens(texts), 0), self.model)


_TOKEN = re.compile(r"[a-z0-9]+")


class HashEmbeddings(EmbeddingProvider):
    name = "fake"

    def __init__(self, model: str = "fake-embedding", **kwargs: Any) -> None:
        super().__init__(model, **kwargs)

    def _vector(self, text: str) -> list[float]:
        vec = [0.0] * self.dim
        tokens = _TOKEN.findall(text.lower())
        # Unigrams plus bigrams, each hashed to a bucket with a +/-1 sign.
        for feature in tokens + [f"{a}_{b}" for a, b in pairwise(tokens)]:
            digest = hashlib.blake2b(feature.encode(), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dim
            vec[bucket] += 1.0 if digest[4] & 1 else -1.0
        if not any(vec):
            vec[0] = 1.0  # avoid a zero vector for empty text
        return vec

    async def _embed(self, texts: list[str], kind: EmbedKind) -> EmbeddingResult:
        return EmbeddingResult([self._vector(t) for t in texts], Usage(0, 0), self.model)
