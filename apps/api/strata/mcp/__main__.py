"""Run Strata's MCP server over stdio, for local clients.

    STRATA_API_KEY=sk_strata_... uv run python -m strata.mcp

The key decides whose collections the server sees. Without one it serves
the demo user (public collections; in dev also writable). The ingestion
worker runs in this process too, so `ingest_url` works even when the API
server isn't running.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys

from strata.agent.service import get_agent_service
from strata.api.auth import authenticate
from strata.config import get_settings
from strata.db.session import get_sessionmaker
from strata.ingestion.worker import IngestionWorker
from strata.mcp.server import StrataTools, build_mcp_server
from strata.providers.factory import get_embeddings
from strata.retrieval.retriever import get_retriever


async def main() -> None:
    # stdout carries the MCP protocol, so logs must go to stderr.
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    settings = get_settings()
    key = os.environ.get("STRATA_API_KEY")
    principal = await authenticate(f"Bearer {key}" if key else None, settings)

    worker = IngestionWorker(get_sessionmaker(), get_embeddings(), concurrency=1)
    worker.start()
    tools = StrataTools(
        settings, get_sessionmaker(), get_retriever, get_agent_service, wake_worker=worker.wake
    )
    try:
        await build_mcp_server(tools, stdio_principal=principal).run_stdio_async()
    finally:
        await worker.stop()


if __name__ == "__main__":
    asyncio.run(main())
