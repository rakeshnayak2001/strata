from __future__ import annotations

import asyncio
import os
from collections.abc import Iterator

import pytest

# Tests never touch real providers unless a test opts in explicitly.
os.environ.setdefault("ENV", "test")
os.environ["LLM_PROVIDER"] = "fake"
os.environ["EMBEDDING_PROVIDER"] = "fake"
os.environ["RERANKER"] = "none"
# Rate limits are tested on their own; everywhere else they would only add flakiness.
os.environ["RATE_LIMIT_ASK_PER_MIN"] = "0"
os.environ["RATE_LIMIT_SEARCH_PER_MIN"] = "0"
os.environ["RATE_LIMIT_INGEST_PER_MIN"] = "0"
# Off unless a test enables it, so asking the same question twice runs the agent twice.
os.environ["SEMANTIC_CACHE_ENABLED"] = "false"
# Voice tests pass in their own fake providers.
os.environ["STT_PROVIDER"] = os.environ["TTS_PROVIDER"] = ""
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/strata"
)

from strata.config import get_settings
from strata.db import session as db_session
from strata.providers import factory
from strata.voice import factory as voice_factory


def _clear_caches() -> None:
    get_settings.cache_clear()
    factory.get_llm.cache_clear()
    factory.get_embeddings.cache_clear()
    voice_factory.get_stt.cache_clear()
    voice_factory.get_tts.cache_clear()


@pytest.fixture(autouse=True)
def fresh_settings() -> Iterator[None]:
    _clear_caches()
    yield
    _clear_caches()


async def _db_reachable() -> bool:
    try:
        result = await db_session.check_database()
        return bool(result["ok"])
    except Exception:
        return False
    finally:
        # The probe runs in a throwaway event loop: close its connections there.
        await db_session.get_engine().dispose()


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if not any(item.get_closest_marker("db") for item in items):
        return
    reachable = asyncio.run(_db_reachable())
    db_session.get_engine.cache_clear()  # engine was bound to that temporary loop
    db_session.get_sessionmaker.cache_clear()
    if reachable:
        return
    skip = pytest.mark.skip(reason="Postgres with pgvector not reachable at DATABASE_URL")
    for item in items:
        if item.get_closest_marker("db"):
            item.add_marker(skip)


# --- database / app fixtures ----------------------------------------------------

from collections.abc import AsyncIterator  # noqa: E402
from typing import Any  # noqa: E402

from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

TABLES = (
    "collections, documents, chunks, jobs, queries, traces, semantic_cache, api_keys, "
    "conversations, eval_runs"
)


@pytest.fixture
async def db() -> AsyncIterator[None]:
    """Empty tables before the test; dispose the engine (bound to this loop) after."""
    async with db_session.get_engine().begin() as conn:
        await conn.execute(text(f"TRUNCATE {TABLES} CASCADE"))
    yield
    await db_session.get_engine().dispose()
    db_session.get_engine.cache_clear()
    db_session.get_sessionmaker.cache_clear()


@pytest.fixture
async def app(db: None, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[object]:
    """The app with its lifespan running, but no background worker: tests
    drive the worker explicitly with `run_once()` so they are deterministic."""
    monkeypatch.setenv("WORKER_ENABLED", "false")
    get_settings.cache_clear()
    from strata.api.main import create_app
    from strata.ingestion.worker import IngestionWorker

    application = create_app()
    # The lifespan holds anyio task groups (the MCP session manager), which must
    # be entered and exited in the same task, so it runs in a task of its own.
    started, stop = asyncio.Event(), asyncio.Event()

    async def run_lifespan() -> None:
        async with application.router.lifespan_context(application):
            started.set()
            await stop.wait()

    task = asyncio.create_task(run_lifespan())
    await started.wait()
    application.state.test_worker = IngestionWorker(
        db_session.get_sessionmaker(), factory.get_embeddings()
    )
    yield application
    stop.set()
    await task


@pytest.fixture
async def client(app: object) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:  # type: ignore[arg-type]
        yield c


@pytest.fixture
async def live_url(app: Any) -> AsyncIterator[str]:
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
