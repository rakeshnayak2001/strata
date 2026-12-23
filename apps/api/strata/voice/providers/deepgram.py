"""Deepgram: streaming in both directions.

- Listen (WebSocket): microphone audio goes up as it is captured and interim
  transcripts come back, so little work is left when the user stops talking.
  https://developers.deepgram.com/reference/speech-to-text/listen-streaming
- Speak (HTTP): the response body streams PCM while it is synthesised.
  https://developers.deepgram.com/reference/text-to-speech/speak-request
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any
from urllib.parse import urlencode

import httpx

from strata.providers.errors import to_provider_error
from strata.providers.types import ProviderError
from strata.voice.base import SAMPLE_RATE, SpeechToText, TextToSpeech, Transcript


class DeepgramSpeechToText(SpeechToText):
    name = "deepgram"
    streaming = True
    usd_per_second = 0.0077 / 60  # nova-3 streaming, regular price, reviewed 2026-12

    def __init__(
        self,
        model: str = "nova-3",
        *,
        api_key: str,
        url: str = "wss://api.deepgram.com/v1/listen",
        timeout_s: float = 10.0,
    ) -> None:
        self.model = model
        self._api_key = api_key
        self._url = url
        self._timeout_s = timeout_s

    async def transcribe(
        self, audio: AsyncIterator[bytes], *, hint: str | None = None
    ) -> AsyncIterator[Transcript]:
        from websockets.asyncio.client import connect

        params = {
            "model": self.model,
            "language": "en-IN",
            "encoding": "linear16",
            "sample_rate": SAMPLE_RATE,
            "channels": 1,
            "interim_results": "true",
            "smart_format": "true",
        }
        settled: list[str] = []  # segments Deepgram won't revise any more
        confidences: list[float] = []
        try:
            async with connect(
                f"{self._url}?{urlencode(params)}",
                additional_headers={"Authorization": f"Token {self._api_key}"},
                open_timeout=self._timeout_s,
            ) as socket:

                async def upload() -> None:
                    async for chunk in audio:
                        await socket.send(chunk)
                    # Flush what is buffered, send the last results, then close.
                    await socket.send(json.dumps({"type": "CloseStream"}))

                uploading = asyncio.create_task(upload())
                try:
                    async for raw in socket:
                        message: dict[str, Any] = json.loads(raw)
                        if message.get("type") != "Results":
                            continue
                        best = message["channel"]["alternatives"][0]
                        heard = best["transcript"].strip()
                        if message.get("is_final") and heard:
                            settled.append(heard)
                            confidences.append(float(best.get("confidence", 0.0)))
                        text = " ".join([*settled, *([] if message.get("is_final") else [heard])])
                        if text.strip():
                            yield Transcript(text.strip())
                    await uploading
                finally:
                    uploading.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await uploading
        except ProviderError:
            raise
        except Exception as exc:
            raise to_provider_error(self.name, exc) from exc
        confidence = min(confidences) if confidences else 0.0
        yield Transcript(" ".join(settled), final=True, confidence=confidence)


class DeepgramTextToSpeech(TextToSpeech):
    name = "deepgram"
    sample_rate = 24_000
    streaming = True
    usd_per_character = 0.030 / 1000  # aura-2, reviewed 2026-12

    def __init__(
        self,
        voice: str = "aura-2-thalia-en",
        *,
        api_key: str,
        url: str = "https://api.deepgram.com/v1/speak",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self.model = self.voice = voice
        self._url = url
        self._headers = {"Authorization": f"Token {api_key}"}
        self._client = client or httpx.AsyncClient(timeout=20.0)

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        params: dict[str, str | int] = {
            "model": self.model,
            "encoding": "linear16",
            "sample_rate": self.sample_rate,
            "container": "none",
        }
        try:
            async with self._client.stream(
                "POST", self._url, params=params, headers=self._headers, json={"text": text}
            ) as response:
                if response.is_error:
                    await response.aread()
                    raise ProviderError(
                        self.name,
                        f"HTTP {response.status_code}",
                        transient=response.status_code in (429, 500, 502, 503, 504),
                    )
                async for chunk in response.aiter_bytes():
                    yield chunk
        except httpx.HTTPError as exc:
            raise to_provider_error(self.name, exc) from exc
