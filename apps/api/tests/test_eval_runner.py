"""The eval runner and judge, with a stub retriever and a scripted LLM (no database)."""

from __future__ import annotations

from typing import Any

import pytest
from test_agent import ART14, ART21, COLLECTION, StubRetriever, scripted

from strata.agent.graph import RAGAgent
from strata.agent.service import AgentService
from strata.evals.dataset import GoldenCase, GoldenSet
from strata.evals.judge import (
    CorrectnessVerdict,
    FaithfulnessVerdict,
    Judge,
    JudgedClaim,
    RelevanceVerdict,
)
from strata.evals.metrics import SourceMatcher
from strata.evals.runner import CONFIGS, EvalRunner, write_report

GOLDEN = GoldenSet(
    name="tiny",
    corpus="data/demo/constitution",
    cases=[
        GoldenCase(
            id="life",
            type="paraphrase",
            question="Can the state take away my life or personal liberty?",
            expected_sources=["Article 21"],
            expected_answer="Only according to procedure established by law.",
        ),
        GoldenCase(
            id="equality",
            type="paraphrase",
            question="Is there equality before the law?",
            expected_sources=["Article 14"],
            expected_answer="Yes.",
        ),
        GoldenCase(id="gst", type="unanswerable", question="What is the GST rate on gold?"),
    ],
)


def stub_retriever() -> StubRetriever:
    # "liberty" questions find Article 14 first and Article 21 second.
    return StubRetriever({"liberty": [ART14, ART21], "equality": [ART14], "gst": []})


async def test_retrieval_run_scores_rankings(tmp_path: Any) -> None:
    runner = EvalRunner(None, stub_retriever(), SourceMatcher({}))  # type: ignore[arg-type]
    run = await runner.run(CONFIGS["hybrid"], GOLDEN, COLLECTION, models={"embedder": "stub"})

    by_id = {c.case.id: c for c in run.cases}
    assert by_id["life"].metrics["hit@1"] == 0.0
    assert by_id["life"].metrics["mrr"] == 0.5
    assert by_id["equality"].metrics["hit@1"] == 1.0
    assert by_id["gst"].metrics == {}  # no retrieval metrics without expected sources
    assert run.metrics["mrr"] == 0.75
    assert run.metrics["n_answerable"] == 2

    report = write_report(run, tmp_path)
    text = report.read_text()
    assert "| mrr | 0.750 |" in text
    assert (tmp_path / f"{report.stem}.json").exists()


def judge_llm() -> Any:
    def faithfulness(_: str) -> FaithfulnessVerdict:
        return FaithfulnessVerdict(
            claims=[JudgedClaim(claim="a", supported=True), JudgedClaim(claim="b", supported=False)]
        )

    return scripted(
        judge_faithfulness=faithfulness,
        judge_relevance=lambda _: RelevanceVerdict(score=5),
        judge_correctness=lambda _: CorrectnessVerdict(verdict="partial"),
    )


async def test_agent_run_judges_answers_and_abstentions() -> None:
    retriever = stub_retriever()
    llm = judge_llm()
    agent = AgentService(RAGAgent(llm, retriever), None)  # type: ignore[arg-type]
    runner = EvalRunner(
        None,  # type: ignore[arg-type]
        retriever,
        SourceMatcher({}),
        agent=agent,
        judge=Judge(llm),
    )
    run = await runner.run(CONFIGS["agent"], GOLDEN, COLLECTION, models={"llm": "fake"})
    by_id = {c.case.id: c for c in run.cases}

    equality = by_id["equality"]
    assert equality.status == "answered"
    assert equality.metrics["faithfulness"] == 0.5
    assert equality.metrics["answer_relevance"] == 1.0
    assert equality.metrics["correctness"] == 0.5
    assert equality.passed is False  # faithfulness 0.5 < 0.8

    gst = by_id["gst"]
    assert gst.status == "abstained"
    assert gst.metrics["correct_abstention"] == 1.0
    assert gst.passed is True

    assert run.metrics["correct_abstention_rate"] == 1.0
    assert "faithfulness" in run.metrics and "pass_rate" in run.metrics


def test_cli_rejects_hash_embeddings() -> None:
    import pytest

    from strata.evals.__main__ import main

    with pytest.raises(SystemExit) as exc:
        main(["benchmark"])
    assert exc.value.code == 2


def test_git_sha_marks_uncommitted_code_and_still_fits_the_column(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    from strata.evals.runner import git_sha, short_sha

    def fake_run(command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        output = "a" * 40 if "rev-parse" in command else " M apps/api/strata/config.py"
        return subprocess.CompletedProcess(command, 0, stdout=output)

    monkeypatch.delenv("GITHUB_SHA", raising=False)
    monkeypatch.setattr(subprocess, "run", fake_run)
    sha = git_sha()
    assert sha is not None and len(sha) <= 40
    assert short_sha(sha).endswith("-dirty")
    assert short_sha("b" * 40) == "b" * 10
