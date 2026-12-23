"""OpenAI and Groq share the Chat Completions request/response shape."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel

from strata.providers.base import LLMProvider, schema_instruction
from strata.providers.errors import to_provider_error
from strata.providers.gateway import BASE_URL, gateway_token_async
from strata.providers.types import Completion, Message, Usage


class _ChatCompletionsLLM(LLMProvider):
    _client: Any

    async def _create(self, messages: list[Message], **params: Any) -> Any:
        try:
            return await self._client.chat.completions.create(
                model=self.model,
                messages=[{"role": m.role, "content": m.content} for m in messages],
                timeout=self.timeout_s,
                **params,
            )
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc

    @staticmethod
    def _usage(response: Any) -> Usage:
        u = response.usage
        return Usage(u.prompt_tokens, u.completion_tokens) if u else Usage()

    async def _complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> Completion:
        response = await self._create(messages, temperature=temperature, max_tokens=max_tokens)
        return Completion(
            response.choices[0].message.content or "", self._usage(response), self.model
        )

    async def _stream(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        params: dict[str, Any] = {"temperature": temperature, "max_tokens": max_tokens}
        if self.name in ("openai", "gateway"):
            params["stream_options"] = {"include_usage": True}
        stream = await self._create(messages, stream=True, **params)
        usage = Usage()
        try:
            async for chunk in stream:
                # OpenAI sends usage on a final chunk; Groq on chunk.x_groq.usage.
                raw = chunk.usage or getattr(getattr(chunk, "x_groq", None), "usage", None)
                if raw is not None:
                    usage = Usage(raw.prompt_tokens, raw.completion_tokens)
                if chunk.choices and chunk.choices[0].delta.content:
                    yield chunk.choices[0].delta.content
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc
        yield usage


class OpenAILLM(_ChatCompletionsLLM):
    name = "openai"

    def __init__(self, model: str, *, api_key: str, **kwargs: Any) -> None:
        super().__init__(model, **kwargs)
        from openai import AsyncOpenAI

        # Retries are handled once, in LLMProvider, so SDK retries are off.
        self._client = AsyncOpenAI(api_key=api_key, max_retries=0)

    async def _structured(
        self, messages: list[Message], schema: type[BaseModel], *, max_tokens: int
    ) -> tuple[str, Usage]:
        response = await self._create(
            messages,
            temperature=0.0,
            max_tokens=max_tokens,
            # Non-strict json_schema: strict mode needs additionalProperties=false
            # on every object, which Pydantic schemas don't emit by default. We
            # validate with Pydantic afterwards either way.
            response_format={
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
            },
        )
        return response.choices[0].message.content or "", self._usage(response)


class GatewayLLM(OpenAILLM):
    """Any model on Vercel AI Gateway, through its OpenAI-compatible API."""

    name = "gateway"

    def __init__(self, model: str, **kwargs: Any) -> None:
        LLMProvider.__init__(self, model, **kwargs)
        from openai import AsyncOpenAI

        # The token is short-lived, so it is read for each request.
        self._client = AsyncOpenAI(
            api_key=gateway_token_async, base_url=f"{BASE_URL}/v1", max_retries=0
        )


class GroqLLM(_ChatCompletionsLLM):
    name = "groq"

    def __init__(self, model: str, *, api_key: str, **kwargs: Any) -> None:
        super().__init__(model, **kwargs)
        from groq import AsyncGroq

        self._client = AsyncGroq(api_key=api_key, max_retries=0)

    async def _structured(
        self, messages: list[Message], schema: type[BaseModel], *, max_tokens: int
    ) -> tuple[str, Usage]:
        # JSON mode is supported on every Groq model; schema mode is not, so
        # the schema goes in the system prompt.
        prompt = [Message("system", schema_instruction(schema)), *messages]
        response = await self._create(
            prompt,
            temperature=0.0,
            max_tokens=max_tokens,
            response_format={"type": "json_object"},
        )
        return response.choices[0].message.content or json.dumps({}), self._usage(response)
