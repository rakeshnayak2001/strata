"""The MCP server, exercised through a real MCP client: in memory, over
Streamable HTTP (a real uvicorn socket) with API-key auth, and over stdio
(a real subprocess, the way Claude Desktop runs it)."""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from typing import Any

import httpx
import httpx2
import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from mcp.client.client import Client
from mcp.client.stdio import StdioServerParameters
from mcp.client.streamable_http import streamable_http_client

from strata.agent.service import get_agent_service
from strata.api.auth import Principal
from strata.config import get_settings
from strata.db.models import Collection
from strata.db.session import get_sessionmaker
from strata.mcp import server as mcp_server
from strata.mcp.server import StrataTools, build_mcp_server
from strata.retrieval.retriever import get_retriever

pytestmark = pytest.mark.db

RIGHTS = (
    b"# Fundamental Rights\n\n## Article 21\n\nNo person shall be deprived of his life or "
    b"personal liberty except according to procedure established by law.\n\n## Article 14\n\n"
    b"The State shall not deny to any person equality before the law."
)


@pytest.fixture
async def rights(client: AsyncClient, app: FastAPI) -> dict[str, Any]:
    created = (await client.post("/collections", json={"name": "Rights"})).json()
    await client.post(
        f"/collections/{created['id']}/documents", files={"file": ("rights.md", RIGHTS)}
    )
    await app.state.test_worker.run_once()
    data: dict[str, Any] = created
    return data


def make_tools(app: FastAPI) -> StrataTools:
    def wake() -> None:
        # Run queued ingestion jobs as the background worker would.
        async def drain() -> None:
            while await app.state.test_worker.run_once():
                pass

        asyncio.get_running_loop().create_task(drain())

    return StrataTools(get_settings(), get_sessionmaker(), get_retriever, get_agent_service, wake)


def demo_client(app: FastAPI) -> Client:
    """An in-memory MCP client acting as the demo user. Opened inside each test:
    the client's anyio task group must be entered and exited in one task."""
    demo = Principal(get_settings().demo_user_id, anonymous=True)
    return Client(build_mcp_server(make_tools(app), stdio_principal=demo))


async def test_tools_and_schemas(app: FastAPI, rights: dict[str, Any]) -> None:
    async with demo_client(app) as mcp:
        tools = {t.name: t for t in (await mcp.list_tools()).tools}
        assert set(tools) == {"list_collections", "search_knowledge", "ask", "ingest_url"}
        schema = tools["search_knowledge"].input_schema
        assert schema["required"] == ["query", "collection"]
        assert schema["properties"]["top_k"]["default"] == 8
        templates = (await mcp.list_resource_templates()).resource_templates
        assert [t.uri_template for t in templates] == ["strata://collections/{collection}"]


async def test_list_collections(app: FastAPI, rights: dict[str, Any]) -> None:
    async with demo_client(app) as mcp:
        result = await mcp.call_tool("list_collections", {})
        assert not result.is_error
        (collection,) = result.structured_content["result"]
        assert (collection["name"], collection["documents"]) == ("Rights", 1)


async def test_search_knowledge_by_name_returns_sourced_passages(
    app: FastAPI, rights: dict[str, Any]
) -> None:
    async with demo_client(app) as mcp:
        result = await mcp.call_tool(
            "search_knowledge", {"query": "personal liberty", "collection": "rights", "top_k": 2}
        )
        assert not result.is_error
        data = result.structured_content
        assert data is not None
        top = data["passages"][0]
        assert top["section"] == "Fundamental Rights > Article 21"
        assert "personal liberty" in top["text"]
        assert top["source"] == "rights.md"


async def test_ask_returns_answer_with_sources_and_follow_up(
    app: FastAPI, rights: dict[str, Any]
) -> None:
    async with demo_client(app) as mcp:
        result = await mcp.call_tool(
            "ask",
            {"question": "Can a person be deprived of personal liberty?", "collection": "Rights"},
        )
        assert not result.is_error
        data = result.structured_content
        assert data is not None
        assert data["status"] == "answered" and data["grounded"] is True
        assert data["sources"][0]["section"] == "Fundamental Rights > Article 21"
        follow_up = await mcp.call_tool(
            "ask",
            {"question": "And equality?", "collection": "Rights",
             "conversation_id": data["conversation_id"]},
        )  # fmt: skip
        assert follow_up.structured_content["conversation_id"] == data["conversation_id"]


async def test_unknown_collection_is_a_readable_tool_error(
    app: FastAPI, rights: dict[str, Any]
) -> None:
    async with demo_client(app) as mcp:
        result = await mcp.call_tool("search_knowledge", {"query": "x", "collection": "nope"})
        assert result.is_error
        message = result.content[0].text  # type: ignore[union-attr]
        assert "no collection 'nope'" in message and "Rights" in message


async def test_collection_resource(app: FastAPI, rights: dict[str, Any]) -> None:
    async with demo_client(app) as mcp:
        result = await mcp.read_resource("strata://collections/rights")
        text = result.contents[0].text  # type: ignore[union-attr]
        assert text.startswith("# Rights")
        assert "rights.md" in text or "Fundamental Rights" in text


