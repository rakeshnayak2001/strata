"""Speech providers against stand-ins for their real protocols. No keys, no network."""

from __future__ import annotations

import base64
import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import numpy as np
import pytest
from websockets.asyncio.server import ServerConnection, serve

from strata.config import get_settings
from strata.providers.gateway import VercelTokenMiddleware, gateway_token
from strata.providers.types import ProviderError
from strata.voice.base import SAMPLE_RATE, Transcript, from_wav, loudest_level, to_wav
from strata.voice.providers.deepgram import DeepgramSpeechToText, DeepgramTextToSpeech
from strata.voice.providers.gateway import GatewaySpeechToText, GatewayTextToSpeech
from strata.voice.providers.local import PiperTextToSpeech, WhisperSpeechToText


async def frames(*chunks: bytes) -> AsyncIterator[bytes]:
    for chunk in chunks:
        yield chunk


async def heard(transcripts: AsyncIterator[Transcript]) -> list[Transcript]:
    return [t async for t in transcripts]


def tone(seconds: float, level: float) -> bytes:
    t = np.arange(int(SAMPLE_RATE * seconds)) / SAMPLE_RATE
    pcm: bytes = (level * np.sqrt(2) * np.sin(2 * np.pi * 200 * t) * 32767).astype("<i2").tobytes()
    return pcm


def test_level_finds_a_short_word_in_a_long_silence() -> None:
    clip = bytes(SAMPLE_RATE * 2 * 5) + tone(0.3, 0.1) + bytes(SAMPLE_RATE * 2 * 5)
    assert loudest_level(clip) == pytest.approx(0.1, rel=0.1)
    assert loudest_level(bytes(SAMPLE_RATE)) == 0
    assert loudest_level(b"\x01") == 0  # an odd byte isn't a sample


def test_wav_round_trip() -> None:
    pcm = tone(0.1, 0.2)
    assert from_wav(to_wav(pcm)) == (pcm, SAMPLE_RATE)


