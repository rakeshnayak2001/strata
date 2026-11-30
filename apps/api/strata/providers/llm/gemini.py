from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel

from strata.providers.base import LLMProvider
from strata.providers.errors import to_provider_error
from strata.providers.types import Completion, Message, Usage, split_system


class GeminiLLM(LLMProvider):
    name = "gemini"

    def __init__(self, model: str, *, api_key: str, **kwargs: Any) -> None:
        super().__init__(model, **kwargs)
        from google import genai

        self._client = genai.Client(api_key=api_key)

    def _request(self, messages: list[Message], **config: Any) -> dict[str, Any]:
        from google.genai import types

        system, turns = split_system(messages)
        contents = [
            types.Content(
                role="model" if m.role == "assistant" else "user",
                parts=[types.Part(text=m.content)],
            )
            for m in turns
        ]
        return {
            "model": self.model,
            "contents": contents,
            "config": types.GenerateContentConfig(
                system_instruction=system,
                http_options=types.HttpOptions(timeout=int(self.timeout_s * 1000)),
                **config,
            ),
        }

    async def _generate(self, messages: list[Message], **config: Any) -> Any:
        try:
            return await self._client.aio.models.generate_content(
                **self._request(messages, **config)
            )
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc

    async def _stream(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> AsyncIterator[str | Usage]:
        request = self._request(messages, temperature=temperature, max_output_tokens=max_tokens)
        usage = Usage()
        try:
            async for chunk in await self._client.aio.models.generate_content_stream(**request):
                if chunk.usage_metadata is not None:
                    usage = self._usage(chunk)  # cumulative; the last one wins
                if chunk.text:
                    yield chunk.text
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc
        yield usage

    @staticmethod
    def _usage(response: Any) -> Usage:
        meta = response.usage_metadata
        if meta is None:
            return Usage()
        return Usage(meta.prompt_token_count or 0, meta.candidates_token_count or 0)

    async def _complete(
        self, messages: list[Message], *, temperature: float, max_tokens: int
    ) -> Completion:
        response = await self._generate(
            messages, temperature=temperature, max_output_tokens=max_tokens
        )
        return Completion(response.text or "", self._usage(response), self.model)

    async def _structured(
        self, messages: list[Message], schema: type[BaseModel], *, max_tokens: int
    ) -> tuple[str, Usage]:
        response = await self._generate(
            messages,
            temperature=0.0,
            max_output_tokens=max_tokens,
            response_mime_type="application/json",
            response_json_schema=schema.model_json_schema(),
        )
        return response.text or "", self._usage(response)
