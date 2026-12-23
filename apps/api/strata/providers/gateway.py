"""Vercel AI Gateway credentials and its speech endpoints.

One credential reaches language, embedding, reranking and speech models. On
Vercel that credential is the deployment's own short-lived OIDC token, which
arrives as a header on every request, so there is no key to create, store or
leak. Elsewhere, set AI_GATEWAY_API_KEY.
https://vercel.com/docs/ai-gateway/authentication-and-byok/oidc
"""

from __future__ import annotations

import os
from contextvars import ContextVar

from starlette.types import ASGIApp, Receive, Scope, Send

from strata.config import get_settings
from strata.providers.types import ProviderError

BASE_URL = "https://ai-gateway.vercel.sh"
_HEADER = b"x-vercel-oidc-token"
_request_token: ContextVar[str | None] = ContextVar("vercel_oidc_token", default=None)


def gateway_token() -> str:
    key = get_settings().ai_gateway_api_key
    if key is not None and key.get_secret_value():
        return key.get_secret_value()
    # The environment variable exists during builds and `vercel dev`.
    token = _request_token.get() or os.environ.get("VERCEL_OIDC_TOKEN")
    if not token:
        raise ProviderError("gateway", "no AI_GATEWAY_API_KEY and no Vercel OIDC token")
    return token


async def gateway_token_async() -> str:
    return gateway_token()


class VercelTokenMiddleware:
    """Make the request's OIDC token available to providers for its duration."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        # Only trust the header where Vercel's proxy sets it.
        if scope["type"] not in ("http", "websocket") or not os.environ.get("VERCEL"):
            await self.app(scope, receive, send)
            return
        token = next((v.decode() for k, v in scope["headers"] if k == _HEADER), None)
        reset = _request_token.set(token)
        try:
            await self.app(scope, receive, send)
        finally:
            _request_token.reset(reset)
