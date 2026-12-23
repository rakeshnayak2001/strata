"""Small local models without PyTorch.

The same bge embedder and MiniLM cross-encoder as the `local` providers,
quantised to 8 bits and run by ONNX Runtime. They need about 300 MB of memory
instead of 1.5 GB, which is what lets Strata run without any key on a small
serverless function. evals/reports/ shows what quantising costs in quality.
"""

from __future__ import annotations

import asyncio
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from strata.config import get_settings
from strata.providers.base import EmbeddingProvider, estimate_tokens
from strata.providers.types import EmbeddingResult, EmbedKind, ProviderError, Usage

MODEL_FILE = "onnx/model_quantized.onnx"
MAX_TOKENS = 512


def model_folder(repo: str, files: Sequence[str]) -> Path:
    """The local folder with these files of a Hugging Face model, downloading what
    is missing. With MODELS_DIR they are plain files that a build can bundle;
    otherwise they live in the shared Hugging Face cache."""
    models_dir = get_settings().models_dir
    target = Path(models_dir) / repo.replace("/", "--") if models_dir else None
    if target is not None and all((target / f).exists() for f in files):
        return target
    try:
        from huggingface_hub import hf_hub_download
    except ImportError as exc:
        raise ProviderError("local models", "install the 'voice' extra") from exc
    path = Path()
    for file in files:
        path = Path(hf_hub_download(repo, file, local_dir=target))
    return target or path.parents[len(Path(files[-1]).parts) - 1]


class OnnxModel:
    """Tokenizer and session for a BERT-style model, loaded on first use."""

    def __init__(self, repo: str) -> None:
        self.repo = repo
        self._lock = threading.Lock()
        self._loaded: tuple[Any, Any] | None = None

    def load(self) -> tuple[Any, Any]:
        with self._lock:
            if self._loaded is None:
                try:
                    import onnxruntime
                    from tokenizers import Tokenizer
                except ImportError as exc:
                    raise ProviderError("onnx", "install the 'voice' extra") from exc
                folder = model_folder(self.repo, (MODEL_FILE, "tokenizer.json"))
                tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
                tokenizer.enable_truncation(MAX_TOKENS)
                tokenizer.enable_padding()
                # The arena never gives memory back after a long batch.
                options = onnxruntime.SessionOptions()
                options.enable_cpu_mem_arena = False
                session = onnxruntime.InferenceSession(
                    str(folder / MODEL_FILE), options, providers=["CPUExecutionProvider"]
                )
                self._loaded = tokenizer, session
            return self._loaded

    def run(self, texts: Sequence[str | tuple[str, str]], batch_size: int = 8) -> np.ndarray:
        tokenizer, session = self.load()
        wanted = {i.name for i in session.get_inputs()}
        # Similar lengths together, so short texts aren't padded to a long one.
        order = sorted(range(len(texts)), key=lambda i: len("".join(texts[i])))
        rows: list[np.ndarray | None] = [None] * len(texts)
        for start in range(0, len(order), batch_size):
            batch = order[start : start + batch_size]
            encoded = tokenizer.encode_batch([texts[i] for i in batch])
            inputs = {
                "input_ids": [e.ids for e in encoded],
                "attention_mask": [e.attention_mask for e in encoded],
                "token_type_ids": [e.type_ids for e in encoded],
            }
            feed = {k: np.array(v, dtype=np.int64) for k, v in inputs.items() if k in wanted}
            output = session.run(None, feed)[0]
            for row, i in enumerate(batch):
                # Hidden states: the [CLS] vector, as bge was trained. Logits: as they are.
                rows[i] = output[row, 0] if output.ndim == 3 else output[row]
        return np.stack([r for r in rows if r is not None])


class OnnxEmbeddings(EmbeddingProvider):
    name = "onnx"

    def __init__(self, model: str = "Xenova/bge-base-en-v1.5", **kwargs: Any) -> None:
        super().__init__(model, **kwargs)
        self._onnx = OnnxModel(model)

    async def _embed(self, texts: list[str], kind: EmbedKind) -> EmbeddingResult:
        from strata.providers.embeddings.local import BGE_QUERY_PREFIX

        if kind == "query" and "bge" in self.model.lower():
            texts = [BGE_QUERY_PREFIX + t for t in texts]
        vectors = await asyncio.to_thread(self._onnx.run, texts)
        vectors = vectors / np.linalg.norm(vectors, axis=1, keepdims=True)
        return EmbeddingResult(vectors.tolist(), Usage(estimate_tokens(texts), 0), self.model)
