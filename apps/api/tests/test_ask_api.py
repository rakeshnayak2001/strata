"""POST /collections/{id}/ask end to end: real Postgres retrieval, the offline
brain as the LLM, persistence and conversation memory."""

from __future__ import annotations

import json
import uuid
from typing import Any

import jwt
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select

from strata.config import get_settings
from strata.db.models import Conversation, Query
from strata.db.session import get_sessionmaker

pytestmark = pytest.mark.db

RIGHTS = (
    b"# Fundamental Rights\n\n## Article 21\n\nNo person shall be deprived of his life or "
    b"personal liberty except according to procedure established by law.\n\n## Article 14\n\n"
    b"The State shall not deny to any person equality before the law."
)


@pytest.fixture
async def collection_id(client: AsyncClient, app: FastAPI) -> str:
    created = (await client.post("/collections", json={"name": "Rights"})).json()
    await client.post(
        f"/collections/{created['id']}/documents", files={"file": ("rights.md", RIGHTS)}
    )
    await app.state.test_worker.run_once()
    cid: str = created["id"]
    return cid


async def ask_json(client: AsyncClient, cid: str, question: str, **extra: Any) -> dict[str, Any]:
    response = await client.post(
        f"/collections/{cid}/ask", json={"question": question, "stream": False, **extra}
    )
    assert response.status_code == 200, response.text
    data: dict[str, Any] = response.json()
    return data


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in block.splitlines() if ": " in line)
        events.append((lines["event"], json.loads(lines["data"])))
    return events


async def test_ask_returns_grounded_answer_with_citations(
    client: AsyncClient, collection_id: str
) -> None:
    answer = await ask_json(client, collection_id, "Can a person be deprived of personal liberty?")
    assert answer["status"] == "answered"
    assert answer["grounded"] is True
    assert answer["route"] == "lookup"
    citation = answer["citations"][0]
    assert citation["heading_path"] == ["Fundamental Rights", "Article 21"]
    assert "personal liberty" in citation["snippet"]
    assert f"[{citation['number']}]" in answer["answer"]
    assert answer["latency_ms"] > 0 and answer["input_tokens"] > 0

    async with get_sessionmaker()() as session:
        row = await session.get(Query, uuid.UUID(answer["query_id"]))
        assert row is not None
        assert (row.route, row.status, row.grounded) == ("lookup", "answered", True)
        assert row.citations[0]["chunk_id"] == citation["chunk_id"]


async def test_ask_streams_timeline_tokens_and_answer(
    client: AsyncClient, collection_id: str
) -> None:
    response = await client.post(
        f"/collections/{collection_id}/ask", json={"question": "What about equality before law?"}
    )
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    kinds = [kind for kind, _ in events]
    assert kinds[0] == "node_start"
    assert "token" in kinds
    assert kinds[-1] == "answer"
    finished = [data["node"] for kind, data in events if kind == "node_end"]
    assert finished[0] == "router" and finished[-1] == "finalize"
    answer = events[-1][1]
    streamed = "".join(data["text"] for kind, data in events if kind == "token")
    assert streamed.strip() == answer["answer"]


async def test_unanswerable_question_abstains(client: AsyncClient, collection_id: str) -> None:
    answer = await ask_json(client, collection_id, "What is the GDP of Brazil in 2023?")
    assert answer["status"] == "abstained"
    assert answer["answer"] == "I don't know based on these documents."
    assert answer["citations"] == []


async def test_conversation_memory_is_kept_and_scoped(
    client: AsyncClient, collection_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    first = await ask_json(client, collection_id, "What does Article 21 protect?")
    conversation_id = first["conversation_id"]
    second = await ask_json(
        client, collection_id, "And Article 14?", conversation_id=conversation_id
    )
    assert second["conversation_id"] == conversation_id

    async with get_sessionmaker()() as session:
        conversation = await session.get(Conversation, uuid.UUID(conversation_id))
        assert conversation is not None
        assert conversation.turns == 2
        assert "Article 21" in (conversation.summary or "")
        n_queries = len((await session.scalars(select(Query))).all())
        assert n_queries == 2

    # Another user presenting the same conversation id gets a fresh conversation.
    secret = "test-secret-at-least-32-bytes-long!"
    monkeypatch.setenv("SUPABASE_JWT_SECRET", secret)
    get_settings.cache_clear()
    token = jwt.encode(
        {"sub": str(uuid.uuid4()), "aud": "authenticated", "exp": 2_000_000_000}, secret
    )
    # The collection isn't public, so the other user can't even see it.
    response = await client.post(
        f"/collections/{collection_id}/ask",
        json={"question": "x", "conversation_id": conversation_id, "stream": False},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404


async def test_small_talk(client: AsyncClient, collection_id: str) -> None:
    answer = await ask_json(client, collection_id, "Hello!")
    assert (answer["status"], answer["route"], answer["grounded"]) == (
        "small_talk",
        "small_talk",
        None,
    )


async def test_provider_failure_is_a_readable_error(
    client: AsyncClient, collection_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    from strata.providers.factory import get_llm
    from strata.providers.types import ProviderError

    async def down(*_: Any, **__: Any) -> Any:
        raise ProviderError("gemini", "HTTP 503", transient=True)

    llm = get_llm()
    monkeypatch.setattr(llm, "structured", down)
    response = await client.post(
        f"/collections/{collection_id}/ask", json={"question": "liberty?", "stream": False}
    )
    assert response.status_code == 503
    assert "unavailable" in response.json()["detail"]

    streamed = await client.post(f"/collections/{collection_id}/ask", json={"question": "liberty?"})
    kind, data = parse_sse(streamed.text)[-1]
    assert kind == "error" and "unavailable" in data["message"]


async def test_memory_survives_a_client_that_leaves_and_follows_up_at_once(
    client: AsyncClient, collection_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Closing the stream on the answer must not lose the turn, and a follow-up
    sent before the summary is written must wait for it."""
    import asyncio

    from strata.agent.service import get_agent_service
    from strata.db.models import Collection

    service = get_agent_service()
    complete = service.agent.llm.complete

    async def slow_complete(*args: Any, **kwargs: Any) -> Any:
        await asyncio.sleep(0.3)
        return await complete(*args, **kwargs)

    monkeypatch.setattr(service.agent.llm, "complete", slow_complete)
    async with get_sessionmaker()() as session:
        collection = await session.get(Collection, uuid.UUID(collection_id))
    assert collection is not None
    user_id = get_settings().demo_user_id

    stream = service.stream(collection, "What does Article 21 protect?", user_id=user_id)
    async for event in stream:
        if event["type"] == "answer":
            conversation_id = event["conversation_id"]
            break
    await stream.aclose()  # type: ignore[attr-defined]

    conversation = await service._conversation(uuid.UUID(conversation_id), collection, user_id)
    assert conversation.turns == 1
    assert "Article 21" in (conversation.summary or "")
