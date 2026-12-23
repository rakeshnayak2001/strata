"""Speech through Vercel AI Gateway's REST endpoints.

Both endpoints take one JSON request and return one JSON response, so audio
isn't streamed within a sentence. Speaking sentence by sentence still lets
playback begin before the rest is synthesised.
https://vercel.com/docs/ai-gateway/modalities/speech-to-text
https://vercel.com/docs/ai-gateway/modalities/text-to-speech
"""

from __future__ import annotations

import base64
from collections.abc import AsyncIterator
from typing import Any

import httpx

from strata.providers.base import with_retries
from strata.providers.errors import to_provider_error
from strata.providers.gateway import BASE_URL, gateway_token
from strata.providers.types import ProviderError
from strata.voice.base import SpeechToText, TextToSpeech, Transcript, collect, from_wav, to_wav


class _GatewayClient:
    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client or httpx.AsyncClient(timeout=30.0)

    async def call(self, kind: str, model: str, body: dict[str, Any]) -> dict[str, Any]:
        async def post() -> dict[str, Any]:
            try:
                response = await self._client.post(
                    f"{BASE_URL}/v4/ai/{kind}-model",
                    headers={
                        "Authorization": f"Bearer {gateway_token()}",
                        "ai-gateway-protocol-version": "0.0.1",
                        f"ai-{kind}-model-specification-version": "4",
                        "ai-model-id": model,
                    },
                    json=body,
                )
            except httpx.HTTPError as exc:
                raise to_provider_error("gateway", exc) from exc
            if response.is_error:
                raise ProviderError(
                    "gateway",
                    f"HTTP {response.status_code}: {response.text[:300]}",
                    transient=response.status_code in (429, 500, 502, 503, 504),
                )
            data: dict[str, Any] = response.json()
            return data

        return await with_retries(post, max_attempts=2)


class GatewaySpeechToText(SpeechToText):
    name = "gateway"
    usd_per_second = 0.000075  # openai/gpt-transcribe, reviewed 2026-12

    def __init__(
        self, model: str = "openai/gpt-transcribe", *, client: httpx.AsyncClient | None = None
    ) -> None:
        self.model = model
        self._gateway = _GatewayClient(client)

    async def transcribe(
        self, audio: AsyncIterator[bytes], *, hint: str | None = None
    ) -> AsyncIterator[Transcript]:
        wav = to_wav(await collect(audio))
        result = await self._gateway.call(
            "transcription",
            self.model,
            {"audio": base64.b64encode(wav).decode(), "mediaType": "audio/wav"},
        )
        yield Transcript(str(result.get("text") or "").strip(), final=True)


class GatewayTextToSpeech(TextToSpeech):
    name = "gateway"
    sample_rate = 24_000
    usd_per_character = 0.000015  # openai/tts-1, reviewed 2026-12

    def __init__(
        self,
        model: str = "openai/tts-1",
        voice: str = "alloy",
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model, self.voice = model, voice
        self._gateway = _GatewayClient(client)

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        result = await self._gateway.call(
            "speech", self.model, {"text": text, "voice": self.voice, "outputFormat": "wav"}
        )
        try:
            pcm, rate = from_wav(base64.b64decode(result["audio"]))
        except Exception as exc:
            raise ProviderError(self.name, f"unreadable audio: {exc}") from exc
        if rate != self.sample_rate:
            raise ProviderError(self.name, f"expected {self.sample_rate} Hz audio, got {rate}")
        yield pcm
