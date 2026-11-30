"""Queue documents for ingestion. Shared by the REST routes and the MCP tools."""

from __future__ import annotations

from datetime import date
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from strata.db.models import Collection, Document, Job
from strata.ingestion import jobs


async def enqueue_document(
    session: AsyncSession,
    collection: Collection,
    document: Document,
    *,
    kind: str,
    payload: dict[str, Any],
    blob: bytes | None = None,
) -> Job:
    """Insert the document row and its job in one transaction (caller commits)."""
    session.add(document)
    await session.flush()
    return await jobs.enqueue(
        session,
        user_id=collection.user_id,
        kind=kind,
        payload=payload,
        document_id=document.id,
        blob=blob,
    )


def url_document(
    collection: Collection,
    url: str,
    *,
    title: str | None = None,
    tags: list[str] | None = None,
    doc_date: date | None = None,
) -> Document:
    return Document(
        collection_id=collection.id,
        user_id=collection.user_id,
        title=title or url,
        source_type="url",
        source_uri=url,
        status="queued",
        tags=tags or [],
        doc_date=doc_date,
        metadata_={},
    )
