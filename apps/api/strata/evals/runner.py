"""Run a golden set against one configuration and record the results.

Two kinds of configuration:

- **retrieval**: `Retriever.search` per question; scores the ranking.
  Needs only an embedder (and a reranker for the `*_rerank` modes), so it runs
  with the free local models and gives stable, cheap numbers.
- **agent**: the full agent (`AgentService`, the same code path as the API
  and the MCP `ask` tool), scoring the context it used, then an LLM judge
  grades the answer. Needs a real LLM; with the offline fake LLM the
  generation metrics are skipped, because they would be meaningless.

Each run is stored in `eval_runs` / `eval_cases` and summarised in
`evals/reports/<dataset>-<config>.md`.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.agent.service import AgentService
from strata.db.models import Collection, EvalCase, EvalRun
from strata.evals.dataset import REPO_ROOT, REPORTS_DIR, GoldenCase, GoldenSet
from strata.evals.judge import Judge
from strata.evals.metrics import SourceMatcher, mean, percentile, score_ranking
from strata.providers.usage import usage_scope
from strata.retrieval.retriever import Retriever
from strata.retrieval.types import RetrievalMode, RetrievedChunk

logger = logging.getLogger(__name__)

# Owner of the eval collections, so they never mix with real users' data.
EVAL_USER_ID = uuid.UUID("00000000-0000-0000-0000-0000000e7a15")

ConfigKind = Literal["retrieval", "agent"]


@dataclass(frozen=True, slots=True)
class EvalConfig:
    name: str
    kind: ConfigKind
    mode: RetrievalMode = "hybrid_rerank"
    top_k: int = 5

    def describe(self) -> dict[str, Any]:
        return asdict(self)


CONFIGS: dict[str, EvalConfig] = {
    "vector": EvalConfig("vector", "retrieval", "vector"),
    "bm25": EvalConfig("bm25", "retrieval", "bm25"),
    "hybrid": EvalConfig("hybrid", "retrieval", "hybrid"),
    "vector_rerank": EvalConfig("vector_rerank", "retrieval", "vector_rerank"),
    "hybrid_rerank": EvalConfig("hybrid_rerank", "retrieval", "hybrid_rerank"),
    "agent": EvalConfig("agent", "agent", "hybrid_rerank"),
}


@dataclass(slots=True)
class CaseResult:
    case: GoldenCase
    retrieved: list[dict[str, Any]]
    metrics: dict[str, float | None]
    latency_ms: float
    cost_usd: float = 0.0
    answer: str | None = None
    status: str | None = None
    passed: bool | None = None
    notes: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class RunResult:
    config: EvalConfig
    dataset: str
    collection: dict[str, Any]
    models: dict[str, str]
    git_sha: str | None
    started_at: datetime
    cases: list[CaseResult]
    metrics: dict[str, Any] = field(default_factory=dict)
    run_id: uuid.UUID | None = None


def git_sha() -> str | None:
    if sha := os.environ.get("GITHUB_SHA"):
        return sha
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, check=True
        )
        # Code changes not yet committed make the sha a lie; say so.
        status = subprocess.run(
            ["git", "status", "--porcelain", "--", "apps/api/strata"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
    except (OSError, subprocess.CalledProcessError):
        return None
    sha = out.stdout.strip()
    # Shortened so the marked version still fits the 40-character column.
    return f"{sha[:12]}-dirty" if sha and status.stdout.strip() else sha or None


def short_sha(sha: str | None) -> str:
    """For reports. Keeps the "-dirty" mark, which plain slicing would hide."""
    return "unknown" if not sha else sha if sha.endswith("-dirty") else sha[:10]


def _retrieved_view(chunks: list[RetrievedChunk], matches: list[set[str]]) -> list[dict[str, Any]]:
    return [
        {
            "rank": i,
            "chunk_id": str(c.chunk_id),
            "document": c.document_title,
            "heading": c.heading_path[-1] if c.heading_path else None,
            "matched": sorted(m),
            "score": round(c.score, 4),
        }
        for i, (c, m) in enumerate(zip(chunks, matches, strict=True), start=1)
    ]


class EvalRunner:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        retriever: Retriever,
        matcher: SourceMatcher,
        *,
        agent: AgentService | None = None,
        judge: Judge | None = None,
    ) -> None:
        self.sessionmaker = sessionmaker
        self.retriever = retriever
        self.matcher = matcher
        self.agent = agent
        self.judge = judge

    def _match(self, chunks: list[RetrievedChunk], case: GoldenCase) -> list[set[str]]:
        return [
            self.matcher.matched_sources(c.heading_path, c.content, case.expected_sources)
            for c in chunks
        ]

    async def _retrieval_case(
        self, config: EvalConfig, collection: Collection, case: GoldenCase
    ) -> CaseResult:
        started = time.perf_counter()
        with usage_scope() as ledger:
            result = await self.retriever.search(
                collection, case.question, top_k=config.top_k, mode=config.mode
            )
        latency = (time.perf_counter() - started) * 1000
        matches = self._match(result.chunks, case)
        metrics: dict[str, float | None] = {}
        if case.answerable:
            metrics.update(score_ranking(matches, case.expected_sources, config.top_k).as_dict())
        return CaseResult(
            case=case,
            retrieved=_retrieved_view(result.chunks, matches),
            metrics=metrics,
            latency_ms=round(latency, 1),
            cost_usd=ledger.cost_usd,
            passed=bool(metrics.get("hit@k")) if case.answerable else None,
            notes={"timings_ms": result.timings_ms, "degraded": result.degraded},
        )

    async def _agent_case(
        self, config: EvalConfig, collection: Collection, case: GoldenCase
    ) -> CaseResult:
        assert self.agent is not None
        sink: dict[str, Any] = {}
        with usage_scope() as ledger:
            answer = await self.agent.ask(
                collection,
                case.question,
                user_id=EVAL_USER_ID,
                retrieval_mode=config.mode,
                persist=False,
                state_sink=sink,
            )
            context: list[RetrievedChunk] = sink.get("context", [])
            matches = self._match(context, case)
            metrics: dict[str, float | None] = {}
            notes: dict[str, Any] = {
                "route": answer.route,
                "sub_queries": answer.sub_queries,
                "attempts": answer.attempts,
                "agent_groundedness": answer.groundedness,
            }
            before_judge = ledger.cost_usd
            abstained = answer.status == "abstained"
            if case.answerable:
                metrics.update(
                    score_ranking(
                        matches[: config.top_k], case.expected_sources, config.top_k
                    ).as_dict()
                )
                metrics["false_abstention"] = float(abstained)
            else:
                metrics["correct_abstention"] = float(abstained)

            if self.judge is not None and case.answerable and not abstained:
                verdict = await self.judge.judge(
                    case.question, answer.answer, context, case.expected_answer
                )
                metrics["faithfulness"] = verdict.faithfulness
                metrics["answer_relevance"] = verdict.answer_relevance
                metrics["correctness"] = verdict.correctness
                notes["unsupported_claims"] = verdict.unsupported_claims
                notes["correctness_reason"] = verdict.correctness_reason
            elif self.judge is not None and case.answerable:
                metrics["correctness"] = 0.0  # abstained on an answerable question

            notes["judge_cost_usd"] = ledger.cost_usd - before_judge
        if case.answerable:
            correctness = metrics.get("correctness")
            faithfulness = metrics.get("faithfulness")
            passed = None
            if correctness is not None:
                passed = correctness >= 0.5 and (faithfulness is None or faithfulness >= 0.8)
        else:
            passed = abstained
        return CaseResult(
            case=case,
            retrieved=_retrieved_view(context, matches),
            metrics=metrics,
            latency_ms=answer.latency_ms,
            cost_usd=answer.cost_usd,
            answer=answer.answer,
            status=answer.status,
            passed=passed,
            notes=notes,
        )

    async def run(
        self,
        config: EvalConfig,
        golden: GoldenSet,
        collection: Collection,
        *,
        models: dict[str, str],
        on_case: Any = None,
    ) -> RunResult:
        if config.kind == "agent" and self.agent is None:
            raise ValueError("agent configs need an AgentService")
        started_at = datetime.now(UTC)
        results: list[CaseResult] = []
        for i, case in enumerate(golden.cases, start=1):
            if config.kind == "retrieval":
                result = await self._retrieval_case(config, collection, case)
            else:
                result = await self._agent_case(config, collection, case)
            results.append(result)
            if on_case:
                on_case(i, len(golden.cases), result)
        run = RunResult(
            config=config,
            dataset=golden.name,
            collection={
                "id": str(collection.id),
                "name": collection.name,
                "chunk_strategy": collection.chunk_strategy,
                "chunk_params": collection.chunk_params,
            },
            models=models,
            git_sha=git_sha(),
            started_at=started_at,
            cases=results,
        )
        run.metrics = aggregate(run)
        return run


# --- aggregation ---------------------------------------------------------------

RETRIEVAL_KEYS = ("hit@1", "hit@k", "recall@k", "mrr", "context_precision")
GENERATION_KEYS = ("faithfulness", "answer_relevance", "correctness")


def _round(value: float | None, digits: int = 4) -> float | None:
    return None if value is None else round(value, digits)


def aggregate(run: RunResult) -> dict[str, Any]:
    cases = run.cases
    answerable = [c for c in cases if c.case.answerable]
    out: dict[str, Any] = {
        "n_cases": len(cases),
        "n_answerable": len(answerable),
        "k": run.config.top_k,
    }
    for key in RETRIEVAL_KEYS:
        out[key] = _round(mean(c.metrics.get(key) for c in answerable))

    by_type: dict[str, dict[str, float | None]] = {}
    for case_type in sorted({c.case.type for c in answerable}):
        group = [c for c in answerable if c.case.type == case_type]
        by_type[case_type] = {
            "n": len(group),
            "hit@k": _round(mean(c.metrics.get("hit@k") for c in group)),
            "mrr": _round(mean(c.metrics.get("mrr") for c in group)),
        }
    out["by_type"] = by_type

    latencies = [c.latency_ms for c in cases]
    out["latency_p50_ms"] = _round(percentile(latencies, 50), 1)
    out["latency_p95_ms"] = _round(percentile(latencies, 95), 1)
    out["cost_usd_total"] = round(sum(c.cost_usd for c in cases), 6)
    out["cost_usd_per_query"] = round(out["cost_usd_total"] / len(cases), 6) if cases else 0.0

    if run.config.kind == "agent":
        for key in GENERATION_KEYS:
            out[key] = _round(mean(c.metrics.get(key) for c in answerable))
        unanswerable = [c for c in cases if not c.case.answerable]
        out["correct_abstention_rate"] = _round(
            mean(c.metrics.get("correct_abstention") for c in unanswerable)
        )
        out["false_abstention_rate"] = _round(
            mean(c.metrics.get("false_abstention") for c in answerable)
        )
        judged = [c.passed for c in cases if c.passed is not None]
        out["pass_rate"] = _round(sum(judged) / len(judged)) if judged else None
    return out


# --- persistence and reports ------------------------------------------------------


async def save_run(sessionmaker: async_sessionmaker[AsyncSession], run: RunResult) -> uuid.UUID:
    async with sessionmaker() as session:
        row = EvalRun(
            config_name=run.config.name,
            config={**run.config.describe(), "collection": run.collection, "models": run.models},
            dataset=run.dataset,
            git_sha=run.git_sha,
            status="done",
            n_cases=len(run.cases),
            metrics=run.metrics,
            started_at=run.started_at,
            finished_at=datetime.now(UTC),
        )
        session.add(row)
        await session.flush()
        for c in run.cases:
            session.add(
                EvalCase(
                    run_id=row.id,
                    case_id=c.case.id,
                    question=c.case.question,
                    expected_answer=c.case.expected_answer,
                    expected_sources=c.case.expected_sources,
                    answer=c.answer,
                    retrieved_ids=c.retrieved,
                    metrics={**c.metrics, "type": c.case.type, "status": c.status, **c.notes},
                    passed=c.passed,
                    latency_ms=c.latency_ms,
                    cost_usd=c.cost_usd,
                )
            )
        await session.commit()
        run.run_id = row.id
        return row.id


def _fmt(value: Any) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def write_report(run: RunResult, directory: Path = REPORTS_DIR) -> Path:
    """`<dataset>-<config>[-<chunking>].md` plus a `.json` with every case."""
    directory.mkdir(parents=True, exist_ok=True)
    stem = f"{run.dataset}-{run.config.name}-{run.collection['chunk_strategy']}"
    m = run.metrics
    lines = [
        f"# Eval report: `{run.config.name}` on `{run.dataset}`",
        "",
        f"- Run id: `{run.run_id}`  ·  commit `{short_sha(run.git_sha)}`  ·  "
        f"{run.started_at:%Y-%m-%d %H:%M} UTC",
        f"- Collection: {run.collection['name']} (chunking: `{run.collection['chunk_strategy']}`)",
        "- Models: " + ", ".join(f"{k} `{v}`" for k, v in run.models.items()),
        f"- Cases: {m['n_cases']} ({m['n_answerable']} answerable), k = {m['k']}",
        "",
        "| Metric | Value |",
        "| --- | --- |",
    ]
    keys = [*RETRIEVAL_KEYS, "latency_p50_ms", "latency_p95_ms", "cost_usd_per_query"]
    if run.config.kind == "agent":
        keys += [*GENERATION_KEYS, "correct_abstention_rate", "false_abstention_rate", "pass_rate"]
    lines += [f"| {k} | {_fmt(m.get(k))} |" for k in keys]
    lines += [
        "",
        "## By question type",
        "",
        "| Type | n | hit@k | MRR |",
        "| --- | --- | --- | --- |",
    ]
    lines += [
        f"| {t} | {v['n']} | {_fmt(v['hit@k'])} | {_fmt(v['mrr'])} |"
        for t, v in m["by_type"].items()
    ]
    failures = [c for c in run.cases if c.passed is False]
    lines += ["", f"## Failed cases ({len(failures)})", ""]
    for c in failures:
        top = ", ".join(r["heading"] or r["document"] for r in c.retrieved[:3]) or "(nothing)"
        expected = c.case.expected_sources or "abstain"
        status = f"; status `{c.status}`" if c.status else ""
        lines.append(
            f"- **{c.case.id}**: {c.case.question}  \n  expected {expected}; got {top}{status}"
        )
    path = directory / f"{stem}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (directory / f"{stem}.json").write_text(
        json.dumps(
            {
                "run_id": str(run.run_id) if run.run_id else None,
                "config": run.config.describe(),
                "dataset": run.dataset,
                "collection": run.collection,
                "models": run.models,
                "git_sha": run.git_sha,
                "started_at": run.started_at.isoformat(),
                "metrics": run.metrics,
                "cases": [
                    {
                        "id": c.case.id,
                        "type": c.case.type,
                        "question": c.case.question,
                        "expected_sources": c.case.expected_sources,
                        "metrics": c.metrics,
                        "passed": c.passed,
                        "latency_ms": c.latency_ms,
                        "status": c.status,
                        "answer": c.answer,
                        "retrieved": c.retrieved,
                    }
                    for c in run.cases
                ],
            },
            indent=2,
            default=str,
        )
        + "\n",
        encoding="utf-8",
    )
    return path
