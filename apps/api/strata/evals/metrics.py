"""Evaluation metrics, implemented here rather than imported from a library,
so every number in a report can be traced to a few lines of code.

Retrieval metrics need to know whether a retrieved chunk is "one of the
expected sources". Expected sources are human citations ("Article 21"), and
chunks come from different chunking strategies, so `SourceMatcher` uses two
signals:

1. **Heading match.** The chunk's heading path contains the source, e.g.
   "Article 21. Protection of life and personal liberty" matches "Article 21"
   but not "Article 21A" or "Article 210".
2. **Text overlap.** A fixed-size chunk can contain an article's text while
   carrying the previous heading (it started mid-way through Article 20).
   It still counts if it shares a run of the source's own words: at least
   10 word 8-grams, or all of them for a very short article.

Definitions (k = cut-off, rel_i = the chunk at rank i matches any expected source):

- hit@k             1 if any of the top k is relevant
- recall@k          share of the expected sources found in the top k
- MRR               1 / rank of the first relevant chunk (0 if none in the list)
- context precision average of precision@i over the relevant ranks i <= k
                    (rewards putting relevant chunks first; same idea as RAGAS)
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

_WORD = re.compile(r"[a-z0-9]+")
_HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
SHINGLE = 8
MIN_SHARED_SHINGLES = 10


def _words(text: str) -> list[str]:
    return _WORD.findall(text.lower())


def _shingles(words: Sequence[str], n: int) -> set[tuple[str, ...]]:
    if len(words) < n:
        return {tuple(words)} if words else set()
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def heading_matches(heading: str, source: str) -> bool:
    """'Article 21. Protection of life' matches 'Article 21'; 'Article 21A' doesn't."""
    if not heading.startswith(source):
        return False
    rest = heading[len(source) :]
    return not rest or not rest[0].isalnum()


@dataclass(slots=True)
class _Section:
    heading: str
    words: list[str] = field(default_factory=list)


class SourceMatcher:
    """Decides which expected sources a chunk belongs to."""

    def __init__(self, sections: dict[str, list[str]]) -> None:
        # heading -> the words of the text under it
        self._sections = sections
        self._cache: dict[str, set[tuple[str, ...]]] = {}

    @classmethod
    def from_markdown_dir(cls, directory: Path) -> SourceMatcher:
        sections: dict[str, list[str]] = {}
        for path in sorted(directory.glob("*.md")):
            for section in _markdown_sections(path.read_text(encoding="utf-8")):
                sections.setdefault(section.heading, []).extend(section.words)
        return cls(sections)

    def _source_shingles(self, source: str) -> set[tuple[str, ...]]:
        if source not in self._cache:
            words: list[str] = []
            for heading, section_words in self._sections.items():
                if heading_matches(heading, source):
                    words.extend(section_words)
            self._cache[source] = _shingles(words, SHINGLE)
        return self._cache[source]

    def matches(self, heading_path: Sequence[str], content: str, source: str) -> bool:
        if any(heading_matches(h, source) for h in heading_path):
            return True
        wanted = self._source_shingles(source)
        if not wanted:
            return False
        shared = len(wanted & _shingles(_words(content), SHINGLE))
        return shared >= min(len(wanted), MIN_SHARED_SHINGLES)

    def matched_sources(
        self, heading_path: Sequence[str], content: str, sources: Iterable[str]
    ) -> set[str]:
        return {s for s in sources if self.matches(heading_path, content, s)}


def _markdown_sections(text: str) -> list[_Section]:
    sections: list[_Section] = []
    current: _Section | None = None
    for line in text.splitlines():
        match = _HEADING.match(line)
        if match:
            current = _Section(match.group(2))
            sections.append(current)
        elif current is not None:
            current.words.extend(_words(line))
    return sections


# --- per-case retrieval metrics ------------------------------------------------


@dataclass(frozen=True, slots=True)
class RetrievalScores:
    hit_at_1: float
    hit_at_k: float
    recall_at_k: float
    mrr: float
    context_precision: float

    def as_dict(self) -> dict[str, float]:
        return {
            "hit@1": self.hit_at_1,
            "hit@k": self.hit_at_k,
            "recall@k": self.recall_at_k,
            "mrr": self.mrr,
            "context_precision": self.context_precision,
        }


def score_ranking(matches: Sequence[set[str]], expected: Sequence[str], k: int) -> RetrievalScores:
    """Score one ranked list. `matches[i]` is the set of expected sources the
    chunk at rank i+1 matched (empty if it's irrelevant)."""
    if not expected:
        raise ValueError("retrieval metrics are undefined for a case with no expected sources")
    relevant = [bool(m) for m in matches]
    top = relevant[:k]

    first = next((i for i, r in enumerate(relevant, start=1) if r), None)
    covered: set[str] = set().union(*matches[:k]) if matches[:k] else set()

    precisions = [sum(top[:i]) / i for i, r in enumerate(top, start=1) if r]
    return RetrievalScores(
        hit_at_1=float(bool(relevant[:1] and relevant[0])),
        hit_at_k=float(any(top)),
        recall_at_k=len(covered & set(expected)) / len(set(expected)),
        mrr=1.0 / first if first else 0.0,
        context_precision=sum(precisions) / len(precisions) if precisions else 0.0,
    )


# --- aggregation -----------------------------------------------------------------


def mean(values: Iterable[float | None]) -> float | None:
    present = [v for v in values if v is not None]
    return sum(present) / len(present) if present else None


def percentile(values: Sequence[float], pct: float) -> float | None:
    """Linear-interpolated percentile (pct in 0..100), like numpy's default."""
    if not values:
        return None
    ordered = sorted(values)
    rank = (len(ordered) - 1) * pct / 100
    low, high = math.floor(rank), math.ceil(rank)
    if low == high:
        return ordered[low]
    return ordered[low] + (ordered[high] - ordered[low]) * (rank - low)
