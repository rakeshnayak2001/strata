"""The retrieval pipeline, with each stage switchable for benchmarking.

    query ──► embed ──► vector search ─┐
          └───────────► bm25 search ───┴─► RRF ──► rerank ──► dedupe ──► top_k

mode="vector" / "bm25"  one first-stage search only
mode="hybrid"           both, fused with RRF
mode="vector_rerank"    vector search, then the cross-encoder (an ablation: what
                        does BM25 add once there is a reranker?)
mode="hybrid_rerank"    hybrid, then a cross-encoder over the fused candidates

The two searches run concurrently on separate connections (one asyncpg
connection runs one query at a time). If the reranker fails, results fall
back to the fused order and the result is marked `degraded` instead of the
request failing.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import TypeVar

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.db.models import Collection
from strata.providers.base import EmbeddingProvider
from strata.providers.types import ProviderError
from strata.retrieval.fusion import near_duplicate_indexes, reciprocal_rank_fusion
from strata.retrieval.rerank import Reranker
from strata.retrieval.search import bm25_search, vector_search
from strata.retrieval.types import (
    RetrievalFilters,
    RetrievalMode,
    RetrievalResult,
    RetrievedChunk,
)

T = TypeVar("T")


class EmbeddingMismatchError(ValueError):
    pass


class Retriever:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        embedder: EmbeddingProvider,
        reranker: Reranker,
        *,
        candidates: int = 30,
        rrf_k: int = 60,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.embedder = embedder
        self.reranker = reranker
        self.candidates = candidates
        self.rrf_k = rrf_k

    async def search(
        self,
        collection: Collection,
        query: str,
        *,
        top_k: int = 8,
        mode: RetrievalMode = "hybrid_rerank",
        filters: RetrievalFilters | None = None,
        dedupe: bool = True,
        query_vector: list[float] | None = None,
    ) -> RetrievalResult:
        if mode != "bm25" and collection.embedding_model != self.embedder.model:
            raise EmbeddingMismatchError(
                f"collection {collection.name!r} was indexed with {collection.embedding_model}; "
                f"the configured embedder is {self.embedder.model}"
            )
        timings: dict[str, float] = {}
        result = RetrievalResult(query=query, mode=mode, chunks=[], timings_ms=timings)
        depth = max(self.candidates, top_k)

        async def timed(name: str, fn: Callable[[], Awaitable[T]]) -> T:
            started = time.perf_counter()
            try:
                return await fn()
            finally:
                timings[name] = round((time.perf_counter() - started) * 1000, 1)

        async def run_vector() -> list[RetrievedChunk]:
            if query_vector is None:
                vector = await timed("embed", lambda: self.embedder.embed_query(query))
            else:
                vector = query_vector
            result.query_vector = vector
            async with self.sessionmaker() as session:
                return await timed(
                    "vector",
                    lambda: vector_search(session, collection.id, vector, depth, filters),
                )

        async def run_bm25() -> list[RetrievedChunk]:
            async with self.sessionmaker() as session:
                return await timed(
                    "bm25", lambda: bm25_search(session, collection.id, query, depth, filters)
                )

        started = time.perf_counter()
        if mode in ("vector", "vector_rerank"):
            candidates = await run_vector()
        elif mode == "bm25":
            candidates = await run_bm25()
        else:
            vector_hits, bm25_hits = await asyncio.gather(run_vector(), run_bm25())
            candidates = timed_fuse(self.rrf_k, vector_hits, bm25_hits, timings)

        if mode in ("hybrid_rerank", "vector_rerank") and candidates:
            try:
                candidates = await timed("rerank", lambda: self._rerank(query, candidates))
            except ProviderError:
                result.degraded.append("rerank")

        # Preserve exact section lookups across fusion and cross-encoder scoring.
        # Python's stable sort keeps the learned order within each tier.
        if any(c.signals.get("heading_match") for c in candidates):
            candidates.sort(key=lambda c: not c.signals.get("heading_match"))

        if dedupe:
            drop = near_duplicate_indexes([c.content for c in candidates])
            candidates = [c for i, c in enumerate(candidates) if i not in drop]

        result.chunks = candidates[:top_k]
        timings["total"] = round((time.perf_counter() - started) * 1000, 1)
        return result

    async def _rerank(self, query: str, chunks: list[RetrievedChunk]) -> list[RetrievedChunk]:
        # The reranker sees the same context header the embedder saw.
        passages = [
            " > ".join((c.document_title, *c.heading_path)) + "\n\n" + c.content for c in chunks
        ]
        scores = await self.reranker.score(query, passages)
        for chunk, score in zip(chunks, scores, strict=True):
            chunk.signals["rerank_score"] = round(score, 4)
            chunk.score = score
        ranked = sorted(chunks, key=lambda c: c.score, reverse=True)
        for rank, chunk in enumerate(ranked, start=1):
            chunk.signals["rerank_rank"] = rank
        return ranked


def timed_fuse(
    rrf_k: int,
    vector_hits: list[RetrievedChunk],
    bm25_hits: list[RetrievedChunk],
    timings: dict[str, float],
) -> list[RetrievedChunk]:
    started = time.perf_counter()
    by_id: dict[uuid.UUID, RetrievedChunk] = {}
    for chunk in [*vector_hits, *bm25_hits]:
        existing = by_id.get(chunk.chunk_id)
        if existing is None:
            by_id[chunk.chunk_id] = chunk
        else:
            existing.signals.update(chunk.signals)  # keep both searches' evidence
    fused = reciprocal_rank_fusion(
        [[c.chunk_id for c in vector_hits], [c.chunk_id for c in bm25_hits]], k=rrf_k
    )
    out = []
    for rank, (chunk_id, score) in enumerate(fused, start=1):
        chunk = by_id[chunk_id]
        chunk.score = score
        chunk.signals["rrf_score"] = round(score, 5)
        chunk.signals["rrf_rank"] = rank
        out.append(chunk)
    timings["fuse"] = round((time.perf_counter() - started) * 1000, 2)
    return out


def get_retriever() -> Retriever:
    """FastAPI dependency; providers are cached singletons, so this is cheap."""
    from strata.config import get_settings
    from strata.db.session import get_sessionmaker
    from strata.providers.factory import get_embeddings
    from strata.retrieval.rerank import NoopReranker, get_reranker

    settings = get_settings()
    try:
        reranker = get_reranker()
    except ProviderError:
        reranker = NoopReranker()  # misconfigured reranker: degrade, don't fail
    return Retriever(
        get_sessionmaker(),
        get_embeddings(),
        reranker,
        candidates=settings.retrieval_candidates,
        rrf_k=settings.rrf_k,
    )
