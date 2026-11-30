"""Reciprocal Rank Fusion and near-duplicate removal.

RRF (Cormack, Clarke & Büttcher, 2009) scores each item by summing
1 / (k + rank) over every ranked list it appears in. It only uses ranks,
never raw scores, which is exactly why it suits hybrid search: cosine
similarities (0..1) and ts_rank values (unbounded, corpus-dependent) are not
on comparable scales, and normalising them is fragile. k = 60 (the paper's
value) damps the influence of the very top ranks so one list can't dominate.
"""

from __future__ import annotations

import re
from collections.abc import Hashable, Sequence
from typing import TypeVar

K = TypeVar("K", bound=Hashable)

DEFAULT_RRF_K = 60


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[K]],
    *,
    k: int = DEFAULT_RRF_K,
    weights: Sequence[float] | None = None,
) -> list[tuple[K, float]]:
    """Fuse ranked lists of ids. Returns (id, score) sorted best-first.

    Ties keep the order in which ids were first seen, so the result is
    deterministic.
    """
    if weights is not None and len(weights) != len(rankings):
        raise ValueError("need one weight per ranking")
    scores: dict[K, float] = {}
    for i, ranking in enumerate(rankings):
        weight = 1.0 if weights is None else weights[i]
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + weight / (k + rank)
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)


_WORD = re.compile(r"\w+")


def _shingles(text: str, n: int = 2) -> set[tuple[str, ...]]:
    words = _WORD.findall(text.lower())
    if len(words) < n:
        return {tuple(words)}
    return {tuple(words[i : i + n]) for i in range(len(words) - n + 1)}


def near_duplicate_indexes(texts: Sequence[str], threshold: float = 0.7) -> set[int]:
    """Indexes of texts that mostly repeat an *earlier* (better-ranked) text.

    Overlapping fixed-size chunks, or the same paragraph in two near-identical
    circulars, would otherwise fill the context window with one fact. Uses
    Jaccard similarity of word-bigram sets. 0.7 catches a one-word edit to a
    short paragraph, while neighbouring fixed-size chunks (which share only
    their ~15% overlap) are kept.
    """
    kept: list[set[tuple[str, ...]]] = []
    dropped: set[int] = set()
    for i, text in enumerate(texts):
        shingles = _shingles(text)
        for other in kept:
            union = len(shingles | other)
            if union and len(shingles & other) / union >= threshold:
                dropped.add(i)
                break
        else:
            kept.append(shingles)
    return dropped
