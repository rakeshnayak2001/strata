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
from strata.api.schemas import DocumentOut, IngestAccepted, UrlIngest, clean_tags
from strata.config import Settings, get_settings
from strata.db.models import Collection, Document
from strata.db.session import get_session
from strata.ingestion import jobs
from strata.ingestion.parsers import ParseError, detect_source_type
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
    session.add(document)
    await session.flush()
    job = await jobs.enqueue(
        session,
        user_id=collection.user_id,
        kind=kind,
        payload=payload,
        document_id=document.id,
        blob=blob,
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
)
async def ingest_url(
    body: UrlIngest,
    collection: Collection = Depends(owned_collection),
    session: AsyncSession = Depends(get_session),
    worker: IngestionWorker | None = Depends(get_worker),
) -> IngestAccepted:
    url = str(body.url)
    document = Document(
        collection_id=collection.id,
        user_id=collection.user_id,
        title=body.title or url,
        source_type="url",
        source_uri=url,
        status="queued",
        tags=body.tags,
        doc_date=body.doc_date,
        metadata_={},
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
        .order_by(Document.created_at.desc())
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
    await session.delete(document)  # chunks and jobs cascade
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
