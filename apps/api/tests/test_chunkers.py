from __future__ import annotations

from itertools import pairwise

import pytest
from pydantic import ValidationError

from strata.ingestion.chunkers import (
    FixedChunker,
    FixedConfig,
    RecursiveChunker,
    RecursiveConfig,
    SemanticChunker,
    SemanticConfig,
    build_chunker,
    split_sentences,
)
from strata.ingestion.tokens import count_tokens
from strata.ingestion.types import Block, Chunk, ParsedDocument
from strata.providers.embeddings.local import HashEmbeddings


def _doc(*blocks: Block) -> ParsedDocument:
    return ParsedDocument("Doc", "md", list(blocks))


def _sentence(i: int) -> str:
    return f"Sentence number {i} talks about banking regulation in some detail."


# --- sentences -------------------------------------------------------------------


def test_sentence_split_respects_abbreviations() -> None:
    text = "See Art. 21 of the Constitution. It protects life. Dr. Ambedkar drafted it! Done?"
    assert split_sentences(text) == [
        "See Art. 21 of the Constitution.",
        "It protects life.",
        "Dr. Ambedkar drafted it!",
        "Done?",
    ]


def test_sentence_split_keeps_initials_together() -> None:
    assert split_sentences("Written by B. R. Ambedkar. Adopted in 1949.") == [
        "Written by B. R. Ambedkar.",
        "Adopted in 1949.",
    ]


# --- fixed -------------------------------------------------------------------------


async def test_fixed_chunks_respect_size_and_overlap() -> None:
    text = " ".join(_sentence(i) for i in range(60))
    chunks = await FixedChunker(FixedConfig(chunk_size=100, overlap=20)).chunk(_doc(Block(text)))
    assert len(chunks) > 3
    assert all(c.token_count <= 100 for c in chunks)
    # Consecutive chunks share text at the boundary.
    for prev, nxt in pairwise(chunks):
        assert prev.text.split()[-1] in nxt.text.split()[:20]
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))


async def test_fixed_covers_every_word() -> None:
    words = [f"w{i}" for i in range(500)]
    chunks = await FixedChunker(FixedConfig(chunk_size=60, overlap=10)).chunk(
        _doc(Block(" ".join(words)))
    )
    seen = {w for c in chunks for w in c.text.split()}
    assert seen == set(words)


def test_fixed_overlap_must_be_smaller_than_chunk() -> None:
    with pytest.raises(ValidationError):
        FixedConfig(chunk_size=100, overlap=100)


# --- recursive ---------------------------------------------------------------------


async def test_recursive_never_crosses_headings() -> None:
    doc = _doc(
        Block("Part III", "heading", 1),
        Block("Article 14", "heading", 2),
        Block("Equality before law."),
        Block("Article 21", "heading", 2),
        Block("Protection of life and personal liberty."),
    )
    chunks = await RecursiveChunker(RecursiveConfig(chunk_size=400, min_size=0)).chunk(doc)
    assert [(c.heading_path, c.text) for c in chunks] == [
        (("Part III", "Article 14"), "Equality before law."),
        (("Part III", "Article 21"), "Protection of life and personal liberty."),
    ]


async def test_recursive_packs_paragraphs_and_splits_long_ones() -> None:
    long_para = " ".join(_sentence(i) for i in range(40))
    doc = _doc(Block("Short one."), Block("Short two."), Block(long_para))
    chunks = await RecursiveChunker(RecursiveConfig(chunk_size=120, min_size=0)).chunk(doc)
    assert chunks[0].text.startswith("Short one.\n\nShort two.")
    assert all(c.token_count <= 120 for c in chunks)
    # The long paragraph is split on sentence boundaries, not mid-sentence.
    assert all(c.text.rstrip().endswith(".") for c in chunks)


async def test_recursive_merges_small_tail() -> None:
    paras = [Block(_sentence(i)) for i in range(9)] + [Block("Tiny.")]
    chunks = await RecursiveChunker(RecursiveConfig(chunk_size=50, min_size=10)).chunk(_doc(*paras))
    assert chunks[-1].text.endswith("Tiny.")
    assert chunks[-1].text != "Tiny."


async def test_recursive_splits_giant_sentence_by_words() -> None:
    giant = " ".join(f"word{i}" for i in range(400))
    chunks = await RecursiveChunker(RecursiveConfig(chunk_size=100, min_size=0)).chunk(
        _doc(Block(giant))
    )
    assert len(chunks) >= 4
    assert all(c.token_count <= 100 for c in chunks)


async def test_chunks_carry_page_span() -> None:
    doc = _doc(Block("On page one.", page=1), Block("On page two.", page=2))
    (chunk,) = await RecursiveChunker(RecursiveConfig()).chunk(doc)
    assert (chunk.page_start, chunk.page_end) == (1, 2)


def test_embedding_text_includes_heading_context() -> None:
    chunk = Chunk("The Governor may...", 0, 5, heading_path=("Part VI", "Article 154"))
    assert chunk.embedding_text("Constitution").startswith("Constitution > Part VI > Article 154")


# --- semantic ----------------------------------------------------------------------


async def test_semantic_breaks_at_topic_shift() -> None:
    banking = [
        f"The bank must verify customer identity documents before account opening {i}."
        for i in range(6)
    ]
    cricket = [
        f"The batsman scored a century while the bowler took wickets at the stadium {i}."
        for i in range(6)
    ]
    doc = _doc(Block(" ".join(banking)), Block(" ".join(cricket)))
    config = SemanticConfig(breakpoint_percentile=90, min_size=10, max_size=500, window=0)
    chunks = await SemanticChunker(config, HashEmbeddings()).chunk(doc)
    assert len(chunks) == 2
    assert "bank" in chunks[0].text and "batsman" not in chunks[0].text
    assert "batsman" in chunks[1].text and "bank " not in chunks[1].text


async def test_semantic_respects_max_size() -> None:
    doc = _doc(Block(" ".join(_sentence(i) for i in range(50))))
    config = SemanticConfig(min_size=10, max_size=60)
    chunks = await SemanticChunker(config, HashEmbeddings()).chunk(doc)
    assert all(c.token_count <= 60 for c in chunks)
    assert sum(count_tokens(c.text) for c in chunks) >= count_tokens(doc.text) - 5


def test_semantic_needs_an_embedder() -> None:
    with pytest.raises(ValueError, match="embedding provider"):
        build_chunker(SemanticConfig())
