from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from strata.api.main import create_app
from strata.db.session import get_engine


@pytest.fixture
async def client() -> AsyncIterator[AsyncClient]:
    transport = ASGITransport(app=create_app())
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c
    await get_engine().dispose()
    get_engine.cache_clear()


async def test_healthz(client: AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


@pytest.mark.db
async def test_readyz_reports_database_and_providers(client: AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200, response.json()
    checks = response.json()["checks"]
    assert checks["database"]["pgvector"]
    assert checks["llm"] == {"ok": True, "provider": "fake", "model": "fake-llm"}


@pytest.mark.db
async def test_readyz_degraded_without_provider_key(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from strata.config import get_settings

    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()
    response = await client.get("/readyz")
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["checks"]["llm"]["error"]


@pytest.mark.db
async def test_schema_has_vector_and_fulltext_indexes() -> None:
    async with get_engine().connect() as conn:
        rows = await conn.execute(
            text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename = 'chunks'")
        )
        indexes: dict[str, str] = {name: ddl for name, ddl in rows.all()}
    await get_engine().dispose()
    get_engine.cache_clear()
    assert "USING hnsw (embedding vector_cosine_ops)" in indexes["ix_chunks_embedding_hnsw"]
    assert "USING gin (tsv)" in indexes["ix_chunks_tsv"]
