"""Ask the agent a question.

With `stream: true` (the default) the response is Server-Sent Events:

    event: node_start      {"node": "router", ...}
    event: node_end        {"node": "router", "duration_ms": 412, "output": {...}, ...}
    event: token           {"text": "The repo rate "}
    event: draft_discarded {"reason": "..."}   the critic rejected the draft
    event: answer          the final AgentAnswer (citations, grounded, cost, ...)
    event: error           {"message": "..."}

With `stream: false` it returns the AgentAnswer as JSON.
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from strata.agent.schemas import AgentAnswer
from strata.agent.service import AgentService, get_agent_service
from strata.api.auth import Principal, get_principal
from strata.api.deps import readable_collection
from strata.api.ratelimit import rate_limit
from strata.api.schemas import AskRequest
from strata.db.models import Collection
from strata.providers.types import ProviderError
from strata.retrieval.retriever import EmbeddingMismatchError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["agent"])


def _error_message(exc: Exception) -> str:
    if isinstance(exc, EmbeddingMismatchError):
        return str(exc)
    if isinstance(exc, ProviderError):
        return f"The language model is unavailable right now ({exc.provider}). Please retry."
    return "Something went wrong while answering. Please retry."


@router.post(
    "/collections/{collection_id}/ask",
    response_model=AgentAnswer,
    dependencies=[Depends(rate_limit("ask"))],
)
async def ask(
    body: AskRequest,
    collection: Collection = Depends(readable_collection),
    principal: Principal = Depends(get_principal),
    service: AgentService = Depends(get_agent_service),
) -> Any:
    kwargs: dict[str, Any] = {
        "user_id": principal.user_id,
        "conversation_id": body.conversation_id,
        "retrieval_mode": body.mode,
        "filters": body.filters,
    }
    if not body.stream:
        try:
            return await service.ask(collection, body.question, **kwargs)
        except (ProviderError, EmbeddingMismatchError) as exc:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, _error_message(exc)) from exc

    async def events() -> AsyncIterator[str]:
        try:
            async for event in service.stream(collection, body.question, **kwargs):
                kind = event.pop("type")
                yield f"event: {kind}\ndata: {json.dumps(event, default=str)}\n\n"
        except Exception as exc:
            logger.exception("agent run failed")
            yield f"event: error\ndata: {json.dumps({'message': _error_message(exc)})}\n\n"

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
