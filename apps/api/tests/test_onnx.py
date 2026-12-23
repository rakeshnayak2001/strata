"""The PyTorch-free local models, with a stand-in for the ONNX session."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from strata.config import get_settings
from strata.providers.onnx import MODEL_FILE, OnnxEmbeddings, OnnxModel, model_folder
from strata.retrieval.rerank import OnnxReranker


class Tokenizer:
    """One token per word, padded to the longest text in the batch."""

    def __init__(self) -> None:
        self.seen: list[Any] = []

    def encode_batch(self, batch: list[Any]) -> list[SimpleNamespace]:
        self.seen += batch
        texts = [" ".join(t) if isinstance(t, tuple) else t for t in batch]
        width = max(len(t.split()) for t in texts)
        return [
            SimpleNamespace(
                ids=[len(w) for w in t.split()] + [0] * (width - len(t.split())),
                attention_mask=[1] * width,
                type_ids=[0] * width,
            )
            for t in texts
        ]


class Session:
    def __init__(self, hidden_states: bool) -> None:
        self.hidden_states = hidden_states

    def get_inputs(self) -> list[SimpleNamespace]:
        return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

    def run(self, _: None, feed: dict[str, np.ndarray]) -> list[np.ndarray]:
        assert set(feed) == {"input_ids", "attention_mask"}
        ids = feed["input_ids"].astype(np.float32)
        if self.hidden_states:  # (batch, tokens, 768): the token's length, a one, zeros
            states = np.zeros((*ids.shape, 768), dtype=np.float32)
            states[..., 0], states[..., 1] = ids, 1
            return [states]
        return [ids.sum(axis=1, keepdims=True)]


@pytest.fixture
def loaded(monkeypatch: pytest.MonkeyPatch) -> Any:
    def load(hidden_states: bool) -> Tokenizer:
        tokenizer = Tokenizer()
        monkeypatch.setattr(OnnxModel, "load", lambda self: (tokenizer, Session(hidden_states)))
        return tokenizer

    return load


async def test_embeddings_use_the_first_token_and_unit_length(loaded: Any) -> None:
    tokenizer = loaded(hidden_states=True)
    embedder = OnnxEmbeddings()
    texts = ["four words are here", "three", "ab cd"]
    vectors = (await embedder.embed(texts)).vectors
    for vector, first in zip(vectors, (4, 5, 2), strict=True):  # the order given, not by length
        assert vector[:2] == pytest.approx([first / np.hypot(first, 1), 1 / np.hypot(first, 1)])
    await embedder.embed_query("life")
    assert tokenizer.seen[-1].startswith("Represent this sentence")


async def test_reranker_scores_pairs_in_order(loaded: Any) -> None:
    loaded(hidden_states=False)
    scores = await OnnxReranker().score("q", ["a much longer passage", "b"])
    assert scores == [19.0, 2.0]


def test_bundled_models_need_no_download(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(get_settings(), "models_dir", str(tmp_path))
    bundled = tmp_path / "org--model" / MODEL_FILE
    bundled.parent.mkdir(parents=True)
    bundled.touch()
    assert model_folder("org/model", (MODEL_FILE,)) == tmp_path / "org--model"