async def test_deepgram_streams_audio_up_and_transcripts_down() -> None:
    received: dict[str, Any] = {"audio": b""}

    def result(text: str, final: bool) -> str:
        alternative = {"transcript": text, "confidence": 0.9}
        return json.dumps(
            {"type": "Results", "is_final": final, "channel": {"alternatives": [alternative]}}
        )

    async def deepgram(socket: ServerConnection) -> None:
        assert socket.request is not None
        received["path"] = socket.request.path
        received["auth"] = socket.request.headers["Authorization"]
        async for message in socket:
            if isinstance(message, bytes):
                received["audio"] += message
                await socket.send(result("what does", final=False))
            elif json.loads(message)["type"] == "CloseStream":
                await socket.send(result("What does Article 21", final=True))
                await socket.send(result("protect?", final=True))
                await socket.send(json.dumps({"type": "Metadata"}))
                return

    async with serve(deepgram, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        stt = DeepgramSpeechToText(api_key="k", url=f"ws://127.0.0.1:{port}/v1/listen")
        transcripts = await heard(stt.transcribe(frames(b"\x01\x00" * 10, b"\x02\x00" * 10)))

    assert received["auth"] == "Token k"
    assert "encoding=linear16" in received["path"] and "sample_rate=16000" in received["path"]
    assert len(received["audio"]) == 40
    assert transcripts[0] == Transcript("what does")
    assert transcripts[-1] == Transcript("What does Article 21 protect?", True, 0.9)
    assert sum(t.final for t in transcripts) == 1


async def test_deepgram_connection_failure_is_a_provider_error() -> None:
    stt = DeepgramSpeechToText(api_key="k", url="ws://127.0.0.1:9/v1/listen", timeout_s=1)
    with pytest.raises(ProviderError):
        await heard(stt.transcribe(frames(b"")))


async def test_deepgram_speech_is_streamed_pcm() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Token k"
        assert json.loads(request.content) == {"text": "Hello."}
        assert request.url.params["container"] == "none"
        return httpx.Response(200, content=b"\x01\x02" * 100)

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    tts = DeepgramTextToSpeech(api_key="k", client=client)
    assert b"".join([c async for c in tts.synthesize("Hello.")]) == b"\x01\x02" * 100

    failing = httpx.AsyncClient(transport=httpx.MockTransport(lambda _r: httpx.Response(429)))
    with pytest.raises(ProviderError) as error:
        _ = [c async for c in DeepgramTextToSpeech(api_key="k", client=failing).synthesize("Hi.")]
    assert error.value.transient


async def test_gateway_speech_round_trip(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AI_GATEWAY_API_KEY", "gw")
    get_settings.cache_clear()
    speech = tone(0.1, 0.2)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == "Bearer gw"
        body = json.loads(request.content)
        if request.url.path.endswith("/transcription-model"):
            assert request.headers["ai-model-id"] == "openai/gpt-transcribe"
            pcm, rate = from_wav(base64.b64decode(body["audio"]))
            assert (pcm, rate) == (speech, SAMPLE_RATE)
            return httpx.Response(200, json={"text": " What is Article 21? "})
        assert body["text"] == "Hello." and body["outputFormat"] == "wav"
        wav = to_wav(speech, 24_000)
        return httpx.Response(200, json={"audio": base64.b64encode(wav).decode()})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    stt = GatewaySpeechToText(client=client)
    assert await heard(stt.transcribe(frames(speech))) == [Transcript("What is Article 21?", True)]
    tts = GatewayTextToSpeech(client=client)
    assert b"".join([c async for c in tts.synthesize("Hello.")]) == speech


async def test_gateway_uses_the_request_token_only_on_vercel(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: list[str | None] = []

    async def app(_scope: Any, _receive: Any, _send: Any) -> None:
        try:
            seen.append(gateway_token())
        except ProviderError:
            seen.append(None)

    scope = {"type": "websocket", "headers": [(b"x-vercel-oidc-token", b"oidc")]}
    monkeypatch.delenv("VERCEL_OIDC_TOKEN", raising=False)
    await VercelTokenMiddleware(app)(scope, None, None)  # type: ignore[arg-type]
    monkeypatch.setenv("VERCEL", "1")
    await VercelTokenMiddleware(app)(scope, None, None)  # type: ignore[arg-type]
    # A header anyone can send is ignored off Vercel, and nothing leaks between requests.
    assert seen == [None, "oidc"]
    with pytest.raises(ProviderError):
        gateway_token()


async def test_whisper_shows_interim_text_and_finishes_with_all_the_audio(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The rolling decode, with the model itself replaced."""
    import asyncio

    from strata.voice.providers import local

    monkeypatch.setattr(local, "INTERIM_EVERY_S", 0.05)
    decoded: list[int] = []

    def decode(_self: Any, pcm: bytes, _hint: str | None) -> tuple[str, float]:
        decoded.append(len(pcm))
        return f"{len(pcm) // SAMPLE_RATE} words", 0.8

    monkeypatch.setattr(WhisperSpeechToText, "_decode", decode)

    async def speaking() -> AsyncIterator[bytes]:
        for _ in range(4):
            yield tone(0.5, 0.1)
            await asyncio.sleep(0.07)

    transcripts = await heard(WhisperSpeechToText().transcribe(speaking()))
    assert len(transcripts) > 1
    assert not any(t.final for t in transcripts[:-1])
    assert transcripts[-1].final and decoded[-1] == SAMPLE_RATE * 2 * 2


def test_long_sentences_are_synthesised_clause_by_clause() -> None:
    sentence = (
        "According to Article 22, every person who is arrested, and detained in custody, "
        "shall be produced before a magistrate: within twenty-four hours."
    )
    clauses = PiperTextToSpeech._clauses(sentence)
    assert clauses[0] == "According to Article 22,"
    assert " ".join(clauses) == sentence
    assert PiperTextToSpeech._clauses("Yes, no person shall.") == ["Yes, no person shall."]
