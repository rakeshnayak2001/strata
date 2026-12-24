"""What gets read aloud. The rule under test: a sentence is spoken only if that
exact sentence passed the groundedness check."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from test_agent import ART14, ART21, scripted

from strata.agent.schemas import (
    AgentAnswer,
    Citation,
    SpokenCheck,
    SpokenDraft,
    SpokenDraftSentence,
)
from strata.providers.types import ProviderError
from strata.retrieval.types import RetrievedChunk
from strata.voice.spoken import MORE_ON_SCREEN, NOT_IN_DOCUMENTS, NOTHING_TO_READ, build_spoken
from strata.voice.text import attribute, cited_sentences, normalise_transcript, speakable


def cite(number: int, chunk: RetrievedChunk) -> Citation:
    return Citation(
        number=number,
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        document_title=chunk.document_title,
        heading_path=chunk.heading_path,
        page_start=None,
        page_end=None,
        source_uri=None,
        snippet=chunk.content,
    )


def make_answer(text: str, *, groundedness: float | None = 1.0, **extra: Any) -> AgentAnswer:
    fields: dict[str, Any] = {
        "answer": text,
        "status": "answered",
        "citations": [cite(1, ART21), cite(2, ART14)],
        "grounded": True,
        "groundedness": groundedness,
        "route": "lookup",
        "sub_queries": [],
        "attempts": 1,
        "conversation_id": uuid.uuid4(),
    }
    return AgentAnswer(**{**fields, **extra})


def draft(*sentences: tuple[str, list[int]]) -> SpokenDraft:
    return SpokenDraft(sentences=[SpokenDraftSentence(text=t, citations=c) for t, c in sentences])


def forbidden(_: str) -> Any:
    raise AssertionError("no model call expected")


CONTEXT = [ART21, ART14]
LONG = " ".join(["No person shall be deprived of his life or personal liberty [1]."] * 6)


async def test_a_short_fully_supported_answer_is_read_without_another_model_call() -> None:
    llm = scripted(spoken_draft=forbidden, spoken_check=forbidden)
    spoken = await build_spoken(
        llm, "q", make_answer("No person shall be deprived of his life [1]."), CONTEXT
    )
    assert spoken.kind == "verbatim"
    assert [s.text for s in spoken.sentences] == [
        "According to Article 21, no person shall be deprived of his life."
    ]
    assert spoken.sentences[0].chunk_ids == [ART21.chunk_id]


async def test_a_partly_supported_answer_is_never_read_verbatim() -> None:
    """0.8 is enough to show an answer on screen, not to read it out."""
    llm = scripted(
        spoken_draft=lambda _u: draft(("Life and liberty are protected.", [1])),
        spoken_check=lambda _u: SpokenCheck(supported=[False]),
    )
    answer = make_answer("No person shall be deprived of his life [1].", groundedness=0.8)
    spoken = await build_spoken(llm, "q", answer, CONTEXT)
    assert spoken.kind == "declined"
    assert [s.text for s in spoken.sentences] == [NOTHING_TO_READ]


async def test_rewritten_sentences_that_fail_the_check_are_dropped() -> None:
    llm = scripted(
        spoken_draft=lambda _u: draft(
            ("The State must treat people equally before the law.", [2]),
            ("Liberty can be taken away at any time.", [1]),
        ),
        spoken_check=lambda _u: SpokenCheck(supported=[True, False]),
    )
    spoken = await build_spoken(llm, "q", make_answer(LONG), CONTEXT)
    assert spoken.kind == "rewritten"
    assert len(spoken.sentences) == 1
    assert spoken.sentences[0].text.startswith("According to Article 14, the State must")
    assert "any time" not in spoken.model_dump_json()


async def test_a_missing_verdict_counts_as_a_failed_one() -> None:
    llm = scripted(
        spoken_draft=lambda _u: draft(("The State may act.", [2]), ("Liberty is safe.", [1])),
        spoken_check=lambda _u: SpokenCheck(supported=[True]),
    )
    spoken = await build_spoken(llm, "q", make_answer(LONG), CONTEXT)
    assert [s.source for s in spoken.sentences] == ["Article 14"]


@pytest.mark.parametrize(
    "sentence",
    [
        ("Article 22 protects liberty.", [1]),  # a reference the passage doesn't have
        ("Liberty is protected for 90 days.", [1]),  # an invented number
        ("Liberty is protected.", []),  # no citation
        ("Liberty is protected.", [9]),  # a citation that doesn't exist
    ],
)
async def test_untraceable_sentences_fail_before_the_model_is_asked(
    sentence: tuple[str, list[int]],
) -> None:
    llm = scripted(spoken_draft=lambda _u: draft(sentence), spoken_check=forbidden)
    spoken = await build_spoken(llm, "q", make_answer(LONG), CONTEXT)
    assert spoken.kind == "fallback"  # the answer's own sentences, all supported
    assert sentence[0] not in spoken.model_dump_json()


async def test_a_failed_rewrite_falls_back_to_the_checked_answer() -> None:
    def unavailable(_: str) -> Any:
        raise ProviderError("gemini", "quota")

    spoken = await build_spoken(scripted(spoken_draft=unavailable), "q", make_answer(LONG), CONTEXT)
    assert spoken.kind == "fallback"
    assert 1 <= len(spoken.sentences) <= 3


async def test_abstentions_and_small_talk_use_fixed_wording() -> None:
    llm = scripted(spoken_draft=forbidden, spoken_check=forbidden)
    abstained = make_answer(
        "I don't know.", status="abstained", grounded=False, groundedness=None, citations=[]
    )
    assert (await build_spoken(llm, "q", abstained, [])).sentences[0].text == NOT_IN_DOCUMENTS

    chat = make_answer(
        "Hi! Paris is the capital of France.",
        status="small_talk", grounded=None, groundedness=None, citations=[],
    )  # fmt: skip
    assert "Paris" not in (await build_spoken(llm, "q", chat, [])).model_dump_json()


async def test_a_source_is_named_once_while_it_stays_the_same() -> None:
    answer = make_answer("Life is protected [1]. Liberty is protected [1]. Equality too [2].")
    spoken = await build_spoken(scripted(), "q", answer, CONTEXT)
    assert [s.text.startswith("According to") for s in spoken.sentences] == [True, False, True]


async def test_a_very_long_clause_is_cut_where_its_conditions_start() -> None:
    opening = "No person shall be deprived of his life or personal liberty"
    clause = f"{opening}: Provided that " + "the State may make a law; " * 12 + "always [1]."

    def spoken_with(*verdicts: bool) -> Any:
        llm = scripted(
            spoken_draft=lambda _u: draft(("Article 99 says so.", [1])),  # fails the check
            spoken_check=lambda _u: SpokenCheck(supported=list(verdicts)),
        )
        return build_spoken(llm, "q", make_answer(clause), CONTEXT)

    spoken = await spoken_with(True)
    assert [s.text for s in spoken.sentences] == [
        f"According to Article 21, {opening[0].lower()}{opening[1:]}.",
        MORE_ON_SCREEN,
    ]
    # The opening is a new sentence. If it fails the check, only the whole one is safe.
    spoken = await spoken_with(False)
    assert "Provided that" in spoken.sentences[0].text
    assert len(spoken.sentences) == 1


def test_clause_numbers_are_not_read_out() -> None:
    assert speakable("(2) No person shall be punished [1].") == "No person shall be punished."
    assert speakable("Clause (2) applies.") == "Clause (2) applies."


def test_markers_urls_and_markdown_are_not_read_aloud() -> None:
    text = "**Article 21** protects life [1][2], see [the text](https://x.org/a_b) or www.x.in/y."
    said = speakable(text)
    assert said == "Article 21 protects life, see the text or."
    assert "http" not in said and "[" not in said


def test_markers_after_the_full_stop_stay_with_their_sentence() -> None:
    citations = [cite(1, ART21), cite(2, ART14)]
    pairs = cited_sentences("Life is protected. [1] Equality is too.[2] Nothing else.", citations)
    assert [numbers for _, numbers in pairs] == [[1], [2], []]


def test_attribution_reads_naturally_and_does_not_confuse_article_numbers() -> None:
    assert (
        attribute("No person shall.", "Article 21") == "According to Article 21, no person shall."
    )
    assert attribute("Parliament may act.", "Article 3").endswith(", Parliament may act.")
    assert attribute("Under Article 21, life is safe.", "Article 21").startswith("Under")
    # "Article 2" is not named by "Article 21".
    assert attribute("Article 21 is repealed.", "Article 2").startswith("According to Article 2,")


@pytest.mark.parametrize(
    ("heard", "expected"),
    [
        ("What does Article 21-A say?", "What does Article 21A say?"),
        ("What does article 243 ZH say?", "What does article 243ZH say?"),
        ("Explain Article 21 A.", "Explain Article 21A."),
        ("Under Article 21 a person is free.", "Under Article 21 a person is free."),
        ("Compare Article 14 and Article 21.", "Compare Article 14 and Article 21."),
    ],
)
def test_split_article_numbers_are_rejoined(heard: str, expected: str) -> None:
    assert normalise_transcript(heard) == expected
