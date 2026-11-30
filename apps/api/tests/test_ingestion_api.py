"""End to end: HTTP upload → job → worker → chunks in Postgres, plus SSE and access control."""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

import jwt
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import func, select, text

from strata.config import get_settings
from strata.db.models import Chunk, Collection, Document, Job
from strata.db.session import get_sessionmaker
from strata.ingestion.worker import IngestionWorker
from strata.providers.types import EmbeddingResult, ProviderError

pytestmark = pytest.mark.db

MARKDOWN = b"""# Reserve Bank Guide

## Repo rate

The repo rate is the rate at which the Reserve Bank lends to commercial banks.
It is the main tool of monetary policy.

## Cash reserve ratio

Banks must keep a share of deposits with the Reserve Bank as cash reserves.
"""


def worker(app: FastAPI) -> IngestionWorker:
    w: IngestionWorker = app.state.test_worker
    return w


async def create_collection(client: AsyncClient, **chunking: Any) -> dict[str, Any]:
    body: dict[str, Any] = {"name": f"Test {uuid.uuid4().hex[:6]}"}
    if chunking:
        body["chunking"] = chunking
    response = await client.post("/collections", json=body)
    assert response.status_code == 201, response.text
    data: dict[str, Any] = response.json()
    return data


async def upload(client: AsyncClient, collection_id: str, content: bytes, name: str) -> Any:
    response = await client.post(
        f"/collections/{collection_id}/documents",
        files={"file": (name, content)},
        data={"tags": "rbi, Policy,rbi"},
    )
    assert response.status_code == 202, response.text
    return response.json()


async def test_upload_is_parsed_chunked_embedded_and_indexed(
    client: AsyncClient, app: FastAPI
) -> None:
    collection = await create_collection(client)
    accepted = await upload(client, collection["id"], MARKDOWN, "guide.md")

    job = (await client.get(f"/jobs/{accepted['job_id']}")).json()
    assert (job["status"], job["stage"]) == ("queued", "queued")

    assert await worker(app).run_once() is True

    job = (await client.get(f"/jobs/{accepted['job_id']}")).json()
    assert (job["status"], job["stage"], job["progress"]) == ("done", "indexed", 1.0)
    assert job["result"]["chunks"] == 2

    (doc,) = (await client.get(f"/collections/{collection['id']}/documents")).json()
    assert doc["status"] == "indexed"
    assert doc["title"] == "Reserve Bank Guide"
    assert doc["tags"] == ["rbi", "policy"]
    assert doc["chunk_count"] == 2

    async with get_sessionmaker()() as session:
        chunks = (await session.scalars(select(Chunk).order_by(Chunk.ordinal))).all()
        assert [c.metadata_["heading_path"] for c in chunks] == [
            ["Reserve Bank Guide", "Repo rate"],
            ["Reserve Bank Guide", "Cash reserve ratio"],
        ]
        assert chunks[0].metadata_["strategy"] == "recursive"
        assert all(c.embedding is not None and len(c.embedding) == 768 for c in chunks)
        # The generated tsvector column makes chunks full-text searchable immediately.
        hits = await session.scalar(
            select(func.count())
            .select_from(Chunk)
            .where(Chunk.tsv.op("@@")(func.plainto_tsquery("english", "monetary policy")))
        )
        assert hits == 1
        blob = await session.scalar(select(Job.input_blob))
        assert blob is None  # upload bytes are dropped once processed

    listed = (await client.get(f"/collections/{collection['id']}")).json()
    assert (listed["document_count"], listed["chunk_count"]) == (1, 2)


async def test_duplicate_content_is_skipped(client: AsyncClient, app: FastAPI) -> None:
    collection = await create_collection(client)
    first = await upload(client, collection["id"], MARKDOWN, "guide.md")
    await worker(app).run_once()
    # Same text, different whitespace and file name.
    second = await upload(client, collection["id"], MARKDOWN.replace(b"\n\n", b"\n\n\n"), "c.md")
    await worker(app).run_once()

    job = (await client.get(f"/jobs/{second['job_id']}")).json()
    assert (job["status"], job["stage"]) == ("done", "duplicate")
    assert job["result"]["duplicate_of"] == first["document_id"]
    docs = (await client.get(f"/collections/{collection['id']}/documents")).json()
    assert [d["id"] for d in docs] == [first["document_id"]]


