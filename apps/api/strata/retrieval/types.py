from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, Field

RetrievalMode = Literal["vector", "bm25", "hybrid", "vector_rerank", "hybrid_rerank"]


class RetrievalFilters(BaseModel):
    """Metadata filters, applied inside both searches (not after fusion), so
    a filtered search still returns up to top_k results."""

    document_ids: list[uuid.UUID] | None = None
    tags: list[str] | None = Field(None, description="Match documents with any of these tags")
    date_from: date | None = None
    date_to: date | None = None

    def is_empty(self) -> bool:
        return not (self.document_ids or self.tags or self.date_from or self.date_to)


@dataclass(slots=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    content: str
    ordinal: int
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    source_uri: str | None
    # The score that produced the final order (rerank > rrf > raw).
    score: float = 0.0
    # Per-stage evidence, e.g. {"vector_rank": 3, "vector_sim": 0.71, "bm25_rank": 1, ...}.
    signals: dict[str, float] = field(default_factory=dict)

    @classmethod
    def from_row(cls, row: Any) -> RetrievedChunk:
        meta = row.metadata or {}
        return cls(
            chunk_id=row.id,
            document_id=row.document_id,
            document_title=row.title,
            content=row.content,
            ordinal=row.ordinal,
            heading_path=list(meta.get("heading_path") or []),
            page_start=meta.get("page_start"),
            page_end=meta.get("page_end"),
            source_uri=row.source_uri,
        )


@dataclass(slots=True)
class RetrievalResult:
    query: str
    mode: RetrievalMode
    chunks: list[RetrievedChunk]
    timings_ms: dict[str, float] = field(default_factory=dict)
    # Set when a stage was skipped because its provider failed (e.g. reranker down).
    degraded: list[str] = field(default_factory=list)
    query_vector: list[float] | None = field(default=None, repr=False)
