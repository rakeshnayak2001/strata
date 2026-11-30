"""Who is calling.

- A `Bearer` Supabase JWT → that user. Verified against the project's JWKS
  (asymmetric keys, SUPABASE_URL) or the legacy HS256 secret.
- No token → anonymous. Anonymous callers act as the demo user: they can read
  public collections everywhere, and outside production they can also write
  (so local development works without setting up Supabase).

API keys for the MCP HTTP transport are added in phase 5.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from functools import lru_cache
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request, status
from jwt.types import Options

from strata.config import Settings, get_settings


@dataclass(frozen=True, slots=True)
class Principal:
    user_id: uuid.UUID
    anonymous: bool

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
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, "authentication is not configured")


def get_principal(request: Request, settings: Settings = Depends(get_settings)) -> Principal:
    header = request.headers.get("authorization", "")
    scheme, _, token = header.partition(" ")
    if not token or scheme.lower() != "bearer":
        return Principal(settings.demo_user_id, anonymous=True)
    try:
        claims = _decode(token, settings)
        return Principal(uuid.UUID(claims["sub"]), anonymous=False)
    except (jwt.PyJWTError, ValueError) as exc:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def require_writer(
    principal: Principal = Depends(get_principal), settings: Settings = Depends(get_settings)
) -> Principal:
    if not principal.can_write(settings):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "sign in to create or change content")
    return principal
