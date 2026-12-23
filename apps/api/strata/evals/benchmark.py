"""The benchmark behind the README's numbers.

For each chunking strategy, the golden set's corpus is ingested into its own
eval collection, then every retrieval mode is scored on the same questions:

    chunking ∈ {fixed, recursive, semantic}
      x  mode ∈ {vector, bm25, hybrid, vector_rerank, hybrid_rerank}

It also calibrates the semantic cache threshold on labelled question pairs
(see `cache_study`). Results go to `evals/reports/benchmark.md` and
`benchmark.json`; every number in them comes from this run.
"""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.demo.corpus import ensure_collection, ingest_markdown_dir
from strata.evals.dataset import DATASETS_DIR, REPORTS_DIR, GoldenSet
from strata.evals.runner import (
    CONFIGS,
    EVAL_USER_ID,
    EvalRunner,
    RunResult,
    git_sha,
    save_run,
    short_sha,
)
from strata.ingestion.chunkers import ChunkConfig, FixedConfig, RecursiveConfig, SemanticConfig
from strata.providers.base import EmbeddingProvider

CHUNKINGS: dict[str, ChunkConfig] = {
    "fixed": FixedConfig(),
    "recursive": RecursiveConfig(),
    "semantic": SemanticConfig(),
}
RETRIEVAL_MODES = ("vector", "bm25", "hybrid", "vector_rerank", "hybrid_rerank")


@dataclass(slots=True)
class CorpusStats:
    chunking: str
    params: dict[str, Any]
    documents: int
    chunks: int
    ingest_seconds: float | None  # None when the collection was already indexed


@dataclass(slots=True)
class BenchmarkResult:
    dataset: str
    models: dict[str, str]
    corpora: list[CorpusStats] = field(default_factory=list)
    runs: list[RunResult] = field(default_factory=list)
    cache: dict[str, Any] | None = None
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))


async def prepare_collection(
    sessionmaker: async_sessionmaker[AsyncSession],
    golden: GoldenSet,
    chunking: str,
    embedder: EmbeddingProvider,
    log: Callable[[str], None] = print,
) -> tuple[Any, CorpusStats]:
    config = CHUNKINGS[chunking]
    async with sessionmaker() as session:
        collection = await ensure_collection(
            session,
            user_id=EVAL_USER_ID,
            name=f"eval {golden.name} {chunking}",
            chunking=config,
            embedding_model=embedder.model,
            description=f"Benchmark copy of {golden.corpus} ({chunking} chunking)",
        )
    started = time.perf_counter()
    stats = await ingest_markdown_dir(sessionmaker, collection, golden.corpus_dir, embedder)
    seconds = round(time.perf_counter() - started, 1) if stats.queued else None
    log(f"[{chunking}] {stats.documents} documents, {stats.chunks} chunks")
    return collection, CorpusStats(
        chunking, config.model_dump(), stats.documents, stats.chunks, seconds
    )


# --- semantic cache calibration ---------------------------------------------------


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))  # vectors are L2-normalised


async def cache_study(embedder: EmbeddingProvider, pairs_path: Path) -> dict[str, Any]:
    """How safe is "same question" at each similarity threshold?

    `cache_pairs.json` holds labelled question pairs: paraphrases that should
    share a cached answer, and near-misses that must not ("retirement age of
    Supreme Court judges" vs "... High Court judges"). A false hit serves a
    confidently wrong answer, so the threshold is chosen for precision first.
    Each threshold is scored on embedding similarity alone and with the
    key-term guard the cache applies (same numbers, ids and proper nouns).
    """
    from strata.retrieval.terms import key_terms

    raw = await asyncio.to_thread(pairs_path.read_text, encoding="utf-8")
    pairs = json.loads(raw)["pairs"]
    texts = sorted({p["a"] for p in pairs} | {p["b"] for p in pairs})
    embedded = await embedder.embed(texts, kind="query")
    vectors = dict(zip(texts, embedded.vectors, strict=True))
    scored = [
        (
            _cosine(vectors[p["a"]], vectors[p["b"]]),
            bool(p["same"]),
            key_terms(p["a"]) == key_terms(p["b"]),
        )
        for p in pairs
    ]
    n_same = sum(same for _, same, _ in scored)

    def score(threshold: float, guard: bool) -> dict[str, Any]:
        hits = [same for sim, same, keys in scored if sim >= threshold and (keys or not guard)]
        true_hits = sum(hits)
        return {
            "hit_rate_on_paraphrases": true_hits / max(1, n_same),
            "false_hits": len(hits) - true_hits,
            "precision": true_hits / len(hits) if hits else None,
        }

    rows = []
    for threshold in (0.70, 0.75, 0.80, 0.85, 0.88, 0.90, 0.92, 0.94, 0.95, 0.97):
        rows.append(
            {"threshold": threshold, **score(threshold, False), "guarded": score(threshold, True)}
        )
    same = sorted(sim for sim, s, _ in scored if s)
    different = sorted(sim for sim, s, _ in scored if not s)
    safe = [r for r in rows if r["guarded"]["false_hits"] == 0]
    best = max(
        safe, default=None, key=lambda r: (r["guarded"]["hit_rate_on_paraphrases"], r["threshold"])
    )
    return {
        "pairs": len(pairs),
        "paraphrase_pairs": len(same),
        "near_miss_pairs": len(different),
        "paraphrase_similarity_min": round(same[0], 4) if same else None,
        "near_miss_similarity_max": round(different[-1], 4) if different else None,
        "near_misses_caught_by_guard": sum(1 for _, s, keys in scored if not s and not keys),
        "recommended_threshold": best["threshold"] if best else None,
        "thresholds": rows,
    }


