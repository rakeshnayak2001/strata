"""Retrieval against real Postgres: documents go in through the ingestion
pipeline, so these tests exercise the same chunks the product would search."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from strata.db.models import Collection
from strata.db.session import get_sessionmaker
from strata.providers.factory import get_embeddings
from strata.providers.types import ProviderError
from strata.retrieval.rerank import NoopReranker, Reranker
from strata.retrieval.retriever import EmbeddingMismatchError, Retriever, get_retriever
from strata.retrieval.types import RetrievalFilters

pytestmark = pytest.mark.db

DOCS = {
    "rbi.md": (
        "rbi",
        "2024-01-10",
        b"# Monetary Policy\n\n## Repo rate\n\nThe repo rate is the interest rate at which the "
        b"Reserve Bank lends money to commercial banks.\n\n## CRR\n\nThe cash reserve ratio, "
        b"CRR, requires banks to hold part of their deposits with the Reserve Bank.",
    ),
    "rights.md": (
        "constitution",
        "1950-01-26",
        b"# Fundamental Rights\n\n## Article 21\n\nNo person shall be deprived of his life or "
        b"personal liberty except according to procedure established by law.\n\n## Article 14\n\n"
        b"The State shall not deny to any person equality before the law.",
    ),
    "kyc.md": (
        "rbi",
        "2023-05-01",
        b"# Know Your Customer\n\nBanks must complete know your customer verification of "
        b"identity before opening accounts for new customers.",
    ),
}


class KeywordReranker(Reranker):
    """Deterministic stand-in for a cross-encoder: scores by keyword presence."""

    name = "keyword"
    model = "keyword"

    def __init__(self, keyword: str) -> None:
        self.keyword = keyword

    async def _score(self, query: str, passages: list[str]) -> list[float]:
        return [1.0 if self.keyword in p.lower() else 0.0 for p in passages]


class BrokenReranker(Reranker):
    name = "broken"
    model = "broken"

    async def _score(self, query: str, passages: list[str]) -> list[float]:
        raise ProviderError("broken", "down", transient=True)


@pytest.fixture
async def corpus(client: AsyncClient, app: FastAPI) -> dict[str, Any]:
    collection = (await client.post("/collections", json={"name": "Corpus"})).json()
    doc_ids = {}
    for name, (tag, day, content) in DOCS.items():
        accepted = (
            await client.post(
                f"/collections/{collection['id']}/documents",
                files={"file": (name, content)},
                data={"tags": tag, "doc_date": day},
            )
        ).json()
        doc_ids[name] = accepted["document_id"]
    while await app.state.test_worker.run_once():
        pass
    async with get_sessionmaker()() as session:
        row = await session.get(Collection, uuid.UUID(collection["id"]))
    return {"collection": row, "docs": doc_ids}


def retriever(reranker: Reranker | None = None) -> Retriever:
    return Retriever(get_sessionmaker(), get_embeddings(), reranker or NoopReranker())


def headings(result: Any) -> list[str]:
    return [c.heading_path[-1] for c in result.chunks]


async def test_vector_search_ranks_by_similarity(corpus: dict[str, Any]) -> None:
    result = await retriever().search(
        corpus["collection"], "deprived of life or personal liberty", mode="vector", top_k=3
    )
    assert headings(result)[0] == "Article 21"
    assert result.chunks[0].signals["vector_rank"] == 1
    assert 0 < result.chunks[0].signals["vector_sim"] <= 1


async def test_bm25_matches_exact_terms(corpus: dict[str, Any]) -> None:
    result = await retriever().search(corpus["collection"], "CRR", mode="bm25", top_k=5)
    assert headings(result) == ["CRR"]
    assert result.chunks[0].signals["bm25_rank"] == 1
    empty = await retriever().search(corpus["collection"], "zebra", mode="bm25")
    assert empty.chunks == []


async def test_hybrid_fuses_both_searches(corpus: dict[str, Any]) -> None:
    result = await retriever().search(
        corpus["collection"], "cash reserve ratio deposits", mode="hybrid", top_k=4
    )
    top = result.chunks[0]
    assert top.heading_path[-1] == "CRR"
    # Found by both searches, so it carries both searches' evidence.
    assert {"vector_rank", "bm25_rank", "rrf_score", "rrf_rank"} <= set(top.signals)
    assert {"embed", "vector", "bm25", "fuse", "total"} <= set(result.timings_ms)
    scores = [c.score for c in result.chunks]
    assert scores == sorted(scores, reverse=True)


async def test_rerank_reorders_candidates(corpus: dict[str, Any]) -> None:
    result = await retriever(KeywordReranker("customer")).search(
        corpus["collection"], "banks", mode="hybrid_rerank", top_k=3
    )
    assert result.chunks[0].document_title == "Know Your Customer"
    assert result.chunks[0].signals["rerank_rank"] == 1
    assert "rerank" in result.timings_ms


async def test_vector_rerank_skips_keyword_search(corpus: dict[str, Any]) -> None:
    result = await retriever(KeywordReranker("customer")).search(
        corpus["collection"], "banks", mode="vector_rerank", top_k=3
    )
    assert result.chunks[0].signals["rerank_rank"] == 1
    assert "rerank" in result.timings_ms and "bm25" not in result.timings_ms
    assert all("bm25_rank" not in c.signals for c in result.chunks)


async def test_reranker_failure_degrades_gracefully(corpus: dict[str, Any]) -> None:
    result = await retriever(BrokenReranker()).search(
        corpus["collection"], "repo rate", mode="hybrid_rerank"
    )
    assert result.degraded == ["rerank"]
    assert headings(result)[0] == "Repo rate"


@pytest.mark.parametrize("mode", ["vector", "bm25", "hybrid"])
async def test_tag_filter(corpus: dict[str, Any], mode: str) -> None:
    result = await retriever().search(
        corpus["collection"],
        "banks law person",
        mode=mode,  # type: ignore[arg-type]
        filters=RetrievalFilters(tags=["constitution"]),
    )
    assert result.chunks
    assert {c.document_title for c in result.chunks} == {"Fundamental Rights"}


async def test_date_and_document_filters(corpus: dict[str, Any]) -> None:
    recent = await retriever().search(
        corpus["collection"], "banks", mode="hybrid",
        filters=RetrievalFilters(date_from="2024-01-01"),
    )  # fmt: skip
    assert {c.document_title for c in recent.chunks} == {"Monetary Policy"}

    kyc_id = uuid.UUID(corpus["docs"]["kyc.md"])
    only_kyc = await retriever().search(
        corpus["collection"], "banks", mode="hybrid",
        filters=RetrievalFilters(document_ids=[kyc_id]),
    )  # fmt: skip
    assert {c.document_id for c in only_kyc.chunks} == {kyc_id}


async def test_near_duplicates_are_dropped(
    corpus: dict[str, Any], client: AsyncClient, app: FastAPI
) -> None:
    collection = corpus["collection"]
    # Same text as the KYC note apart from one word, so not a content-hash duplicate.
    content = DOCS["kyc.md"][2].replace(b"new customers", b"all new customers")
    await client.post(
        f"/collections/{collection.id}/documents", files={"file": ("kyc-copy.md", content)}
    )
    await app.state.test_worker.run_once()

    deduped = await retriever().search(collection, "know your customer verification", mode="bm25")
    raw = await retriever().search(
        collection, "know your customer verification", mode="bm25", dedupe=False
    )
    assert len(raw.chunks) == len(deduped.chunks) + 1


async def test_embedding_model_mismatch_is_refused(corpus: dict[str, Any]) -> None:
    collection = corpus["collection"]
    collection.embedding_model = "some-other-model"
    with pytest.raises(EmbeddingMismatchError):
        await retriever().search(collection, "repo rate", mode="hybrid")
    # BM25 doesn't use embeddings, so it still works.
    assert (await retriever().search(collection, "repo", mode="bm25")).chunks


async def test_search_endpoint(client: AsyncClient, app: FastAPI, corpus: dict[str, Any]) -> None:
    app.dependency_overrides[get_retriever] = lambda: retriever(KeywordReranker("liberty"))
    cid = corpus["collection"].id
    response = await client.post(
        f"/collections/{cid}/search",
        json={"query": "what rights does a person have", "top_k": 2},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["mode"] == "hybrid_rerank"
    assert body["hits"][0]["heading_path"] == ["Fundamental Rights", "Article 21"]
    assert len(body["hits"]) <= 2
    assert body["timings_ms"]["total"] > 0

    bad = await client.post(f"/collections/{cid}/search", json={"query": "x", "mode": "magic"})
    assert bad.status_code == 422
    missing = await client.post(f"/collections/{uuid.uuid4()}/search", json={"query": "x"})
    assert missing.status_code == 404
