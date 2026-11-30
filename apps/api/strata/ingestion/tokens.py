"""Provider-neutral token counting.

Each LLM vendor tokenises differently, and pulling in one vendor's tokenizer
(and its downloaded vocab) for chunk sizing would tie ingestion to that vendor.
Chunk sizes only need to be consistent and roughly right, so we count
word pieces: runs of letters/digits split at ~6 characters, plus punctuation.
On English prose this lands within ~10% of BPE tokenizers like cl100k.
"""

from __future__ import annotations

import re

_PIECE = re.compile(r"\w{1,6}|[^\w\s]")


def count_tokens(text: str) -> int:
    return len(_PIECE.findall(text))
