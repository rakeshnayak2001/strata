"""Offline speech for tests: a canned transcript and a quiet tone.

Never enabled by default, because it ignores what you actually say.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import numpy as np

from strata.voice.base import SpeechToText, TextToSpeech, Transcript


class FakeSpeechToText(SpeechToText):
    name = "fake"
    model = "fake-stt"
    streaming = True

    def __init__(self, text: str = "What does Article 21 protect?") -> None:
        self.text = text
        self.confidence: float | None = 1.0

    async def transcribe(
        self, audio: AsyncIterator[bytes], *, hint: str | None = None
    ) -> AsyncIterator[Transcript]:
        words = self.text.split()
        heard = 0
        async for _ in audio:
            if heard < len(words):
                heard += 1
                yield Transcript(" ".join(words[:heard]))
        yield Transcript(self.text, final=True, confidence=self.confidence)


class FakeTextToSpeech(TextToSpeech):
    name = "fake"
    model = "fake-tts"
    voice = "tone"
    sample_rate = 16_000
    streaming = True

    def __init__(self, seconds_per_word: float = 0.15) -> None:
        self.seconds_per_word = seconds_per_word
        self.spoken: list[str] = []

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        self.spoken.append(text)
        size = int(self.sample_rate * self.seconds_per_word)
        tone = 0.05 * np.sin(2 * np.pi * 220 * np.arange(size) / self.sample_rate)
        chunk = (tone * 32767).astype("<i2").tobytes()
        for _ in text.split():
            await asyncio.sleep(0)
            yield chunk
