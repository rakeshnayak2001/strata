"""Shared FastAPI dependencies: access control and app-level services."""

from __future__ import annotations

import uuid

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from strata.api.auth import Principal, get_principal, require_writer
from strata.db.models import Collection
from strata.db.session import get_session
from strata.ingestion.events import JobEventHub
from strata.ingestion.worker import IngestionWorker


async def readable_collection(
    collection_id: uuid.UUID,
    principal: Principal = Depends(get_principal),
    session: AsyncSession = Depends(get_session),
) -> Collection:
    """A collection the caller owns, or a public one. Anything else is a 404,
    not a 403, so collection ids can't be probed."""
    collection = await session.get(Collection, collection_id)
    if collection is None or not (collection.is_public or collection.user_id == principal.user_id):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "collection not found")
    return collection


async def owned_collection(
    collection_id: uuid.UUID,
    principal: Principal = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
) -> Collection:
    collection = await readable_collection(collection_id, principal, session)
    if collection.is_public or collection.user_id != principal.user_id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "this collection is read-only")
    return collection


def get_worker(request: Request) -> IngestionWorker | None:
    return getattr(request.app.state, "worker", None)


def get_event_hub(request: Request) -> JobEventHub:
    hub: JobEventHub = request.app.state.event_hub
    return hub
