"""Retrieval without generation: the ranked chunks for a query, with the
evidence from every stage. Used by the UI's explore view, by the MCP
`search_knowledge` tool, and for debugging retrieval quality."""

from __future__ import annotations

from dataclasses import asdict

from fastapi import APIRouter, Depends, HTTPException, status

from strata.api.deps import readable_collection
from strata.api.ratelimit import rate_limit
from strata.api.schemas import SearchHit, SearchRequest, SearchResponse
from strata.db.models import Collection
from strata.providers.types import ProviderError
from strata.retrieval.retriever import EmbeddingMismatchError, Retriever, get_retriever

router = APIRouter(tags=["search"])


@router.post(
    "/collections/{collection_id}/search",
    response_model=SearchResponse,
    dependencies=[Depends(rate_limit("search"))],
)
async def search(
    body: SearchRequest,
    collection: Collection = Depends(readable_collection),
    retriever: Retriever = Depends(get_retriever),
) -> SearchResponse:
    try:
        result = await retriever.search(
            collection, body.query, top_k=body.top_k, mode=body.mode, filters=body.filters
        )
    except EmbeddingMismatchError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    except ProviderError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, f"embedding provider unavailable: {exc}"
        ) from exc
    return SearchResponse(
        query=result.query,
        mode=result.mode,
        hits=[SearchHit.model_validate(asdict(c)) for c in result.chunks],
        timings_ms=result.timings_ms,
        degraded=result.degraded,
    )
