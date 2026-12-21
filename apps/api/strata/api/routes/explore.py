"""The vector-space explorer: every chunk of a collection projected to 3D,
and a query projected into the same space with lines to what it retrieved.

Projection is PCA (an SVD of the centred embedding matrix), not UMAP or t-SNE:

- it's a fixed linear map, so a *new* query lands exactly where the same
  text would have landed in the original fit (UMAP's `transform` is only an
  approximation, and t-SNE has none);
- it's deterministic and fast (a 5,000 x 768 SVD takes well under a second),
  with no extra dependency beyond numpy;
- the trade-off is that 3 linear components keep only part of the variance
  (reported as `explained_variance`), so clusters overlap more than in UMAP.
  Distances in the picture are a hint, not the retrieval truth: the hits come
  from the real search, and are drawn as lines.

The fit is cached per collection and refreshed when its chunk count or
newest chunk changes.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from typing import Any

import numpy as np
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from strata.api.auth import Principal, get_principal
from strata.api.deps import readable_collection
from strata.api.ratelimit import rate_limit
from strata.db.models import Chunk, Collection, Document
from strata.db.session import get_session
from strata.providers.types import ProviderError
from strata.retrieval.retriever import EmbeddingMismatchError, Retriever, get_retriever
from strata.retrieval.types import RetrievalMode

router = APIRouter(tags=["explore"])

MAX_POINTS = 5000


@dataclass(frozen=True, slots=True)
class _Fit:
    version: tuple[int, datetime | None]
    mean: Any  # np.ndarray (768,)
    components: Any  # np.ndarray (3, 768)
    scale: float
    explained: list[float]
    points: list[dict[str, Any]]
    documents: list[dict[str, Any]]


_fits: OrderedDict[uuid.UUID, _Fit] = OrderedDict()


def pca_fit(matrix: Any, dims: int = 3) -> tuple[Any, Any, Any, list[float]]:
    """Returns (mean, components, projected, explained variance ratios)."""
    mean = matrix.mean(axis=0)
    centred = matrix - mean
    _, singular, vt = np.linalg.svd(centred, full_matrices=False)
    components = np.zeros((dims, matrix.shape[1]), dtype=matrix.dtype)
    rank = min(dims, len(matrix) - 1)
    components[:rank] = vt[:rank]
    projected = centred @ components.T
    variance = singular**2
    explained = (variance[:dims] / variance.sum()).tolist() if variance.sum() else [0.0] * dims
    explained += [0.0] * (dims - len(explained))
    return mean, components, projected, [round(float(v), 4) for v in explained]


async def _fit(session: AsyncSession, collection: Collection) -> _Fit:
    count, newest = (
        await session.execute(
            select(func.count(), func.max(Chunk.created_at)).where(
                Chunk.collection_id == collection.id
            )
        )
    ).one()
    version = (int(count), newest)
    cached = _fits.get(collection.id)
    if cached is not None and cached.version == version:
        _fits.move_to_end(collection.id)
        return cached

    rows = (
        await session.execute(
            select(
                Chunk.id,
                Chunk.document_id,
                Chunk.ordinal,
                Chunk.token_count,
                Chunk.metadata_,
                Chunk.embedding,
            )
            .where(Chunk.collection_id == collection.id, Chunk.embedding.is_not(None))
            .order_by(Chunk.id)
            .limit(MAX_POINTS)
        )
    ).all()
    docs = (
        await session.execute(
            select(Document.id, Document.title)
            .where(Document.collection_id == collection.id, Document.status == "indexed")
            .order_by(Document.source_uri, Document.title)
        )
    ).all()
    doc_index = {d.id: i for i, d in enumerate(docs)}

    if not rows:
        fit = _Fit(version, None, None, 1.0, [], [], [])
    else:
        matrix = np.asarray([list(r.embedding) for r in rows], dtype=np.float32)
        mean, components, projected, explained = await asyncio.to_thread(pca_fit, matrix)
        # Scale so 98% of points fall inside a unit cube: one outlier shouldn't shrink the rest.
        scale = float(np.percentile(np.abs(projected), 98)) or 1.0
        projected = projected / scale
        points = [
            {
                "chunk_id": str(r.id),
                "document_id": str(r.document_id),
                "doc": doc_index.get(r.document_id, 0),
                "ordinal": r.ordinal,
                "tokens": r.token_count,
                "heading": ((r.metadata_ or {}).get("heading_path") or [None])[-1],
                "x": round(float(p[0]), 4),
                "y": round(float(p[1]), 4),
                "z": round(float(p[2]), 4),
            }
            for r, p in zip(rows, projected, strict=True)
        ]
        documents = [{"id": str(d.id), "title": d.title, "index": i} for i, d in enumerate(docs)]
        fit = _Fit(version, mean, components, scale, explained, points, documents)
    _fits[collection.id] = fit
    if len(_fits) > 16:
        _fits.popitem(last=False)
    return fit


class Projection(BaseModel):
    collection_id: uuid.UUID
    method: str = "pca"
    explained_variance: list[float]
    documents: list[dict[str, Any]]
    points: list[dict[str, Any]]


@router.get(
    "/collections/{collection_id}/projection",
    response_model=Projection,
    dependencies=[Depends(rate_limit("search"))],
)
async def projection(
    collection: Collection = Depends(readable_collection),
    session: AsyncSession = Depends(get_session),
) -> Projection:
    fit = await _fit(session, collection)
    return Projection(
        collection_id=collection.id,
        explained_variance=fit.explained,
        documents=fit.documents,
        points=fit.points,
    )


class ProjectQuery(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    mode: RetrievalMode = "hybrid_rerank"
    top_k: int = Field(8, ge=1, le=30)


class ProjectedQuery(BaseModel):
    query: str
    point: dict[str, float] | None
    hits: list[dict[str, Any]]
    timings_ms: dict[str, float]


@router.post(
    "/collections/{collection_id}/projection/query",
    response_model=ProjectedQuery,
    dependencies=[Depends(rate_limit("search"))],
)
async def project_query(
    body: ProjectQuery,
    collection: Collection = Depends(readable_collection),
    session: AsyncSession = Depends(get_session),
    retriever: Retriever = Depends(get_retriever),
) -> ProjectedQuery:
    fit = await _fit(session, collection)
    try:
        result = await retriever.search(collection, body.query, top_k=body.top_k, mode=body.mode)
        point = None
        if fit.components is not None and collection.embedding_model == retriever.embedder.model:
            # The bge query prefix is applied here too, as in search.
            vector = np.asarray(
                result.query_vector or await retriever.embedder.embed_query(body.query),
                dtype=np.float32,
            )
            coords = ((vector - fit.mean) @ fit.components.T) / fit.scale
            point = {k: round(float(v), 4) for k, v in zip("xyz", coords, strict=True)}
    except EmbeddingMismatchError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    return ProjectedQuery(
        query=body.query,
        point=point,
        hits=[
            {
                "chunk_id": str(c.chunk_id),
                "rank": i,
                "score": round(c.score, 4),
                "heading": c.heading_path[-1] if c.heading_path else None,
                "document_title": c.document_title,
            }
            for i, c in enumerate(result.chunks, start=1)
        ],
        timings_ms=result.timings_ms,
    )


class ChunkOut(BaseModel):
    id: uuid.UUID
    document_id: uuid.UUID
    document_title: str
    collection_id: uuid.UUID
    ordinal: int
    token_count: int
    heading_path: list[str]
    page_start: int | None
    page_end: int | None
    content: str
    previous_id: uuid.UUID | None = Field(None, description="Previous chunk in the document")
    next_id: uuid.UUID | None = Field(None, description="Next chunk in the document")


@router.get("/chunks/{chunk_id}", response_model=ChunkOut)
async def get_chunk(
    chunk_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> ChunkOut:
    row = (
        await session.execute(
            select(Chunk, Document.title, Collection.user_id, Collection.is_public)
            .join(Document, Document.id == Chunk.document_id)
            .join(Collection, Collection.id == Chunk.collection_id)
            .where(Chunk.id == chunk_id)
        )
    ).first()
    if row is None or not (row.is_public or row.user_id == principal.user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "chunk not found")
    chunk: Chunk = row[0]
    neighbours = dict(
        (
            await session.execute(
                select(Chunk.ordinal, Chunk.id).where(
                    Chunk.document_id == chunk.document_id,
                    Chunk.ordinal.in_([chunk.ordinal - 1, chunk.ordinal + 1]),
                )
            )
        ).all()
    )
    meta = chunk.metadata_ or {}
    return ChunkOut(
        id=chunk.id,
        document_id=chunk.document_id,
        document_title=row.title,
        collection_id=chunk.collection_id,
        ordinal=chunk.ordinal,
        token_count=chunk.token_count,
        heading_path=list(meta.get("heading_path") or []),
        page_start=meta.get("page_start"),
        page_end=meta.get("page_end"),
        content=chunk.content,
        previous_id=neighbours.get(chunk.ordinal - 1),
        next_id=neighbours.get(chunk.ordinal + 1),
    )
