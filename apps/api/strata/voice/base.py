"""The two speech interfaces, and the audio format they agree on.

Audio is raw 16-bit little-endian mono PCM in both directions: no containers to
parse, any chunk boundary is valid, and playback can start on the first chunk.
Microphone audio is always 16 kHz; each TextToSpeech says what it produces.
"""

from __future__ import annotations

import io
import wave
from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass

import numpy as np

SAMPLE_RATE = 16_000
BYTES_PER_SECOND = SAMPLE_RATE * 2


@dataclass(frozen=True, slots=True)
class Transcript:
    text: str
    final: bool = False
    # 0..1 where the provider reports one. Low values ask the user to confirm.
    confidence: float | None = None


class SpeechToText(ABC):
    name: str
    model: str
    # Whether transcripts arrive while the user is still speaking.
    streaming: bool = False
    # List price, for the cost shown in traces. Zero for local models.
    usd_per_second: float = 0.0

    @abstractmethod
    def transcribe(
        self, audio: AsyncIterator[bytes], *, hint: str | None = None
    ) -> AsyncIterator[Transcript]:
        """Consume microphone PCM until the iterator ends, yielding interim
        transcripts (each replaces the last) and exactly one final one.

        `hint` is a short description of the documents, for providers that can
        bias recognition towards their vocabulary."""


class TextToSpeech(ABC):
    name: str
    model: str
    voice: str
    sample_rate: int
    # Whether audio arrives before the whole sentence is synthesised.
    streaming: bool = False
    usd_per_character: float = 0.0

    @abstractmethod
    def synthesize(self, text: str) -> AsyncIterator[bytes]:
        """Yield PCM for one sentence."""


async def collect(audio: AsyncIterator[bytes]) -> bytes:
    buffer = bytearray()
    async for chunk in audio:
        buffer.extend(chunk)
    return bytes(buffer)


def samples(pcm: bytes) -> np.ndarray:
    """PCM bytes to float samples in [-1, 1]; an odd trailing byte is dropped."""
    return np.frombuffer(pcm[: len(pcm) // 2 * 2], dtype="<i2").astype(np.float32) / 32768.0


def loudest_level(pcm: bytes, window_s: float = 0.1) -> float:
    """RMS of the loudest `window_s` of audio. The whole clip's RMS would let a
    long pause hide a short question."""
    audio = samples(pcm)
    size = int(SAMPLE_RATE * window_s)
    if len(audio) < size:
        return 0.0
    windows = audio[: len(audio) // size * size].reshape(-1, size)
    return float(np.sqrt((windows**2).mean(axis=1)).max())


def to_wav(pcm: bytes, sample_rate: int = SAMPLE_RATE) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sample_rate)
        f.writeframes(pcm)
    return out.getvalue()


def from_wav(data: bytes) -> tuple[bytes, int]:
    with wave.open(io.BytesIO(data), "rb") as f:
        if f.getnchannels() != 1 or f.getsampwidth() != 2:
            raise ValueError("expected 16-bit mono WAV")
        return f.readframes(f.getnframes()), f.getframerate()
