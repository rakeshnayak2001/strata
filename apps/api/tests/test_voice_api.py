"""The voice WebSocket end to end: a real server and socket, real Postgres, the
offline brain, and fake speech providers."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy import select
from test_voice_providers import tone
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

from strata.agent.service import AgentService
from strata.api.ratelimit import limiter
from strata.config import get_settings
from strata.db.models import Conversation, Trace
from strata.db.session import get_sessionmaker
from strata.voice import factory
from strata.voice.providers.fake import FakeSpeechToText, FakeTextToSpeech

pytestmark = pytest.mark.db

RIGHTS = (
    b"# Fundamental Rights\n\n## Article 21\n\nNo person shall be deprived of his life or "
    b"personal liberty except according to procedure established by law.\n\n## Article 14\n\n"
    b"The State shall not deny to any person equality before the law."
)
SPEECH = tone(0.5, 0.1)


@pytest.fixture
async def collection_id(client: AsyncClient, app: FastAPI) -> str:
    cid: str = (await client.post("/collections", json={"name": "Rights"})).json()["id"]
    await client.post(f"/collections/{cid}/documents", files={"file": ("rights.md", RIGHTS)})
    await app.state.test_worker.run_once()
    return cid


@pytest.fixture
def stt() -> FakeSpeechToText:
    return FakeSpeechToText("What does Article 21 say about personal liberty?")


@pytest.fixture
def tts() -> FakeTextToSpeech:
    return FakeTextToSpeech()


@pytest.fixture(autouse=True)
def speech(monkeypatch: pytest.MonkeyPatch, stt: FakeSpeechToText, tts: FakeTextToSpeech) -> None:
    from strata.api.routes import voice

    monkeypatch.setattr(voice, "get_stt", lambda: stt)
    monkeypatch.setattr(voice, "get_tts", lambda: tts)
    limiter.reset()


class Caller:
    """A test client that keeps every event, and counts audio per turn."""

    def __init__(self, socket: ClientConnection) -> None:
        self.socket = socket
        self.events: list[dict[str, Any]] = []
        self.audio_after: list[tuple[int, int]] = []  # (index of last event, bytes)

    async def send(self, **message: Any) -> None:
        await self.socket.send(json.dumps(message))

    async def until(self, *kinds: str) -> dict[str, Any]:
        async with asyncio.timeout(10):
            while True:
                raw = await self.socket.recv()
                if isinstance(raw, bytes):
                    self.audio_after.append((len(self.events) - 1, len(raw)))
                    continue
                event: dict[str, Any] = json.loads(raw)
                self.events.append(event)
                if event["type"] in kinds:
                    return event
                assert event["type"] != "error", event

    async def say(self, turn: str, pcm: bytes = SPEECH, **extra: Any) -> None:
        await self.send(type="listen", turn=turn, **extra)
        for i in range(0, len(pcm), 3200):
            await self.socket.send(pcm[i : i + 3200])
        await self.send(type="stop")

    def kinds(self, turn: str) -> list[str]:
        return [e["type"] for e in self.events if e.get("turn") == turn]


Dial = Callable[..., Any]


@pytest.fixture
async def dial(live_url: str, collection_id: str) -> AsyncIterator[Dial]:
    import contextlib

    @contextlib.asynccontextmanager
    async def open_(cid: str = collection_id, **kwargs: Any) -> AsyncIterator[Caller]:
        url = f"{live_url.replace('http', 'ws')}/collections/{cid}/voice"
        async with connect(url, proxy=None, **kwargs) as socket:
            caller = Caller(socket)
            await caller.send(type="hello", session="s1")
            yield caller

    yield open_


async def saved_traces(count: int = 1) -> list[Trace]:
    """Traces are completed after the last event is sent."""
    for _ in range(100):
        async with get_sessionmaker()() as session:
            rows = list(await session.scalars(select(Trace).order_by(Trace.started_at)))
        if len(rows) >= count and all(r.spans[0]["attrs"].get("voice") for r in rows):
            return rows
        await asyncio.sleep(0.02)
    raise AssertionError("trace was not completed")


async def test_a_spoken_question_uses_the_same_agent_and_is_answered_aloud(
    dial: Dial, tts: FakeTextToSpeech
) -> None:
    async with dial() as caller:
        await caller.until("ready")
        await caller.say("t1")
        end = await caller.until("speech_end")

    kinds = caller.kinds("t1")
    transcripts = [e for e in caller.events if e["type"] == "transcript"]
    assert not transcripts[0]["final"] and transcripts[-1]["final"]
    nodes = [e["node"] for e in caller.events if e["type"] == "node_end"]
    assert nodes == ["router", "retriever", "select", "generator", "critic", "finalize"]

    # Nothing is spoken before the critic has passed the answer.
    critic = next(
        i for i, e in enumerate(caller.events)
        if e["type"] == "node_end" and e["node"] == "critic"
    )  # fmt: skip
    assert caller.audio_after and all(index > critic for index, _ in caller.audio_after)
    assert kinds.index("answer") < kinds.index("spoken") < kinds.index("speech")

    answer = next(e for e in caller.events if e["type"] == "answer")
    spoken = next(e for e in caller.events if e["type"] == "spoken")
    assert "[1]" in answer["answer"]
    assert tts.spoken == [s["text"] for s in spoken["sentences"]]
    assert tts.spoken[0].startswith("According to Article 21, no person")
    assert not any("[" in s for s in tts.spoken)
    assert spoken["sentences"][0]["chunk_ids"] == [answer["citations"][0]["chunk_id"]]
    assert end["first_audio_ms"] <= end["total_ms"]


async def test_voice_timings_join_the_request_trace(dial: Dial) -> None:
    async with dial() as caller:
        await caller.say("t1")
        await caller.until("speech_end")
        trace = (await saved_traces())[0]
    spans = {s["name"]: s for s in trace.spans}
    assert {"voice:stt", "voice:spoken_version", "voice:first_audio", "voice:tts"} <= set(spans)
    assert "node:critic" in spans  # one trace, not two
    assert spans["voice:stt"]["attrs"]["audio_s"] == 0.5
    assert spans["voice:tts"]["start_ms"] >= spans["node:critic"]["start_ms"]
    assert trace.duration_ms == spans["request"]["duration_ms"]
    assert spans["request"]["attrs"]["first_audio_ms"] > 0
    assert "audio" not in json.dumps(trace.spans).replace("audio_s", "").replace("first_audio", "")


async def test_interrupting_the_answer_stops_audio_and_listens(
    dial: Dial, tts: FakeTextToSpeech, monkeypatch: pytest.MonkeyPatch
) -> None:
    synthesize = tts.synthesize

    async def slowly(text: str) -> AsyncIterator[bytes]:
        async for chunk in synthesize(text):
            await asyncio.sleep(0.05)
            yield chunk

    monkeypatch.setattr(tts, "synthesize", slowly)
    async with dial() as caller:
        await caller.say("t1")
        await caller.until("speech")
        # The user starts talking: no separate interrupt message is needed.
        await caller.say("t2")
        interrupted = await caller.until("interrupted")
        assert interrupted["turn"] == "t1"
        mark = len(caller.events)
        await caller.until("speech_end")
        first, second = await saved_traces(2)

    assert "speech_end" not in caller.kinds("t1")
    # After `interrupted`, the next audio belongs to the new turn.
    next_audio = next(index for index, _ in caller.audio_after if index >= mark - 1)
    assert caller.events[next_audio] == {
        "type": "speech", "turn": "t2", "index": 0, "sample_rate": tts.sample_rate,
    }  # fmt: skip
    assert first.spans[0]["attrs"]["interrupted"] is True
    assert second.spans[0]["attrs"]["interrupted"] is False


async def test_interrupting_the_agent_cancels_the_run_but_keeps_the_question(
    dial: Dial, stt: FakeSpeechToText, tts: FakeTextToSpeech, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Cut off before the answer, then "and Article 14?": the first question is
    still what the follow-up refers to."""
    from strata.providers.factory import get_llm

    llm = get_llm()
    stream = llm.stream
    generating, cancelled = asyncio.Event(), asyncio.Event()

    async def stuck(*args: Any, **kwargs: Any) -> AsyncIterator[str]:
        if generating.is_set():
            async for delta in stream(*args, **kwargs):
                yield delta
            return
        generating.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            cancelled.set()
            raise
        yield ""

    monkeypatch.setattr(llm, "stream", stuck)
    async with dial() as caller:
        await caller.say("t1")
        await generating.wait()
        await caller.send(type="interrupt")
        interrupted = await caller.until("interrupted")
        assert cancelled.is_set()
        assert "answer" not in caller.kinds("t1") and not tts.spoken

        stt.text = "And what about equality before the law?"
        # As a client would that never learned the conversation id.
        await caller.say("t2")
        answer = await caller.until("answer")
        await caller.until("speech_end")
        traces = await saved_traces(2)

    assert answer["conversation_id"] == interrupted["conversation_id"]
    async with get_sessionmaker()() as session:
        conversation = await session.get(Conversation, uuid.UUID(answer["conversation_id"]))
    assert conversation is not None and "Article 21" in (conversation.summary or "")
    assert [t.status for t in traces] == ["cancelled", "ok"]


