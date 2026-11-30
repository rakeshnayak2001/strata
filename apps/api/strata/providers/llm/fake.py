"""Deterministic, offline LLM for tests and key-less local runs."""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from typing import Any

from pydantic import BaseModel

from strata.providers.base import LLMProvider, estimate_tokens
from strata.providers.types import Completion, Message, ProviderError, Usage

# Given the messages (and, for structured calls, the schema), return text or a model.
Handler = Callable[[list[Message], type[BaseModel] | None], "str | BaseModel"]


class FakeLLM(LLMProvider):
    name = "fake"

    def __init__(self, model: str = "fake-llm", *, handler: Handler | None = None, **kw: Any):
        super().__init__(model, **kw)
        self.handler = handler
        self.calls: list[list[Message]] = []

    def _respond(self, messages: list[Message], schema: type[BaseModel] | None) -> str:
        self.calls.append(messages)
        if self.handler is not None:
            out = self.handler(messages, schema)
            return out.model_dump_json() if isinstance(out, BaseModel) else out
        if schema is None:
            last = next((m.content for m in reversed(messages) if m.role == "user"), "")
            return f"[fake answer] {last[:200]}"
        try:
            return schema.model_validate({}).model_dump_json()
        except Exception as exc:
            raise ProviderError(self.name, f"no fake handler for {schema.__name__}") from exc

    def _usage(self, messages: list[Message], out: str) -> Usage:
        return Usage(estimate_tokens([m.content for m in messages]), estimate_tokens([out]))

    async def _complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> Completion:
        out = self._respond(messages, None)
        return Completion(out, self._usage(messages, out), self.model)

    async def _stream(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        out = self._respond(messages, None)
        for i, word in enumerate(out.split(" ")):
            yield word if i == 0 else " " + word
        yield self._usage(messages, out)

    async def _structured(
        self, messages: list[Message], schema: type[BaseModel], *, max_tokens: int
    ) -> tuple[str, Usage]:
        out = self._respond(messages, schema)
        return out, self._usage(messages, out)
