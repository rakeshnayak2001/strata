"""Talk to the agent over one WebSocket.

A WebSocket, not SSE, because voice needs both directions at once: microphone
audio goes up while transcripts come down, and an interruption has to reach the
server in the middle of an answer.

Client to server (JSON text frames, plus binary PCM frames while listening):

    {"type": "hello", "token": "...", "session": "..."}       first message
    {"type": "listen", "turn": "t1", "conversation_id": null, "mode": "hybrid_rerank"}
    <binary: 16 kHz 16-bit mono PCM> ...
    {"type": "stop"}                                           finished speaking
    {"type": "interrupt"}                                      stop answering
    {"type": "ask", "turn": "t2", "question": "...", "conversation_id": "..."}

Server to client (every event of a turn carries its `turn` id):

    ready, transcript, no_speech, recording_limit
    node_start, node_end, token, draft_discarded, cache_hit, answer   (as in /ask)
    step, spoken, speech, <binary PCM>, speech_end, interrupted, error

Browsers can't set headers on a WebSocket, so credentials travel in the first
message rather than in the URL, where they would end up in access logs.
"""

from __future__ import annotations

import asyncio
import json
import logging
import math
import uuid
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Depends, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from strata.agent.service import get_agent_service
from strata.api.auth import AuthError, Principal, resolve_principal
from strata.api.ratelimit import client_key, limiter
from strata.config import Settings, get_settings
from strata.db.models import Collection
from strata.db.session import get_sessionmaker
from strata.providers.types import ProviderError
from strata.retrieval.types import RetrievalMode
from strata.voice.base import SAMPLE_RATE
from strata.voice.factory import get_stt, get_tts
from strata.voice.session import VoiceSession

logger = logging.getLogger(__name__)
router = APIRouter(tags=["voice"])

HELLO_TIMEOUT_S = 10.0
MAX_FRAME_BYTES = 64 * 1024

# WebSocket close codes in the application range.
CLOSE_UNAUTHORIZED, CLOSE_NOT_FOUND, CLOSE_UNAVAILABLE, CLOSE_IDLE = 4401, 4404, 4503, 4408


class VoiceInfo(BaseModel):
    enabled: bool
    max_recording_s: float
    sample_rate: int = SAMPLE_RATE
    stt: str | None = None
    tts: str | None = None
    # False when speech runs on this server and no audio is sent to a third party.
    third_party: bool = False


class Hello(BaseModel):
    type: Literal["hello"]
    token: str | None = Field(None, max_length=8192)
    session: str | None = Field(None, max_length=128)


class _TurnCommand(BaseModel):
    turn: str = Field(min_length=1, max_length=64)
    conversation_id: uuid.UUID | None = None
    mode: RetrievalMode = "hybrid_rerank"


class Listen(_TurnCommand):
    type: Literal["listen"]


class Ask(_TurnCommand):
    type: Literal["ask"]
    question: str = Field(min_length=1, max_length=4000)


class Simple(BaseModel):
    type: Literal["stop", "interrupt"]


_command: TypeAdapter[Listen | Ask | Simple] = TypeAdapter(Listen | Ask | Simple)


@router.get("/voice", response_model=VoiceInfo)
async def voice_info(settings: Settings = Depends(get_settings)) -> VoiceInfo:
    """What the interface needs to know before showing the talk button."""
    try:
        stt, tts = get_stt(), get_tts()
    except ProviderError as exc:
        logger.warning("voice is misconfigured: %s", exc)
        stt = tts = None
    return VoiceInfo(
        enabled=stt is not None and tts is not None,
        max_recording_s=settings.voice_max_recording_s,
        stt=stt.model if stt else None,
        tts=tts.model if tts else None,
        third_party=any(p is not None and p.name not in ("local", "fake") for p in (stt, tts)),
    )


def _origin_allowed(websocket: WebSocket, settings: Settings) -> bool:
    """CORS doesn't apply to WebSockets, so check the origin here. Clients that
    aren't browsers send none."""
    origin = websocket.headers.get("origin")
    if origin is not None and urlsplit(origin).netloc == websocket.headers.get("host"):
        return True  # the app is served from this very address
    return origin is None or "*" in settings.cors_origins or origin in settings.cors_origins


