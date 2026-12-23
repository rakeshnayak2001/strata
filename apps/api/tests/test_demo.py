"""Real Postgres demo provisioning, access controls and job isolation."""

from functools import partial
from pathlib import Path

import pytest
from httpx import AsyncClient
from sqlalchemy import select, update

from strata.config import get_settings
from strata.db.models import Document, Job
from strata.db.session import get_sessionmaker
from strata.demo.corpus import ensure_collection, ingest_markdown_dir
from strata.ingestion.chunkers import RecursiveConfig
from strata.providers.factory import get_embeddings

pytestmark = pytest.mark.db


async def test_demo_is_read_only_and_idempotent(client: AsyncClient, tmp_path: Path) -> None:
    sessions = get_sessionmaker()
    embedder = get_embeddings()
    private = (await client.post("/collections", json={"name": "Private"})).json()
    await client.post(
        f"/collections/{private['id']}/documents", files={"file": ("work.md", b"Other work")}
    )
    async with sessions() as db:
        collection = await ensure_collection(
            db,
            user_id=get_settings().demo_user_id,
            name="Demo",
            chunking=RecursiveConfig(),
            embedding_model=embedder.model,
            is_public=True,
        )
    file = tmp_path / "demo.md"
    file.write_text("# Public\n\nPublic evidence.", encoding="utf-8")
    first = await ingest_markdown_dir(sessions, collection, tmp_path, embedder)
    second = await ingest_markdown_dir(sessions, collection, tmp_path, embedder)
    assert first.documents == second.documents == 1 and second.queued == 0
    async with sessions() as db:
        assert await db.scalar(select(Job.id).where(Job.status == "queued"))
    url = f"/collections/{collection.id}"
    docs = (await client.get(url + "/documents")).json()
    assert (await client.delete(f"/documents/{docs[0]['id']}")).status_code == 403
    assert (
        await client.post(url + "/documents", files={"file": ("a.txt", b"x")})
    ).status_code == 403
    assert (await client.delete(url)).status_code == 403
    file.write_text("New edition", encoding="utf-8")
    with pytest.raises(ValueError, match="changed"):
        await ingest_markdown_dir(sessions, collection, tmp_path, embedder)
    # Another embedding model would mean a rebuild, which a working demo refuses.
    other_model = partial(
        ensure_collection,
        user_id=get_settings().demo_user_id,
        name="Demo",
        chunking=RecursiveConfig(),
        embedding_model="another-model",
        is_public=True,
    )
    async with sessions() as db:
        with pytest.raises(ValueError, match="recreate"):
            await other_model(db)
        await db.execute(
            update(Document).where(Document.collection_id == collection.id).values(status="failed")
        )
        await db.commit()
        rebuilt = await other_model(db)  # nothing in it works, so nothing is lost
        assert rebuilt.id != collection.id
        await db.delete(rebuilt)
        await db.commit()


async def test_export_omits_prompt(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import MagicMock

    from strata.observability import export

    tracer = MagicMock()
    monkeypatch.setattr(export, "exporter", lambda: tracer)
    export.export_trace(
        1,
        [
            dict(
                id="root",
                name="ask",
                status="ok",
                start_ms=0,
                duration_ms=5,
                attrs={"question": "private", "input_tokens": 2},
            )
        ],
    )
    attrs = tracer.start_span.call_args.kwargs["attributes"]
    assert attrs == {"input_tokens": 2}
    tracer.start_span.return_value.end.assert_called_once()


async def test_production_guest(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ENV", "prod")
    get_settings.cache_clear()
    try:
        from strata.api.auth import authenticate

        settings = get_settings()
        guest = await authenticate(None, settings)
        assert guest.anonymous and guest.user_id != settings.demo_user_id
        assert (await client.get("/capabilities")).json() == {
            "can_write": False,
            "quotes_only": True,
        }
        assert (await client.post("/collections", json={"name": "Forbidden"})).status_code == 401
        assert (await client.post("/api-keys", json={"name": "Forbidden"})).status_code == 401
    finally:
        get_settings.cache_clear()


async def test_article_lookup_on_full_demo(client: AsyncClient) -> None:
    from strata.demo.__main__ import DEMO_DIR
    from strata.retrieval.terms import numbered_references

    assert numbered_references("Article 21A and section 1.2.") == {"article 21a", "section 1.2"}
    embedder = get_embeddings()
    sessions = get_sessionmaker()
    async with sessions() as db:
        collection = await ensure_collection(
            db,
            user_id=get_settings().demo_user_id,
            name="Demo",
            chunking=RecursiveConfig(),
            embedding_model=embedder.model,
            is_public=True,
        )
    await ingest_markdown_dir(sessions, collection, DEMO_DIR, embedder)
    for article, phrase in [("21", "personal liberty"), ("21A", "education")]:
        response = await client.post(
            f"/collections/{collection.id}/ask",
            json={"question": f"What does Article {article} protect?", "stream": False},
        )
        assert response.status_code == 200
        answer = response.json()
        assert phrase in answer["answer"].lower()
        assert all(
            c["heading_path"][-1].startswith(f"Article {article}.") for c in answer["citations"]
        )
