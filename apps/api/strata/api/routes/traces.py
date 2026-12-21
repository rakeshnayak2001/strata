"""Request traces and usage stats.

Traces are scoped to their owner. Production browser sessions use separate anonymous identities.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import Float, Integer, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from strata.api.auth import Principal, get_principal
from strata.cache.semantic import SemanticCache, get_semantic_cache
from strata.db.models import Collection, Trace
from strata.db.models import Query as QueryRow
from strata.db.session import get_session

router = APIRouter(tags=["observability"])


class TraceSummary(BaseModel):
    id: uuid.UUID
    query_id: uuid.UUID | None
    collection_id: uuid.UUID | None
    question: str | None
    route: str | None
    outcome: str | None
    grounded: bool | None
    cache_hit: bool
    status: str
    started_at: datetime
    duration_ms: float
    input_tokens: int
    output_tokens: int
    cost_usd: float


class TraceDetail(TraceSummary):
    spans: list[dict[str, Any]]
    answer: str | None
    groundedness: float | None


def _summary_fields(trace: Trace, query: QueryRow | None) -> dict[str, Any]:
    root = trace.spans[0]["attrs"] if trace.spans else {}
    return {
        "id": trace.id,
        "query_id": trace.query_id,
        "collection_id": query.collection_id if query else root.get("collection_id"),
        "question": query.question if query else root.get("question"),
        "route": query.route if query else root.get("route"),
        "outcome": query.status if query else root.get("outcome"),
        "grounded": query.grounded if query else None,
        "cache_hit": bool(query.cache_hit) if query else False,
        "status": trace.status,
        "started_at": trace.started_at,
        "duration_ms": trace.duration_ms,
        "input_tokens": trace.input_tokens,
        "output_tokens": trace.output_tokens,
        "cost_usd": trace.cost_usd,
    }


@router.get("/traces", response_model=list[TraceSummary])
async def list_traces(
    collection_id: uuid.UUID | None = None,
    limit: int = Query(50, ge=1, le=200),
    before: datetime | None = Query(None, description="Cursor: started_at of the last item"),
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> list[TraceSummary]:
    query = (
        select(Trace, QueryRow)
        .outerjoin(QueryRow, QueryRow.id == Trace.query_id)
        .where(Trace.user_id == principal.user_id)
        .order_by(Trace.started_at.desc())
        .limit(limit)
    )
    if collection_id is not None:
        query = query.where(QueryRow.collection_id == collection_id)
    if before is not None:
        query = query.where(Trace.started_at < before)
    rows = (await session.execute(query)).all()
    return [TraceSummary(**_summary_fields(t, q)) for t, q in rows]


@router.get("/traces/{trace_id}", response_model=TraceDetail)
async def get_trace(
    trace_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> TraceDetail:
    trace = await session.get(Trace, trace_id)
    if trace is None or trace.user_id != principal.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "trace not found")
    query = await session.get(QueryRow, trace.query_id) if trace.query_id else None
    return TraceDetail(
        **_summary_fields(trace, query),
        spans=trace.spans,
        answer=query.answer if query else None,
        groundedness=query.groundedness if query else None,
    )


class Stats(BaseModel):
    queries: int
    cache_hits: int
    cache_hit_rate: float | None
    grounded_rate: float | None
    abstention_rate: float | None
    avg_groundedness: float | None
    latency_p50_ms: float | None
    latency_p95_ms: float | None
    # Latency of answered (non-cached) queries vs cache hits: what the cache saves.
    latency_p50_uncached_ms: float | None
    latency_p50_cached_ms: float | None
    latency_saved_ms: float | None
    avg_cost_usd: float | None
    total_cost_usd: float
    total_tokens: int
    routes: dict[str, int]
    cache_entries: int


def _pct(column: Any, pct: float) -> Any:
    return func.percentile_cont(pct).within_group(column)


@router.get("/stats", response_model=Stats)
async def stats(
    collection_id: uuid.UUID | None = None,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
    cache: SemanticCache = Depends(get_semantic_cache),
) -> Stats:
    scope = [QueryRow.user_id == principal.user_id]
    if collection_id is not None:
        scope.append(QueryRow.collection_id == collection_id)

    row = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(QueryRow.cache_hit),
                func.avg(cast(cast(QueryRow.grounded, Integer()), Float())),
                func.avg(case((QueryRow.status == "abstained", 1.0), else_=0.0)),
                func.avg(QueryRow.groundedness),
                _pct(QueryRow.latency_ms, 0.5),
                _pct(QueryRow.latency_ms, 0.95),
                func.avg(QueryRow.cost_usd),
                func.coalesce(func.sum(QueryRow.cost_usd), 0.0),
                func.coalesce(func.sum(QueryRow.input_tokens + QueryRow.output_tokens), 0),
            ).where(*scope)
        )
    ).one()
    split: dict[bool, Any] = dict(
        (
            await session.execute(
                select(QueryRow.cache_hit, _pct(QueryRow.latency_ms, 0.5))
                .where(*scope, QueryRow.route != "small_talk")
                .group_by(QueryRow.cache_hit)
            )
        ).all()
    )
    routes = dict(
        (
            await session.execute(
                select(QueryRow.route, func.count()).where(*scope).group_by(QueryRow.route)
            )
        ).all()
    )
    total, hits = int(row[0]), int(row[1])
    cache_entries = 0
    if collection_id is not None:
        collection = await session.get(Collection, collection_id)
        if collection and (collection.is_public or collection.user_id == principal.user_id):
            cache_entries = (await cache.stats(collection_id))["entries"]

    def rnd(value: Any, digits: int = 1) -> float | None:
        return None if value is None else round(float(value), digits)

    return Stats(
        queries=total,
        cache_hits=hits,
        cache_hit_rate=round(hits / total, 4) if total else None,
        grounded_rate=rnd(row[2], 4),
        abstention_rate=rnd(row[3], 4),
        avg_groundedness=rnd(row[4], 4),
        latency_p50_ms=rnd(row[5]),
        latency_p95_ms=rnd(row[6]),
        latency_p50_uncached_ms=rnd(split.get(False)),
        latency_p50_cached_ms=rnd(split.get(True)),
        latency_saved_ms=rnd(split[False] - split[True])
        if True in split and False in split
        else None,
        avg_cost_usd=rnd(row[7], 6),
        total_cost_usd=round(float(row[8]), 6),
        total_tokens=int(row[9]),
        routes={str(k): int(v) for k, v in routes.items() if k},
        cache_entries=cache_entries,
    )
