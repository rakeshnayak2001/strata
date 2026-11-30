"""Three chunking strategies, selectable per collection.

fixed      Sliding window of N tokens with overlap. Ignores structure, so it
           happily cuts mid-sentence, but it's predictable: the baseline.
recursive  Follows the document's structure: never crosses a heading, packs
           whole paragraphs, and only splits a paragraph (by sentence, then by
           word) when it alone is too big. The default.
semantic   Embeds every sentence and starts a new chunk where the similarity
           between neighbouring sentences drops (a topic shift), within
           min/max size bounds. Costs one embedding per sentence at ingest.

All three return `Chunk`s carrying the heading path and page span of their
text, and their config is stored on the collection and on every chunk.
"""

from __future__ import annotations

import math
import re
from abc import ABC, abstractmethod
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated, Literal

from pydantic import BaseModel, Field, model_validator

from strata.ingestion.tokens import count_tokens
from strata.ingestion.types import Block, Chunk, ParsedDocument
from strata.providers.base import EmbeddingProvider

# --- configuration -------------------------------------------------------------


class FixedConfig(BaseModel):
    strategy: Literal["fixed"] = "fixed"
    chunk_size: int = Field(400, ge=50, le=4000)
    overlap: int = Field(60, ge=0)

    @model_validator(mode="after")
    def _overlap_smaller_than_chunk(self) -> FixedConfig:
        if self.overlap >= self.chunk_size:
            raise ValueError("overlap must be smaller than chunk_size")
        return self


class RecursiveConfig(BaseModel):
    strategy: Literal["recursive"] = "recursive"
    chunk_size: int = Field(400, ge=50, le=4000)
    # A trailing piece smaller than this is merged into the previous chunk.
    min_size: int = Field(60, ge=0)


class SemanticConfig(BaseModel):
    strategy: Literal["semantic"] = "semantic"
    # Break where the distance between neighbouring sentences is above this
    # percentile of all distances in the document (higher = fewer, larger chunks).
    breakpoint_percentile: float = Field(90, gt=0, lt=100)
    min_size: int = Field(80, ge=0)
    max_size: int = Field(500, ge=50, le=4000)
    # Each sentence is embedded together with this many neighbours on each
    # side, which smooths out short sentences like "See below."
    window: int = Field(1, ge=0, le=3)


ChunkConfig = Annotated[
    FixedConfig | RecursiveConfig | SemanticConfig, Field(discriminator="strategy")
]


def build_chunker(config: ChunkConfig, embedder: EmbeddingProvider | None = None) -> Chunker:
    if isinstance(config, FixedConfig):
        return FixedChunker(config)
    if isinstance(config, RecursiveConfig):
        return RecursiveChunker(config)
    if embedder is None:
        raise ValueError("semantic chunking needs an embedding provider")
    return SemanticChunker(config, embedder)


class Chunker(ABC):
    @abstractmethod
    async def chunk(self, doc: ParsedDocument) -> list[Chunk]: ...


# --- shared helpers --------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Unit:
    """A piece of text (word, sentence or paragraph) with where it came from."""

    text: str
    tokens: int
    heading_path: tuple[str, ...]
    page: int | None


def _with_heading_paths(blocks: list[Block]) -> Iterator[tuple[Block, tuple[str, ...]]]:
    """Yield paragraph blocks with the path of headings above them."""
    stack: list[tuple[int, str]] = []
    for block in blocks:
        if block.kind == "heading":
            while stack and stack[-1][0] >= block.level:
                stack.pop()
            stack.append((block.level, block.text))
            continue
        yield block, tuple(text for _, text in stack)


# Common abbreviations that end in a full stop but don't end a sentence,
# including the ones that are everywhere in legal and RBI documents.
_ABBREVIATIONS = {
    "art", "arts", "no", "nos", "sec", "cl", "mr", "mrs", "ms", "dr", "st", "vs",
    "govt", "dept", "e.g", "i.e", "etc", "viz", "approx", "fig", "rs", "inc", "ltd",
}  # fmt: skip
_SENTENCE_END = re.compile(r"(?<=[.!?])[\"')\]]*\s+(?=[\"'(\[]?[A-Z0-9])")


def split_sentences(text: str) -> list[str]:
    sentences: list[str] = []
    start = 0
    for match in _SENTENCE_END.finditer(text):
        candidate = text[start : match.start()].strip()
        last_word = candidate.rsplit(None, 1)[-1].rstrip(".").lower() if candidate else ""
        if last_word in _ABBREVIATIONS or (len(last_word) == 1 and last_word.isalpha()):
            continue  # "Art. 21", "A. B. Smith"
        sentences.append(text[start : match.end()].strip())
        start = match.end()
    tail = text[start:].strip()
    if tail:
        sentences.append(tail)
    return sentences


def _split_words(unit: _Unit, max_tokens: int) -> list[_Unit]:
    """Last resort for a single sentence longer than a chunk."""
    pieces: list[_Unit] = []
    words: list[str] = []
    tokens = 0
    for word in unit.text.split():
        t = count_tokens(word)
        if words and tokens + t > max_tokens:
            pieces.append(_Unit(" ".join(words), tokens, unit.heading_path, unit.page))
            words, tokens = [], 0
        words.append(word)
        tokens += t
    if words:
        pieces.append(_Unit(" ".join(words), tokens, unit.heading_path, unit.page))
    return pieces


