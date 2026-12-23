"""Upload files or URLs into a collection, and list/delete documents.

Uploads return 202 straight away with a job id; the work happens in the
ingestion worker and progress streams from GET /jobs/{id}/events.
"""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from strata.api.auth import Principal, require_writer
from strata.api.deps import get_worker, owned_collection, readable_collection
from strata.api.ratelimit import rate_limit
from strata.api.schemas import DocumentOut, IngestAccepted, UrlIngest, clean_tags
from strata.cache.semantic import invalidate_collection
from strata.config import Settings, get_settings
from strata.db.models import Collection, Document
from strata.db.session import get_session
from strata.ingestion.parsers import ParseError, detect_source_type
from strata.ingestion.service import enqueue_document, url_document
from strata.ingestion.worker import IngestionWorker

router = APIRouter(tags=["documents"])


async def _accept(
    session: AsyncSession,
    worker: IngestionWorker | None,
    *,
    collection: Collection,
    document: Document,
    kind: str,
    payload: dict[str, object],
    blob: bytes | None = None,
) -> IngestAccepted:
    job = await enqueue_document(
        session, collection, document, kind=kind, payload=payload, blob=blob
    )
    await session.commit()
    if worker is not None:
        worker.wake()
    return IngestAccepted(
        job_id=job.id, document_id=document.id, events_url=f"/jobs/{job.id}/events"
    )


@router.post(
    "/collections/{collection_id}/documents",
    response_model=IngestAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit("ingest"))],
)
async def upload_document(
    file: UploadFile = File(...),
    title: str | None = Form(None),
    tags: str = Form("", description="Comma-separated"),
    doc_date: date | None = Form(None),
    collection: Collection = Depends(owned_collection),
    session: AsyncSession = Depends(get_session),
    settings: Settings = Depends(get_settings),
    worker: IngestionWorker | None = Depends(get_worker),
) -> IngestAccepted:
    filename = file.filename or "upload"
    try:
        source_type = detect_source_type(filename)
    except ParseError as exc:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, str(exc)) from exc

    limit = settings.max_upload_mb * 1024 * 1024
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, f"files are limited to {settings.max_upload_mb} MB"
        )
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "the file is empty")

    document = Document(
        collection_id=collection.id,
        user_id=collection.user_id,
        title=title or filename,
        source_type=source_type,
        source_uri=filename,
        status="queued",
        tags=clean_tags([tags]),
        doc_date=doc_date,
        metadata_={"filename": filename, "bytes": len(data)},
    )
    return await _accept(
        session,
        worker,
        collection=collection,
        document=document,
        kind="ingest_file",
        payload={"filename": filename, "title": title},
        blob=data,
    )


@router.post(
    "/collections/{collection_id}/documents/url",
    response_model=IngestAccepted,
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(rate_limit("ingest"))],
)
async def ingest_url(
    body: UrlIngest,
    collection: Collection = Depends(owned_collection),
    session: AsyncSession = Depends(get_session),
    worker: IngestionWorker | None = Depends(get_worker),
) -> IngestAccepted:
    url = str(body.url)
    document = url_document(
        collection, url, title=body.title, tags=body.tags, doc_date=body.doc_date
    )
    return await _accept(
        session,
        worker,
        collection=collection,
        document=document,
        kind="ingest_url",
        payload={"url": url, "title": body.title},
    )


@router.get("/collections/{collection_id}/documents", response_model=list[DocumentOut])
async def list_documents(
    collection: Collection = Depends(readable_collection),
    session: AsyncSession = Depends(get_session),
) -> list[Document]:
    rows = await session.scalars(
        select(Document)
        .where(Document.collection_id == collection.id)
        # Newest first; files uploaded together keep their filename order.
        .order_by(Document.created_at.desc(), Document.source_uri)
    )
    return list(rows)


@router.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: uuid.UUID,
    principal: Principal = Depends(require_writer),
    session: AsyncSession = Depends(get_session),
) -> Response:
    document = await session.get(Document, document_id)
    if document is None or document.user_id != principal.user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "document not found")
    collection = await session.get(Collection, document.collection_id)
    if collection is None or collection.is_public:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "this collection is read-only")
    await session.delete(document)  # chunks and jobs cascade
    await invalidate_collection(session, document.collection_id)  # answers may cite it
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
