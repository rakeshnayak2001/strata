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
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/strata"
)

from strata.config import get_settings
from strata.db import session as db_session
from strata.providers import factory


def _clear_caches() -> None:
    get_settings.cache_clear()
    factory.get_llm.cache_clear()
    factory.get_embeddings.cache_clear()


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


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    if not any(item.get_closest_marker("db") for item in items):
        return
    reachable = asyncio.run(_db_reachable())
    db_session.get_engine.cache_clear()  # engine was bound to that temporary loop
    if reachable:
        return
    skip = pytest.mark.skip(reason="Postgres with pgvector not reachable at DATABASE_URL")
    for item in items:
        if item.get_closest_marker("db"):
            item.add_marker(skip)


# --- database / app fixtures ----------------------------------------------------

from collections.abc import AsyncIterator  # noqa: E402

from httpx import ASGITransport, AsyncClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

TABLES = (
    "collections, documents, chunks, jobs, queries, traces, semantic_cache, api_keys, conversations"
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
    async with application.router.lifespan_context(application):
        application.state.test_worker = IngestionWorker(
            db_session.get_sessionmaker(), factory.get_embeddings()
        )
        yield application


@pytest.fixture
async def client(app: object) -> AsyncIterator[AsyncClient]:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:  # type: ignore[arg-type]
        yield c