def _make_chunk(units: list[_Unit], ordinal: int, sep: str = " ") -> Chunk:
    pages = [u.page for u in units if u.page is not None]
    text = sep.join(u.text for u in units)
    return Chunk(
        text=text,
        ordinal=ordinal,
        token_count=count_tokens(text),
        heading_path=units[0].heading_path,
        page_start=min(pages) if pages else None,
        page_end=max(pages) if pages else None,
    )


# --- fixed -------------------------------------------------------------------------


class FixedChunker(Chunker):
    def __init__(self, config: FixedConfig) -> None:
        self.config = config

    async def chunk(self, doc: ParsedDocument) -> list[Chunk]:
        words = [
            _Unit(word, count_tokens(word), path, block.page)
            for block, path in _with_heading_paths(doc.blocks)
            for word in block.text.split()
        ]
        size, overlap = self.config.chunk_size, self.config.overlap
        chunks: list[Chunk] = []
        start = 0
        while start < len(words):
            end, tokens = start, 0
            while end < len(words) and (tokens + words[end].tokens <= size or end == start):
                tokens += words[end].tokens
                end += 1
            chunks.append(_make_chunk(words[start:end], len(chunks)))
            if end >= len(words):
                break
            # Step back far enough to repeat ~`overlap` tokens in the next chunk.
            back, back_tokens = end, 0
            while back > start + 1 and back_tokens + words[back - 1].tokens <= overlap:
                back -= 1
                back_tokens += words[back].tokens
            start = back
        return chunks


# --- recursive -----------------------------------------------------------------------


class RecursiveChunker(Chunker):
    def __init__(self, config: RecursiveConfig) -> None:
        self.config = config

    def _pieces(self, block: Block, path: tuple[str, ...]) -> list[_Unit]:
        """A paragraph, or its sentences, or words: the largest that fit."""
        size = self.config.chunk_size
        unit = _Unit(block.text, count_tokens(block.text), path, block.page)
        if unit.tokens <= size:
            return [unit]
        pieces: list[_Unit] = []
        for sentence in split_sentences(block.text):
            s = _Unit(sentence, count_tokens(sentence), path, block.page)
            pieces.extend([s] if s.tokens <= size else _split_words(s, size))
        return pieces

    async def chunk(self, doc: ParsedDocument) -> list[Chunk]:
        size, min_size = self.config.chunk_size, self.config.min_size
        groups: list[list[_Unit]] = []
        current: list[_Unit] = []
        current_tokens = 0
        current_path: tuple[str, ...] | None = None

        for block, path in _with_heading_paths(doc.blocks):
            if path != current_path:  # never let a chunk cross a heading
                if current:
                    groups.append(current)
                current, current_tokens, current_path = [], 0, path
            for piece in self._pieces(block, path):
                if current and current_tokens + piece.tokens > size:
                    groups.append(current)
                    current, current_tokens = [], 0
                current.append(piece)
                current_tokens += piece.tokens
        if current:
            groups.append(current)

        # Fold a small trailing group into its predecessor in the same section.
        merged: list[list[_Unit]] = []
        for group in groups:
            tokens = sum(u.tokens for u in group)
            prev = merged[-1] if merged else None
            if (
                prev is not None
                and tokens < min_size
                and prev[0].heading_path == group[0].heading_path
                and sum(u.tokens for u in prev) + tokens <= size * 1.25
            ):
                prev.extend(group)
            else:
                merged.append(group)

        return [_make_chunk(group, i, sep="\n\n") for i, group in enumerate(merged)]


# --- semantic --------------------------------------------------------------------------


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))  # vectors are unit-length


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    k = (len(ordered) - 1) * pct / 100
    lo, hi = math.floor(k), math.ceil(k)
    return ordered[lo] + (ordered[hi] - ordered[lo]) * (k - lo)


class SemanticChunker(Chunker):
    def __init__(self, config: SemanticConfig, embedder: EmbeddingProvider) -> None:
        self.config = config
        self.embedder = embedder

    async def chunk(self, doc: ParsedDocument) -> list[Chunk]:
        cfg = self.config
        sentences: list[_Unit] = []
        for block, path in _with_heading_paths(doc.blocks):
            for s in split_sentences(block.text):
                unit = _Unit(s, count_tokens(s), path, block.page)
                sentences.extend(
                    [unit] if unit.tokens <= cfg.max_size else _split_words(unit, cfg.max_size)
                )
        if not sentences:
            return []

        # Embed each sentence with its neighbours for a more stable signal.
        windows = [
            " ".join(u.text for u in sentences[max(0, i - cfg.window) : i + cfg.window + 1])
            for i in range(len(sentences))
        ]
        vectors = (await self.embedder.embed(windows, kind="document")).vectors
        distances = [1 - _cosine(vectors[i], vectors[i + 1]) for i in range(len(vectors) - 1)]
        threshold = _percentile(distances, cfg.breakpoint_percentile) if distances else 1.0

        chunks: list[Chunk] = []
        current: list[_Unit] = [sentences[0]]
        tokens = sentences[0].tokens
        for i, sentence in enumerate(sentences[1:]):
            topic_shift = distances[i] > threshold and tokens >= cfg.min_size
            if topic_shift or tokens + sentence.tokens > cfg.max_size:
                chunks.append(_make_chunk(current, len(chunks)))
                current, tokens = [], 0
            current.append(sentence)
            tokens += sentence.tokens
        chunks.append(_make_chunk(current, len(chunks)))
        return chunks
