"""Build the speech providers named in Settings."""

from __future__ import annotations

from functools import lru_cache
from typing import Any

from strata.config import Settings, get_settings
from strata.providers.types import ProviderError
from strata.voice.base import SpeechToText, TextToSpeech


def _deepgram_key(settings: Settings) -> str:
    if settings.deepgram_api_key is None:
        raise ProviderError("deepgram", "DEEPGRAM_API_KEY is not set")
    return settings.deepgram_api_key.get_secret_value()


def build_stt(settings: Settings) -> SpeechToText | None:
    model: dict[str, Any] = {"model": settings.stt_model} if settings.stt_model else {}
    match settings.stt_provider:
        case "local":
            from strata.voice.providers.local import WhisperSpeechToText

            return WhisperSpeechToText(**model)
        case "deepgram":
            from strata.voice.providers.deepgram import DeepgramSpeechToText

            return DeepgramSpeechToText(**model, api_key=_deepgram_key(settings))
        case "gateway":
            from strata.voice.providers.gateway import GatewaySpeechToText

            return GatewaySpeechToText(**model)
        case "fake":
            from strata.voice.providers.fake import FakeSpeechToText

            return FakeSpeechToText()
        case _:
            return None


def build_tts(settings: Settings) -> TextToSpeech | None:
    voice: dict[str, Any] = {"voice": settings.tts_voice} if settings.tts_voice else {}
    match settings.tts_provider:
        case "local":
            from strata.voice.providers.local import PiperTextToSpeech

            if not settings.tts_voice:
                return PiperTextToSpeech()
            name, _, speaker = settings.tts_voice.partition("/")
            return PiperTextToSpeech(name, speaker or None)
        case "deepgram":
            from strata.voice.providers.deepgram import DeepgramTextToSpeech

            return DeepgramTextToSpeech(**voice, api_key=_deepgram_key(settings))
        case "gateway":
            from strata.voice.providers.gateway import GatewayTextToSpeech

            model: dict[str, Any] = {"model": settings.tts_model} if settings.tts_model else {}
            return GatewayTextToSpeech(**model, **voice)
        case "fake":
            from strata.voice.providers.fake import FakeTextToSpeech

            return FakeTextToSpeech()
        case _:
            return None


@lru_cache
def get_stt() -> SpeechToText | None:
    return build_stt(get_settings())


@lru_cache
def get_tts() -> TextToSpeech | None:
    return build_tts(get_settings())
