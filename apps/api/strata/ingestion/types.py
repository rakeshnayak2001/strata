"""The parser → chunker contract.

Every parser turns its input into a flat list of `Block`s (headings and
paragraphs, with the page they came from). Chunkers only ever see blocks, so
adding a format never touches chunking, and vice versa.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Literal

BlockKind = Literal["heading", "paragraph"]
SourceType = Literal["pdf", "docx", "md", "txt", "url"]


@dataclass(frozen=True, slots=True)
class Block:
    text: str
    kind: BlockKind = "paragraph"
    level: int = 0  # heading level (1 = top); 0 for paragraphs
    page: int | None = None  # 1-based, for paged formats


@dataclass(slots=True)
class ParsedDocument:
    title: str
    source_type: SourceType
    blocks: list[Block]
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text(self) -> str:
        return "\n\n".join(b.text for b in self.blocks)

    @property
    def content_hash(self) -> str:
        """Hash of the normalised extracted text, not the raw bytes.

        Re-uploading the same document (or re-fetching a URL whose markup
        changed but whose text didn't) is detected as a duplicate.
        """
        return hashlib.sha256(normalise(self.text).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Chunk:
    text: str
    ordinal: int
    token_count: int
    heading_path: tuple[str, ...] = ()
    page_start: int | None = None
    page_end: int | None = None

    def embedding_text(self, title: str) -> str:
        """What gets embedded: the chunk prefixed with where it sits in the
        document. A paragraph that says "the Governor may..." is far easier to
        retrieve once it carries "Constitution > Part VI > Article 154"."""
        context = " > ".join((title, *self.heading_path))
        return f"{context}\n\n{self.text}"


_WS = re.compile(r"\s+")


def normalise(text: str) -> str:
    return _WS.sub(" ", unicodedata.normalize("NFKC", text)).strip().lower()


def clean_text(text: str) -> str:
    """Tidy extracted text: unicode-normalise, re-join hyphenated line breaks,
    collapse runs of spaces, keep paragraph breaks."""
    text = unicodedata.normalize("NFKC", text).replace("­", "")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()
