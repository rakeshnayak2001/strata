"""One voice connection: listen, ask the agent, speak, and stop when interrupted.

Transport-free, so it can be tested without a socket. The route feeds it
messages and gives it two functions, one that sends JSON events and one that
sends audio.

At most one turn runs at a time, in its own task. Starting a turn, or an
explicit interrupt, cancels the running one and waits until it has stopped
before anything else is sent, so no audio of the old answer can follow the
`interrupted` event.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from strata.agent.schemas import AgentAnswer
from strata.agent.service import AgentService
from strata.db.models import Collection
from strata.observability.traces import TraceBuilder, extend_trace, save_trace
from strata.providers.types import ProviderError
from strata.providers.usage import UsageLedger, usage_scope
from strata.retrieval.retriever import EmbeddingMismatchError
from strata.retrieval.search import load_chunks
from strata.retrieval.types import RetrievalMode
from strata.voice.base import BYTES_PER_SECOND, SpeechToText, TextToSpeech, loudest_level
from strata.voice.spoken import build_spoken
from strata.voice.text import normalise_transcript

logger = logging.getLogger(__name__)

# RMS of the loudest 100 ms. A quiet room is around 0.001, speech 0.02 and up.
SILENCE_LEVEL = 0.004
# Below this, show the transcript and let the user confirm instead of guessing.
MIN_CONFIDENCE = 0.45

SendEvent = Callable[[dict[str, Any]], Awaitable[None]]
SendAudio = Callable[[bytes], Awaitable[None]]


class Recording:
    """Microphone audio for one turn, bounded in length, readable as it arrives.
    It lives in memory for the length of the turn and is never stored."""

    def __init__(self, max_seconds: float) -> None:
        self.max_bytes = int(max_seconds * BYTES_PER_SECOND)
        self.audio = bytearray()
        self.ended_at: float | None = None  # wall clock, when the user stopped
        self._changed = asyncio.Event()

    @property
    def seconds(self) -> float:
        return len(self.audio) / BYTES_PER_SECOND

    def add(self, pcm: bytes) -> bool:
        """Append audio. False once the recording is full."""
        if self.ended_at is None:
            self.audio.extend(pcm[: self.max_bytes - len(self.audio)])
            self._changed.set()
        return len(self.audio) < self.max_bytes

    def end(self) -> None:
        if self.ended_at is None:
            self.ended_at = time.time()
            self._changed.set()

    async def stream(self) -> AsyncIterator[bytes]:
        position = 0
        while True:
            self._changed.clear()
            if position < len(self.audio):
                chunk = bytes(self.audio[position:])
                position += len(chunk)
                yield chunk
            elif self.ended_at is not None:
                return
            else:
                await self._changed.wait()


@dataclass(slots=True)
class Turn:
    id: str
    conversation_id: uuid.UUID | None
    mode: RetrievalMode
    recording: Recording | None = None
    question: str | None = None
    # Filled in as the turn runs; read when it is cancelled.
    trace: TraceBuilder | None = None
    trace_id: uuid.UUID | None = None
    sink: dict[str, Any] = field(default_factory=dict)
    answered: bool = False
    speaking: bool = False


class VoiceSession:
    def __init__(
        self,
        *,
        service: AgentService,
        stt: SpeechToText,
        tts: TextToSpeech,
        collection: Collection,
        user_id: uuid.UUID,
        send: SendEvent,
        send_audio: SendAudio,
        max_recording_s: float,
    ) -> None:
        self.service, self.stt, self.tts = service, stt, tts
        self.collection, self.user_id = collection, user_id
        self._send, self._send_audio = send, send_audio
        self.max_recording_s = max_recording_s
        self._turn: Turn | None = None
        self._task: asyncio.Task[None] | None = None

    # --- commands from the client ----------------------------------------------

    async def listen(
        self, turn_id: str, conversation_id: uuid.UUID | None, mode: RetrievalMode
    ) -> None:
        """Start a spoken turn. Audio follows through `audio()` until `stop()`."""
        await self.interrupt()
        recording = Recording(self.max_recording_s)
        turn = Turn(turn_id, self._continue(conversation_id), mode, recording=recording)
        self._start(turn)

    async def ask(
        self, turn_id: str, question: str, conversation_id: uuid.UUID | None, mode: RetrievalMode
    ) -> None:
        """Ask in text and hear the answer, e.g. after correcting a transcript."""
        await self.interrupt()
        self._start(Turn(turn_id, self._continue(conversation_id), mode, question=question))

    async def audio(self, pcm: bytes) -> None:
        turn = self._turn
        if turn is None or turn.recording is None or turn.recording.ended_at is not None:
            return  # frames still in flight after a stop or an interrupt
        if not turn.recording.add(pcm):
            turn.recording.end()
            await self._send(
                {"type": "recording_limit", "turn": turn.id, "seconds": self.max_recording_s}
            )

    async def stop(self) -> None:
        """The user finished speaking."""
        if self._turn is not None and self._turn.recording is not None:
            self._turn.recording.end()

    async def interrupt(self) -> None:
        """Stop the running turn, wherever it is, and confirm once it has stopped."""
        turn, task = self._turn, self._task
        if turn is None or task is None or task.done():
            return
        task.cancel()
        await asyncio.wait({task})
        conversation_id = turn.sink.get("conversation_id")
        if not turn.answered and turn.question and conversation_id:
            self.service.remember_interrupted(conversation_id, turn.question)
        await self._save_interrupted_trace(turn)
        await self._send(
            {
                "type": "interrupted",
                "turn": turn.id,
                "conversation_id": conversation_id or turn.conversation_id,
            }
        )

    async def close(self) -> None:
        if self._task is not None and not self._task.done():
            self._task.cancel()
            await asyncio.wait({self._task})

    # --- running a turn ----------------------------------------------------------

    def _continue(self, conversation_id: uuid.UUID | None) -> uuid.UUID | None:
        """The client learns the conversation id with the first answer. If it was
        interrupted before that, continue the conversation this socket knows."""
        if conversation_id is None and self._turn is not None and not self._turn.answered:
            return self._turn.sink.get("conversation_id")
        return conversation_id

    def _start(self, turn: Turn) -> None:
        self._turn = turn
        self._task = asyncio.create_task(self._run(turn))

    async def _run(self, turn: Turn) -> None:
        try:
            if turn.recording is not None and not await self._hear(turn, turn.recording):
                return
            await self._answer(turn)
        except asyncio.CancelledError:
            raise
        except (ProviderError, EmbeddingMismatchError) as exc:
            logger.warning("voice turn failed: %s", exc)
            message = (
                f"The {exc.provider} service is unavailable right now. Please retry, or type."
                if isinstance(exc, ProviderError)
                else str(exc)
            )
            await self._send(
                {"type": "error", "turn": turn.id, "code": "provider", "message": message}
            )
        except Exception:
            logger.exception("voice turn failed")
            await self._send(
                {
                    "type": "error",
                    "turn": turn.id,
                    "code": "internal",
                    "message": "Something went wrong while answering. Please retry.",
                }
            )

    async def _hear(self, turn: Turn, recording: Recording) -> bool:
        """Transcribe. True if there is a question worth asking."""
        text, confidence = "", None
        hint = f"A question about {self.collection.name}."
        async for transcript in self.stt.transcribe(recording.stream(), hint=hint):
            text = normalise_transcript(transcript.text)
            confidence = transcript.confidence
            if not transcript.final and text:
                await self._send(
                    {"type": "transcript", "turn": turn.id, "text": text, "final": False}
                )
        heard_at = time.time()
        ended_at = recording.ended_at or heard_at
        # The request the user waits for begins when they stop talking.
        turn.trace = TraceBuilder("ask", started=ended_at)
        turn.trace.add_span(
            "voice:stt",
            "voice",
            (heard_at - ended_at) * 1000,
            provider=self.stt.name,
            model=self.stt.model,
            audio_s=round(recording.seconds, 2),
            confidence=confidence,
            cost_usd=round(recording.seconds * self.stt.usd_per_second, 6),
        )
        silent = loudest_level(bytes(recording.audio)) < SILENCE_LEVEL
        recording.audio.clear()
        if silent or not any(c.isalnum() for c in text):
            await self._send(
                {
                    "type": "no_speech",
                    "turn": turn.id,
                    "message": "I didn't hear anything. Check your microphone, or type instead."
                    if silent
                    else "I couldn't make out any words. Try again closer to the microphone.",
                }
            )
            return False
        unclear = confidence is not None and confidence < MIN_CONFIDENCE
        await self._send(
            {
                "type": "transcript",
                "turn": turn.id,
                "text": text,
                "final": True,
                "confidence": confidence,
                "needs_confirmation": unclear,
            }
        )
        turn.question = text
        return not unclear

    async def _answer(self, turn: Turn) -> None:
        assert turn.question is not None
        turn.trace = trace = turn.trace or TraceBuilder("ask")
        answer: AgentAnswer | None = None
        stored_spans = 0
        events = self.service.stream(
            self.collection,
            turn.question,
            user_id=self.user_id,
            conversation_id=turn.conversation_id,
            retrieval_mode=turn.mode,
            state_sink=turn.sink,
            trace=trace,
        )
        async with contextlib.aclosing(events) as stream:  # type: ignore[type-var]
            async for event in stream:
                if event["type"] == "answer":
                    answer = AgentAnswer.model_validate(
                        {k: v for k, v in event.items() if k != "type"}
                    )
                    turn.answered, turn.trace_id = True, answer.trace_id
                    stored_spans = len(trace.spans)
                await self._send({**event, "turn": turn.id})
                if answer is not None:
                    break  # don't wait for the memory summary; it runs on its own
        assert answer is not None
        await self._speak(turn, trace, answer, stored_spans)

    async def _speak(
        self, turn: Turn, trace: TraceBuilder, answer: AgentAnswer, stored_spans: int
    ) -> None:
        assert turn.question is not None
        began = time.time()
        chunks = turn.sink.get("context") or []
        cited = [c.chunk_id for c in answer.citations]
        if cited and not {c.chunk_id for c in chunks} >= set(cited):  # served from the cache
            async with self.service.sessionmaker() as session:
                chunks = await load_chunks(session, cited)
        await self._send({"type": "step", "turn": turn.id, "step": "preparing_speech"})
        with usage_scope() as ledger:
            spoken = await build_spoken(self.service.agent.llm, turn.question, answer, chunks)
        trace.add_model_calls(ledger)
        turn.sink["speech_cost_usd"] = ledger.cost_usd
        trace.add_span(
            "voice:spoken_version",
            "voice",
            (time.time() - began) * 1000,
            version=spoken.kind,
            sentences=len(spoken.sentences),
        )
        await self._send({"type": "spoken", "turn": turn.id, **spoken.model_dump(mode="json")})

        began = time.time()
        first_audio_ms: float | None = None
        characters = 0
        turn.speaking = True
        finished = False
        try:
            for index, sentence in enumerate(spoken.sentences):
                characters += len(sentence.text)
                started = False
                async for pcm in self.tts.synthesize(sentence.text):
                    if not started:
                        started = True
                        # Always precedes the audio it describes.
                        await self._send(
                            {
                                "type": "speech",
                                "turn": turn.id,
                                "index": index,
                                "sample_rate": self.tts.sample_rate,
                            }
                        )
                    await self._send_audio(pcm)
                    if first_audio_ms is None:
                        first_audio_ms = round((time.time() - trace.started) * 1000, 1)
                        trace.add_span("voice:first_audio", "voice", (time.time() - began) * 1000)
            finished = True
        finally:
            trace.add_span(
                "voice:tts",
                "voice",
                (time.time() - began) * 1000,
                provider=self.tts.name,
                model=self.tts.model,
                voice=self.tts.voice,
                characters=characters,
                interrupted=not finished,
            )
            if finished:
                await self._extend(turn, trace, stored_spans, first_audio_ms, characters)
            else:
                turn.sink["unsaved"] = (stored_spans, first_audio_ms, characters)
        await self._send(
            {
                "type": "speech_end",
                "turn": turn.id,
                "first_audio_ms": first_audio_ms,
                "total_ms": round((time.time() - trace.started) * 1000, 1),
            }
        )

    # --- traces --------------------------------------------------------------------

    async def _extend(
        self,
        turn: Turn,
        trace: TraceBuilder,
        stored_spans: int,
        first_audio_ms: float | None,
        characters: int,
        interrupted: bool = False,
    ) -> None:
        if turn.trace_id is None:
            return
        speech_cost = (
            characters * self.tts.usd_per_character
            + turn.sink.get("speech_cost_usd", 0.0)
            + sum(s["attrs"]["cost_usd"] for s in trace.spans if s["name"] == "voice:stt")
        )
        await extend_trace(
            self.service.sessionmaker,
            turn.trace_id,
            trace,
            since=stored_spans,
            cost_usd=speech_cost,
            attrs={
                "voice": True,
                "first_audio_ms": first_audio_ms,
                "interrupted": interrupted,
            },
        )

    async def _save_interrupted_trace(self, turn: Turn) -> None:
        if turn.trace is None or turn.question is None or not self.service.traces_enabled:
            return
        if turn.answered:
            stored, first_audio_ms, characters = turn.sink.get(
                "unsaved", (len(turn.trace.spans), None, 0)
            )
            await self._extend(
                turn, turn.trace, stored, first_audio_ms, characters, interrupted=True
            )
            return
        spans = turn.trace.finish(
            "cancelled",
            question=turn.question,
            collection_id=str(self.collection.id),
            outcome="interrupted",
            voice=True,
            interrupted=True,
        )
        await save_trace(
            self.service.sessionmaker, turn.trace, spans,
            user_id=self.user_id, query_id=None, ledger=UsageLedger(), status="cancelled",
        )  # fmt: skip
