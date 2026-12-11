"""Semantic cache: reuse an answer when a new question means the same thing
as one already answered for the same collection and configuration.

    question ──► embed ──► nearest cached question (pgvector HNSW, cosine)
                              │ similarity ≥ threshold → cached answer (no LLM calls)
                              └ otherwise            → run the agent, store the answer

Safety rules, because a false hit serves a confidently wrong answer:

- Embedding similarity alone can't be trusted: "retirement age of Supreme
  Court judges" and "... of High Court judges" are closer as vectors than
  many genuine paraphrases are. So a hit also needs the same *key terms*
  (numbers, article ids and proper nouns) in both questions, and the
  threshold is calibrated on labelled near-miss pairs with that guard on
  (`python -m strata.evals benchmark`, cache section).
- Only standalone questions are cached: a follow-up ("and the second one?")
  depends on conversation memory, so turns with a summary skip the cache.
- Only grounded answers are stored: never abstentions or unverified drafts.
- The key includes a hash of everything that changes an answer (embedding
  model, chunking, retrieval mode, filters, LLM, prompt version), and the
  collection's entries are deleted whenever its documents change.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.db.models import Collection, SemanticCacheEntry
from strata.providers.base import EmbeddingProvider
from strata.retrieval.types import RetrievalFilters

# Bump when prompts or answer format change, so stale answers stop matching.
PROMPT_VERSION = "1"

# Numbers and ids ("21", "21A", "243ZH") and capitalised words ("Supreme", "Governor").
_KEY_TERM = re.compile(r"\b(?:\d+[A-Za-z]*|[A-Z][A-Za-z]*(?:-[A-Z][A-Za-z]*)*)\b")
# Capitalised only because they start a question.
_NOT_KEY = frozenset(
    {
        "what",
        "who",
        "whom",
        "whose",
        "which",
        "how",
        "when",
        "where",
        "why",
        "can",
        "could",
        "is",
        "are",
        "was",
        "were",
        "does",
        "do",
        "did",
        "the",
        "a",
        "an",
        "in",
        "on",
        "at",
        "of",
        "for",
        "to",
        "from",
        "under",
        "if",
        "compare",
        "within",
        "should",
        "would",
        "will",
        "may",
        "must",
        "has",
        "have",
        "tell",
        "explain",
        "describe",
        "list",
        "give",
    }
)


def key_terms(text: str) -> frozenset[str]:
    """The terms that change what a question is about: numbers, ids and proper
    nouns. Two questions can share an answer only if these match exactly."""
    return frozenset(t.lower() for t in _KEY_TERM.findall(text) if t.lower() not in _NOT_KEY)


@dataclass(frozen=True, slots=True)
class CacheHit:
    entry_id: uuid.UUID
    query_text: str
    similarity: float
    response: dict[str, Any]
    lookup_ms: float


def config_hash(
    collection: Collection,
    *,
    mode: str,
    llm_model: str,
    filters: RetrievalFilters | None = None,
) -> str:
    key = {
        "embedding_model": collection.embedding_model,
        "chunking": [collection.chunk_strategy, collection.chunk_params],
        "mode": mode,
        "llm": llm_model,
        "filters": filters.model_dump(mode="json") if filters and not filters.is_empty() else None,
        "prompts": PROMPT_VERSION,
    }
    raw = json.dumps(key, sort_keys=True, default=str)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


class SemanticCache:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        *,
        threshold: float = 0.88,
        key_term_guard: bool = True,
        max_entries_per_collection: int = 5000,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.threshold = threshold
        self.key_term_guard = key_term_guard
        self.max_entries = max_entries_per_collection

    async def lookup(
        self, collection_id: uuid.UUID, key: str, vector: list[float], question: str
    ) -> CacheHit | None:
        started = time.perf_counter()
        distance = SemanticCacheEntry.embedding.cosine_distance(vector)
        wanted = key_terms(question)
        async with self.sessionmaker() as session:
            rows = (
                await session.execute(
                    select(SemanticCacheEntry, distance.label("distance"))
                    .where(
                        SemanticCacheEntry.collection_id == collection_id,
                        SemanticCacheEntry.config_hash == key,
                    )
                    .order_by(distance)
                    .limit(5)
                )
            ).all()
            match = None
            for entry, dist in rows:
                similarity = 1.0 - float(dist)
                if similarity < self.threshold:
                    break  # ordered by distance: the rest are further away
                if not self.key_term_guard or key_terms(entry.query_text) == wanted:
                    match = (entry, similarity)
                    break
            if match is None:
                return None
            entry, similarity = match
            await session.execute(
                update(SemanticCacheEntry)
                .where(SemanticCacheEntry.id == entry.id)
                .values(hit_count=SemanticCacheEntry.hit_count + 1, last_hit_at=datetime.now(UTC))
            )
            await session.commit()
            return CacheHit(
                entry_id=entry.id,
                query_text=entry.query_text,
                similarity=round(similarity, 4),
                response=entry.response,
                lookup_ms=round((time.perf_counter() - started) * 1000, 1),
            )

    async def store(
        self,
        collection_id: uuid.UUID,
        key: str,
        query_text: str,
        vector: list[float],
        response: dict[str, Any],
    ) -> None:
        async with self.sessionmaker() as session:
            session.add(
                SemanticCacheEntry(
                    collection_id=collection_id,
                    config_hash=key,
                    query_text=query_text,
                    embedding=vector,
                    response=response,
                )
            )
            await session.flush()
            # Bound the table per collection: evict the least recently useful entries.
            count = await session.scalar(
                select(func.count())
                .select_from(SemanticCacheEntry)
                .where(SemanticCacheEntry.collection_id == collection_id)
            )
            if count and count > self.max_entries:
                stale = (
                    select(SemanticCacheEntry.id)
                    .where(SemanticCacheEntry.collection_id == collection_id)
                    .order_by(
                        func.coalesce(SemanticCacheEntry.last_hit_at, SemanticCacheEntry.created_at)
                    )
                    .limit(count - self.max_entries)
                )
                await session.execute(
                    delete(SemanticCacheEntry).where(SemanticCacheEntry.id.in_(stale))
                )
            await session.commit()

    async def stats(self, collection_id: uuid.UUID | None = None) -> dict[str, Any]:
        query = select(
            func.count(), func.coalesce(func.sum(SemanticCacheEntry.hit_count), 0)
        ).select_from(SemanticCacheEntry)
        if collection_id is not None:
            query = query.where(SemanticCacheEntry.collection_id == collection_id)
        async with self.sessionmaker() as session:
            entries, hits = (await session.execute(query)).one()
        return {"entries": int(entries), "hits": int(hits), "threshold": self.threshold}


async def invalidate_collection(session: AsyncSession, collection_id: uuid.UUID) -> None:
    """Drop cached answers for a collection whose documents changed (caller commits)."""
    await session.execute(
        delete(SemanticCacheEntry).where(SemanticCacheEntry.collection_id == collection_id)
    )


def get_semantic_cache() -> SemanticCache:
    from strata.config import get_settings
    from strata.db.session import get_sessionmaker

    settings = get_settings()
    return SemanticCache(
        get_sessionmaker(),
        threshold=settings.semantic_cache_threshold,
        key_term_guard=settings.semantic_cache_key_term_guard,
    )


def _entry(
    collection_id: uuid.UUID, key: str, text: str, vector: list[float], response: dict[str, Any]
) -> SemanticCacheEntry:
    return SemanticCacheEntry(
        collection_id=collection_id,
        config_hash=key,
        query_text=text,
        embedding=vector,
        response=response,
    )


async def measure_lookup_latency(
    sessionmaker: async_sessionmaker[AsyncSession],
    embedder: EmbeddingProvider,
    golden: Any,
    *,
    filler_entries: int = 2000,
) -> dict[str, Any]:
    """Benchmark: time `embed + lookup` against a cache holding the golden
    questions plus `filler_entries` random vectors, then remove them all."""
    import random

    from strata.evals.metrics import percentile
    from strata.evals.runner import EVAL_USER_ID

    async with sessionmaker() as session:
        collection = await session.scalar(
            select(Collection).where(Collection.user_id == EVAL_USER_ID).limit(1)
        )
    if collection is None:
        return {"entries": 0, "p50_ms": 0.0, "p95_ms": 0.0}

    key = "benchmark-" + uuid.uuid4().hex[:6]
    cache = SemanticCache(sessionmaker)
    questions = [c.question for c in golden.cases]
    vectors = (await embedder.embed(questions, kind="query")).vectors
    rng = random.Random(0)
    async with sessionmaker() as session:
        for q, v in zip(questions, vectors, strict=True):
            session.add(
                SemanticCacheEntry(
                    collection_id=collection.id,
                    config_hash=key,
                    query_text=q,
                    embedding=v,
                    response={"answer": "benchmark"},
                )
            )
        for i in range(filler_entries):
            raw = [rng.gauss(0, 1) for _ in range(len(vectors[0]))]
            norm = sum(x * x for x in raw) ** 0.5
            session.add(
                SemanticCacheEntry(
                    collection_id=collection.id,
                    config_hash=key,
                    query_text=f"filler {i}",
                    embedding=[x / norm for x in raw],
                    response={},
                )
            )
        await session.commit()
    try:
        timings = []
        for question in questions:
            started = time.perf_counter()
            vector = await embedder.embed_query(question)
            await cache.lookup(collection.id, key, vector, question)
            timings.append((time.perf_counter() - started) * 1000)
    finally:
        async with sessionmaker() as session:
            await session.execute(
                delete(SemanticCacheEntry).where(SemanticCacheEntry.config_hash == key)
            )
            await session.commit()
    return {
        "entries": len(questions) + filler_entries,
        "p50_ms": round(percentile(timings, 50) or 0.0, 2),
        "p95_ms": round(percentile(timings, 95) or 0.0, 2),
    }
