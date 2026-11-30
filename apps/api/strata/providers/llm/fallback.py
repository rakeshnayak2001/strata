"""Try a primary provider, then a secondary one, so a single vendor outage or
free-tier quota exhaustion degrades service instead of breaking it."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator

from pydantic import BaseModel

from strata.providers.base import LLMProvider
from strata.providers.types import (
    Completion,
    Message,
    ProviderError,
    StructuredCompletion,
    T,
    Usage,
)

logger = logging.getLogger(__name__)


class FallbackLLM(LLMProvider):
    def __init__(self, primary: LLMProvider, secondary: LLMProvider) -> None:
        super().__init__(primary.model)
        self.name = f"{primary.name}->{secondary.name}"
        self.primary = primary
        self.secondary = secondary

    # Delegating at the public-method level keeps retries and usage recording
    # inside each concrete provider, so costs are attributed to the model that
    # actually answered.
    async def complete(
        self, messages: list[Message], *, temperature: float = 0.2, max_tokens: int = 2048
    ) -> Completion:
        try:
            return await self.primary.complete(
                messages, temperature=temperature, max_tokens=max_tokens
            )
        except ProviderError as exc:
            logger.warning("primary LLM failed (%s); falling back to %s", exc, self.secondary.name)
            return await self.secondary.complete(
                messages, temperature=temperature, max_tokens=max_tokens
            )

    async def stream(
        self, messages: list[Message], *, temperature: float = 0.2, max_tokens: int = 2048
    ) -> AsyncIterator[str]:
        emitted = False
        try:
            async for delta in self.primary.stream(
                messages, temperature=temperature, max_tokens=max_tokens
            ):
                emitted = True
                yield delta
        except ProviderError as exc:
            if emitted:  # can't switch models halfway through an answer
                raise
            logger.warning("primary LLM failed (%s); falling back to %s", exc, self.secondary.name)
            async for delta in self.secondary.stream(
                messages, temperature=temperature, max_tokens=max_tokens
            ):
                yield delta

    async def structured(
        self, messages: list[Message], schema: type[T], *, max_tokens: int = 2048
    ) -> StructuredCompletion[T]:
        try:
            return await self.primary.structured(messages, schema, max_tokens=max_tokens)
        except ProviderError as exc:
            logger.warning("primary LLM failed (%s); falling back to %s", exc, self.secondary.name)
            return await self.secondary.structured(messages, schema, max_tokens=max_tokens)

    # The underscore hooks are never reached: the public methods above are
    # overridden and delegate to fully-formed providers.
    async def _complete(  # pragma: no cover
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> Completion:
        raise NotImplementedError

    async def _structured(  # pragma: no cover
        self, messages: list[Message], schema: type[BaseModel], *, max_tokens: int
    ) -> tuple[str, Usage]:
        raise NotImplementedError
