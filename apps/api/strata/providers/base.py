"""The two provider interfaces the rest of Strata depends on.

Public methods (`complete`, `stream`, `structured`, `embed`) live here and own the
cross-cutting behaviour: retries with backoff, latency/token/cost recording,
JSON validation and batching. Concrete providers only implement the
underscore methods, i.e. "turn this request into one SDK call".
"""

from __future__ import annotations

import asyncio
import json
import math
import time
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator, Awaitable, Callable
from functools import partial
from typing import TypeVar

from pydantic import BaseModel, ValidationError
from tenacity import (
    AsyncRetrying,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

from strata.config import EMBEDDING_DIM
from strata.providers.types import (
    Completion,
    EmbeddingResult,
    EmbedKind,
    Message,
    ProviderError,
    StructuredCompletion,
    T,
    Usage,
)
from strata.providers.usage import CallKind, record_call

R = TypeVar("R")


def _is_transient(exc: BaseException) -> bool:
    return isinstance(exc, ProviderError) and exc.transient


async def with_retries(fn: Callable[[], Awaitable[R]], max_attempts: int) -> R:
    """Retry transient provider errors with exponential backoff and jitter."""
    async for attempt in AsyncRetrying(
        stop=stop_after_attempt(max_attempts),
        wait=wait_exponential_jitter(initial=1, max=20),
        retry=retry_if_exception(_is_transient),
        reraise=True,
    ):
        with attempt:
            return await fn()
    raise AssertionError("unreachable")  # pragma: no cover


class LLMProvider(ABC):
    name: str

    def __init__(self, model: str, *, max_retries: int = 3, timeout_s: float = 60.0) -> None:
        self.model = model
        self.max_retries = max_retries
        self.timeout_s = timeout_s

    # --- public API -----------------------------------------------------------

    async def complete(
        self, messages: list[Message], *, temperature: float = 0.2, max_tokens: int = 2048
    ) -> Completion:
        started = time.perf_counter()
        result = await with_retries(
            lambda: self._complete(messages, temperature=temperature, max_tokens=max_tokens),
            self.max_retries,
        )
        self._record("completion", result.usage, started)
        return result

    async def stream(
        self, messages: list[Message], *, temperature: float = 0.2, max_tokens: int = 2048
    ) -> AsyncIterator[str]:
        """Yield the answer as text deltas.

        Transient errors are retried only *before* the first token: once text
        has reached the user, a retry would duplicate it, so a mid-stream
        failure propagates and the caller decides what to show.
        """
        started = time.perf_counter()
        usage = Usage()
        for attempt in range(1, self.max_retries + 1):
            emitted = False
            try:
                async for item in self._stream(
                    messages, temperature=temperature, max_tokens=max_tokens
                ):
                    if isinstance(item, Usage):
                        usage = item
                    elif item:
                        emitted = True
                        yield item
                break
            except ProviderError as exc:
                if emitted or not exc.transient or attempt == self.max_retries:
                    self._record("stream", usage, started)
                    raise
                await asyncio.sleep(min(20.0, 2.0**attempt))
        self._record("stream", usage, started)

    async def structured(
        self, messages: list[Message], schema: type[T], *, max_tokens: int = 2048
    ) -> StructuredCompletion[T]:
        """Return an instance of `schema`, validated with Pydantic.

        Providers use their native JSON/schema mode. If the model still returns
        something that does not validate, we retry once, showing it the
        validation error ("repair" turn), before giving up.
        """
        started = time.perf_counter()
        usage = Usage()
        attempt_messages = list(messages)
        for attempt in range(2):
            raw, call_usage = await with_retries(
                partial(self._structured, attempt_messages, schema, max_tokens=max_tokens),
                self.max_retries,
            )
            usage = usage + call_usage
            try:
                value = schema.model_validate_json(_strip_code_fence(raw))
            except ValidationError as exc:
                if attempt == 1:
                    self._record("structured", usage, started)
                    raise ProviderError(
                        self.name, f"output did not match {schema.__name__}: {exc}"
                    ) from exc
                attempt_messages = [
                    *messages,
                    Message("assistant", raw),
                    Message(
                        "user",
                        "That JSON did not match the schema. Errors:\n"
                        f"{exc}\nReturn only corrected JSON.",
                    ),
                ]
                continue
            self._record("structured", usage, started)
            return StructuredCompletion(value=value, usage=usage, model=self.model)
        raise AssertionError("unreachable")  # pragma: no cover

    # --- provider hooks --------------------------------------------------------

    @abstractmethod
    async def _complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> Completion: ...

    async def _stream(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        """Yield text deltas, then (optionally) one final `Usage`. The default
        makes a non-streaming call and yields it whole, so a provider without
        streaming still works."""
        result = await self._complete(messages, temperature=temperature, max_tokens=max_tokens)
        yield result.text
        yield result.usage

    @abstractmethod
    async def _structured(
        self, messages: list[Message], schema: type[BaseModel], *, max_tokens: int
    ) -> tuple[str, Usage]:
        """Return the raw JSON text the model produced, plus usage."""

    def _record(self, kind: CallKind, usage: Usage, started: float) -> None:
        record_call(
            provider=self.name,
            model=self.model,
            kind=kind,
            usage=usage,
            latency_ms=(time.perf_counter() - started) * 1000,
        )


class EmbeddingProvider(ABC):
    name: str
    dim: int = EMBEDDING_DIM

    def __init__(self, model: str, *, batch_size: int = 64, max_retries: int = 3) -> None:
        self.model = model
        self.batch_size = batch_size
        self.max_retries = max_retries

    async def embed(self, texts: list[str], *, kind: EmbedKind = "document") -> EmbeddingResult:
        """Embed texts in batches; vectors come back L2-normalised, in order."""
        started = time.perf_counter()
        vectors: list[list[float]] = []
        usage = Usage()
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i : i + self.batch_size]
            result = await with_retries(partial(self._embed, batch, kind), self.max_retries)
            if len(result.vectors) != len(batch):
                raise ProviderError(self.name, "embedding count does not match input count")
            vectors.extend(_normalise(v, self.dim, self.name) for v in result.vectors)
            usage = usage + result.usage
        if texts:
            record_call(
                provider=self.name,
                model=self.model,
                kind="embedding",
                usage=usage,
                latency_ms=(time.perf_counter() - started) * 1000,
            )
        return EmbeddingResult(vectors=vectors, usage=usage, model=self.model)

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed([text], kind="query")).vectors[0]

    @abstractmethod
    async def _embed(self, texts: list[str], kind: EmbedKind) -> EmbeddingResult: ...


def _normalise(vector: list[float], dim: int, provider: str) -> list[float]:
    if len(vector) != dim:
        raise ProviderError(provider, f"expected {dim}-dim embedding, got {len(vector)}")
    norm = math.sqrt(sum(x * x for x in vector))
    return [x / norm for x in vector] if norm else vector


def _strip_code_fence(text: str) -> str:
    """Some models wrap JSON in ```json fences even in JSON mode."""
    stripped = text.strip()
    if stripped.startswith("```"):
        stripped = stripped.split("\n", 1)[1] if "\n" in stripped else ""
        stripped = stripped.rsplit("```", 1)[0]
    return stripped.strip()


def schema_instruction(schema: type[BaseModel]) -> str:
    """Prompt text describing the expected JSON, for providers without schema mode."""
    return (
        "Respond with a single JSON object that matches this JSON Schema, and nothing else:\n"
        + json.dumps(schema.model_json_schema())
    )


def estimate_tokens(texts: list[str]) -> int:
    """Rough token count (~4 chars/token) for APIs that do not report usage."""
    return sum(len(t) for t in texts) // 4
