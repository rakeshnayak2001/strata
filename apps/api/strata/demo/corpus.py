"""Load a directory of Markdown files into a collection, synchronously.

Used by the demo seeder (`python -m strata.demo seed`) and the benchmark,
which needs one copy of the corpus per chunking strategy. Files go through
the same job queue and pipeline as uploads, so what gets measured is exactly
what users get; a private worker drains the queue instead of waiting for the
API's background one.
"""

from __future__ import annotations

import asyncio
import hashlib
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
        if existing.is_public != is_public:
            raise ValueError(f"Refusing to change visibility of existing collection {name!r}")
        stale = (
            existing.embedding_model != embedding_model
            or existing.chunk_strategy != chunking.strategy
            or existing.chunk_params != params
        )
        # Rebuilding takes a working demo offline, so it has to be asked for. A demo
        # whose documents all failed has nothing to protect.
        usable = await session.scalar(
            select(Document.id)
            .where(Document.collection_id == existing.id, Document.status != "failed")
            .limit(1)
        )
        if is_public and stale and usable and not recreate:
            raise ValueError("Demo model changed. Use --recreate to explicitly rebuild it.")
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

    pending: set[uuid.UUID] = set()
    queued = 0
    async with sessionmaker() as session:
        await session.execute(
            select(Collection.id).where(Collection.id == collection.id).with_for_update()
        )
        existing = {
            d.source_uri: d
            for d in await session.scalars(
                select(Document).where(Document.collection_id == collection.id)
            )
        }
        for path in files:
            data = await asyncio.to_thread(path.read_bytes)
            digest = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
            previous = existing.get(path.name)
            if previous is not None:
                if previous.status == "indexed":
                    if previous.metadata_.get("source_sha256", digest) != digest:
                        raise ValueError(
                            f"{path.name} changed. Rebuild the collection before continuing."
                        )
                    continue
                if previous.status != "failed":
                    running = await session.scalar(
                        select(Job.id).where(
                            Job.document_id == previous.id, Job.status.in_(["queued", "running"])
                        )
                    )
                    if running is None:
                        raise RuntimeError(f"No active ingestion for {path.name}")
                    pending.add(running)
                    continue
                await session.delete(previous)
                await session.flush()
            document = Document(
                collection_id=collection.id,
                user_id=collection.user_id,
                title=await asyncio.to_thread(_title, path),
                source_type="md",
                source_uri=path.name,
                status="queued",
                tags=tags or [],
                metadata_={"source_sha256": digest, "filename": path.name, "bytes": len(data)},
            )
            session.add(document)
            await session.flush()
            job = await jobs.enqueue(
                session,
                user_id=collection.user_id,
                kind="ingest_file",
                payload={"filename": path.name, "title": document.title},
                document_id=document.id,
                blob=data,
            )
            pending.add(job.id)
            queued += 1
        await session.commit()

    worker = IngestionWorker(sessionmaker, embedder, concurrency=1, max_attempts=3)
    total = len(pending)
    while pending:
        ran = await worker.run_once(job_ids=pending)
        async with sessionmaker() as session:
            pending = set(
                await session.scalars(
                    select(Job.id).where(Job.id.in_(pending), Job.status.in_(["queued", "running"]))
                )
            )
        if on_progress and ran:
            on_progress(f"{total - len(pending)}/{total} documents processed")
        if pending and not ran:
            # Another worker owns these rows, or the retry deadline is in the future.
            await asyncio.sleep(1)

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
        reason = await session.scalar(
            select(Job.error)
            .join(Document, Document.id == Job.document_id)
            .where(Document.collection_id == collection.id, Job.status == "failed")
            .limit(1)
        )
    if failed or documents != len(files) or not chunks:
        raise RuntimeError(
            f"Incomplete corpus: {documents} indexed of {len(files)}, {failed} failed"
            + (f". First error: {reason}" if reason else "")
        )
    return IngestStats(int(documents or 0), int(chunks or 0), queued, int(failed or 0))
