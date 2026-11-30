"""API keys for MCP clients and scripts.

A key looks like `sk_strata_<43 url-safe chars>` (256 bits of randomness).
Only its SHA-256 is stored; the plaintext is shown once, at creation. A fast
unsalted hash is fine here (unlike passwords) because the key is
high-entropy random data: there is nothing to brute-force from a dictionary.
"""

from __future__ import annotations

import hashlib
import secrets
import uuid
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from strata.db.models import ApiKey

PREFIX = "sk_strata_"


@dataclass(frozen=True, slots=True)
class NewKey:
    row: ApiKey
    plaintext: str


def hash_key(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode()).hexdigest()


def looks_like_key(token: str) -> bool:
    return token.startswith(PREFIX)


async def create_key(session: AsyncSession, user_id: uuid.UUID, name: str) -> NewKey:
    plaintext = PREFIX + secrets.token_urlsafe(32)
    row = ApiKey(
        user_id=user_id,
        name=name,
        prefix=plaintext[: len(PREFIX) + 4],
        key_hash=hash_key(plaintext),
    )
    session.add(row)
    await session.flush()
    return NewKey(row, plaintext)


async def resolve_key(session: AsyncSession, plaintext: str) -> uuid.UUID | None:
    """The owner of an active key, or None. Records last use."""
    key_hash = hash_key(plaintext)
    user_id = await session.scalar(
        select(ApiKey.user_id).where(ApiKey.key_hash == key_hash, ApiKey.revoked_at.is_(None))
    )
    if user_id is not None:
        await session.execute(
            update(ApiKey).where(ApiKey.key_hash == key_hash).values(last_used_at=func.now())
        )
        await session.commit()
    return user_id
