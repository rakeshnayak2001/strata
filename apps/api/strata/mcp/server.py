"""Strata as an MCP server: tools and resources over the same services the
REST API uses, so Claude Desktop, Cursor or any MCP client gets exactly the
retrieval and agent behaviour the web app has.

Tools
    list_collections()                       collections the caller can read
    search_knowledge(query, collection, top_k)  ranked chunks with sources
    ask(question, collection, conversation_id)  agent answer with citations
    ingest_url(url, collection, wait_seconds)    fetch, chunk and index a page

Resources
    strata://collections/{collection}        one collection: description + documents

(The list itself is a tool, not a static resource: a static resource gets no
request context in the SDK, so it couldn't know whose collections to list.)

Identity: over Streamable HTTP, `ApiKeyMiddleware` (strata/mcp/http.py) puts
the caller's Principal on the request scope. Over stdio there is no request,
so the server acts as the owner of the STRATA_API_KEY it was started with.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from typing import TypeVar

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ResourceError, ToolError
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from strata.agent.service import AgentService
from strata.api.auth import Principal
from strata.config import Settings
from strata.db.models import Collection, Document, Job
from strata.ingestion.fetch import UnsafeURLError, assert_public_url
from strata.ingestion.jobs import TERMINAL_STATUSES
from strata.ingestion.service import enqueue_document, url_document
from strata.providers.types import ProviderError
from strata.retrieval.retriever import Retriever
from strata.retrieval.types import RetrievalMode

PRINCIPAL_SCOPE_KEY = "strata_principal"
T = TypeVar("T")

INSTRUCTIONS = """Strata is a knowledge base over the user's documents.
Use `list_collections` to see what exists. Use `search_knowledge` to get the
most relevant passages (with sources) for a query, when you want to read and
reason over the raw text yourself. Use `ask` to get Strata's own grounded,
cited answer: it plans, retrieves, and checks every claim against the sources,
and answers "I don't know based on these documents" rather than guess.
Always tell the user which documents an answer came from."""


class CollectionInfo(BaseModel):
    id: str
    name: str
    slug: str
    description: str | None
    documents: int
    public: bool
    chunking: str


class Passage(BaseModel):
    rank: int
    document: str
    section: str | None = Field(description="Heading path inside the document")
    pages: str | None
    source: str | None
    score: float
    chunk_id: str
    text: str


class SearchResult(BaseModel):
    collection: str
    query: str
    passages: list[Passage]


class Source(BaseModel):
    number: int
    document: str
    section: str | None
    pages: str | None
    source: str | None
    quote: str


class AskResult(BaseModel):
    answer: str
    status: str = Field(description="answered | abstained | small_talk")
    grounded: bool | None
    groundedness: float | None = Field(description="Share of claims the critic verified")
    sources: list[Source]
    conversation_id: str = Field(description="Pass back to ask follow-up questions")


class IngestResult(BaseModel):
    job_id: str
    document_id: str | None
    status: str = Field(description="queued | running | done | failed")
    stage: str
    chunks: int | None = None
    error: str | None = None
    duplicate_of: str | None = None


class StrataTools:
    """The tool implementations, independent of the MCP plumbing (and tested directly)."""

    def __init__(
        self,
        settings: Settings,
        sessionmaker: async_sessionmaker[AsyncSession],
        retriever_factory: Callable[[], Retriever],
        agent_factory: Callable[[], AgentService],
        wake_worker: Callable[[], None] = lambda: None,
    ) -> None:
        self.settings = settings
        self.sessionmaker = sessionmaker
        self.retriever_factory = retriever_factory
        self.agent_factory = agent_factory
        self.wake_worker = wake_worker

    async def resolve_collection(self, principal: Principal, ref: str) -> Collection:
        """Find a readable collection by id, slug or name (case-insensitive)."""
        visible = or_(Collection.user_id == principal.user_id, Collection.is_public)
        try:
            by_id = Collection.id == uuid.UUID(ref)
        except ValueError:
            by_id = None
        match = or_(
            *(c for c in (by_id,) if c is not None),
            Collection.slug == ref.lower(),
            func.lower(Collection.name) == ref.lower(),
        )
        async with self.sessionmaker() as session:
            rows = (
                await session.scalars(
                    select(Collection)
                    .where(visible, match)
                    # Prefer the caller's own collection over a public one of the same name.
                    .order_by((Collection.user_id == principal.user_id).desc())
                )
            ).all()
        if not rows:
            names = ", ".join(c.name for c in await self.list_collections(principal)) or "none"
            raise ValueError(f"no collection {ref!r}; available: {names}")
        return rows[0]

    async def list_collections(self, principal: Principal) -> list[CollectionInfo]:
        docs = (
            select(Document.collection_id, func.count().label("n"))
            .where(Document.status == "indexed")
            .group_by(Document.collection_id)
            .subquery()
        )
        async with self.sessionmaker() as session:
            rows = (
                await session.execute(
                    select(Collection, func.coalesce(docs.c.n, 0))
                    .outerjoin(docs, docs.c.collection_id == Collection.id)
                    .where(or_(Collection.user_id == principal.user_id, Collection.is_public))
                    .order_by(Collection.created_at)
                )
            ).all()
        return [
            CollectionInfo(
                id=str(c.id),
                name=c.name,
                slug=c.slug,
                description=c.description,
                documents=n,
                public=c.is_public,
                chunking=c.chunk_strategy,
            )
            for c, n in rows
        ]

    async def search_knowledge(
        self,
        principal: Principal,
        query: str,
        collection: str,
        top_k: int = 8,
        mode: RetrievalMode = "hybrid_rerank",
    ) -> SearchResult:
        target = await self.resolve_collection(principal, collection)
        result = await self.retriever_factory().search(
            target, query, top_k=max(1, min(top_k, 20)), mode=mode
        )
        return SearchResult(
            collection=target.name,
            query=query,
            passages=[
                Passage(
                    rank=i,
                    document=c.document_title,
                    section=" > ".join(c.heading_path) or None,
                    pages=_pages(c.page_start, c.page_end),
                    source=c.source_uri,
                    score=round(c.score, 4),
                    chunk_id=str(c.chunk_id),
                    text=c.content,
                )
                for i, c in enumerate(result.chunks, start=1)
            ],
        )

    async def ask(
        self,
        principal: Principal,
        question: str,
        collection: str,
        conversation_id: str | None = None,
    ) -> AskResult:
        target = await self.resolve_collection(principal, collection)
        answer = await self.agent_factory().ask(
            target,
            question,
            user_id=principal.user_id,
            conversation_id=uuid.UUID(conversation_id) if conversation_id else None,
        )
        return AskResult(
            answer=answer.answer,
            status=answer.status,
            grounded=answer.grounded,
            groundedness=answer.groundedness,
            sources=[
                Source(
                    number=c.number,
                    document=c.document_title,
                    section=" > ".join(c.heading_path) or None,
                    pages=_pages(c.page_start, c.page_end),
                    source=c.source_uri,
                    quote=c.snippet[:400],
                )
                for c in answer.citations
            ],
            conversation_id=str(answer.conversation_id),
        )

    async def ingest_url(
        self, principal: Principal, url: str, collection: str, wait_seconds: float = 45
    ) -> IngestResult:
        if not principal.can_write(self.settings):
            raise PermissionError("an API key is required to add documents")
        target = await self.resolve_collection(principal, collection)
        if target.is_public or target.user_id != principal.user_id:
            raise PermissionError(f"collection {target.name!r} is read-only")
        try:
            await assert_public_url(url)  # fail fast, before queueing anything
        except UnsafeURLError as exc:
            raise ValueError(str(exc)) from exc
        async with self.sessionmaker() as session:
            job = await enqueue_document(
                session, target, url_document(target, url), kind="ingest_url",
                payload={"url": url, "title": None},
            )  # fmt: skip
            await session.commit()
            job_id = job.id
        self.wake_worker()

        # Most pages index in a few seconds, so wait for the result rather
        # than making the model poll; give up politely if it takes longer.
        deadline = asyncio.get_running_loop().time() + max(0.0, min(wait_seconds, 120))
        while True:
            async with self.sessionmaker() as session:
                current = await session.get(Job, job_id)
            assert current is not None
            done = current.status in TERMINAL_STATUSES
            if done or asyncio.get_running_loop().time() >= deadline:
                return IngestResult(
                    job_id=str(current.id),
                    document_id=str(current.document_id) if current.document_id else None,
                    status=current.status,
                    stage=current.stage,
                    chunks=current.result.get("chunks"),
                    error=current.error if current.status == "failed" else None,
                    duplicate_of=current.result.get("duplicate_of"),
                )
            await asyncio.sleep(1.0)


def _pages(start: int | None, end: int | None) -> str | None:
    if start is None:
        return None
    return str(start) if end in (None, start) else f"{start}-{end}"


def build_mcp_server(tools: StrataTools, stdio_principal: Principal | None = None) -> MCPServer:
    """Wire StrataTools into an MCPServer. `stdio_principal` is the identity used
    when a call arrives without an HTTP request (stdio transport)."""
    mcp = MCPServer(
        name="strata",
        title="Strata knowledge base",
        instructions=INSTRUCTIONS,
        website_url="https://github.com/rakeshnayak2001/strata",
    )

    async def guarded(call: Awaitable[T]) -> T:
        """Turn expected failures into ToolErrors, whose message the model sees
        (any other exception reaches the client only as a generic error)."""
        try:
            return await call
        except (ValueError, PermissionError) as exc:
            raise ToolError(str(exc)) from exc
        except ProviderError as exc:
            raise ToolError(
                f"the language model is unavailable right now ({exc.provider})"
            ) from exc

    def principal_of(ctx: Context, bucket: str = "search") -> Principal:
        request = ctx.request_context.request
        if request is not None:
            principal = getattr(request, "scope", {}).get(PRINCIPAL_SCOPE_KEY)
            if isinstance(principal, Principal):
                from strata.api.ratelimit import client_key, limiter

                limit = getattr(tools.settings, f"rate_limit_{bucket}_per_min")
                retry = limiter.hit(bucket, client_key(request, principal, tools.settings), limit)
                if retry is not None:
                    raise ToolError(f"Rate limit exceeded. Retry in {int(retry) + 1}s.")
                return principal
            raise PermissionError("missing credentials")
        if stdio_principal is None:
            raise PermissionError("missing credentials")
        return stdio_principal

    @mcp.tool(description="List the knowledge-base collections you can search.")
    async def list_collections(ctx: Context) -> list[CollectionInfo]:
        return await guarded(tools.list_collections(principal_of(ctx)))

    @mcp.tool(
        description="Hybrid search (vector + keyword, reranked) over a collection. Returns the "
        "most relevant passages with their document, section, pages and source."
    )
    async def search_knowledge(
        query: str, collection: str, ctx: Context, top_k: int = 8
    ) -> SearchResult:
        return await guarded(tools.search_knowledge(principal_of(ctx), query, collection, top_k))

    @mcp.tool(
        description="Ask Strata's agent a question about a collection. Returns a grounded answer "
        "with numbered sources, or 'I don't know based on these documents'. Pass "
        "conversation_id back for follow-up questions."
    )
    async def ask(
        question: str, collection: str, ctx: Context, conversation_id: str | None = None
    ) -> AskResult:
        return await guarded(
            tools.ask(principal_of(ctx, "ask"), question, collection, conversation_id)
        )

    @mcp.tool(
        description="Fetch a public web page or PDF URL and add it to one of your collections. "
        "Waits up to wait_seconds for indexing to finish."
    )
    async def ingest_url(
        url: str, collection: str, ctx: Context, wait_seconds: float = 45
    ) -> IngestResult:
        return await guarded(
            tools.ingest_url(principal_of(ctx, "ingest"), url, collection, wait_seconds)
        )

    @mcp.resource(
        "strata://collections/{collection}",
        name="collection",
        description="One collection: its description and documents",
        mime_type="text/markdown",
    )
    async def collection_resource(collection: str, ctx: Context) -> str:
        try:
            target = await tools.resolve_collection(principal_of(ctx), collection)
        except (ValueError, PermissionError) as exc:
            raise ResourceError(str(exc)) from exc
        async with tools.sessionmaker() as session:
            docs = (
                await session.scalars(
                    select(Document)
                    .where(Document.collection_id == target.id, Document.status == "indexed")
                    .order_by(Document.title)
                )
            ).all()
        lines = [f"# {target.name}", "", target.description or "", "", "## Documents", ""]
        lines += [
            f"- {d.title} ({d.source_type}, {d.chunk_count} chunks"
            + (f", tags: {', '.join(d.tags)}" if d.tags else "")
            + ")"
            for d in docs
        ] or ["(no indexed documents yet)"]
        return "\n".join(lines)

    return mcp