async def test_follow_up_carries_the_conversation(
    dial: Dial, stt: FakeSpeechToText, monkeypatch: pytest.MonkeyPatch
) -> None:
    summaries: list[str | None] = []
    stream = AgentService.stream

    async def spy(self: AgentService, *args: Any, **kwargs: Any) -> AsyncIterator[dict[str, Any]]:
        async for event in stream(self, *args, **kwargs):
            if event["type"] == "node_end" and event["node"] == "router":
                async with get_sessionmaker()() as session:
                    row = await session.get(Conversation, kwargs["state_sink"]["conversation_id"])
                    summaries.append(row.summary if row else None)
            yield event

    monkeypatch.setattr(AgentService, "stream", spy)
    async with dial() as caller:
        await caller.say("t1")
        first = await caller.until("answer")
        stt.text = "What about Article 14?"
        await caller.say("t2", conversation_id=first["conversation_id"])
        await caller.until("interrupted")
        second = await caller.until("answer")
    assert second["conversation_id"] == first["conversation_id"]
    assert summaries[0] is None and "Article 21" in (summaries[1] or "")


async def test_a_corrected_transcript_is_asked_again_and_spoken(
    dial: Dial, tts: FakeTextToSpeech
) -> None:
    async with dial() as caller:
        await caller.send(type="ask", turn="t1", question="What does Article 14 say?")
        await caller.until("speech_end")
    assert "transcript" not in caller.kinds("t1")
    assert tts.spoken[0].startswith("According to Article 14,")


