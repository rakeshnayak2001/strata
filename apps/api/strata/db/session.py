from __future__ import annotations

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from strata.config import get_settings


def uses_transaction_pooler(url: str) -> bool:
    """A transaction-mode pooler (Supabase's port 6543, Neon's `-pooler` hosts)
    can't keep prepared statements or LISTEN across transactions."""
    return ":6543/" in url or "-pooler." in url


@lru_cache
def get_engine() -> AsyncEngine:
    url = get_settings().database_url
    connect_args: dict[str, object] = {}
    if uses_transaction_pooler(url):
        # asyncpg caches prepared statements per connection; through a
        # transaction pooler the next statement may land on another backend.
        connect_args["statement_cache_size"] = 0
    return create_async_engine(
        url,
        pool_size=5,
        max_overflow=5,
        pool_pre_ping=True,
        connect_args=connect_args,
    )


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(get_engine(), expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request."""
    async with get_sessionmaker()() as session:
        yield session


async def check_database() -> dict[str, object]:
    """Used by /readyz: can we connect, and is pgvector installed?"""
    async with get_engine().connect() as conn:
        version = await conn.scalar(
            text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        )
    return {"ok": version is not None, "pgvector": version}
