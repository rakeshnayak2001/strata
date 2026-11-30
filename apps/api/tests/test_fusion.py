from __future__ import annotations

import httpx
import pytest

from strata.config import Settings
from strata.providers.types import ProviderError
from strata.retrieval.fusion import near_duplicate_indexes, reciprocal_rank_fusion
from strata.retrieval.rerank import CohereReranker, NoopReranker, build_reranker
from strata.retrieval.search import to_or_tsquery


def test_rrf_rewards_agreement_between_lists() -> None:
    vector = ["a", "b", "c"]
    bm25 = ["c", "d", "a"]
    fused = dict(reciprocal_rank_fusion([vector, bm25], k=60))
    # "a" is 1st and 3rd; "c" is 3rd and 1st: equal, and both beat single-list items.
    assert fused["a"] == pytest.approx(1 / 61 + 1 / 63)
    assert fused["a"] == pytest.approx(fused["c"])
    assert fused["a"] > fused["b"] and fused["a"] > fused["d"]


def test_rrf_order_and_ties_are_deterministic() -> None:
    fused = reciprocal_rank_fusion([["x", "y"], ["y", "x"]])
    assert [item for item, _ in fused] == ["x", "y"]  # tie: first seen wins


def test_rrf_small_k_favours_top_ranks() -> None:
    # With small k, being #1 in one list beats being #4 in both; with the
    # standard k=60, agreement wins.
    rankings = [["solo", "a", "b", "both"], ["other", "c", "d", "both"]]
    small_k = [i for i, _ in reciprocal_rank_fusion(rankings, k=1)]
    large_k = [i for i, _ in reciprocal_rank_fusion(rankings, k=60)]
    assert small_k[0] == "solo"
    assert large_k[0] == "both"


def test_rrf_weights() -> None:
    fused = reciprocal_rank_fusion([["a"], ["b"]], weights=[1.0, 2.0])
    assert [i for i, _ in fused] == ["b", "a"]
    with pytest.raises(ValueError):
        reciprocal_rank_fusion([["a"]], weights=[1.0, 2.0])


def test_rrf_empty() -> None:
    assert reciprocal_rank_fusion([[], []]) == []


def test_near_duplicates_keep_the_better_ranked_copy() -> None:
    base = "the reserve bank of india sets the repo rate every two months in its policy meeting"
    texts = [base, "unrelated text about the constitution of india and its articles", base + "."]
    assert near_duplicate_indexes(texts) == {2}
    assert near_duplicate_indexes(["one two three", "four five six"]) == set()


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("What is the repo rate?", "what | is | the | repo | rate"),
        ("a & b | !c:* (d)", "a | b | c | d"),  # tsquery operators can't be injected
        ("CRR crr", "crr"),
        ("?!", None),
    ],
)
def test_or_tsquery(query: str, expected: str | None) -> None:
    assert to_or_tsquery(query) == expected


async def test_noop_reranker_preserves_order() -> None:
    scores = await NoopReranker().score("q", ["a", "b", "c"])
    assert scores == sorted(scores, reverse=True)


async def test_hosted_reranker_maps_scores_back_to_input_order() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "results": [
                    {"index": 1, "relevance_score": 0.9},
                    {"index": 0, "relevance_score": 0.2},
                ]
            },
        )

    reranker = CohereReranker("rerank-v3.5", "key")
    reranker._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert await reranker.score("q", ["p0", "p1"]) == [0.2, 0.9]


async def test_hosted_reranker_errors_are_provider_errors() -> None:
    reranker = CohereReranker("rerank-v3.5", "key")
    reranker._client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _r: httpx.Response(401))
    )
    with pytest.raises(ProviderError) as info:
        await reranker.score("q", ["p0"])
    assert not info.value.transient


def test_build_reranker() -> None:
    assert build_reranker(Settings(reranker="none")).name == "none"
    with pytest.raises(ProviderError, match="COHERE_API_KEY"):
        build_reranker(Settings(reranker="cohere"))
    jina = build_reranker(Settings(reranker="jina", jina_api_key="k"))
    assert (jina.name, jina.model) == ("jina", "jina-reranker-v2-base-multilingual")
