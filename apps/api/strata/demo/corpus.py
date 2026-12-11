"""Load a directory of Markdown files into a collection, synchronously.

Used by the demo seeder (`python -m strata.demo seed`) and the benchmark,
which needs one copy of the corpus per chunking strategy. Files go through
the same job queue and pipeline as uploads, so what gets measured is exactly
what users get; a private worker drains the queue instead of waiting for the
API's background one.
"""

from __future__ import annotations

import asyncio
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.db.models import Chunk, Collection, Document, Job
from strata.ingestion import jobs
from strata.ingestion.chunkers import ChunkConfig
from strata.ingestion.worker import IngestionWorker
from strata.providers.base import EmbeddingProvider

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class IngestStats:
    documents: int
    chunks: int
    queued: int
    failed: int


def _title(path: Path) -> str:
    """'03-part-iii-fundamental-rights.md' -> the file's first `#` heading, if any."""
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return path.stem


async def ensure_collection(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    name: str,
    chunking: ChunkConfig,
    embedding_model: str,
    description: str | None = None,
    is_public: bool = False,
    recreate: bool = False,
) -> Collection:
    """Get the user's collection called `name`, creating it if needed. An
    existing one indexed with another embedding model or chunking config is
    unusable for this run, so it is replaced."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    params = chunking.model_dump(exclude={"strategy"})
    existing = await session.scalar(
        select(Collection).where(Collection.user_id == user_id, Collection.slug == slug)
    )
    if existing is not None:
        stale = (
            existing.embedding_model != embedding_model
            or existing.chunk_strategy != chunking.strategy
            or existing.chunk_params != params
        )
        if not (stale or recreate):
            existing.is_public = is_public
            existing.description = description or existing.description
            await session.commit()
            return existing
        logger.info("replacing collection %r (stale config or --recreate)", name)
        await session.delete(existing)
        await session.commit()

    collection = Collection(
        user_id=user_id,
        name=name,
        slug=slug,
        description=description,
        chunk_strategy=chunking.strategy,
        chunk_params=params,
        embedding_model=embedding_model,
        is_public=is_public,
    )
    session.add(collection)
    await session.commit()
    return collection


async def ingest_markdown_dir(
    sessionmaker: async_sessionmaker[AsyncSession],
    collection: Collection,
    directory: Path,
    embedder: EmbeddingProvider,
    *,
    tags: list[str] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> IngestStats:
    """Queue every `*.md` file not already indexed, then run the jobs to completion."""
    files = sorted(await asyncio.to_thread(lambda: list(directory.glob("*.md"))))
    if not files:
        raise FileNotFoundError(f"no .md files in {directory}")

    queued = 0
    async with sessionmaker() as session:
        indexed = set(
            await session.scalars(
                select(Document.source_uri).where(
                    Document.collection_id == collection.id, Document.status == "indexed"
                )
            )
        )
        for path in files:
            if path.name in indexed:
                continue
            data = await asyncio.to_thread(path.read_bytes)
            document = Document(
                collection_id=collection.id,
                user_id=collection.user_id,
                title=await asyncio.to_thread(_title, path),
                source_type="md",
                source_uri=path.name,
                status="queued",
                tags=tags or [],
                metadata_={"filename": path.name, "bytes": len(data)},
            )
            session.add(document)
            await session.flush()
            await jobs.enqueue(
                session,
                user_id=collection.user_id,
                kind="ingest_file",
                payload={"filename": path.name, "title": document.title},
                document_id=document.id,
                blob=data,
            )
            queued += 1
        await session.commit()

    worker = IngestionWorker(sessionmaker, embedder, concurrency=1, max_attempts=3)
    done = 0
    while await worker.run_once():
        done += 1
        if on_progress:
            on_progress(f"{done}/{queued} documents processed")

    async with sessionmaker() as session:
        documents = await session.scalar(
            select(func.count())
            .select_from(Document)
            .where(Document.collection_id == collection.id, Document.status == "indexed")
        )
        chunks = await session.scalar(
            select(func.count()).select_from(Chunk).where(Chunk.collection_id == collection.id)
        )
        failed = await session.scalar(
            select(func.count())
            .select_from(Job)
            .join(Document, Document.id == Job.document_id)
            .where(Document.collection_id == collection.id, Job.status == "failed")
        )
    return IngestStats(int(documents or 0), int(chunks or 0), queued, int(failed or 0))
