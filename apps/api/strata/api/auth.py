"""Who is calling.

- A `Bearer` Supabase JWT → that user. Verified against the project's JWKS
  (asymmetric keys, SUPABASE_URL) or the legacy HS256 secret.
- A `Bearer sk_strata_...` API key → its owner (MCP clients, scripts).
- No token → anonymous. Anonymous callers act as the demo user: they can read
  public collections everywhere, and outside production they can also write
  (so local development works without setting up Supabase).
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from jwt.types import Options

from strata.api.keys import hash_key, looks_like_key, resolve_key
from strata.config import Settings, get_settings
from strata.db.session import get_sessionmaker


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: uuid.UUID
    anonymous: bool
    key_id: str | None = None

    def can_write(self, settings: Settings) -> bool:
        return not self.anonymous or settings.env != "prod"


@lru_cache
def _jwks_client(supabase_url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(f"{supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json")


def _decode(token: str, settings: Settings) -> dict[str, Any]:
    options: Options = {"require": ["sub", "exp"]}
    if settings.supabase_url:
        key = _jwks_client(settings.supabase_url).get_signing_key_from_jwt(token)
        return jwt.decode(
            token, key.key, algorithms=["ES256", "RS256"], audience="authenticated", options=options
        )
    if settings.supabase_jwt_secret:
        return jwt.decode(
            token,
            settings.supabase_jwt_secret.get_secret_value(),
            algorithms=["HS256"],
            audience="authenticated",
            options=options,
        )
    raise AuthError("authentication is not configured")


class AuthError(Exception):
    pass


async def authenticate(authorization: str | None, settings: Settings) -> Principal:
    """Resolve an Authorization header. Shared by the REST API and the MCP server."""
    scheme, _, token = (authorization or "").partition(" ")
    if not token or scheme.lower() != "bearer":
        # A guest must never inherit private data from the account that owns the seed.
        guest = uuid.uuid4() if settings.env == "prod" else settings.demo_user_id
        return Principal(guest, anonymous=True)
    if looks_like_key(token):
        async with get_sessionmaker()() as session:
            user_id = await resolve_key(session, token.strip())
        if user_id is None:
            raise AuthError("invalid or revoked API key")
        return Principal(user_id, anonymous=False, key_id=hash_key(token.strip()))
    try:
        claims = _decode(token, settings)
        return Principal(uuid.UUID(claims["sub"]), anonymous=False)
    except (jwt.PyJWTError, ValueError) as exc:
        raise AuthError("invalid or expired token") from exc


async def resolve_principal(
    authorization: str | None, guest_session: str | None, settings: Settings
) -> Principal:
    principal = await authenticate(authorization, settings)
    if principal.anonymous and settings.env == "prod":
        # Separate browser sessions even though the corpus is public.
        session = guest_session or uuid.uuid4().hex
        return Principal(uuid.uuid5(settings.demo_user_id, session), anonymous=True)
    return principal


async def get_principal(request: Request, settings: Settings = Depends(get_settings)) -> Principal:
    try:
        return await resolve_principal(
            request.headers.get("authorization"), request.headers.get("x-strata-session"), settings
        )
    except AuthError as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, str(exc), headers={"WWW-Authenticate": "Bearer"}
        ) from exc


def require_writer(
    principal: Principal = Depends(get_principal), settings: Settings = Depends(get_settings)
) -> Principal:
    if not principal.can_write(settings):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in to create or change content")
    return principal
