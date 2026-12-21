"""The ingestion pipeline: one job in, one indexed document out.

    queued → parsing → chunking → embedding → indexed
                    ↘ duplicate (same text already in this collection)

Each stage commits its progress (so the UI sees it over SSE). The final write
(delete any old chunks, insert new ones, mark the document indexed) happens in
one transaction, so a retried or crashed job never leaves half a document
searchable.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import TypeAdapter
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from strata.cache.semantic import invalidate_collection
from strata.db.models import Chunk as ChunkRow
from strata.db.models import Collection, Document, Job
from strata.ingestion import jobs
from strata.ingestion.chunkers import ChunkConfig, build_chunker
from strata.ingestion.fetch import fetch_url
from strata.ingestion.parsers import ParseError, parse_file, parse_html, parse_pdf, parse_text
from strata.ingestion.types import ParsedDocument
from strata.providers.base import EmbeddingProvider

logger = logging.getLogger(__name__)

chunk_config_adapter: TypeAdapter[ChunkConfig] = TypeAdapter(ChunkConfig)

# Embed in slices this big so progress updates arrive while a big document embeds.
_PROGRESS_SLICE = 128

Commit = Callable[[], Awaitable[None]]


class IngestionError(Exception):
    """A permanent failure: retrying the job will not help."""


async def parse_job_input(job: Job, blob: bytes | None, *, url_timeout_s: float) -> ParsedDocument:
    if job.kind == "ingest_file":
        if blob is None:
            raise IngestionError("upload data is missing")
        return parse_file(blob, job.payload["filename"])
    if job.kind == "ingest_url":
        page = await fetch_url(job.payload["url"], timeout_s=url_timeout_s)
        if page.content_type == "application/pdf":
            doc = parse_pdf(page.body, page.url.rsplit("/", 1)[-1] or page.url)
            doc.source_type = "url"
        elif page.content_type == "text/plain":
            doc = parse_text(page.body.decode("utf-8", "replace"), page.url)
            doc.source_type = "url"
        else:
            doc = parse_html(page.body.decode("utf-8", "replace"), page.url)
        doc.metadata["url"] = page.url
        return doc
    raise IngestionError(f"unknown job kind {job.kind!r}")


async def run_ingestion(
    session: AsyncSession,
    job: Job,
    embedder: EmbeddingProvider,
    *,
    commit: Commit,
    url_timeout_s: float = 15.0,
) -> dict[str, Any]:
    """Run one claimed job to completion. Raises on failure; the worker
    decides whether to retry."""
    document = await session.get(Document, job.document_id) if job.document_id else None
    if document is None:
        raise IngestionError("document row is missing")
    collection = await session.get(Collection, document.collection_id)
    if collection is None:
        raise IngestionError("collection is missing")
    if collection.embedding_model != embedder.model:
        raise IngestionError(
            f"collection was indexed with {collection.embedding_model}, "
            f"but the configured embedder is {embedder.model}"
        )

    # 1. Parse
    await jobs.set_stage(session, job, "parsing", 0.05)
    document.status = "parsing"
    await commit()
    blob = await session.scalar(select(Job.input_blob).where(Job.id == job.id))
    parsed = await parse_job_input(job, blob, url_timeout_s=url_timeout_s)

    # 2. Deduplicate on the normalised text
    content_hash = parsed.content_hash
    existing = await session.scalar(
        select(Document.id).where(
            Document.collection_id == collection.id,
            Document.content_hash == content_hash,
            Document.id != document.id,
        )
    )
    if existing is not None:
        # Detach the job before deleting the placeholder row (the FK cascades).
        job.document_id = None
        await session.flush()
        await session.delete(document)
        result: dict[str, Any] = {"duplicate_of": str(existing)}
        await jobs.finish(session, job, "duplicate", result)
        await commit()
        return result

    document.content_hash = content_hash
    document.title = job.payload.get("title") or parsed.title
    document.metadata_ = {**document.metadata_, **parsed.metadata}
    if document.source_type == "url":
        document.source_uri = parsed.metadata.get("url", document.source_uri)

    # 3. Chunk
    await jobs.set_stage(session, job, "chunking", 0.15)
    document.status = "chunking"
    await commit()
    config = chunk_config_adapter.validate_python(
        {"strategy": collection.chunk_strategy, **collection.chunk_params}
    )
    chunks = await build_chunker(config, embedder).chunk(parsed)
    if not chunks:
        raise IngestionError("document produced no chunks")

    # 4. Embed
    await jobs.set_stage(session, job, "embedding", 0.25)
    document.status = "embedding"
    await commit()
    texts = [c.embedding_text(document.title) for c in chunks]
    vectors: list[list[float]] = []
    for start in range(0, len(texts), _PROGRESS_SLICE):
        result_slice = await embedder.embed(texts[start : start + _PROGRESS_SLICE])
        vectors.extend(result_slice.vectors)
        await jobs.set_stage(session, job, "embedding", 0.25 + 0.7 * len(vectors) / len(texts))
        await commit()

    # 5. Index, atomically
    chunk_meta: dict[str, Any] = {
        "strategy": config.strategy,
        "params": config.model_dump(exclude={"strategy"}),
    }
    await session.execute(delete(ChunkRow).where(ChunkRow.document_id == document.id))
    session.add_all(
        ChunkRow(
            id=uuid.uuid4(),
            collection_id=collection.id,
            document_id=document.id,
            user_id=document.user_id,
            ordinal=chunk.ordinal,
            content=chunk.text,
            token_count=chunk.token_count,
            embedding=vector,
            metadata_={
                **chunk_meta,
                "heading_path": list(chunk.heading_path),
                "page_start": chunk.page_start,
                "page_end": chunk.page_end,
            },
        )
        for chunk, vector in zip(chunks, vectors, strict=True)
    )
    document.status = "indexed"
    # The collection's content changed, so cached answers may be stale.
    await invalidate_collection(session, collection.id)
    document.error = None
    document.chunk_count = len(chunks)
    indexed: dict[str, Any] = {"chunks": len(chunks), "tokens": sum(c.token_count for c in chunks)}
    await jobs.finish(session, job, "indexed", indexed)
    await commit()
    logger.info("indexed document %s: %d chunks", document.id, len(chunks))
    return indexed


__all__ = ["IngestionError", "ParseError", "run_ingestion"]
