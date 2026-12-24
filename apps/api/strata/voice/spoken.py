"""The spoken version of a checked answer.

The rule: a sentence is spoken only if that exact sentence passed the
groundedness check.

An answer counts as grounded when at least CRITIC_THRESHOLD (0.8) of its claims
are supported, so a grounded answer may still contain a claim that isn't. On
screen that is visible in the badge and the sources. Aloud there is no badge,
so voice is stricter than the screen:

- `verbatim`: every claim was supported and the answer is already short. Its own
  sentences are spoken, minus the markers. No extra model call.
- `rewritten`: otherwise the model writes 2-3 sentences, and each is checked
  against the cited passages again. Sentences that fail are dropped.
- `fallback`: if none survives, use the answer's own sentences that do pass.
- `declined`: nothing passed, or the agent abstained. Fixed wording is spoken.

Naming the source ("According to Article 21, ...") is done in code from the
citation, so a model can't attribute a sentence to the wrong place.
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Sequence
from typing import Literal

from pydantic import BaseModel, Field

from strata.agent import prompts
from strata.agent.schemas import AgentAnswer, SpokenCheck, SpokenDraft
from strata.providers.base import LLMProvider
from strata.providers.types import ProviderError
from strata.providers.usage import usage_label
from strata.retrieval.types import RetrievedChunk
from strata.voice.text import attribute, cited_sentences, source_name, speakable

logger = logging.getLogger(__name__)

MAX_SENTENCES = 3
MAX_WORDS = 70

NOT_IN_DOCUMENTS = "I couldn't find the answer to that in these documents."
NOTHING_TO_READ = (
    "I found an answer, but I can't confirm it well enough to read it aloud. "
    "It's on your screen, with its sources."
)
MORE_ON_SCREEN = "There is more to it. The full text is on your screen."
GREETING = "Hello, I'm Strata. Ask me a question about these documents."

SpokenKind = Literal["verbatim", "rewritten", "fallback", "declined", "greeting"]


class SpokenSentence(BaseModel):
    text: str
    # What the interface lights up while this sentence plays.
    source: str | None = None
    chunk_ids: list[uuid.UUID] = Field(default_factory=list)


class SpokenAnswer(BaseModel):
    kind: SpokenKind
    sentences: list[SpokenSentence]


def _fixed(kind: SpokenKind, text: str) -> SpokenAnswer:
    return SpokenAnswer(kind=kind, sentences=[SpokenSentence(text=text)])


def _words(sentences: Sequence[tuple[str, list[int]]]) -> int:
    return sum(len(speakable(text).split()) for text, _ in sentences)


_NUMBER = re.compile(r"\d+[A-Za-z]*")


def _numbers_present(sentence: str, numbers: list[int], context: dict[int, RetrievedChunk]) -> bool:
    """A second, deterministic check on what matters most in legal answers:
    every number and article reference must appear in the cited passages."""
    cited = " ".join(" ".join([*context[n].heading_path, context[n].content]) for n in numbers)
    available = {m.lower() for m in _NUMBER.findall(cited.replace(",", ""))}
    wanted = {m.lower() for m in _NUMBER.findall(speakable(sentence).replace(",", ""))}
    return wanted <= available


async def _passing(
    llm: LLMProvider,
    sentences: list[tuple[str, list[int]]],
    context: dict[int, RetrievedChunk],
) -> list[tuple[str, list[int]]]:
    candidates = [
        (text, numbers)
        for text, numbers in sentences
        if numbers
        and all(n in context for n in numbers)
        and _numbers_present(text, numbers, context)
    ]
    if not candidates:
        return []
    with usage_label("spoken_check"):
        check = await llm.structured(
            prompts.spoken_check_messages(candidates, context), SpokenCheck, max_tokens=200
        )
    # A missing verdict is a failed one.
    verdicts = [*check.value.supported, *[False] * len(candidates)]
    return [c for c, ok in zip(candidates, verdicts, strict=False) if ok]


async def _rewrite(
    llm: LLMProvider, question: str, answer: str, context: dict[int, RetrievedChunk]
) -> list[tuple[str, list[int]]]:
    with usage_label("spoken_draft"):
        draft = await llm.structured(
            prompts.spoken_draft_messages(question, answer), SpokenDraft, max_tokens=400
        )
    sentences = [(s.text, s.citations) for s in draft.value.sentences[:MAX_SENTENCES]]
    return await _passing(llm, sentences, context)


def _fit(sentences: list[tuple[str, list[int]]]) -> list[tuple[str, list[int]]]:
    """At most MAX_SENTENCES and about MAX_WORDS, but never nothing."""
    kept: list[tuple[str, list[int]]] = []
    for sentence in sentences[:MAX_SENTENCES]:
        if kept and _words([*kept, sentence]) > MAX_WORDS:
            break
        kept.append(sentence)
    return kept


# Legal clauses carry their conditions after a colon or a semicolon.
_PART_END = re.compile(r"[:;](?=\s)")
MIN_OPENING_WORDS = 8


async def _opening(
    llm: LLMProvider, sentence: tuple[str, list[int]], context: dict[int, RetrievedChunk]
) -> tuple[str, list[int]] | None:
    """The first part of a sentence too long to listen to, checked in its own right."""
    text, numbers = speakable(sentence[0]), sentence[1]
    for end in _PART_END.finditer(text):
        words = len(text[: end.start()].split())
        if words > MAX_WORDS:
            break
        if words >= MIN_OPENING_WORDS:
            passing = await _passing(llm, [(text[: end.start()] + ".", numbers)], context)
            return passing[0] if passing else None
    return None


async def build_spoken(
    llm: LLMProvider,
    question: str,
    answer: AgentAnswer,
    chunks: Sequence[RetrievedChunk],
) -> SpokenAnswer:
    """`chunks` must include every chunk the answer cites."""
    if answer.status == "small_talk":
        # Small talk is never checked against anything, so it isn't read out.
        return _fixed("greeting", GREETING)
    if answer.status != "answered" or not answer.grounded:
        return _fixed("declined", NOT_IN_DOCUMENTS)

    by_id = {c.chunk_id: c for c in chunks}
    context = {c.number: by_id[c.chunk_id] for c in answer.citations if c.chunk_id in by_id}
    names = {c.number: source_name(c) for c in answer.citations}
    original = cited_sentences(answer.answer, answer.citations)
    every_claim_passed = answer.groundedness == 1.0 and all(numbers for _, numbers in original)

    kind: SpokenKind = "verbatim"
    chosen: list[tuple[str, list[int]]] = []
    if every_claim_passed and len(original) <= MAX_SENTENCES and _words(original) <= MAX_WORDS:
        chosen = original
    else:
        try:
            kind, chosen = "rewritten", _fit(await _rewrite(llm, question, answer.answer, context))
        except ProviderError as exc:
            logger.warning("spoken rewrite failed (%s)", exc)
        if not chosen:
            kind = "fallback"
            if every_claim_passed:
                chosen = _fit(original)
            else:
                try:
                    chosen = _fit(await _passing(llm, original, context))
                except ProviderError as exc:
                    logger.warning("spoken check failed (%s)", exc)
    if not chosen:
        return _fixed("declined", NOTHING_TO_READ)

    # A single clause of a statute can run for a minute. Say how it starts, and
    # that it goes on, since what follows may be an exception.
    shortened = False
    if _words(chosen[:1]) > MAX_WORDS:
        try:
            opening = await _opening(llm, chosen[0], context)
        except ProviderError as exc:
            logger.warning("spoken check failed (%s)", exc)
            opening = None
        if opening:
            shortened, chosen = True, [opening]

    sentences = []
    previous: str | None = None
    for text, numbers in chosen:
        source = names[numbers[0]]
        said = speakable(text)
        sentences.append(
            SpokenSentence(
                # Name a source once, not at the start of every sentence.
                text=said if source == previous else attribute(said, source),
                source=source,
                chunk_ids=[c.chunk_id for c in answer.citations if c.number in numbers],
            )
        )
        previous = source
    if shortened:
        sentences.append(SpokenSentence(text=MORE_ON_SCREEN))
    return SpokenAnswer(kind=kind, sentences=sentences)
