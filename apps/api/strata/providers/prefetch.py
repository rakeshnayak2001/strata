"""Download and load the configured local models, so that a build fails instead
of the first request: `python -m strata.providers.prefetch`."""

from __future__ import annotations

import asyncio

from strata.providers.factory import get_embeddings
from strata.retrieval.rerank import get_reranker
from strata.voice.factory import get_stt, get_tts
from strata.voice.providers.local import PiperTextToSpeech, WhisperSpeechToText


async def prefetch() -> None:
    embedder, reranker, stt, tts = get_embeddings(), get_reranker(), get_stt(), get_tts()
    if embedder.name in ("local", "onnx"):
        await embedder.embed_query("warm up")
        print(f"embeddings: {embedder.model}")
    if reranker.name in ("local", "onnx"):
        await reranker.score("warm up", ["warm up"])
        print(f"reranker: {reranker.model}")
    for speech in (stt, tts):
        if isinstance(speech, WhisperSpeechToText | PiperTextToSpeech):
            await asyncio.to_thread(speech.load)
            print(f"speech: {speech.model}")


if __name__ == "__main__":
    asyncio.run(prefetch())
