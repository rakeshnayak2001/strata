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
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.db.models import Collection, SemanticCacheEntry
from strata.retrieval.terms import key_terms as key_terms
from strata.retrieval.types import RetrievalFilters

# Bump when prompts or answer format change, so stale answers stop matching.
PROMPT_VERSION = "1"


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
    policy: dict[str, object] | None = None,
    user_id: uuid.UUID | None = None,
) -> str:
    key = {
        "revision": collection.content_revision,
        "embedding_model": collection.embedding_model,
        "chunking": [collection.chunk_strategy, collection.chunk_params],
        "mode": mode,
        "policy": policy,
        "principal": user_id,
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
        threshold: float = 0.95,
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
        *,
        revision: int,
    ) -> None:
        async with self.sessionmaker() as session:
            # A shared row lock serializes this short write with invalidation.
            current = await session.scalar(
                select(Collection.content_revision)
                .where(Collection.id == collection_id)
                .with_for_update(read=True)
            )
            if current != revision:
                return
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
        update(Collection)
        .where(Collection.id == collection_id)
        .values(content_revision=Collection.content_revision + 1)
    )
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
