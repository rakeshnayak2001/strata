from __future__ import annotations

from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Any, cast

from pydantic import BaseModel

from strata.providers.base import LLMProvider
from strata.providers.errors import to_provider_error
from strata.providers.types import Completion, Message, Usage, split_system

if TYPE_CHECKING:
    from anthropic.types import MessageParam


class AnthropicLLM(LLMProvider):
    """Claude via the Messages API.

    Current Claude models reject sampling parameters, so `temperature` is not
    sent. Structured output uses `messages.parse(output_format=...)`, which
    constrains the response to the Pydantic schema server-side.
    """

    name = "anthropic"

    def __init__(self, model: str, *, api_key: str, **kwargs: Any) -> None:
        super().__init__(model, **kwargs)
        from anthropic import AsyncAnthropic

        self._client = AsyncAnthropic(api_key=api_key, max_retries=0, timeout=self.timeout_s)

    @staticmethod
    def _split(messages: list[Message]) -> tuple[str | None, list[MessageParam]]:
        system, turns = split_system(messages)
        payload = [{"role": m.role, "content": m.content} for m in turns]
        return system, cast("list[MessageParam]", payload)

    @staticmethod
    def _usage(response: Any) -> Usage:
        return Usage(response.usage.input_tokens, response.usage.output_tokens)

    @staticmethod
    def _text(response: Any) -> str:
        return "".join(b.text for b in response.content if b.type == "text")

    async def _complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> Completion:
        system, payload = self._split(messages)
        kwargs: dict[str, Any] = {"system": system} if system else {}
        try:
            response = await self._client.messages.create(
                model=self.model, max_tokens=max_tokens, messages=payload, **kwargs
            )
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc
        return Completion(self._text(response), self._usage(response), self.model)

    async def _stream(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        system, payload = self._split(messages)
        kwargs: dict[str, Any] = {"system": system} if system else {}
        try:
            async with self._client.messages.stream(
                model=self.model, max_tokens=max_tokens, messages=payload, **kwargs
            ) as stream:
                async for text in stream.text_stream:
                    yield text
                final = await stream.get_final_message()
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc
        yield self._usage(final)

    async def _structured(
        self, messages: list[Message], schema: type[BaseModel], *, max_tokens: int
    ) -> tuple[str, Usage]:
        system, payload = self._split(messages)
        kwargs: dict[str, Any] = {"system": system} if system else {}
        try:
            response = await self._client.messages.parse(
                model=self.model,
                max_tokens=max_tokens,
                messages=payload,
                output_format=schema,
                **kwargs,
            )
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc
        # Re-validated by LLMProvider.structured, so return the raw JSON text.
        return self._text(response), self._usage(response)
