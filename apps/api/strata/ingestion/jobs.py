"""A small job queue on Postgres.

- `enqueue` inserts a row.
- Workers `claim` one with `FOR UPDATE SKIP LOCKED`: concurrent workers (even
  across API instances) never get the same job and never block each other.
- Jobs whose worker died (a `running` row whose lock is older than
  STALE_AFTER) become claimable again.
- Every state change also sends `pg_notify('strata_jobs', ...)` in the same
  transaction, so listeners only hear about committed state.
"""

from __future__ import annotations

import json
import uuid
from datetime import timedelta
from typing import Any, Literal

from sqlalchemy import func, or_, select, text, true, update
from sqlalchemy.ext.asyncio import AsyncSession

from strata.db.models import Job

CHANNEL = "strata_jobs"
STALE_AFTER = timedelta(minutes=10)

Stage = Literal["queued", "parsing", "chunking", "embedding", "indexed", "duplicate", "failed"]
TERMINAL_STATUSES = frozenset({"done", "failed"})


def job_event(job: Job) -> dict[str, Any]:
    """The payload sent over NOTIFY and SSE (and returned by GET /jobs/{id})."""
    return {
        "job_id": str(job.id),
        "document_id": str(job.document_id) if job.document_id else None,
        "status": job.status,
        "stage": job.stage,
        "progress": round(job.progress, 3),
        "error": job.error,
        "result": job.result,
    }


async def notify(session: AsyncSession, job: Job) -> None:
    payload = json.dumps(job_event(job))
    await session.execute(text("SELECT pg_notify(:channel, :payload)"), {
        "channel": CHANNEL, "payload": payload,
    })  # fmt: skip


async def enqueue(
    session: AsyncSession,
    *,
    user_id: uuid.UUID,
    kind: str,
    payload: dict[str, Any],
    document_id: uuid.UUID | None = None,
    blob: bytes | None = None,
) -> Job:
    job = Job(
        user_id=user_id,
        kind=kind,
        payload=payload,
        document_id=document_id,
        input_blob=blob,
        status="queued",
        stage="queued",
        progress=0.0,
        attempts=0,
        result={},
    )
    session.add(job)
    await session.flush()
    await notify(session, job)
    return job


async def claim(session: AsyncSession, *, job_ids: set[uuid.UUID] | None = None) -> Job | None:
    """Atomically take the oldest runnable job. Caller commits."""
    now = func.now()
    candidate = (
        select(Job.id)
        .where(Job.id.in_(job_ids) if job_ids is not None else true())
        .where(
            or_(
                (Job.status == "queued") & (Job.run_after <= now),
                (Job.status == "running") & (Job.locked_at < now - STALE_AFTER),
            )
        )
        .order_by(Job.created_at)
        .limit(1)
        .with_for_update(skip_locked=True)
        .scalar_subquery()
    )
    result = await session.execute(
        update(Job)
        .where(Job.id == candidate)
        .values(status="running", locked_at=now, attempts=Job.attempts + 1)
        .returning(Job)
        .execution_options(synchronize_session=False)
    )
    return result.scalar_one_or_none()


async def set_stage(
    session: AsyncSession, job: Job, stage: Stage, progress: float | None = None
) -> None:
    job.stage = stage
    if progress is not None:
        job.progress = progress
    job.locked_at = func.now()  # heartbeat: a progressing job is not stale
    await session.flush()
    await notify(session, job)


async def finish(session: AsyncSession, job: Job, stage: Stage, result: dict[str, Any]) -> None:
    job.status = "done"
    job.stage = stage
    job.progress = 1.0
    job.result = result
    job.input_blob = None
    job.locked_at = None
    await session.flush()
    await notify(session, job)


async def fail(
    session: AsyncSession, job: Job, error: str, *, retry_in: timedelta | None = None
) -> None:
    """Mark failed, or put back in the queue to retry after `retry_in`."""
    job.error = error[:2000]
    job.locked_at = None
    if retry_in is not None:
        job.status = "queued"
        job.stage = "queued"
        job.run_after = func.now() + retry_in
    else:
        job.status = "failed"
        job.stage = "failed"
        job.input_blob = None
    await session.flush()
    await notify(session, job)