async def _authenticate(websocket: WebSocket, settings: Settings) -> Principal:
    raw = await asyncio.wait_for(websocket.receive_text(), HELLO_TIMEOUT_S)
    hello = Hello.model_validate_json(raw)
    authorization = f"Bearer {hello.token}" if hello.token else None
    return await resolve_principal(authorization, hello.session, settings)


def _over_limit(websocket: WebSocket, principal: Principal, settings: Settings) -> str | None:
    """Every turn spends from both budgets: it costs an answer and some speech."""
    key = client_key(websocket, principal, settings)
    for bucket, limit in (
        ("voice", settings.rate_limit_voice_per_min),
        ("ask", settings.rate_limit_ask_per_min),
    ):
        retry_after = limiter.hit(bucket, key, limit)
        if retry_after is not None:
            return f"That's a lot of questions at once. Try again in {math.ceil(retry_after)}s."
    return None


@router.websocket("/collections/{collection_id}/voice")
async def voice(websocket: WebSocket, collection_id: uuid.UUID) -> None:
    settings = get_settings()
    if not _origin_allowed(websocket, settings):
        await websocket.close(code=1008)  # before accept: the handshake gets a 403
        return
    await websocket.accept()
    try:
        principal = await _authenticate(websocket, settings)
    except (AuthError, ValidationError, TimeoutError, KeyError):
        await websocket.close(code=CLOSE_UNAUTHORIZED, reason="authentication failed")
        return
    except WebSocketDisconnect:
        return

    async with get_sessionmaker()() as db:
        collection = await db.get(Collection, collection_id)
    if collection is None or not (collection.is_public or collection.user_id == principal.user_id):
        await websocket.close(code=CLOSE_NOT_FOUND, reason="collection not found")
        return
    try:
        stt, tts, service = get_stt(), get_tts(), get_agent_service()
    except ProviderError as exc:
        logger.warning("voice unavailable: %s", exc)
        stt = tts = service = None
    if stt is None or tts is None or service is None:
        await websocket.close(code=CLOSE_UNAVAILABLE, reason="voice is not configured")
        return

    async def send(event: dict[str, Any]) -> None:
        await websocket.send_text(json.dumps(event, default=str))

    session = VoiceSession(
        service=service,
        stt=stt,
        tts=tts,
        collection=collection,
        user_id=principal.user_id,
        send=send,
        send_audio=websocket.send_bytes,
        max_recording_s=settings.voice_max_recording_s,
    )
    await send({"type": "ready", "max_recording_s": settings.voice_max_recording_s})
    try:
        while True:
            message = await asyncio.wait_for(websocket.receive(), settings.voice_idle_timeout_s)
            if message["type"] == "websocket.disconnect":
                return
            if (pcm := message.get("bytes")) is not None:
                if len(pcm) <= MAX_FRAME_BYTES:
                    await session.audio(pcm)
                continue
            try:
                command = _command.validate_json(message.get("text") or "")
            except ValidationError:
                await send({"type": "error", "code": "bad_message", "message": "Unknown message."})
                continue
            if isinstance(command, Simple):
                await (session.stop() if command.type == "stop" else session.interrupt())
                continue
            if limited := _over_limit(websocket, principal, settings):
                # An interruption still interrupts, even with no budget left.
                await session.interrupt()
                await send(
                    {
                        "type": "error",
                        "turn": command.turn,
                        "code": "rate_limited",
                        "message": limited,
                    }
                )
            elif isinstance(command, Listen):
                await session.listen(command.turn, command.conversation_id, command.mode)
            else:
                await session.ask(
                    command.turn, command.question, command.conversation_id, command.mode
                )
    except TimeoutError:
        await session.close()
        await websocket.close(code=CLOSE_IDLE, reason="idle")
    except (WebSocketDisconnect, RuntimeError):
        pass  # the client left; sends fail with RuntimeError after that
    finally:
        await session.close()
