"""Fetch a URL for ingestion, safely.

`ingest_url` is reachable from the public demo and from any MCP client, so the
server will fetch whatever URL it's handed. Without care that is a
server-side request forgery (SSRF) hole: `http://169.254.169.254/` (cloud
metadata), `http://localhost:5432`, or the internal network. So:

- only http/https, on default-ish ports;
- every hostname is resolved and *all* its addresses must be public;
- redirects are followed by hand, re-checking each hop;
- the body is size-capped and must be HTML, plain text or PDF.

Residual risk: DNS rebinding between our check and httpx's own lookup. Closing
it fully means pinning the resolved IP for the connection; for this project
the check above plus the deployment's egress rules are the defence.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx

from strata.ingestion.parsers import ParseError

MAX_BYTES = 10 * 1024 * 1024
MAX_REDIRECTS = 5
ALLOWED_PORTS = {None, 80, 443, 8080, 8443}
ALLOWED_CONTENT_TYPES = {"text/html", "application/xhtml+xml", "text/plain", "application/pdf"}
_USER_AGENT = "StrataBot/0.1 (+https://github.com/rakeshnayak2001/strata)"


class UnsafeURLError(ParseError):
    pass


@dataclass(frozen=True, slots=True)
class FetchedPage:
    url: str  # final URL after redirects
    content_type: str
    body: bytes


async def resolve(host: str, port: int) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return [ipaddress.ip_address(info[4][0]) for info in infos]


async def assert_public_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURLError("only http and https URLs can be ingested")
    if not parts.hostname:
        raise UnsafeURLError("URL has no host")
    if parts.username or parts.password:
        raise UnsafeURLError("URLs with credentials are not allowed")
    if parts.port not in ALLOWED_PORTS:
        raise UnsafeURLError(f"port {parts.port} is not allowed")
    try:
        addresses = await resolve(parts.hostname, parts.port or 443)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"cannot resolve {parts.hostname}") from exc
    for address in addresses:
        if not address.is_global:
            raise UnsafeURLError(f"{parts.hostname} resolves to a non-public address")


async def fetch_url(
    url: str, *, timeout_s: float = 15.0, transport: httpx.AsyncBaseTransport | None = None
) -> FetchedPage:
    async with httpx.AsyncClient(
        timeout=timeout_s,
        follow_redirects=False,
        headers={"User-Agent": _USER_AGENT, "Accept": "text/html,application/pdf,text/plain"},
        transport=transport,
    ) as client:
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            await assert_public_url(current)
            async with client.stream("GET", current) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise ParseError("redirect without a Location header")
                    current = urljoin(current, location)
                    continue
                if response.status_code >= 400:
                    raise ParseError(f"fetching {current} returned HTTP {response.status_code}")
                content_type = response.headers.get("content-type", "").split(";")[0].strip()
                if content_type not in ALLOWED_CONTENT_TYPES:
                    raise ParseError(f"unsupported content type {content_type or '(none)'}")
                body = bytearray()
                async for piece in response.aiter_bytes():
                    body.extend(piece)
                    if len(body) > MAX_BYTES:
                        raise ParseError("page is larger than the 10 MB limit")
                return FetchedPage(current, content_type, bytes(body))
        raise ParseError("too many redirects")
