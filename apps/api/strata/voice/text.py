"""Text on its way in from, and out to, speech."""

from __future__ import annotations

import re

from strata.agent.graph import cited_numbers
from strata.agent.schemas import Citation
from strata.ingestion.chunkers import split_sentences

_MARKER = re.compile(r"\s*\[\d+\]")
# "(2) No person shall…": which clause it is means nothing to a listener.
_CLAUSE_NUMBER = re.compile(r"^\s*\(\w{1,3}\)\s+")
_LINK = re.compile(r"\[([^\]]+)\]\(\s*(?:https?://|www\.)[^)]*\)", re.I)
_URL = re.compile(r"(?:https?://|www\.)\S*[^\s.,;:!?)\]]", re.I)
_MARKDOWN = re.compile(r"(\*\*|__|`|^#+\s+|^\s*[-*•]\s+)", re.M)
# "...to that effect. [1][2]" -> "...to that effect [1][2]."
_TRAILING_MARKERS = re.compile(r"([.!?;])[ \t]*((?:\[\d+\][ \t]*)+)(?=\s|$)")

# The suffix must be upper case: "Article 21 a person" has an article, not a suffix.
_SPLIT_REFERENCE = re.compile(
    r"\b((?i:articles?|sections?|clauses?|rules?|chapters?))\s+(\d+)[\s-]+([A-HJ-Z]|[A-Z]{2})\b"
)
_HEADING_REFERENCE = re.compile(
    r"^(article|section|chapter|clause|rule|part|schedule)\s+[\dIVXLC]+[A-Z]*(?:\.\d+)*\b", re.I
)


def normalise_transcript(text: str) -> str:
    """Rejoin identifiers that speech-to-text splits: "Article 21-A" and
    "Article 243 ZH" name the headings "Article 21A" and "Article 243ZH",
    and retrieval matches those exactly."""

    return _SPLIT_REFERENCE.sub(r"\1 \2\3", " ".join(text.split()))


def speakable(text: str) -> str:
    """Remove everything that shouldn't be read aloud: citation markers, URLs, Markdown."""
    text = _CLAUSE_NUMBER.sub("", text)
    text = _LINK.sub(r"\1", text)
    text = _MARKER.sub("", text)
    text = _URL.sub("", text)
    text = _MARKDOWN.sub("", text)
    text = re.sub(r"\(\s*\)", "", text)
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    return " ".join(text.split())


def cited_sentences(answer: str, citations: list[Citation]) -> list[tuple[str, list[int]]]:
    """The answer's sentences, each with the citation numbers it carries."""
    known = {c.number for c in citations}
    tidy = _TRAILING_MARKERS.sub(lambda m: f" {m.group(2).strip()}{m.group(1)}", answer)
    out = []
    for line in tidy.splitlines():
        for sentence in split_sentences(line.strip()):
            if speakable(sentence):
                numbers = cited_numbers(sentence, max(known, default=0))
                out.append((sentence, [n for n in numbers if n in known]))
    return out


def source_name(citation: Citation) -> str:
    """How a person would name the source: "Article 21", not "[2]" or a file name."""
    heading = citation.heading_path[-1] if citation.heading_path else citation.document_title
    match = _HEADING_REFERENCE.match(heading.strip())
    return speakable(match.group(0) if match else heading).rstrip(".:")


# Capitalised only because they open a sentence.
_ORDINARY_OPENERS = re.compile(
    r"(a|an|the|no|any|every|each|all|both|in|on|at|under|if|when|where|there|it|this|that|these|"
    r"those|such|nothing|subject|for|by|to|as|once|after|before|they|he|she)$",
    re.I,
)


def attribute(sentence: str, source: str) -> str:
    """ "No person shall…" -> "According to Article 21, no person shall…" """
    if re.search(rf"(?<!\w){re.escape(source)}(?!\w)", sentence, re.I):
        return sentence
    first, _, rest = sentence.partition(" ")
    if _ORDINARY_OPENERS.match(first):
        sentence = f"{first.lower()} {rest}"
    return f"According to {source}, {sentence}"