async def test_fixed_chunking_collection(client: AsyncClient, app: FastAPI) -> None:
    collection = await create_collection(client, strategy="fixed", chunk_size=50, overlap=10)
    assert collection["chunk_strategy"] == "fixed"
    assert collection["chunk_params"] == {"chunk_size": 50, "overlap": 10}
    long_text = b"\n\n".join(b"Paragraph %d about liquidity and credit." % i for i in range(40))
    accepted = await upload(client, collection["id"], long_text, "notes.txt")
    await worker(app).run_once()
    job = (await client.get(f"/jobs/{accepted['job_id']}")).json()
    assert job["result"]["chunks"] >= 5


async def test_unparseable_file_fails_without_retry(client: AsyncClient, app: FastAPI) -> None:
    collection = await create_collection(client)
    accepted = await upload(client, collection["id"], b"%PDF-garbage", "broken.pdf")
    await worker(app).run_once()
    job = (await client.get(f"/jobs/{accepted['job_id']}")).json()
    assert job["status"] == "failed"
    assert "not a valid PDF" in job["error"]
    (doc,) = (await client.get(f"/collections/{collection['id']}/documents")).json()
    assert doc["status"] == "failed"
    assert await worker(app).run_once() is False  # not requeued


async def test_transient_provider_error_is_retried(
    client: AsyncClient, app: FastAPI, monkeypatch: pytest.MonkeyPatch
) -> None:
    collection = await create_collection(client)
    accepted = await upload(client, collection["id"], MARKDOWN, "guide.md")
    w = worker(app)

    async def rate_limited(texts: list[str], kind: str) -> EmbeddingResult:
        raise ProviderError("fake", "HTTP 429", transient=True)

    monkeypatch.setattr(w.embedder, "_embed", rate_limited)
    monkeypatch.setattr(w.embedder, "max_retries", 1)
    await w.run_once()

    job = (await client.get(f"/jobs/{accepted['job_id']}")).json()
    assert (job["status"], job["error"]) == ("queued", "[fake] HTTP 429")
    async with get_sessionmaker()() as session:
        attempts, run_after_s = (
            await session.execute(
                text("SELECT attempts, extract(epoch FROM run_after - now()) FROM jobs")
            )
        ).one()
    assert attempts == 1
    assert run_after_s > 5  # backed off, not immediately runnable


@pytest.fixture
async def live_url(app: FastAPI) -> AsyncIterator[str]:
    """Serve the app over a real socket. httpx's in-process ASGI transport
    buffers whole responses, so streaming can only be tested this way."""
    import socket

    import uvicorn

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="warning", lifespan="off"))
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 - uvicorn exposes a flag, not an event
        await asyncio.sleep(0.02)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    await task


async def test_sse_streams_progress_until_indexed(
    client: AsyncClient, app: FastAPI, live_url: str
) -> None:
    collection = await create_collection(client)
    accepted = await upload(client, collection["id"], MARKDOWN, "guide.md")

    events: list[dict[str, Any]] = []
    started = asyncio.Event()

    async def read_stream() -> None:
        async with (
            AsyncClient(base_url=live_url, trust_env=False) as live,
            live.stream("GET", accepted["events_url"]) as response,
        ):
            assert response.headers["content-type"].startswith("text/event-stream")
            async for line in response.aiter_lines():
                if line.startswith("data: "):
                    events.append(json.loads(line[6:]))
                    started.set()

    reader = asyncio.create_task(read_stream())
    await asyncio.wait_for(started.wait(), 5)
    await worker(app).run_once()
    await asyncio.wait_for(reader, 5)

    stages = [e["stage"] for e in events]
    assert stages[0] == "queued"
    assert stages[-1] == "indexed"
    assert {"parsing", "chunking", "embedding"} <= set(stages)
    progress = [e["progress"] for e in events]
    assert progress == sorted(progress)


async def test_sse_for_finished_job_closes_immediately(client: AsyncClient, app: FastAPI) -> None:
    collection = await create_collection(client)
    accepted = await upload(client, collection["id"], MARKDOWN, "guide.md")
    await worker(app).run_once()
    response = await client.get(accepted["events_url"])
    assert response.text.count("event: job") == 1
    assert '"indexed"' in response.text


