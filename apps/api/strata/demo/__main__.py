"""Seed the public demo collection.

    python -m strata.demo seed               # idempotent; skips indexed files
    python -m strata.demo seed --recreate    # drop and rebuild it

The collection belongs to DEMO_USER_ID and is public, so anonymous visitors
(and every signed-in user) can query it, and only the seeding command can rebuild it.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import time

from strata.config import get_settings
from strata.db.session import get_engine, get_sessionmaker
from strata.demo.corpus import ensure_collection, ingest_markdown_dir
from strata.evals.dataset import REPO_ROOT
from strata.ingestion.chunkers import RecursiveConfig
from strata.providers.factory import get_embeddings

DEMO_NAME = "Constitution of India"
DEMO_DIR = REPO_ROOT / "data" / "demo" / "constitution"
DEMO_DESCRIPTION = (
    "The Constitution of India: the Preamble and all 22 Parts, one document per Part. "
    "Try: “Can a person be tried twice for the same crime?” or "
    "“Compare the retirement ages of Supreme Court and High Court judges.”"
)


async def seed(recreate: bool) -> None:
    settings = get_settings()
    embedder = get_embeddings()
    sessionmaker = get_sessionmaker()
    async with sessionmaker() as session:
        collection = await ensure_collection(
            session,
            user_id=settings.demo_user_id,
            name=DEMO_NAME,
            chunking=RecursiveConfig(),
            embedding_model=embedder.model,
            description=DEMO_DESCRIPTION,
            is_public=True,
            recreate=recreate,
        )
    started = time.perf_counter()
    stats = await ingest_markdown_dir(
        sessionmaker,
        collection,
        DEMO_DIR,
        embedder,
        tags=["constitution"],
        on_progress=lambda msg: print(f"  {msg}", flush=True),
    )
    print(
        f"demo collection {collection.id}: {stats.documents} documents, {stats.chunks} chunks "
        f"({stats.queued} newly ingested, {stats.failed} failed) "
        f"in {time.perf_counter() - started:.0f}s with {embedder.model}"
    )
    await get_engine().dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m strata.demo")
    sub = parser.add_subparsers(dest="command", required=True)
    seed_cmd = sub.add_parser("seed", help="create or update the public demo collection")
    seed_cmd.add_argument("--recreate", action="store_true", help="drop and rebuild it")
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)
    if args.command == "seed":
        asyncio.run(seed(args.recreate))


if __name__ == "__main__":
    main()
