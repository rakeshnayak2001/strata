from __future__ import annotations

import ipaddress
from typing import Any

import httpx
import pytest

from strata.ingestion import fetch
from strata.ingestion.fetch import UnsafeURLError, assert_public_url, fetch_url
from strata.ingestion.parsers import ParseError

PUBLIC_IP = "93.184.216.34"


@pytest.fixture
def fake_dns(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """Resolve hostnames from a dict instead of real DNS."""
    table = {"example.com": PUBLIC_IP, "internal.example.com": "10.0.0.5"}

    async def resolve(host: str, port: int) -> list[Any]:
        return [ipaddress.ip_address(table.get(host, host).strip("[]"))]

    monkeypatch.setattr(fetch, "resolve", resolve)
    return table


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://localhost/",
        "http://169.254.169.254/latest/meta-data/",  # cloud metadata
        "http://internal.example.com/",
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://example.com/",
        "http://user:pass@example.com/",
        "http://example.com:5432/",
    ],
)
async def test_unsafe_urls_rejected(url: str, fake_dns: dict[str, str]) -> None:
    fake_dns["localhost"] = "127.0.0.1"
    with pytest.raises(UnsafeURLError):
        await assert_public_url(url)


async def test_public_url_allowed(fake_dns: dict[str, str]) -> None:
    await assert_public_url("https://example.com/page")


def _transport(routes: dict[str, httpx.Response]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        return routes[str(request.url)]

    return httpx.MockTransport(handler)


async def test_redirect_to_private_address_is_blocked(fake_dns: dict[str, str]) -> None:
    transport = _transport(
        {"https://example.com/a": httpx.Response(302, headers={"location": "http://10.0.0.5/"})}
    )
    with pytest.raises(UnsafeURLError):
        await fetch_url("https://example.com/a", transport=transport)


async def test_follows_safe_redirect(fake_dns: dict[str, str]) -> None:
    transport = _transport(
        {
            "https://example.com/a": httpx.Response(301, headers={"location": "/b"}),
            "https://example.com/b": httpx.Response(
                200, headers={"content-type": "text/html; charset=utf-8"}, text="<p>hi</p>"
            ),
        }
    )
    page = await fetch_url("https://example.com/a", transport=transport)
    assert page.url == "https://example.com/b"
    assert page.content_type == "text/html"


async def test_rejects_unsupported_content_and_errors(fake_dns: dict[str, str]) -> None:
    transport = _transport(
        {
            "https://example.com/img": httpx.Response(200, headers={"content-type": "image/png"}),
            "https://example.com/404": httpx.Response(404),
        }
    )
    with pytest.raises(ParseError, match="unsupported content type"):
        await fetch_url("https://example.com/img", transport=transport)
    with pytest.raises(ParseError, match="HTTP 404"):
        await fetch_url("https://example.com/404", transport=transport)


async def test_size_limit(fake_dns: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(fetch, "MAX_BYTES", 100)
    transport = _transport(
        {
            "https://example.com/big": httpx.Response(
                200, headers={"content-type": "text/plain"}, content=b"x" * 1000
            )
        }
    )
    with pytest.raises(ParseError, match="larger than"):
        await fetch_url("https://example.com/big", transport=transport)
