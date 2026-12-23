"""Liveness and readiness probes.

`/healthz` answers as long as the process is up (used by Docker/Render to
restart a hung container). `/readyz` checks dependencies: the database and
pgvector, and that the configured providers can be constructed (keys present).
It does not call the LLM, so probes never spend tokens.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Response, status

from strata import __version__
from strata.api.auth import Principal, get_principal
from strata.config import get_settings
from strata.db.session import check_database
from strata.providers.factory import build_embeddings, build_llm, resolve_embedding_provider
from strata.providers.types import ProviderError

router = APIRouter(tags=["health"])


@router.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}


@router.get("/readyz")
async def readyz(response: Response) -> dict[str, Any]:
    settings = get_settings()
    checks: dict[str, Any] = {}

    try:
        checks["database"] = await check_database()
    except Exception as exc:  # report any connection failure, don't crash the probe
        checks["database"] = {"ok": False, "error": type(exc).__name__}

    def provider_check(kind: str, build: Any, name: str) -> dict[str, Any]:
        try:
            provider = build(settings)
        except ProviderError as exc:
            return {"ok": False, "provider": name, "error": str(exc)}
        return {"ok": True, "provider": name, "model": provider.model}

    checks["llm"] = provider_check("llm", build_llm, settings.llm_provider)
    checks["embeddings"] = provider_check(
        "embeddings", build_embeddings, resolve_embedding_provider(settings)
    )

    ready = all(c.get("ok") for c in checks.values())
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "degraded", "checks": checks}


@router.get("/capabilities")
async def capabilities(principal: Principal = Depends(get_principal)) -> dict[str, bool]:
    settings = get_settings()
    return {
        "can_write": principal.can_write(settings),
        # Without a language model the answers are sentences quoted from the sources.
        "quotes_only": settings.llm_provider == "fake",
    }
