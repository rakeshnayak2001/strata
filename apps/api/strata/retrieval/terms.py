import re

# Numbers and ids ("21", "21A", "243ZH") and capitalised words ("Supreme", "Governor").
_KEY_TERM = re.compile(r"\b(?:\d+[A-Za-z]*|[A-Z][A-Za-z]*(?:-[A-Z][A-Za-z]*)*)\b")
# Capitalised only because they start a question.
_NOT_KEY = frozenset(
    {
        "what",
        "who",
        "whom",
        "whose",
        "which",
        "how",
        "when",
        "where",
        "why",
        "can",
        "could",
        "is",
        "are",
        "was",
        "were",
        "does",
        "do",
        "did",
        "the",
        "a",
        "an",
        "in",
        "on",
        "at",
        "of",
        "for",
        "to",
        "from",
        "under",
        "if",
        "compare",
        "within",
        "should",
        "would",
        "will",
        "may",
        "must",
        "has",
        "have",
        "tell",
        "explain",
        "describe",
        "list",
        "give",
    }
)


def key_terms(text: str) -> frozenset[str]:
    """The terms that change what a question is about: numbers, ids and proper
    nouns. Two questions can share an answer only if these match exactly."""
    return frozenset(t.lower() for t in _KEY_TERM.findall(text) if t.lower() not in _NOT_KEY)


_REFERENCE = re.compile(
    r"\b(article|section|chapter|clause|rule)\s+([0-9]+[a-z]*(?:\.[0-9]+)*)\b", re.I
)


def numbered_references(text: str) -> set[str]:
    """Keep identifiers intact, including alphabetic suffixes and decimal sections."""
    return {f"{kind} {number}" for kind, number in _REFERENCE.findall(text.lower())}
