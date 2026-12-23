"""Per-caller rate limits for the expensive endpoints.

The public demo lets anyone call an LLM-backed endpoint without signing in,
so each caller gets a budget per minute and per bucket (`ask`, `search`,
`ingest`, `voice`). Callers are identified by API key or user id when authenticated,
and by client IP when anonymous.

The algorithm is a token bucket: `limit` tokens, refilled continuously at
`limit / 60` per second. That allows a short burst (a user asking three
questions quickly) while capping the sustained rate, and unlike a fixed
window it has no boundary at which a caller can spend two windows' worth of
requests at once.

State is in process memory: simple and free, but each API instance counts
separately. With several instances behind a load balancer, move the buckets
to Redis (one `INCR` + `EXPIRE`, or a Lua token bucket) so the limit is global.
"""

from __future__ import annotations

import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request, status
from starlette.requests import HTTPConnection

from strata.api.auth import Principal, get_principal
from strata.config import Settings, get_settings


@dataclass(slots=True)
class _Bucket:
    tokens: float
    updated: float


class RateLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic, max_keys: int = 50_000) -> None:
        self._buckets: dict[tuple[str, str], _Bucket] = {}
        self._clock = clock
        self._max_keys = max_keys

    def hit(self, bucket: str, key: str, limit_per_min: int) -> float | None:
        """Take one token. Returns None if allowed, else seconds until a token is free."""
        if limit_per_min <= 0:
            return None
        now = self._clock()
        rate = limit_per_min / 60.0
        state = self._buckets.get((bucket, key))
        if state is None:
            if len(self._buckets) >= self._max_keys:
                self._evict(now)
            state = self._buckets[(bucket, key)] = _Bucket(float(limit_per_min), now)
        state.tokens = min(float(limit_per_min), state.tokens + (now - state.updated) * rate)
        state.updated = now
        if state.tokens >= 1.0:
            state.tokens -= 1.0
            return None
        return (1.0 - state.tokens) / rate

    def _evict(self, now: float) -> None:
        """Drop buckets idle for over a minute (they're full again anyway)."""
        idle = [k for k, b in self._buckets.items() if now - b.updated > 60]
        for k in idle:
            del self._buckets[k]
        if len(self._buckets) >= self._max_keys:  # still full: drop the oldest half
            oldest = sorted(self._buckets, key=lambda k: self._buckets[k].updated)
            for k in oldest[: len(oldest) // 2]:
                del self._buckets[k]

    def reset(self) -> None:
        self._buckets.clear()


limiter = RateLimiter()


def client_key(request: HTTPConnection, principal: Principal, settings: Settings) -> str:
    if principal.key_id:
        return f"key:{principal.key_id}"
    if not principal.anonymous:
        return f"user:{principal.user_id}"
    if settings.trust_proxy_headers:
        forwarded = request.headers.get("x-forwarded-for", "")
        if forwarded:
            return f"ip:{forwarded.split(',')[-1].strip()}"
    return f"ip:{request.client.host if request.client else 'unknown'}"


def rate_limit(bucket: str) -> Callable[..., Awaitable[None]]:
    """FastAPI dependency: `Depends(rate_limit("ask"))`."""

    async def check(
        request: Request,
        principal: Principal = Depends(get_principal),
        settings: Settings = Depends(get_settings),
    ) -> None:
        limit = int(getattr(settings, f"rate_limit_{bucket}_per_min"))
        retry_after = limiter.hit(bucket, client_key(request, principal, settings), limit)
        if retry_after is not None:
            raise HTTPException(
                status.HTTP_429_TOO_MANY_REQUESTS,
                f"rate limit: {limit} {bucket} requests per minute; retry in "
                f"{math.ceil(retry_after)}s",
                headers={"Retry-After": str(math.ceil(retry_after))},
            )

    return check
