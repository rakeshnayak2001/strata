"""The two first-stage searches. Both return chunks in rank order.

vector   cosine distance on the HNSW index (`embedding <=> query`).
bm25     Postgres full-text search on the generated `tsv` column.

On "BM25": Postgres ranks with `ts_rank_cd` (cover density: term frequency
and proximity), here with length normalisation. Unlike real BM25 it has no
inverse document frequency, so rare terms aren't boosted. For this project
the important property is the one it shares with BM25, which is exact lexical
matching (article numbers, acronyms like "CRR", names) that embeddings blur.
If ranking quality here became the bottleneck, the ParadeDB `pg_search`
extension provides true BM25 inside Postgres.
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from functools import lru_cache
from typing import Any

from sqlalchemy import Select, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from strata.db.models import Chunk, Document
from strata.retrieval.terms import numbered_references
from strata.retrieval.types import RetrievalFilters, RetrievedChunk

_COLUMNS = (
    Chunk.id,
    Chunk.document_id,
    Chunk.content,
    Chunk.ordinal,
    Chunk.metadata_.label("metadata"),
    Document.title,
    Document.source_uri,
)


def _base(collection_id: uuid.UUID, filters: RetrievalFilters | None) -> Select[Any]:
    query = (
        select(*_COLUMNS)
        .join(Document, Document.id == Chunk.document_id)
        .where(Chunk.collection_id == collection_id, Document.status == "indexed")
    )
    if filters is None:
        return query
    if filters.document_ids:
        query = query.where(Chunk.document_id.in_(filters.document_ids))
    if filters.tags:
        query = query.where(Document.tags.overlap([t.lower() for t in filters.tags]))
    if filters.date_from:
        query = query.where(Document.doc_date >= filters.date_from)
    if filters.date_to:
        query = query.where(Document.doc_date <= filters.date_to)
    return query


async def load_chunks(session: AsyncSession, ids: Sequence[uuid.UUID]) -> list[RetrievedChunk]:
    """Chunks by id, e.g. the passages a cached answer cites."""
    query = select(*_COLUMNS).join(Document, Document.id == Chunk.document_id)
    rows = (await session.execute(query.where(Chunk.id.in_(ids)))).all()
    return [RetrievedChunk.from_row(row) for row in rows]


@lru_cache(maxsize=4)
def _version_tuple(version: str) -> tuple[int, ...]:
    return tuple(int(p) for p in version.split(".")[:2])


async def _tune_hnsw(session: AsyncSession, limit: int, filtered: bool) -> None:
    """HNSW explores `ef_search` candidates (default 40). Raise it to cover the
    requested depth. With filters, pgvector >= 0.8 can keep scanning the index
    until enough rows pass the filter ("iterative scan"); older versions may
    return fewer than `limit` rows for a very selective filter."""
    await session.execute(text(f"SET LOCAL hnsw.ef_search = {max(40, min(limit * 2, 1000))}"))
    if filtered:
        version = await session.scalar(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        )
        if version and _version_tuple(version) >= (0, 8):
            await session.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))


async def vector_search(
    session: AsyncSession,
    collection_id: uuid.UUID,
    query_vector: list[float],
    limit: int,
    filters: RetrievalFilters | None = None,
) -> list[RetrievedChunk]:
    # SET LOCAL lasts until the end of the session's current transaction.
    await _tune_hnsw(session, limit, filtered=filters is not None and not filters.is_empty())
    distance = Chunk.embedding.cosine_distance(query_vector)
    query = _base(collection_id, filters).add_columns(distance.label("distance"))
    rows = (await session.execute(query.order_by(distance).limit(limit))).all()
    results = []
    for rank, row in enumerate(rows, start=1):
        chunk = RetrievedChunk.from_row(row)
        chunk.score = 1 - row.distance
        chunk.signals = {"vector_rank": rank, "vector_sim": round(1 - row.distance, 4)}
        results.append(chunk)
    return results


_TERM = re.compile(r"[\w]+", re.UNICODE)


def to_or_tsquery(query: str) -> str | None:
    """Turn a natural-language question into an OR of its terms.

    `plainto_tsquery` / `websearch_to_tsquery` AND every word together, so
    "what does the RBI say about the repo rate" would only match chunks
    containing all of those words. For retrieval we want any of them, ranked
    by how many and how close. Stop words are dropped by Postgres itself.
    """
    terms = list(dict.fromkeys(t.lower() for t in _TERM.findall(query)))
    return " | ".join(terms) if terms else None


async def bm25_search(
    session: AsyncSession,
    collection_id: uuid.UUID,
    query: str,
    limit: int,
    filters: RetrievalFilters | None = None,
) -> list[RetrievedChunk]:
    or_query = to_or_tsquery(query)
    if or_query is None:
        return []
    tsquery = func.to_tsquery("english", or_query)
    # Normalisation 1: divide the rank by 1 + log(document length), so long
    # chunks don't win just by containing more words.
    rank = func.ts_rank_cd(Chunk.tsv, tsquery, 1)
    refs = numbered_references(query)
    predicate = Chunk.tsv.bool_op("@@")(tsquery)
    stmt = _base(collection_id, filters).add_columns(rank.label("rank"), Chunk.heading_ref)
    if refs:
        exact = Chunk.heading_ref.in_(sorted(refs))
        stmt = stmt.where(predicate | exact).order_by(exact.desc().nulls_last())
    else:
        stmt = stmt.where(predicate)
    stmt = stmt.order_by(rank.desc(), Chunk.ordinal, Chunk.id).limit(limit)
    rows = (await session.execute(stmt)).all()
    results = []
    for position, row in enumerate(rows, start=1):
        chunk = RetrievedChunk.from_row(row)
        if row.heading_ref in refs:
            chunk.signals["heading_match"] = 1.0
        chunk.score = float(row.rank)
        chunk.signals.update(bm25_rank=position, bm25_score=round(float(row.rank), 4))
        results.append(chunk)
    return results