async def test_rejects_unsupported_and_oversized_uploads(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    collection = await create_collection(client)
    url = f"/collections/{collection['id']}/documents"
    response = await client.post(url, files={"file": ("deck.pptx", b"x")})
    assert response.status_code == 415
    monkeypatch.setenv("MAX_UPLOAD_MB", "1")
    get_settings.cache_clear()
    response = await client.post(url, files={"file": ("big.txt", b"x" * (1024 * 1024 + 1))})
    assert response.status_code == 413


async def test_unsafe_url_job_fails(client: AsyncClient, app: FastAPI) -> None:
    collection = await create_collection(client)
    response = await client.post(
        f"/collections/{collection['id']}/documents/url", json={"url": "http://127.0.0.1:8000/x"}
    )
    assert response.status_code == 202
    await worker(app).run_once()
    job = (await client.get(f"/jobs/{response.json()['job_id']}")).json()
    assert job["status"] == "failed"
    assert "not allowed" in job["error"] or "non-public" in job["error"]


async def test_delete_document_cascades_to_chunks(client: AsyncClient, app: FastAPI) -> None:
    collection = await create_collection(client)
    accepted = await upload(client, collection["id"], MARKDOWN, "guide.md")
    await worker(app).run_once()
    assert (await client.delete(f"/documents/{accepted['document_id']}")).status_code == 204
    async with get_sessionmaker()() as session:
        assert await session.scalar(select(func.count()).select_from(Chunk)) == 0
    assert (await client.delete(f"/collections/{collection['id']}")).status_code == 204


# --- access control -------------------------------------------------------------------


def _token(sub: uuid.UUID, secret: str = "test-secret-at-least-32-bytes-long!") -> str:
    claims = {"sub": str(sub), "aud": "authenticated", "exp": int(time.time()) + 600}
    return jwt.encode(claims, secret, algorithm="HS256")


@pytest.fixture
def jwt_secret(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setenv("SUPABASE_JWT_SECRET", "test-secret-at-least-32-bytes-long!")
    get_settings.cache_clear()
    return "test-secret-at-least-32-bytes-long!"


async def test_users_cannot_see_each_others_collections(
    client: AsyncClient, jwt_secret: str
) -> None:
    alice = {"Authorization": f"Bearer {_token(uuid.uuid4())}"}
    bob = {"Authorization": f"Bearer {_token(uuid.uuid4())}"}
    created = await client.post("/collections", json={"name": "Private"}, headers=alice)
    cid = created.json()["id"]
    assert (await client.get(f"/collections/{cid}", headers=alice)).status_code == 200
    assert (await client.get(f"/collections/{cid}", headers=bob)).status_code == 404
    assert (await client.get("/collections", headers=bob)).json() == []


async def test_invalid_token_is_rejected(client: AsyncClient, jwt_secret: str) -> None:
    bad = {"Authorization": f"Bearer {_token(uuid.uuid4(), secret='wrong')}"}
    assert (await client.get("/collections", headers=bad)).status_code == 401


async def test_public_collection_is_readable_but_read_only(
    client: AsyncClient, jwt_secret: str
) -> None:
    settings = get_settings()
    async with get_sessionmaker()() as session:
        demo = Collection(
            user_id=settings.demo_user_id,
            name="Demo",
            slug="demo",
            chunk_strategy="recursive",
            chunk_params={},
            embedding_model="fake-embedding",
            is_public=True,
        )
        session.add(demo)
        await session.commit()
        demo_id = demo.id

    visitor = {"Authorization": f"Bearer {_token(uuid.uuid4())}"}
    listed = (await client.get("/collections", headers=visitor)).json()
    assert [c["name"] for c in listed] == ["Demo"]
    response = await client.post(
        f"/collections/{demo_id}/documents", files={"file": ("a.md", b"# x")}, headers=visitor
    )
    assert response.status_code == 403


async def test_anonymous_writes_blocked_in_production(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ENV", "prod")
    get_settings.cache_clear()
    response = await client.post("/collections", json={"name": "Nope"})
    assert response.status_code == 401
    assert (await client.get("/collections")).status_code == 200


async def test_document_rows_exist_before_processing(client: AsyncClient) -> None:
    collection = await create_collection(client)
    await upload(client, collection["id"], MARKDOWN, "guide.md")
    async with get_sessionmaker()() as session:
        doc = await session.scalar(select(Document))
        assert doc is not None
        assert (doc.status, doc.content_hash) == ("queued", None)
