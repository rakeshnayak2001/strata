"""Eval runs and the latest benchmark, read-only and public: they describe
the system, not anyone's data."""

from __future__ import annotations

import asyncio
import json
import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from strata.config import get_settings
from strata.db.models import EvalCase, EvalRun
from strata.db.session import get_session
from strata.evals.dataset import REPORTS_DIR

router = APIRouter(prefix="/evals", tags=["evals"])


class EvalRunOut(BaseModel):
    id: uuid.UUID
    config_name: str
    config: dict[str, Any]
    dataset: str
    git_sha: str | None
    status: str
    n_cases: int
    metrics: dict[str, Any]
    started_at: datetime
    finished_at: datetime | None


class EvalCaseOut(BaseModel):
    case_id: str
    question: str
    expected_answer: str | None
    expected_sources: list[Any]
    answer: str | None
    retrieved: list[Any]
    metrics: dict[str, Any]
    passed: bool | None
    latency_ms: float | None
    cost_usd: float


class EvalRunDetail(EvalRunOut):
    cases: list[EvalCaseOut]


def _run_out(run: EvalRun) -> dict[str, Any]:
    return {f: getattr(run, f) for f in EvalRunOut.model_fields}


@router.get("/runs", response_model=list[EvalRunOut])
async def list_runs(
    dataset: str | None = None,
    config_name: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    session: AsyncSession = Depends(get_session),
) -> list[EvalRunOut]:
    query = select(EvalRun).order_by(EvalRun.started_at.desc()).limit(limit)
    if get_settings().env == "prod":
        query = query.where(EvalRun.dataset == "constitution")
    if dataset:
        query = query.where(EvalRun.dataset == dataset)
    if config_name:
        query = query.where(EvalRun.config_name == config_name)
    return [EvalRunOut(**_run_out(r)) for r in await session.scalars(query)]


@router.get("/runs/{run_id}", response_model=EvalRunDetail)
async def get_run(run_id: uuid.UUID, session: AsyncSession = Depends(get_session)) -> EvalRunDetail:
    run = await session.get(EvalRun, run_id)
    if run is None or (get_settings().env == "prod" and run.dataset != "constitution"):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "eval run not found")
    cases = await session.scalars(
        select(EvalCase).where(EvalCase.run_id == run_id).order_by(EvalCase.id)
    )
    return EvalRunDetail(
        **_run_out(run),
        cases=[
            EvalCaseOut(
                case_id=c.case_id,
                question=c.question,
                expected_answer=c.expected_answer,
                expected_sources=c.expected_sources,
                answer=c.answer,
                retrieved=c.retrieved_ids,
                metrics=c.metrics,
                passed=c.passed,
                latency_ms=c.latency_ms,
                cost_usd=c.cost_usd,
            )
            for c in cases
        ],
    )


@router.get("/benchmark")
async def benchmark() -> dict[str, Any]:
    """The committed `evals/reports/benchmark.json` (the README's numbers)."""
    path = REPORTS_DIR / "benchmark.json"
    try:
        raw = await asyncio.to_thread(path.read_text, encoding="utf-8")
    except FileNotFoundError as exc:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND, "no benchmark yet: run `python -m strata.evals benchmark`"
        ) from exc
    data: dict[str, Any] = json.loads(raw)
    if get_settings().env == "prod" and data.get("dataset") != "constitution":
        raise HTTPException(404, "no public benchmark yet")
    return data
