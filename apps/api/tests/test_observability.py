"""Phase 7 end to end: semantic cache, traces, stats, rate limits, the
vector-space explorer and the eval API (real Postgres, offline brain)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select

from strata.api.ratelimit import RateLimiter, limiter
from strata.cache.semantic import SemanticCache, config_hash, key_terms
from strata.config import get_settings
from strata.db.models import Collection, SemanticCacheEntry
from strata.db.session import get_sessionmaker
from strata.evals.dataset import GoldenCase
from strata.evals.runner import CONFIGS, CaseResult, RunResult, save_run

pytestmark = pytest.mark.db

RIGHTS = (
    b"# Fundamental Rights\n\n## Article 21\n\nNo person shall be deprived of his life or "
    b"personal liberty except according to procedure established by law.\n\n## Article 14\n\n"
    b"The State shall not deny to any person equality before the law.\n\n## Article 17\n\n"
    b"Untouchability is abolished and its practice in any form is forbidden.\n\n## Article 24\n\n"
    b"No child below the age of fourteen years shall be employed to work in any factory."
)
QUESTION = "Can a person be deprived of personal liberty?"


@pytest.fixture
async def collection_id(client: AsyncClient, app: FastAPI) -> str:
    created = (await client.post("/collections", json={"name": "Rights"})).json()
    await client.post(
        f"/collections/{created['id']}/documents", files={"file": ("rights.md", RIGHTS)}
    )
    await app.state.test_worker.run_once()
    cid: str = created["id"]
    return cid


@pytest.fixture
def cache_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SEMANTIC_CACHE_ENABLED", "true")
    get_settings.cache_clear()


async def ask(client: AsyncClient, cid: str, question: str, **extra: Any) -> dict[str, Any]:
    response = await client.post(
        f"/collections/{cid}/ask", json={"question": question, "stream": False, **extra}
    )
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


async def cache_entries() -> int:
    async with get_sessionmaker()() as session:
        return int(await session.scalar(select(func.count()).select_from(SemanticCacheEntry)) or 0)


# --- semantic cache ----------------------------------------------------------------


async def test_repeated_question_is_served_from_cache(
    client: AsyncClient, collection_id: str, cache_on: None
) -> None:
    first = await ask(client, collection_id, QUESTION)
    assert first["grounded"] is True and first["cache_hit"] is False
    assert await cache_entries() == 1

    second = await ask(client, collection_id, QUESTION)
    assert second["cache_hit"] is True
    assert second["cached_question"] == QUESTION
    assert second["answer"] == first["answer"]
    assert second["citations"] == first["citations"]
    assert second["output_tokens"] == 0  # no LLM generation on a hit

    stats = (await client.get("/stats", params={"collection_id": collection_id})).json()
    assert stats["queries"] == 2 and stats["cache_hits"] == 1
    assert stats["cache_hit_rate"] == 0.5
    assert stats["cache_entries"] == 1
    assert stats["latency_saved_ms"] is not None


async def test_cache_skips_follow_ups_abstentions_and_other_modes(
    client: AsyncClient, collection_id: str, cache_on: None
) -> None:
    first = await ask(client, collection_id, QUESTION)
    # A follow-up in the same conversation depends on memory: never cached.
    follow_up = await ask(client, collection_id, QUESTION, conversation_id=first["conversation_id"])
    assert follow_up["cache_hit"] is False
    # A different retrieval config is a different cache key.
    other_mode = await ask(client, collection_id, QUESTION, mode="bm25")
    assert other_mode["cache_hit"] is False
    # Abstentions are never stored.
    before = await cache_entries()
    abstained = await ask(client, collection_id, "What is the GST rate on gold jewellery?")
    assert abstained["status"] == "abstained"
    assert await cache_entries() == before


async def test_new_documents_invalidate_the_cache(
    client: AsyncClient, app: FastAPI, collection_id: str, cache_on: None
) -> None:
    await ask(client, collection_id, QUESTION)
    assert await cache_entries() == 1
    await client.post(
        f"/collections/{collection_id}/documents",
        files={"file": ("more.md", b"# More\n\nArticle 32 lets citizens move the Supreme Court.")},
    )
    await app.state.test_worker.run_once()
    assert await cache_entries() == 0


async def test_cache_threshold_and_key(collection_id: str) -> None:
    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session:
        collection = await session.get(Collection, uuid.UUID(collection_id))
    assert collection is not None
    key = config_hash(collection, mode="hybrid_rerank", llm_model="m")
    assert key != config_hash(collection, mode="vector", llm_model="m")
    assert config_hash(
        collection, mode="hybrid", llm_model="m", user_id=uuid.uuid4()
    ) != config_hash(collection, mode="hybrid", llm_model="m", user_id=uuid.uuid4())
    assert key != config_hash(collection, mode="hybrid_rerank", llm_model="other")

    cache = SemanticCache(sessionmaker, threshold=0.95)
    question = "What is the retirement age of Supreme Court judges?"
    vector = [1.0] + [0.0] * 767
    await cache.store(
        collection.id, key, question, vector, {"answer": "a"}, revision=collection.content_revision
    )
    hit = await cache.lookup(
        collection.id, key, vector, "At what age do Supreme Court judges retire?"
    )
    assert hit is not None and hit.similarity == pytest.approx(1.0)
    # Same vector, different court: the key-term guard refuses it.
    other_court = "What is the retirement age of High Court judges?"
    assert await cache.lookup(collection.id, key, vector, other_court) is None
    # cos = 0.9 < 0.95: below the threshold.
    near = [0.9, (1 - 0.81) ** 0.5] + [0.0] * 766
    assert await cache.lookup(collection.id, key, near, question) is None
    assert await cache.lookup(collection.id, "other-key", vector, question) is None


def test_key_terms() -> None:
    assert key_terms("What does Article 21A say?") == {"article", "21a"}
    assert key_terms("Who appoints the Governor?") != key_terms("Who appoints the Chief Minister?")
    assert key_terms("How long is the President's term?") != key_terms(
        "How long is the Vice-President's term?"
    )
    assert key_terms("can children work in factories?") == frozenset()


# --- traces and stats -----------------------------------------------------------------


async def test_every_answer_has_a_trace_with_spans(client: AsyncClient, collection_id: str) -> None:
    answer = await ask(client, collection_id, QUESTION)
    assert answer["trace_id"]

    listed = (await client.get("/traces", params={"collection_id": collection_id})).json()
    assert [t["id"] for t in listed] == [answer["trace_id"]]
    assert listed[0]["question"] == QUESTION and listed[0]["outcome"] == "answered"

    trace = (await client.get(f"/traces/{answer['trace_id']}")).json()
    spans = trace["spans"]
    root = spans[0]
    assert root["name"] == "request" and root["attrs"]["route"] == "lookup"
    assert root["attrs"]["retrieved_chunk_ids"]
    names = [s["name"] for s in spans]
    for node in ("node:router", "node:retriever", "node:generator", "node:critic"):
        assert node in names
    assert any(n.startswith("retrieval:") for n in names)
    llm = [s for s in spans if s["kind"] == "llm"]
    assert llm and all(s["parent"] != "root" for s in llm)  # attached to their node
    assert all(s["start_ms"] >= 0 for s in spans)
    assert trace["input_tokens"] == answer["input_tokens"]

    assert (await client.get(f"/traces/{uuid.uuid4()}")).status_code == 404


# --- rate limits ------------------------------------------------------------------------


def test_token_bucket_allows_bursts_then_refills() -> None:
    now = [0.0]
    rl = RateLimiter(clock=lambda: now[0])
    assert all(rl.hit("ask", "ip:1", 3) is None for _ in range(3))
    retry = rl.hit("ask", "ip:1", 3)
    assert retry == pytest.approx(20.0)  # 3/min -> one token every 20s
    assert rl.hit("ask", "ip:2", 3) is None  # other callers are unaffected
    assert rl.hit("search", "ip:1", 3) is None  # and so are other buckets
    now[0] += 20.0
    assert rl.hit("ask", "ip:1", 3) is None
    assert rl.hit("ask", "ip:1", 0) is None  # 0 disables the limit


async def test_ask_is_rate_limited(
    client: AsyncClient, collection_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RATE_LIMIT_ASK_PER_MIN", "1")
    get_settings.cache_clear()
    limiter.reset()
    await ask(client, collection_id, QUESTION)
    response = await client.post(
        f"/collections/{collection_id}/ask", json={"question": QUESTION, "stream": False}
    )
    assert response.status_code == 429
    assert int(response.headers["retry-after"]) > 0
    limiter.reset()


async def test_production_sessions_and_keys() -> None:
    from starlette.requests import Request

    from strata.api.auth import Principal, get_principal
    from strata.api.ratelimit import client_key
    from strata.config import Settings

    settings = Settings(env="prod")

    def request(key: bytes) -> Request:
        return Request({"type": "http", "headers": [(b"x-strata-session", key)]})

    one = await get_principal(request(b"a"), settings)
    assert one == await get_principal(request(b"a"), settings)
    assert one != await get_principal(request(b"b"), settings)
    assert client_key(request(b"a"), Principal(one.user_id, False, "k1"), settings) != client_key(
        request(b"a"), Principal(one.user_id, False, "k2"), settings
    )


async def test_cache_replay(collection_id: str, cache_on: None) -> None:
    from strata.agent.service import get_agent_service
    from strata.evals.dataset import GoldenSet
    from strata.evals.replay import replay
    from strata.evals.runner import EVAL_USER_ID

    async with get_sessionmaker()() as session:
        collection = await session.get(Collection, uuid.UUID(collection_id))
        assert collection
        collection.user_id = EVAL_USER_ID
        await session.commit()
    case = GoldenCase(
        id="rights", type="keyword", question=QUESTION, expected_sources=["Article 21"]
    )
    rows = await replay(
        get_agent_service(), collection, GoldenSet(name="test", corpus="test", cases=[case])
    )
    assert [rows[m]["hit_rate"] for m in ("off", "cold", "warm")] == [0, 0, 1]


# --- eval API ---------------------------------------------------------------------------


async def test_eval_runs_api(client: AsyncClient) -> None:
    case = GoldenCase(id="c1", type="paraphrase", question="q", expected_sources=["Article 1"])
    run = RunResult(
        CONFIGS["hybrid"],
        "tiny",
        {"name": "x", "chunk_strategy": "recursive"},
        {"embedder": "e"},
        None,
        datetime.now(UTC),
        [CaseResult(case, [], {"hit@1": 1.0}, 12.0, passed=True)],
        metrics={"hit@1": 1.0, "n_cases": 1},
    )
    run_id = await save_run(get_sessionmaker(), run)

    runs = (await client.get("/evals/runs", params={"dataset": "tiny"})).json()
    assert runs[0]["id"] == str(run_id) and runs[0]["metrics"]["hit@1"] == 1.0
    detail = (await client.get(f"/evals/runs/{run_id}")).json()
    assert detail["cases"][0]["case_id"] == "c1" and detail["cases"][0]["passed"] is True


# --- explorer ------------------------------------------------------------------------


async def test_projection_and_query_point(client: AsyncClient, collection_id: str) -> None:
    projection = (await client.get(f"/collections/{collection_id}/projection")).json()
    points = projection["points"]
    assert len(points) >= 4
    assert {"x", "y", "z", "chunk_id", "doc", "heading"} <= set(points[0])
    assert len(projection["explained_variance"]) == 3
    assert projection["documents"][0]["title"]

    projected = (
        await client.post(
            f"/collections/{collection_id}/projection/query",
            json={"query": "personal liberty", "mode": "hybrid", "top_k": 3},
        )
    ).json()
    assert set(projected["point"]) == {"x", "y", "z"}
    assert projected["hits"][0]["rank"] == 1

    chunk = (await client.get(f"/chunks/{projected['hits'][0]['chunk_id']}")).json()
    assert chunk["content"] and chunk["document_title"]
    assert (await client.get(f"/chunks/{uuid.uuid4()}")).status_code == 404


@pytest.mark.parametrize("size", [1, 2, 3])
def test_small_cloud(size: int) -> None:
    import numpy as np

    from strata.api.routes.explore import pca_fit

    mean, basis, points, explained = pca_fit(np.eye(size, 768))
    assert points.shape == (size, 3)
    assert len(explained) == 3
    assert np.allclose(points, (np.eye(size, 768) - mean) @ basis.T)
    assert np.isfinite(points).all()


async def test_stale_answer_cannot_repopulate_cache(collection_id: str) -> None:
    from strata.cache.semantic import invalidate_collection

    sessions = get_sessionmaker()
    cid = uuid.UUID(collection_id)
    async with sessions() as db:
        original = await db.get_one(Collection, cid)
        revision = original.content_revision
        key = config_hash(original, mode="hybrid", llm_model="m")
    async with sessions() as db:
        await invalidate_collection(db, cid)
        await db.commit()
    cache = SemanticCache(sessions)
    await cache.store(
        cid, key, QUESTION, [1.0] + [0.0] * 767, {"answer": "stale"}, revision=revision
    )
    assert await cache_entries() == 0