# --- reporting ---------------------------------------------------------------------


def _f(value: Any, pct: bool = False) -> str:
    if value is None:
        return "n/a"
    if pct:
        return f"{value * 100:.1f}%"
    if isinstance(value, float):
        return f"{value:.3f}"
    return str(value)


def _relative(new: float | None, base: float | None) -> str:
    if new is None or not base:
        return "n/a"
    return f"{(new - base) / base * 100:+.1f}%"


def benchmark_data(result: BenchmarkResult) -> dict[str, Any]:
    """The JSON form of a run; the Markdown report is rendered from this."""
    return {
        "generated_at": result.started_at.isoformat(),
        "git_sha": git_sha(),
        "dataset": result.dataset,
        "models": result.models,
        "corpora": [asdict(c) for c in result.corpora],
        "results": [
            {
                "chunking": r.collection["chunk_strategy"],
                "mode": r.config.mode,
                "run_id": str(r.run_id),
                "metrics": r.metrics,
            }
            for r in result.runs
        ],
        "cache": result.cache,
    }


def render_markdown(data: dict[str, Any]) -> str:
    results = data["results"]
    lookup = {(r["chunking"], r["mode"]): r["metrics"] for r in results}
    k = results[0]["metrics"]["k"] if results else 5
    n = results[0]["metrics"]["n_answerable"] if results else 0
    generated = datetime.fromisoformat(data["generated_at"])

    lines = [
        "# Strata retrieval benchmark",
        "",
        f"Generated {generated:%Y-%m-%d %H:%M} UTC at commit "
        f"`{short_sha(data['git_sha'])}` by `python -m strata.evals benchmark`. "
        "Every number below comes from that run; nothing is hand-edited.",
        "",
        f"- Dataset: `{data['dataset']}` ({n} answerable questions, top-{k} retrieval)",
        "- Models: " + ", ".join(f"{role} `{model}`" for role, model in data["models"].items()),
        "",
        "## Corpus per chunking strategy",
        "",
        "| Chunking | Documents | Chunks | Ingest time |",
        "| --- | --- | --- | --- |",
    ]
    for c in data["corpora"]:
        seconds = f"{c['ingest_seconds']:.0f}s" if c["ingest_seconds"] is not None else "cached"
        lines.append(f"| {c['chunking']} | {c['documents']} | {c['chunks']} | {seconds} |")

    lines += [
        "",
        "## Retrieval quality",
        "",
        f"| Chunking | Mode | hit@1 | hit@{k} | recall@{k} | MRR | Context precision "
        "| p50 latency | p95 latency |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for r in results:
        m = r["metrics"]
        lines.append(
            f"| {r['chunking']} | {r['mode']} | {_f(m['hit@1'], True)} | {_f(m['hit@k'], True)} "
            f"| {_f(m['recall@k'], True)} | {_f(m['mrr'])} | {_f(m['context_precision'])} "
            f"| {m['latency_p50_ms']:.0f} ms | {m['latency_p95_ms']:.0f} ms |"
        )

    base = lookup.get(("recursive", "vector"))
    vector_rerank = lookup.get(("recursive", "vector_rerank"))
    best = lookup.get(("recursive", "hybrid_rerank"))
    if base and best:
        lines += [
            "",
            "## Headline (recursive chunking)",
            "",
            f"- Reranking: MRR {_f(base['mrr'])} (vector) → {_f(best['mrr'])} (hybrid + rerank), "
            f"{_relative(best['mrr'], base['mrr'])}; hit@1 {_f(base['hit@1'], True)} → "
            f"{_f(best['hit@1'], True)}.",
            f"- Cost: p50 latency {base['latency_p50_ms']:.0f} ms → "
            f"{best['latency_p50_ms']:.0f} ms.",
        ]
        if vector_rerank:
            lines.append(
                f"- Ablation: vector + rerank scores MRR {_f(vector_rerank['mrr'])} at "
                f"{vector_rerank['latency_p50_ms']:.0f} ms p50, so on this golden set keyword "
                f"search changes MRR by {_relative(best['mrr'], vector_rerank['mrr'])} once there "
                "is a reranker."
            )
        hybrid = lookup.get(("recursive", "hybrid"))
        if hybrid:
            lines.append(
                f"- Plain RRF hybrid without a reranker: MRR {_f(hybrid['mrr'])} "
                f"({_relative(hybrid['mrr'], base['mrr'])} vs vector-only)."
            )

    lines += ["", "## By question type (recursive chunking, MRR)", ""]
    types = sorted({t for r in results for t in r["metrics"]["by_type"]})
    lines += ["| Mode | " + " | ".join(types) + " |", "| --- |" + " --- |" * len(types)]
    for mode_name in RETRIEVAL_MODES:
        mode_metrics = lookup.get(("recursive", mode_name))
        if mode_metrics:
            cells = [_f(mode_metrics["by_type"].get(t, {}).get("mrr")) for t in types]
            lines.append(f"| {mode_name} | " + " | ".join(cells) + " |")

    cache = data.get("cache")
    if cache:
        lines += [
            "",
            "## Semantic cache threshold calibration",
            "",
            f"{cache['pairs']} labelled question pairs: {cache['paraphrase_pairs']} paraphrases "
            f"(should hit) and {cache['near_miss_pairs']} near-misses (must not hit). "
            f"Lowest paraphrase similarity: {_f(cache['paraphrase_similarity_min'])}; "
            f"highest near-miss similarity: {_f(cache['near_miss_similarity_max'])}. "
            "Embedding similarity alone can't separate them, so the cache also requires the "
            f"same key terms (numbers, ids, proper nouns); that guard rejects "
            f"{cache['near_misses_caught_by_guard']} of the {cache['near_miss_pairs']} "
            "near-misses outright.",
            "",
            "| Threshold | Hit rate (embedding only) | False hits | "
            "Hit rate (+ key-term guard) | False hits |",
            "| --- | --- | --- | --- | --- |",
        ]
        for row in cache["thresholds"]:
            guarded = row["guarded"]
            lines.append(
                f"| {row['threshold']:.2f} | {_f(row['hit_rate_on_paraphrases'], True)} "
                f"| {row['false_hits']} | {_f(guarded['hit_rate_on_paraphrases'], True)} "
                f"| {guarded['false_hits']} |"
            )
        lines += [
            "",
            (
                f"Best zero-false-hit threshold on this set: {cache['recommended_threshold']:.2f}."
                if cache["recommended_threshold"] is not None
                else "Every tested threshold produced false hits."
            ),
        ]
        if "lookup" in cache:
            lookup_stats = cache["lookup"]
            lines += [
                "",
                f"Cache lookup (pgvector HNSW, {lookup_stats['entries']} cached answers): "
                f"p50 {lookup_stats['p50_ms']:.1f} ms, p95 {lookup_stats['p95_ms']:.1f} ms, "
                "including embedding the question.",
            ]
    if "replay" in data:
        lines += [
            "",
            "## Agent replay · same questions in each pass",
            "",
            "| Cache | Requests | Hit rate | p50 ms | p95 ms | USD/query |",
            "|---|---|---|---|---|---|",
        ]
        for mode, row in data["replay"].items():
            lines.append(
                f"| {mode} | {row['requests']} | {row['hit_rate']:.1%} "
                f"| {row['p50_ms']:.1f} | {row['p95_ms']:.1f} | {row['usd_per_query']:.6f} |"
            )
    return "\n".join(lines) + "\n"


def write_benchmark(
    data: dict[str, Any], directory: Path = REPORTS_DIR, name: str = "benchmark"
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{name}.md"
    path.write_text(render_markdown(data), encoding="utf-8")
    (directory / f"{name}.json").write_text(
        json.dumps(data, indent=2, default=str) + "\n", encoding="utf-8"
    )
    return path


async def run_benchmark(
    sessionmaker: async_sessionmaker[AsyncSession],
    runner: EvalRunner,
    embedder: EmbeddingProvider,
    golden: GoldenSet,
    *,
    models: dict[str, str],
    chunkings: list[str],
    modes: list[str],
    with_cache: bool = True,
    log: Callable[[str], None] = print,
) -> BenchmarkResult:
    result = BenchmarkResult(dataset=golden.name, models=models)
    # Load the reranker before timing anything: its first call loads the model.
    await runner.retriever.reranker.score("warm-up", ["warm-up"])
    await embedder.embed_query("warm-up")
    for chunking in chunkings:
        collection, stats = await prepare_collection(sessionmaker, golden, chunking, embedder, log)
        result.corpora.append(stats)
        for mode in modes:
            run = await runner.run(CONFIGS[mode], golden, collection, models=models)
            if any(c.notes.get("degraded") for c in run.cases):
                raise RuntimeError(f"Degraded retrieval in {mode}, refusing benchmark")
            await save_run(sessionmaker, run)
            result.runs.append(run)
            m = run.metrics
            log(
                f"[{chunking}/{mode}] hit@1 {m['hit@1']:.3f}  hit@k {m['hit@k']:.3f}  "
                f"MRR {m['mrr']:.3f}  p50 {m['latency_p50_ms']:.0f}ms"
            )
    if with_cache:
        result.cache = await cache_study(embedder, DATASETS_DIR / "cache_pairs.json")
    return result
