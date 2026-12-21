"""Background worker that runs ingestion jobs inside the API process.

It is a few asyncio tasks, each looping: claim a job, run it, repeat. When the
queue is empty a task sleeps until `wake()` is called (the API calls it right
after enqueueing) or a short poll interval passes (which also picks up jobs
enqueued by other instances, and stale jobs). Running it in-process keeps
deployment to one container; set WORKER_ENABLED=false on API replicas and run
`python -m strata.ingestion.worker` separately to scale it out.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import uuid
from datetime import timedelta

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.db.models import Document, Job
from strata.ingestion import jobs
from strata.ingestion.parsers import ParseError
from strata.ingestion.pipeline import IngestionError, run_ingestion
from strata.providers.base import EmbeddingProvider
from strata.providers.types import ProviderError

logger = logging.getLogger(__name__)

POLL_INTERVAL_S = 2.0


def retry_delay(attempt: int) -> timedelta:
    """Exponential backoff between attempts: 10s, 40s, 160s, ..."""
    return timedelta(seconds=10 * 4 ** (attempt - 1))


class IngestionWorker:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        embedder: EmbeddingProvider,
        *,
        concurrency: int = 2,
        max_attempts: int = 3,
        url_timeout_s: float = 15.0,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.embedder = embedder
        self.concurrency = concurrency
        self.max_attempts = max_attempts
        self.url_timeout_s = url_timeout_s
        self._wake = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []

    def wake(self) -> None:
        self._wake.set()

    def start(self) -> None:
        self._tasks = [
            asyncio.create_task(self._loop(), name=f"ingestion-worker-{i}")
            for i in range(self.concurrency)
        ]

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
        self._tasks = []

    async def _loop(self) -> None:
        while True:
            try:
                ran = await self.run_once()
            except Exception:
                logger.exception("ingestion worker loop error")
                ran = False
            if not ran:
                self._wake.clear()
                with contextlib.suppress(TimeoutError):
                    await asyncio.wait_for(self._wake.wait(), POLL_INTERVAL_S)

    async def run_once(self, *, job_ids: set[uuid.UUID] | None = None) -> bool:
        """Claim and run one job. Returns False if the queue was empty."""
        async with self.sessionmaker() as session:
            job = await jobs.claim(session, job_ids=job_ids)
            await session.commit()
            if job is None:
                return False
            job_id = job.id  # rollback() expires `job`; keep the id at hand
            logger.info("running job %s (%s, attempt %d)", job_id, job.kind, job.attempts)
            try:
                await run_ingestion(
                    session,
                    job,
                    self.embedder,
                    commit=session.commit,
                    url_timeout_s=self.url_timeout_s,
                )
            except Exception as exc:
                await session.rollback()
                await self._handle_failure(session, job_id, exc)
            return True

    async def _handle_failure(
        self, session: AsyncSession, job_id: uuid.UUID, exc: Exception
    ) -> None:
        job = await session.get(Job, job_id)
        if job is None:  # pragma: no cover - deleted while running
            return
        # Rate limits, provider outages and network blips are worth retrying;
        # a corrupt file or a bad config is not.
        transient = (isinstance(exc, ProviderError) and exc.transient) or isinstance(
            exc, httpx.TransportError
        )
        message = str(exc) or type(exc).__name__
        if transient and job.attempts < self.max_attempts:
            logger.warning("job %s failed (%s); retrying", job.id, message)
            await jobs.fail(session, job, message, retry_in=retry_delay(job.attempts))
        else:
            if not isinstance(exc, IngestionError | ParseError | ProviderError):
                logger.exception("job %s crashed", job.id, exc_info=exc)
            await jobs.fail(session, job, message)
            if job.document_id is not None:
                document = await session.get(Document, job.document_id)
                if document is not None:
                    document.status = "failed"
                    document.error = message[:2000]
        await session.commit()


async def _main() -> None:  # pragma: no cover - standalone entry point
    from strata.config import get_settings
    from strata.db.session import get_sessionmaker
    from strata.providers.factory import get_embeddings

    settings = get_settings()
    logging.basicConfig(level=settings.log_level)
    worker = IngestionWorker(
        get_sessionmaker(),
        get_embeddings(),
        concurrency=settings.worker_concurrency,
        max_attempts=settings.job_max_attempts,
        url_timeout_s=settings.url_fetch_timeout_s,
    )
    worker.start()
    await asyncio.Event().wait()


if __name__ == "__main__":  # pragma: no cover
    asyncio.run(_main())
