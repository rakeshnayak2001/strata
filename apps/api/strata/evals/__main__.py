"""Evaluation CLI.

    python -m strata.evals run --config hybrid_rerank          # one config, report + DB row
    python -m strata.evals run --config agent --limit 10       # full agent + LLM judge
    python -m strata.evals benchmark                           # the README's numbers
    python -m strata.evals gate --config hybrid_rerank --min hit@k=0.9 --min mrr=0.75
    python -m strata.evals generate --collection "Constitution of India" -n 20

Configs: vector, bm25, hybrid, vector_rerank, hybrid_rerank (retrieval only; free with the
local models) and agent (needs a real LLM for the judge).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import random
import sys
from pathlib import Path
from typing import Any

from pydantic import BaseModel
from sqlalchemy import select

from strata.agent.service import get_agent_service
from strata.config import get_settings
from strata.db.models import Chunk, Collection
from strata.db.session import get_engine, get_sessionmaker
from strata.evals.benchmark import (
    CHUNKINGS,
    RETRIEVAL_MODES,
    benchmark_data,
    cache_study,
    prepare_collection,
    run_benchmark,
)
from strata.evals.benchmark import write_benchmark as write_benchmark_report
from strata.evals.dataset import DATASETS_DIR, REPORTS_DIR, GoldenCase, GoldenSet, load_dataset
from strata.evals.judge import Judge
from strata.evals.metrics import SourceMatcher
from strata.evals.runner import CONFIGS, CaseResult, EvalRunner, RunResult, save_run, write_report
from strata.providers.factory import build_llm, get_embeddings, get_llm
from strata.providers.types import Message
from strata.retrieval.retriever import get_retriever


def _models(with_llm: bool) -> dict[str, str]:
    retriever = get_retriever()
    models = {"embedder": retriever.embedder.model, "reranker": retriever.reranker.model}
    if with_llm:
        models["llm"] = get_llm().model
    return models


def _print_case(i: int, n: int, result: CaseResult) -> None:
    mark = {True: "✓", False: "✗", None: "·"}[result.passed]
    print(f"  {mark} [{i}/{n}] {result.case.id:<28} {result.latency_ms:>8.0f} ms", flush=True)


def _summary(run: RunResult) -> None:
    keys = ("hit@1", "hit@k", "mrr", "context_precision", "faithfulness", "answer_relevance",
            "correctness", "correct_abstention_rate", "pass_rate", "latency_p50_ms")  # fmt: skip
    print(f"\n{run.config.name} on {run.dataset} ({run.metrics['n_cases']} cases)")
    for key in keys:
        if key in run.metrics:
            print(f"  {key:<24} {run.metrics[key]}")


async def _runner(config_name: str, judge_model: str | None) -> EvalRunner:
    settings = get_settings()
    agent = judge = None
    if CONFIGS[config_name].kind == "agent":
        agent = get_agent_service()
        if settings.llm_provider == "fake":
            print("LLM_PROVIDER=fake: generation metrics are skipped (they need a real LLM).")
        else:
            llm = build_llm(settings, model=judge_model) if judge_model else get_llm()
            judge = Judge(llm)
    return EvalRunner(
        get_sessionmaker(), get_retriever(), SourceMatcher({}), agent=agent, judge=judge
    )


async def _run(args: argparse.Namespace) -> RunResult:
    golden = load_dataset(args.dataset).subset(args.limit, args.types)
    runner = await _runner(args.config, args.judge_model)
    runner.matcher = SourceMatcher.from_markdown_dir(golden.corpus_dir)
    collection, _ = await prepare_collection(
        get_sessionmaker(), golden, args.chunking, get_embeddings()
    )
    config = CONFIGS[args.config]
    run = await runner.run(
        config, golden, collection, models=_models(config.kind == "agent"), on_case=_print_case
    )
    if not args.no_save:
        await save_run(get_sessionmaker(), run)
        print(f"\nreport: {write_report(run)}")
    _summary(run)
    return run


async def cmd_run(args: argparse.Namespace) -> int:
    await _run(args)
    return 0


async def cmd_gate(args: argparse.Namespace) -> int:
    """Run a config and fail (exit 1) if any metric is below its minimum."""
    run = await _run(args)
    failed = []
    for spec in args.min:
        name, _, raw = spec.partition("=")
        value = run.metrics.get(name)
        if value is None:
            print(f"GATE ERROR: metric {name!r} was not computed")
            failed.append(name)
        elif value < float(raw):
            print(f"GATE FAIL: {name} = {value:.3f} < {float(raw):.3f}")
            failed.append(name)
        else:
            print(f"gate ok:   {name} = {value:.3f} >= {float(raw):.3f}")
    return 1 if failed else 0


async def cmd_benchmark(args: argparse.Namespace) -> int:
    golden = load_dataset(args.dataset)
    if (
        not args.cache_only
        and any(m.endswith("_rerank") for m in args.modes.split(","))
        and not args.reranker_model
        and get_settings().reranker == "none"
    ):
        raise ValueError("A reranking benchmark requires a real reranker")
    sessionmaker = get_sessionmaker()
    if args.cache_only:
        # Re-run only the cache study and splice it into the existing report.
        path = REPORTS_DIR / f"{args.output}.json"
        data = json.loads(await asyncio.to_thread(path.read_text, encoding="utf-8"))
    else:
        runner = await _runner("hybrid_rerank", None)
        if args.reranker_model:
            from strata.retrieval.rerank import CrossEncoderReranker

            runner.retriever.reranker = CrossEncoderReranker(args.reranker_model)
        runner.matcher = SourceMatcher.from_markdown_dir(golden.corpus_dir)
        models = _models(False)
        models["reranker"] = runner.retriever.reranker.model
        result = await run_benchmark(
            sessionmaker,
            runner,
            get_embeddings(),
            golden,
            models=models,
            chunkings=args.chunkings.split(","),
            modes=args.modes.split(","),
            with_cache=False,
        )
        data = benchmark_data(result)
    if not args.skip_cache:
        cache = await cache_study(get_embeddings(), DATASETS_DIR / "cache_pairs.json")
        data["cache"] = cache
    if args.replay:
        from strata.evals.replay import replay

        collection, _ = await prepare_collection(
            sessionmaker, golden, "recursive", get_embeddings()
        )
        data["replay"] = await replay(get_agent_service(), collection, golden.subset(args.replay))
        data["models"]["llm"] = get_llm().model
    print(f"\nreport: {write_benchmark_report(data, name=args.output)}")
    return 0


async def cmd_voice(args: argparse.Namespace) -> int:
    from strata.evals import voice

    golden = load_dataset(args.dataset)
    manifest, clips = await asyncio.to_thread(voice.load_clips, args.set)
    clips = clips[: args.limit]
    name = "voice" if args.set == "synthetic" else f"voice-{args.set}"
    if args.url:
        rows = await voice.measure_latency(args.url, clips, pause_s=args.pause)
        run = {
            **voice.stamp(),
            "label": args.label,
            "summary": voice.summarise_latency(rows),
            "turns": rows,
        }
        print(json.dumps(run["summary"], indent=2))
        if not args.no_save:
            path = await asyncio.to_thread(voice.update_report, name, latency={args.label: run})
            print(f"report: {path}")
        return 0

    from strata.voice.factory import get_stt

    stt = get_stt()
    if stt is None or stt.name == "fake":
        raise ValueError("Set STT_PROVIDER to a real speech-to-text provider")
    runner = await _runner("hybrid_rerank", None)
    runner.matcher = SourceMatcher.from_markdown_dir(golden.corpus_dir)
    collection, _ = await prepare_collection(
        get_sessionmaker(), golden, "recursive", get_embeddings()
    )
    models = _models(False)
    transcription: dict[str, Any] = {}
    retrieval = {"typed": await voice.score_retrieval(runner, golden, collection, None, models)}
    for label, snr in (
        ("clean", None),
        (f"with noise ({voice.NOISE_SNR_DB:.0f} dB SNR)", voice.NOISE_SNR_DB),
    ):
        heard = await voice.transcribe(stt, golden, clips, snr_db=snr)
        transcription[label] = voice.score_transcripts(heard)
        retrieval[f"spoken, {label}"] = await voice.score_retrieval(
            runner, golden, collection, heard, models
        )
        print(f"{label}: WER {transcription[label]['wer']:.3f}  {retrieval[f'spoken, {label}']}")
    speech = {
        **voice.stamp(),
        "stt": f"{stt.name}/{stt.model}",
        "models": models,
        "clips": voice.describe(manifest, clips),
        "transcription": transcription,
        "retrieval": retrieval,
    }
    if not args.no_save:
        print(f"report: {await asyncio.to_thread(voice.update_report, name, speech=speech)}")
    return 0


class DraftCase(BaseModel):
    question: str
    answer: str


GENERATE = """TASK: generate_eval_case
Write one question a real user might ask that this passage answers, and the
answer in one or two sentences. Don't copy the passage's wording into the
question (paraphrase it), and don't mention "the passage"."""