async def test_an_unanswerable_question_says_so_aloud(dial: Dial, tts: FakeTextToSpeech) -> None:
    async with dial() as caller:
        await caller.send(type="ask", turn="t1", question="What is the GDP of Brazil?")
        await caller.until("speech_end")
    assert tts.spoken == ["I couldn't find the answer to that in these documents."]


@pytest.mark.parametrize("pcm", [bytes(32_000), b""])
async def test_silence_is_reported_and_never_reaches_the_agent(dial: Dial, pcm: bytes) -> None:
    async with dial() as caller:
        await caller.say("t1", pcm)
        await caller.until("no_speech")
    assert "node_start" not in caller.kinds("t1")


async def test_noise_without_words_is_reported(dial: Dial, stt: FakeSpeechToText) -> None:
    stt.text = " ... "
    async with dial() as caller:
        await caller.say("t1")
        event = await caller.until("no_speech")
    assert "words" in event["message"]


async def test_an_unclear_transcript_waits_for_the_user(dial: Dial, stt: FakeSpeechToText) -> None:
    stt.confidence = 0.2
    async with dial() as caller:
        await caller.say("t1")
        event = await caller.until("transcript")
        while not event["final"]:
            event = await caller.until("transcript")
        assert event["needs_confirmation"] is True
        await caller.send(type="ask", turn="t2", question=event["text"])
        await caller.until("speech_end")
    assert "node_start" not in caller.kinds("t1")


