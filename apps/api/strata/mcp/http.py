"""Streamable HTTP transport for the MCP server, mounted in the API at /mcp/.

- Stateless JSON mode: every request carries its own credentials and no
  server-side session is kept, so any API instance can serve any request
  (no sticky sessions behind a load balancer). Strata's tools need no
  server-initiated messages, so nothing is lost.
- `ApiKeyMiddleware` authenticates `Authorization: Bearer sk_strata_...`
  (or a Supabase JWT) and stores the Principal on the ASGI scope, where the
  tools read it. With no credentials the caller is the anonymous demo user,
  so the public demo collection can be queried without signing up.
"""

from __future__ import annotations

import json
from typing import Any

from starlette.types import ASGIApp, Receive, Scope, Send

from strata.api.auth import AuthError, authenticate
from strata.config import get_settings
from strata.mcp.server import PRINCIPAL_SCOPE_KEY


class ApiKeyMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        try:
            principal = await authenticate(headers.get("authorization"), get_settings())
        except AuthError as exc:
            body = json.dumps({"error": "unauthorized", "message": str(exc)}).encode()
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [(b"content-type", b"application/json"),
                            (b"www-authenticate", b'Bearer realm="strata"')],
            })  # fmt: skip
            await send({"type": "http.response.body", "body": body})
            return
        scope[PRINCIPAL_SCOPE_KEY] = principal
        await self.app(scope, receive, send)


def build_http_app(mcp: Any) -> tuple[ASGIApp, Any]:
    """Returns (asgi_app, session_manager). The session manager must be run in
    the host application's lifespan."""
    inner = mcp.streamable_http_app(
        streamable_http_path="/",
        stateless_http=True,
        json_response=True,
        host="0.0.0.0",  # host-header checks are left to the deployment's proxy
    )
    return ApiKeyMiddleware(inner), mcp.session_manager
