from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pytest

from strata.evals.voice import (
    Clip,
    Heard,
    add_noise,
    normalise,
    render_markdown,
    score_transcripts,
    summarise_latency,
    word_errors,
)

CLIP = Clip("c", Path("c.ogg"), "p1", "Indian")


def test_word_errors_count_each_kind_of_mistake() -> None:
    def errors(heard: str) -> int:
        return word_errors(["who", "appoints", "the", "governor"], heard.split())

    assert errors("who appoints the governor") == 0
    assert errors("who appoint the governor") == 1  # substitution
    assert errors("who appoints governor") == 1  # deletion
    assert errors("who appoints the the governor") == 1  # insertion
    assert errors("") == 4


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("Article twenty-one?", "article 21"),
        ("the same offence", "The same offense."),
        ("the Auditor-General", "the auditor general"),
        ("the President's term", "the Presidents term"),
        ("within twenty four hours", "within 24 hours"),
    ],
)
def test_spelling_and_format_are_not_errors(a: str, b: str) -> None:
    assert normalise(a) == normalise(b)


def test_different_numbers_are_errors() -> None:
    assert normalise("Article 21") != normalise("Article 20")
    assert normalise("twenty ten") == ["20", "10"]


def test_scores_are_weighted_by_length_and_track_legal_terms() -> None:
    heard = [
        Heard(
            CLIP, "Who appoints the Governor of a State?", "Who appoints the Governor of a state", 2
        ),
        Heard(CLIP, "Is untouchability legal in India?", "Is untouched ability legal in India", 2),
    ]
    score = score_transcripts(heard)
    assert score["wer"] == round(2 / 12, 4)
    assert score["perfect"] == 0.5
    assert score["legal_term_recall"] == 0.5  # governor yes, untouchability no
    assert [m["errors"] for m in score["mistakes"]] == [2]


def test_noise_has_the_requested_level() -> None:
    audio = np.sin(np.arange(16_000) / 10)
    noise = add_noise(audio, 10, seed=1) - audio
    assert 10 * np.log10((audio**2).mean() / (noise**2).mean()) == pytest.approx(10)


def test_latency_ignores_cached_and_failed_turns() -> None:
    rows: list[dict[str, Any]] = [
        {"first_audio_ms": 1000.0, "cache_hit": False},
        {"first_audio_ms": 10.0, "cache_hit": True},
        {"error": "provider"},
    ]
    summary = summarise_latency(rows)
    assert (summary["turns"], summary["cached"], summary["failed"]) == (1, 1, 1)
    assert summary["first_audio_ms"]["p50"] == 1000
    run = {"label": "test", "generated_at": "2026-12-23T00:00:00", "summary": summary}
    assert "**first audio** | 1000" in render_markdown({"latency": {"test": run}})
