"""Job status, as JSON or as a Server-Sent Events stream.

SSE rather than WebSockets: the stream is one-way (server → browser), works
through every proxy and CDN as plain HTTP, and the browser's EventSource
reconnects on its own.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from strata.api.auth import Principal, get_principal
from strata.api.deps import get_event_hub
from strata.api.schemas import JobOut
from strata.db.models import Job
from strata.db.session import get_sessionmaker
from strata.ingestion.events import JobEventHub
from strata.ingestion.jobs import TERMINAL_STATUSES, job_event

router = APIRouter(prefix="/jobs", tags=["jobs"])

HEARTBEAT_S = 15.0


async def _load_job(session: AsyncSession, job_id: uuid.UUID, principal: Principal) -> Job:
    job = await session.get(Job, job_id)
    if job is None or job.user_id != principal.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "job not found")
    return job


@router.get("/{job_id}", response_model=JobOut)
async def get_job(job_id: uuid.UUID, principal: Principal = Depends(get_principal)) -> Any:
    async with get_sessionmaker()() as session:
        return job_event(await _load_job(session, job_id, principal))


def sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


@router.get("/{job_id}/events")
async def job_events(
    job_id: uuid.UUID,
    request: Request,
    principal: Principal = Depends(get_principal),
    hub: JobEventHub = Depends(get_event_hub),
) -> StreamingResponse:
    # Authorise before streaming; the session is closed before the long-lived stream starts.
    async with get_sessionmaker()() as session:
        await _load_job(session, job_id, principal)

    async def stream() -> AsyncIterator[str]:
        # Subscribe *before* reading the current state, so no event can fall
        # in the gap between the two.
        async with hub.subscribe(str(job_id)) as queue:
            async with get_sessionmaker()() as session:
                current = job_event(await _load_job(session, job_id, principal))
            yield sse("job", current)
            if current["status"] in TERMINAL_STATUSES:
                return
            while not await request.is_disconnected():
                try:
                    event = await asyncio.wait_for(queue.get(), HEARTBEAT_S)
                except TimeoutError:
                    yield ": keep-alive\n\n"  # comment line; stops proxies timing out
                    continue
                yield sse("job", event)
                if event["status"] in TERMINAL_STATUSES:
                    return

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
