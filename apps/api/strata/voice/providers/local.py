"""Free speech models that run on the API's own CPU. No key, and no audio
leaves the server. Needs the `voice` extra.

- Speech-to-text: Whisper through faster-whisper (CTranslate2, int8). Whisper
  isn't a streaming model, so interim transcripts come from decoding what has
  been said so far, again and again, while the user talks.
- Text-to-speech: Piper, which synthesises far faster than real time on a CPU.
"""

from __future__ import annotations

import asyncio
import math
import re
import threading
from collections.abc import AsyncIterator, Iterator
from typing import Any

from strata.providers.onnx import model_folder
from strata.providers.types import ProviderError
from strata.voice.base import BYTES_PER_SECOND, SpeechToText, TextToSpeech, Transcript, samples

INTERIM_EVERY_S = 0.8
MIN_NEW_AUDIO_S = 0.5
# An interim decode that already covered all but this much audio is the answer.
REUSE_TAIL_S = 0.15
WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
MIN_CLAUSE_WORDS = 4  # shorter pieces sound clipped


class WhisperSpeechToText(SpeechToText):
    name = "local"
    streaming = True

    def __init__(self, model: str = "base.en", *, threads: int = 2) -> None:
        self.model = model
        self.threads = threads
        self._whisper: Any = None
        # One decode at a time: two would only make both slower on a small CPU.
        self._lock = threading.Lock()

    def load(self) -> Any:
        with self._lock:
            if self._whisper is None:
                try:
                    from faster_whisper import WhisperModel
                except ImportError as exc:
                    raise ProviderError(self.name, "install the 'voice' extra") from exc
                folder = model_folder(f"Systran/faster-whisper-{self.model}", WHISPER_FILES)
                self._whisper = WhisperModel(
                    str(folder), device="cpu", compute_type="int8", cpu_threads=self.threads
                )
            return self._whisper

    def _decode(self, pcm: bytes, hint: str | None) -> tuple[str, float]:
        whisper = self.load()
        with self._lock:
            segments, _ = whisper.transcribe(
                samples(pcm),
                language="en",
                beam_size=1,
                # No retries at higher temperatures: they can turn half a second
                # into ten, and a doubtful transcript is shown to the user anyway.
                temperature=0.0,
                # Silero VAD drops silence and steady noise, where Whisper
                # otherwise invents phrases like "Thanks for watching".
                vad_filter=True,
                condition_on_previous_text=False,
                without_timestamps=True,
                initial_prompt=hint,
            )
            kept = [s for s in segments if s.no_speech_prob < 0.6 or s.avg_logprob > -0.8]
        if not kept:
            return "", 0.0
        confidence = math.exp(sum(s.avg_logprob for s in kept) / len(kept))
        return " ".join(s.text.strip() for s in kept).strip(), round(confidence, 3)

    async def transcribe(
        self, audio: AsyncIterator[bytes], *, hint: str | None = None
    ) -> AsyncIterator[Transcript]:
        buffer = bytearray()

        async def fill() -> None:
            async for chunk in audio:
                buffer.extend(chunk)

        listening = asyncio.create_task(fill())
        covered = 0
        text, confidence = "", 0.0
        try:
            while True:
                await asyncio.wait({listening}, timeout=INTERIM_EVERY_S)
                if listening.done():
                    break
                if len(buffer) - covered < MIN_NEW_AUDIO_S * BYTES_PER_SECOND:
                    continue
                covered = len(buffer)
                text, confidence = await asyncio.to_thread(self._decode, bytes(buffer), hint)
                if text and not listening.done():
                    yield Transcript(text)
            await listening
            if not covered or len(buffer) - covered > REUSE_TAIL_S * BYTES_PER_SECOND:
                text, confidence = await asyncio.to_thread(self._decode, bytes(buffer), hint)
        finally:
            listening.cancel()
        yield Transcript(text, final=True, confidence=confidence)


class PiperTextToSpeech(TextToSpeech):
    name = "local"
    model = "piper"
    streaming = True

    def __init__(self, voice: str = "en_GB-vctk-medium", speaker: str | None = "p251") -> None:
        self.voice = voice if speaker is None else f"{voice}/{speaker}"
        self._voice_name, self._speaker = voice, speaker
        self.sample_rate = 22_050  # every "medium" and "high" Piper voice
        self._piper: Any = None
        self._lock = threading.Lock()

    def load(self) -> Any:
        with self._lock:
            if self._piper is None:
                try:
                    from piper_tts import PiperVoice
                except ImportError as exc:
                    raise ProviderError(self.name, "install the 'voice' extra") from exc
                # "en_GB-vctk-medium" lives at en/en_GB/vctk/medium/.
                locale, dataset, quality = self._voice_name.split("-")
                folder = f"{locale.split('_')[0]}/{locale}/{dataset}/{quality}"
                path = f"{folder}/{self._voice_name}.onnx"
                voices = model_folder("rhasspy/piper-voices", (path, f"{path}.json"))
                self._piper = PiperVoice.load(
                    str(voices / path), config_path=str(voices / f"{path}.json")
                )
                self.sample_rate = int(self._piper.config.sample_rate)
            return self._piper

    @staticmethod
    def _clauses(text: str) -> list[str]:
        """Piper returns nothing until a whole input is done, and legal sentences
        are long. Feeding it clause by clause lets the first words play while the
        rest is synthesised."""
        clauses: list[str] = []
        for part in re.split(r"(?<=[,;:])\s+", text):
            if clauses and len(clauses[-1].split()) < MIN_CLAUSE_WORDS:
                clauses[-1] += f" {part}"
            else:
                clauses.append(part)
        return clauses

    def _chunks(self, text: str) -> Iterator[bytes]:
        from piper_tts import SynthesisConfig

        piper = self.load()
        speaker = piper.config.speaker_id_map.get(self._speaker) if self._speaker else None
        for clause in self._clauses(text):
            for chunk in piper.synthesize(clause, SynthesisConfig(speaker_id=speaker)):
                yield chunk.audio_int16_bytes

    async def synthesize(self, text: str) -> AsyncIterator[bytes]:
        chunks = self._chunks(text)
        while (pcm := await asyncio.to_thread(next, chunks, None)) is not None:
            yield pcm