async def test_recording_length_is_capped(
    dial: Dial, stt: FakeSpeechToText, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("VOICE_MAX_RECORDING_S", "0.3")
    get_settings.cache_clear()
    async with dial() as caller:
        await caller.send(type="listen", turn="t1")
        for _ in range(10):
            await caller.socket.send(tone(0.1, 0.1))
        limit = await caller.until("recording_limit")
        await caller.until("speech_end")  # what was said is still answered
        trace = (await saved_traces())[0]
    assert limit["seconds"] == 0.3
    stt_span = next(s for s in trace.spans if s["name"] == "voice:stt")
    assert stt_span["attrs"]["audio_s"] == 0.3


async def test_turns_are_rate_limited(dial: Dial, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RATE_LIMIT_VOICE_PER_MIN", "1")
    get_settings.cache_clear()
    async with dial() as caller:
        await caller.send(type="ask", turn="t1", question="What does Article 14 say?")
        await caller.until("speech_end")
        await caller.send(type="ask", turn="t2", question="What does Article 21 say?")
        error = json.loads(await caller.socket.recv())
    assert (error["type"], error["code"], error["turn"]) == ("error", "rate_limited", "t2")


async def test_a_failing_speech_provider_is_a_readable_error(
    dial: Dial, stt: FakeSpeechToText, monkeypatch: pytest.MonkeyPatch
) -> None:
    from strata.providers.types import ProviderError

    async def down(*_: Any, **__: Any) -> AsyncIterator[Any]:
        raise ProviderError("deepgram", "HTTP 401: secret detail")
        yield

    monkeypatch.setattr(stt, "transcribe", down)
    async with dial() as caller:
        await caller.until("ready")
        await caller.say("t1")
        error = json.loads(await caller.socket.recv())
        assert error["code"] == "provider" and "secret" not in error["message"]
        # The connection survives, and typing still works.
        await caller.send(type="ask", turn="t2", question="What does Article 14 say?")
        await caller.until("speech_end")


async def test_access_is_checked(dial: Dial, live_url: str, collection_id: str) -> None:
    async with dial(str(uuid.uuid4())) as caller:
        with pytest.raises(ConnectionClosed) as closed:
            await caller.until("ready")
        assert closed.value.rcvd is not None and closed.value.rcvd.code == 4404

    with pytest.raises(InvalidStatus):  # another site's page can't open a socket
        async with dial(origin="https://evil.example"):
            pass
    for origin in ("http://localhost:3000", live_url):  # the web app, wherever it is served
        async with dial(origin=origin) as caller:
            await caller.until("ready")

    url = f"{live_url.replace('http', 'ws')}/collections/{collection_id}/voice"
    async with connect(url, proxy=None) as socket:
        await socket.send(json.dumps({"type": "hello", "token": "sk_strata_nope"}))
        with pytest.raises(ConnectionClosed) as closed:
            await socket.recv()
        assert closed.value.rcvd is not None and closed.value.rcvd.code == 4401


async def test_malformed_messages_do_not_end_the_session(dial: Dial) -> None:
    async with dial() as caller:
        await caller.until("ready")
        for bad in ("not json", '{"type": "dance"}', '{"type": "ask", "turn": "t"}'):
            await caller.socket.send(bad)
            assert json.loads(await caller.socket.recv())["code"] == "bad_message"
        await caller.socket.send(b"\x00" * 100)  # audio with no turn is ignored
        await caller.send(type="ask", turn="t1", question="What does Article 14 say?")
        await caller.until("speech_end")


async def test_voice_is_off_unless_configured(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from strata.api.routes import voice

    monkeypatch.setattr(voice, "get_stt", factory.get_stt)
    monkeypatch.setattr(voice, "get_tts", factory.get_tts)
    info = (await client.get("/voice")).json()
    assert info["enabled"] is False
    monkeypatch.setenv("STT_PROVIDER", "deepgram")
    get_settings.cache_clear()
    factory.get_stt.cache_clear()
    assert (await client.get("/voice")).json()["enabled"] is False  # key missing
