"""FastAPI application factory. Run with `uvicorn strata.api.main:app`."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from strata import __version__
from strata.api.routes import collections, documents, health, jobs
from strata.config import get_settings
from strata.db.session import get_engine, get_sessionmaker
from strata.ingestion.events import JobEventHub
from strata.ingestion.worker import IngestionWorker
from strata.providers.factory import get_embeddings
from strata.providers.types import ProviderError

logger = logging.getLogger(__name__)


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
    try:
        yield
    finally:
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
    for module in (health, collections, documents, jobs):
        app.include_router(module.router)
    return app


app = create_app()