async def test_ingest_url_indexes_the_page(
    app: FastAPI, rights: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with demo_client(app) as mcp:
        from strata.ingestion import pipeline
        from strata.ingestion.fetch import FetchedPage

        async def public(_url: str) -> None:
            return None

        async def fake_fetch(url: str, **_: Any) -> FetchedPage:
            html = (
                "<html><head><title>Article 32</title></head><body><article><h1>Article 32</h1>"
                "<p>The right to move the Supreme Court for the enforcement of the rights "
                "conferred by this Part is guaranteed by the Constitution of India.</p>"
                "</article></body></html>"
            )
            return FetchedPage(url, "text/html", html.encode())

        monkeypatch.setattr(mcp_server, "assert_public_url", public)
        monkeypatch.setattr(pipeline, "fetch_url", fake_fetch)
        result = await mcp.call_tool(
            "ingest_url",
            {"url": "https://example.com/art32", "collection": "Rights", "wait_seconds": 10},
        )
        data = result.structured_content
        assert data is not None, result.content
        assert (data["status"], data["stage"]) == ("done", "indexed")
        assert data["chunks"] >= 1

        found = await mcp.call_tool(
            "search_knowledge", {"query": "move the Supreme Court", "collection": "Rights"}
        )
        assert "Supreme Court" in found.structured_content["passages"][0]["text"]


async def test_ingest_url_refuses_private_addresses(app: FastAPI, rights: dict[str, Any]) -> None:
    async with demo_client(app) as mcp:
        result = await mcp.call_tool(
            "ingest_url", {"url": "http://127.0.0.1:5432/", "collection": "Rights"}
        )
        assert result.is_error
        assert "not allowed" in result.content[0].text  # type: ignore[union-attr]


async def test_public_collections_are_read_only(app: FastAPI, rights: dict[str, Any]) -> None:
    async with get_sessionmaker()() as session:
        session.add(
            Collection(user_id=uuid.uuid4(), name="Demo", slug="demo", chunk_strategy="recursive",
                       chunk_params={}, embedding_model="fake-embedding", is_public=True)
        )  # fmt: skip
        await session.commit()
    visitor = Principal(uuid.uuid4(), anonymous=False)
    async with Client(build_mcp_server(make_tools(app), stdio_principal=visitor)) as client:
        names = [c["name"] for c in (await client.call_tool("list_collections", {}))
                 .structured_content["result"]]  # fmt: skip
        assert names == ["Demo"]  # not someone else's private "Rights"
        result = await client.call_tool(
            "ingest_url", {"url": "https://example.com/", "collection": "Demo"}
        )
        assert result.is_error and "read-only" in result.content[0].text  # type: ignore[union-attr]


# --- Streamable HTTP + API keys ------------------------------------------------------


async def create_api_key(client: AsyncClient) -> str:
    response = await client.post("/api-keys", json={"name": "Claude Desktop"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["key"].startswith("sk_strata_") and body["prefix"] == body["key"][:14]
    key: str = body["key"]
    return key


async def http_client(url: str, key: str | None) -> Client:
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    transport = streamable_http_client(
        f"{url}/mcp/", http_client=httpx2.AsyncClient(headers=headers, timeout=30)
    )
    return Client(transport)


async def test_http_transport_with_api_key(
    client: AsyncClient, rights: dict[str, Any], live_url: str
) -> None:
    key = await create_api_key(client)
    async with await http_client(live_url, key) as mcp:
        result = await mcp.call_tool(
            "search_knowledge", {"query": "equality", "collection": "rights"}
        )
        assert not result.is_error
        assert result.structured_content["passages"]

    listed = (await client.get("/api-keys")).json()
    assert listed[0]["last_used_at"] is not None
    assert "key" not in listed[0]  # plaintext is never shown again


async def test_http_rejects_bad_and_revoked_keys(client: AsyncClient, live_url: str) -> None:
    async with httpx.AsyncClient(trust_env=False) as raw:
        bad = await raw.post(
            f"{live_url}/mcp/",
            headers={"Authorization": "Bearer sk_strata_not-a-real-key"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
    assert bad.status_code == 401
    assert bad.headers["www-authenticate"].startswith("Bearer")

    key = await create_api_key(client)
    key_id = (await client.get("/api-keys")).json()[0]["id"]
    assert (await client.delete(f"/api-keys/{key_id}")).status_code == 204
    async with httpx.AsyncClient(trust_env=False) as raw:
        revoked = await raw.post(
            f"{live_url}/mcp/",
            headers={"Authorization": f"Bearer {key}"},
            json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
        )
    assert revoked.status_code == 401


async def test_http_without_key_acts_as_the_demo_user(
    client: AsyncClient, rights: dict[str, Any], live_url: str
) -> None:
    # In dev, anonymous = the demo user, who owns the collections created above.
    async with await http_client(live_url, None) as mcp:
        result = await mcp.call_tool("list_collections", {})
        assert [c["name"] for c in result.structured_content["result"]] == ["Rights"]


# --- stdio (a real subprocess, as Claude Desktop runs it) -----------------------------


async def test_stdio_transport(client: AsyncClient, rights: dict[str, Any]) -> None:
    key = await create_api_key(client)
    env = {
        **{k: v for k, v in os.environ.items() if k in ("PATH", "HOME", "DATABASE_URL")},
        "LLM_PROVIDER": "fake",
        "EMBEDDING_PROVIDER": "fake",
        "RERANKER": "none",
        "STRATA_API_KEY": key,
    }
    params = StdioServerParameters(command=sys.executable, args=["-m", "strata.mcp"], env=env)
    async with Client(params) as mcp:
        result = await mcp.call_tool(
            "ask", {"question": "What does Article 14 say about equality?", "collection": "rights"}
        )
        assert not result.is_error, result.content
        data = result.structured_content
        assert data is not None
        assert data["status"] == "answered"
        assert "equality" in data["answer"].lower()