async def cmd_generate(args: argparse.Namespace) -> int:
    """Draft a golden set from random chunks of a collection. Review it by hand
    before using it: generated questions are often too easy or ambiguous."""
    if get_settings().llm_provider == "fake":
        print("generate needs a real LLM (set LLM_PROVIDER and its API key)")
        return 1
    async with get_sessionmaker()() as session:
        collection = await session.scalar(
            select(Collection).where(Collection.name == args.collection)
        )
        if collection is None:
            print(f"no collection named {args.collection!r}")
            return 1
        chunks = list(
            await session.scalars(select(Chunk).where(Chunk.collection_id == collection.id))
        )
    random.Random(args.seed).shuffle(chunks)
    llm = get_llm()
    cases: list[GoldenCase] = []
    for chunk in chunks[: args.n]:
        heading = (chunk.metadata_.get("heading_path") or ["passage"])[-1]
        draft = await llm.structured(
            [
                Message("system", GENERATE),
                Message("user", f"PASSAGE ({heading}):\n{chunk.content}"),
            ],
            DraftCase,
            max_tokens=400,
        )
        cases.append(
            GoldenCase(
                id=f"gen-{len(cases) + 1:03d}",
                type="paraphrase",
                question=draft.value.question,
                expected_sources=[heading.split(". ")[0]],
                expected_answer=draft.value.answer,
            )
        )
        print(f"  {cases[-1].id}: {cases[-1].question}")
    out = Path(args.out)
    draft_set = GoldenSet(
        name=out.stem,
        description=f"DRAFT generated from {args.collection!r}; review before use.",
        corpus="REPLACE/with/corpus/dir",
        cases=cases,
    )
    await asyncio.to_thread(out.write_text, draft_set.model_dump_json(indent=2), encoding="utf-8")
    print(f"wrote {len(cases)} draft cases to {out}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m strata.evals")
    sub = parser.add_subparsers(dest="command", required=True)

    def add_run_args(p: argparse.ArgumentParser) -> None:
        p.add_argument("--config", choices=sorted(CONFIGS), default="hybrid_rerank")
        p.add_argument("--dataset", default="constitution")
        p.add_argument("--chunking", choices=sorted(CHUNKINGS), default="recursive")
        p.add_argument("--limit", type=int, help="only the first N cases")
        p.add_argument("--types", nargs="*", help="only these case types")
        p.add_argument("--judge-model", help="judge with this model instead of LLM_MODEL")
        p.add_argument("--no-save", action="store_true", help="don't store the run or a report")

    add_run_args(sub.add_parser("run", help="evaluate one configuration"))
    gate = sub.add_parser("gate", help="run, then fail if a metric is below a minimum")
    add_run_args(gate)
    gate.add_argument("--min", action="append", default=[], metavar="METRIC=VALUE")

    bench = sub.add_parser("benchmark", help="every chunking x retrieval mode, plus cache study")
    bench.add_argument("--dataset", default="constitution")
    bench.add_argument("--chunkings", default=",".join(CHUNKINGS))
    bench.add_argument("--modes", default=",".join(RETRIEVAL_MODES))
    bench.add_argument(
        "--replay", type=int, help="Compare off, cold and warm caches on N agent questions"
    )
    bench.add_argument("--skip-cache", action="store_true")
    bench.add_argument(
        "--reranker-model", help="local cross-encoder to use instead of RERANKER_MODEL"
    )
    bench.add_argument("--output", default="benchmark", help="report name in evals/reports/")
    bench.add_argument(
        "--cache-only", action="store_true", help="re-run only the cache study in that report"
    )

    gen = sub.add_parser("generate", help="draft golden cases with the LLM")
    gen.add_argument("--collection", required=True)
    gen.add_argument("-n", type=int, default=20)
    gen.add_argument("--seed", type=int, default=7)
    gen.add_argument("--out", default=str(DATASETS_DIR / "draft.json"))

    spoken = sub.add_parser("voice", help="spoken against typed questions, and latency")
    spoken.add_argument("--dataset", default="constitution")
    spoken.add_argument("--set", default="synthetic", help="folder in evals/voice/")
    spoken.add_argument("--limit", type=int, help="only the first N clips")
    spoken.add_argument("--url", help="measure latency against this ws(s)://…/voice endpoint")
    spoken.add_argument("--label", default="local", help="what was measured, for the report")
    spoken.add_argument("--pause", type=float, default=0.0, help="seconds between questions")
    spoken.add_argument("--no-save", action="store_true")

    args = parser.parse_args(argv)
    if getattr(args, "replay", None) is not None and (
        args.replay < 1 or get_settings().llm_provider == "fake"
    ):
        parser.error("Replay requires a positive count and a real LLM")
    from strata.providers.embeddings.local import HashEmbeddings

    remote = args.command == "voice" and args.url
    if args.command != "generate" and not remote and isinstance(get_embeddings(), HashEmbeddings):
        parser.error("Evaluation requires real embeddings. Use pytest for offline tests.")
    if (
        args.command == "generate" or getattr(args, "config", "") == "agent"
    ) and get_settings().llm_provider == "fake":
        parser.error("Generation requires a real LLM.")
    logging.basicConfig(level=logging.WARNING)
    commands: dict[str, Any] = {
        "run": cmd_run,
        "gate": cmd_gate,
        "benchmark": cmd_benchmark,
        "generate": cmd_generate,
        "voice": cmd_voice,
    }

    async def go() -> int:
        try:
            code: int = await commands[args.command](args)
            return code
        finally:
            await get_engine().dispose()

    return asyncio.run(go())


if __name__ == "__main__":
    sys.exit(main())
