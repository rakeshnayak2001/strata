"""Map vendor SDK exceptions onto ProviderError(transient=...).

All four SDKs expose an HTTP status on their API errors (`status_code` for
the OpenAI-style SDKs, `code` for google-genai), and raise timeout/connection
errors whose class names say so. That is enough to decide "retry or not"
without importing every SDK's exception hierarchy here.
"""

from __future__ import annotations

from strata.providers.types import ProviderError

_TRANSIENT_STATUS = {408, 409, 425, 429, 500, 502, 503, 504, 529}


def to_provider_error(provider: str, exc: Exception) -> ProviderError:
    if isinstance(exc, ProviderError):
        return exc
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if isinstance(status, int):
        return ProviderError(
            provider, f"HTTP {status}: {exc}", transient=status in _TRANSIENT_STATUS
        )
    name = type(exc).__name__.lower()
    transient = any(word in name for word in ("timeout", "connection", "deadline"))
    return ProviderError(provider, f"{type(exc).__name__}: {exc}", transient=transient)
