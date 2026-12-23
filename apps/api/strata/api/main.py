"""FastAPI application factory. Run with `uvicorn strata.api.main:app`."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from strata import __version__
from strata.agent.service import get_agent_service
from strata.api.routes import (
    api_keys,
    ask,
    collections,
    documents,
    evals,
    explore,
    health,
    jobs,
    search,
    traces,
    voice,
)
from strata.config import get_settings
from strata.db.session import get_engine, get_sessionmaker
from strata.ingestion.events import JobEventHub
from strata.ingestion.worker import IngestionWorker
from strata.mcp.http import build_http_app
from strata.mcp.server import StrataTools, build_mcp_server
from strata.providers.factory import get_embeddings
from strata.providers.gateway import VercelTokenMiddleware
from strata.providers.types import ProviderError
from strata.retrieval.rerank import get_reranker
from strata.retrieval.retriever import get_retriever
from strata.voice.factory import get_stt, get_tts

logger = logging.getLogger(__name__)


async def _warm_local_models() -> None:
    """Load the local cross-encoder in the background at startup. The first
    load (download + init) takes ~20s on CPU, which would otherwise land on
    the first user's request."""
    if get_settings().embedding_provider == "onnx":
        await get_embeddings().embed_query("warm-up")
    try:
        await get_reranker().score("warm-up", ["warm-up"])
        logger.info("local reranker loaded")
    except Exception as exc:  # optional: retrieval degrades without it
        logger.warning("local reranker unavailable (%s); results will not be reranked", exc)


async def _warm_local_speech() -> None:
    """Same for local speech models, so the first spoken question isn't the slow one."""
    for provider in (get_stt(), get_tts()):
        load = getattr(provider, "load", None)
        if load is None:
            continue
        try:
            await asyncio.to_thread(load)
        except Exception as exc:
            logger.warning("local speech model unavailable (%s)", exc)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    app.state.event_hub = JobEventHub(settings.asyncpg_dsn)
    app.state.worker = None
    if settings.worker_enabled:
        try:
            worker = IngestionWorker(
                get_sessionmaker(),
                get_embeddings(),
                concurrency=settings.worker_concurrency,
                max_attempts=settings.job_max_attempts,
                url_timeout_s=settings.url_fetch_timeout_s,
            )
        except ProviderError as exc:
            # Missing key: serve the API (and a red /readyz) instead of crashing.
            logger.error("ingestion worker disabled: %s", exc)
        else:
            worker.start()
            app.state.worker = worker
    warmups = (
        [asyncio.create_task(_warm_local_models())]
        if settings.reranker in ("local", "onnx")
        else []
    )
    if "local" in (settings.stt_provider, settings.tts_provider):
        warmups.append(asyncio.create_task(_warm_local_speech()))
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(app.state.mcp_session_manager.run())
        try:
            yield
        finally:
            for warmup in warmups:
                warmup.cancel()
            if app.state.worker is not None:
                await app.state.worker.stop()
            await app.state.event_hub.close()
            await get_engine().dispose()


def create_app() -> FastAPI:
    settings = get_settings()
    logging.basicConfig(
        level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )

    app = FastAPI(title="Strata API", version=__version__, lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(VercelTokenMiddleware)
    routers = (
        health, collections, documents, jobs, search, ask, voice, explore, traces, evals, api_keys,
    )  # fmt: skip
    for module in routers:
        app.include_router(module.router)
    _mount_mcp(app)
    return app


def _mount_mcp(app: FastAPI) -> None:
    """Serve the MCP server (Streamable HTTP) at /mcp/, sharing this process's
    services and ingestion worker."""

    def wake_worker() -> None:
        worker = getattr(app.state, "worker", None)
        if worker is not None:
            worker.wake()

    tools = StrataTools(
        get_settings(), get_sessionmaker(), get_retriever, get_agent_service, wake_worker
    )
    http_app, session_manager = build_http_app(build_mcp_server(tools))
    app.state.mcp_session_manager = session_manager
    app.mount("/mcp", http_app)


app = create_app()
