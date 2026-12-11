"""Eval metrics: source matching, per-case scores and aggregation."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest

from strata.evals.dataset import DATASETS_DIR, CaseType, GoldenCase, load_dataset
from strata.evals.metrics import SourceMatcher, heading_matches, percentile, score_ranking
from strata.evals.runner import CaseResult, EvalConfig, RunResult, aggregate


def test_heading_match_respects_article_boundaries() -> None:
    assert heading_matches("Article 21. Protection of life and personal liberty", "Article 21")
    assert heading_matches("Article 21", "Article 21")
    assert not heading_matches("Article 21A. Right to education", "Article 21")
    assert not heading_matches("Article 210. Language to be used", "Article 21")
    assert heading_matches("Article 21A. Right to education", "Article 21A")


@pytest.fixture
def matcher(tmp_path: Path) -> SourceMatcher:
    (tmp_path / "part.md").write_text(
        "# Part III\n\n## Article 20. Conviction\n\n"
        "No person shall be prosecuted and punished for the same offence more than once.\n\n"
        "## Article 21. Protection of life and personal liberty\n\n"
        "No person shall be deprived of his life or personal liberty except according "
        "to procedure established by law.\n",
        encoding="utf-8",
    )
    return SourceMatcher.from_markdown_dir(tmp_path)


def test_matcher_uses_headings_first(matcher: SourceMatcher) -> None:
    heading = ["Part III", "Article 21. Protection of life and personal liberty"]
    assert matcher.matches(heading, "anything", "Article 21")
    assert not matcher.matches(heading, "anything", "Article 20")


def test_matcher_falls_back_to_text_overlap(matcher: SourceMatcher) -> None:
    # A fixed-size chunk that starts in Article 20 but contains all of Article 21.
    content = (
        "more than once. No person shall be deprived of his life or personal liberty "
        "except according to procedure established by law."
    )
    heading = ["Part III", "Article 20. Conviction"]
    assert matcher.matches(heading, content, "Article 21")
    # A passing mention of a few words is not enough.
    assert not matcher.matches(["Part IV"], "personal liberty is important", "Article 21")


def test_score_ranking() -> None:
    expected = ["Article 72", "Article 161"]
    matches: list[set[str]] = [set(), {"Article 161"}, set(), {"Article 72"}, set()]
    scores = score_ranking(matches, expected, k=5)
    assert scores.hit_at_1 == 0.0
    assert scores.hit_at_k == 1.0
    assert scores.recall_at_k == 1.0
    assert scores.mrr == pytest.approx(0.5)
    # precision@2 = 1/2, precision@4 = 2/4 -> mean 0.5
    assert scores.context_precision == pytest.approx(0.5)

    top3 = score_ranking(matches, expected, k=3)
    assert top3.recall_at_k == 0.5  # Article 72 is at rank 4

    miss = score_ranking([set(), set()], ["Article 1"], k=2)
    assert (miss.hit_at_k, miss.mrr, miss.context_precision) == (0.0, 0.0, 0.0)

    with pytest.raises(ValueError):
        score_ranking([], [], k=5)


def test_percentile_interpolates() -> None:
    assert percentile([], 50) is None
    assert percentile([10.0], 95) == 10.0
    assert percentile([1.0, 2.0, 3.0, 4.0], 50) == pytest.approx(2.5)
    assert percentile([1.0, 2.0, 3.0, 4.0, 5.0], 95) == pytest.approx(4.8)


def _case(i: str, type_: CaseType, sources: list[str]) -> GoldenCase:
    return GoldenCase(id=i, type=type_, question=f"q {i}", expected_sources=sources)


def _scores(hit1: float, hitk: float, mrr: float) -> dict[str, float | None]:
    return {"hit@1": hit1, "hit@k": hitk, "recall@k": hitk, "mrr": mrr, "context_precision": mrr}


def test_aggregate_ignores_unanswerable_for_retrieval_metrics() -> None:
    cases = [
        CaseResult(_case("a", "paraphrase", ["Article 1"]), [], _scores(1.0, 1.0, 1.0), 10.0),
        CaseResult(_case("b", "keyword", ["Article 2"]), [], _scores(0.0, 1.0, 0.5), 30.0),
        CaseResult(_case("c", "unanswerable", []), [], {}, 20.0),
    ]
    run = RunResult(
        EvalConfig("hybrid", "retrieval", "hybrid"), "t", {}, {}, None, datetime.now(UTC), cases
    )
    m = aggregate(run)
    assert m["n_cases"] == 3 and m["n_answerable"] == 2
    assert m["hit@1"] == 0.5 and m["mrr"] == 0.75
    assert m["by_type"]["keyword"] == {"n": 1, "hit@k": 1.0, "mrr": 0.5}
    assert m["latency_p50_ms"] == 20.0
    assert "faithfulness" not in m  # retrieval configs have no generation metrics


def test_shipped_golden_set_is_valid() -> None:
    golden = load_dataset("constitution")
    assert len(golden.cases) >= 50
    assert golden.corpus_dir.is_dir()
    matcher = SourceMatcher.from_markdown_dir(golden.corpus_dir)
    # Every expected source exists in the corpus (a typo would silently score 0).
    for case in golden.cases:
        for source in case.expected_sources:
            assert matcher._source_shingles(source), f"{case.id}: {source} not in corpus"
    assert {c.type for c in golden.cases} >= {"paraphrase", "multi", "unanswerable"}
    assert (DATASETS_DIR / "cache_pairs.json").is_file()


def test_subset_is_stratified_by_type() -> None:
    golden = load_dataset("constitution")
    small = golden.subset(8)
    assert len(small.cases) == 8
    assert {c.type for c in small.cases} == {"paraphrase", "keyword", "multi", "unanswerable"}
    assert [c.type for c in golden.subset(types=["multi"]).cases] == ["multi"] * 3
