"""How much does speaking cost, compared with typing?

    python -m strata.evals voice                  # transcription and retrieval
    python -m strata.evals voice --url wss://...  # latency, against a running API

- **Word error rate** and legal-term recall of the speech-to-text provider, on
  clean clips and again with background noise mixed in.
- **Retrieval**: the same golden questions, typed and as transcribed, through
  the same retriever. The difference is what mishearing costs.
- **Latency**: clips are streamed at the speed of speech to a real server, and
  the clock runs from the last audio frame to the first byte of the answer's
  audio, as a user would experience it. Network time included.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np

from strata.db.models import Collection
from strata.evals.dataset import REPO_ROOT, REPORTS_DIR, GoldenSet
from strata.evals.metrics import percentile
from strata.evals.runner import CONFIGS, EvalRunner, git_sha, short_sha
from strata.voice.base import SAMPLE_RATE, SpeechToText
from strata.voice.text import normalise_transcript

VOICE_DIR = REPO_ROOT / "evals" / "voice"
NOISE_SNR_DB = 10.0
FRAME_BYTES = SAMPLE_RATE // 20 * 2  # 50 ms, as the browser sends

# Words this domain can't afford to lose.
LEGAL_TERMS = (
    "article", "constitution", "parliament", "president", "vice president", "governor", "judge",
    "judges", "supreme court", "high court", "magistrate", "untouchability", "panchayat",
    "uniform civil code", "comptroller", "auditor general", "money bill", "finance commission",
    "financial emergency", "national emergency", "house of the people", "council of states",
    "lok sabha", "judiciary", "executive", "legal aid", "titles", "pardon", "pardons",
    "pardoning", "offence", "prosecuted", "testify", "accused", "arrested", "citizenship",
    "official language", "monuments", "amended", "gst", "odisha",
)  # fmt: skip


@dataclass(frozen=True, slots=True)
class Clip:
    case_id: str
    path: Path
    speaker: str
    accent: str


@dataclass(frozen=True, slots=True)
class Heard:
    clip: Clip
    reference: str
    text: str
    seconds: float


def load_clips(name: str) -> tuple[dict[str, Any], list[Clip]]:
    folder = VOICE_DIR / name
    manifest: dict[str, Any] = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    clips = [
        Clip(c["id"], folder / c["file"], c["speaker"], c["accent"]) for c in manifest["clips"]
    ]
    return manifest, clips


def read_audio(path: Path) -> np.ndarray:
    from faster_whisper.audio import decode_audio

    audio: np.ndarray = decode_audio(str(path), sampling_rate=SAMPLE_RATE)
    return audio


def add_noise(audio: np.ndarray, snr_db: float, seed: int) -> np.ndarray:
    """Mix in pink noise (equal power per octave, like a fan or a street)."""
    rng = np.random.default_rng(seed)
    spectrum = np.fft.rfft(rng.standard_normal(len(audio)))
    spectrum /= np.sqrt(np.maximum(np.arange(len(spectrum)), 1))
    noise = np.fft.irfft(spectrum, len(audio))
    wanted = np.sqrt((audio**2).mean()) / 10 ** (snr_db / 20)
    mixed: np.ndarray = audio + noise * wanted / np.sqrt((noise**2).mean())
    return mixed


def to_pcm(audio: np.ndarray) -> bytes:
    pcm: bytes = (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
    return pcm


# --- word error rate --------------------------------------------------------------

_ONES = (
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
    "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen",
    "nineteen",
)  # fmt: skip
_TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70}
# Spelling isn't a hearing mistake.
_SPELLINGS = {
    "offense": "offence", "labor": "labour", "jewelry": "jewellery", "defense": "defence",
    "honor": "honour", "program": "programme", "vs": "versus",
}  # fmt: skip


def normalise(text: str) -> list[str]:
    """Words to compare: no case, punctuation or spelling differences, and
    numbers as digits however they were written."""
    cleaned = re.sub(r"[^a-z0-9 ]", " ", text.lower().replace("\u2019", "'").replace("'", ""))
    words = cleaned.split()
    out: list[str] = []
    for word in words:
        word = _SPELLINGS.get(word, word)
        if word in _TENS:
            out.append(str(_TENS[word]))
        elif word in _ONES:
            value = _ONES.index(word)
            if 0 < value < 10 and out and out[-1] in {str(t) for t in _TENS.values()}:
                out[-1] = str(int(out[-1]) + value)
            else:
                out.append(str(value))
        else:
            out.append(word)
    return out


def word_errors(reference: Sequence[str], heard: Sequence[str]) -> int:
    """Substitutions + insertions + deletions (Levenshtein distance over words)."""
    row = list(range(len(heard) + 1))
    for i, expected in enumerate(reference, start=1):
        previous, row[0] = row[0], i
        for j, word in enumerate(heard, start=1):
            previous, row[j] = (
                row[j],
                min(row[j] + 1, row[j - 1] + 1, previous + (expected != word)),
            )
    return row[-1]


def _count(term: str, words: Sequence[str]) -> int:
    parts = term.split()
    return sum(list(words[i : i + len(parts)]) == parts for i in range(len(words)))


def score_transcripts(heard: Sequence[Heard]) -> dict[str, Any]:
    """Corpus-level WER (all errors over all words), so long questions count for more."""
    errors = words = perfect = term_total = term_found = 0
    mistakes = []
    for h in heard:
        reference, hypothesis = normalise(h.reference), normalise(h.text)
        wrong = word_errors(reference, hypothesis)
        errors += wrong
        words += len(reference)
        perfect += wrong == 0
        for term in LEGAL_TERMS:
            n = _count(term, reference)
            term_total += n
            term_found += min(n, _count(term, hypothesis))
        if wrong:
            mistakes.append({"id": h.clip.case_id, "speaker": h.clip.speaker,
                             "said": h.reference, "heard": h.text, "errors": wrong})  # fmt: skip
    return {
        "clips": len(heard),
        "words": words,
        "wer": round(errors / max(1, words), 4),
        "perfect": round(perfect / max(1, len(heard)), 4),
        "legal_term_recall": round(term_found / max(1, term_total), 4),
        "legal_terms": term_total,
        "mistakes": mistakes,
    }


async def transcribe(
    stt: SpeechToText, golden: GoldenSet, clips: Sequence[Clip], *, snr_db: float | None
) -> list[Heard]:
    questions = {c.id: c.question for c in golden.cases}
    heard = []
    for i, clip in enumerate(clips):
        audio = await asyncio.to_thread(read_audio, clip.path)
        if snr_db is not None:
            audio = add_noise(audio, snr_db, seed=i)

        async def whole(pcm: bytes = to_pcm(audio)) -> AsyncIterator[bytes]:
            yield pcm

        text = ""
        hint = "A question about Constitution of India."  # as the voice session gives
        async for transcript in stt.transcribe(whole(), hint=hint):
            text = transcript.text
        seconds = len(audio) / SAMPLE_RATE
        heard.append(Heard(clip, questions[clip.case_id], normalise_transcript(text), seconds))
    return heard


async def score_retrieval(
    runner: EvalRunner,
    golden: GoldenSet,
    collection: Collection,
    heard: Sequence[Heard] | None,
    models: dict[str, str],
) -> dict[str, Any]:
    """Retrieval metrics on the typed questions, or on what was heard instead."""
    ids = {h.clip.case_id for h in heard} if heard else {c.id for c in golden.cases}
    said = {h.clip.case_id: h.text for h in heard or ()}
    cases = [
        c.model_copy(update={"question": said.get(c.id) or c.question})
        for c in golden.cases
        if c.id in ids
    ]
    asked = golden.model_copy(update={"cases": cases})
    run = await runner.run(CONFIGS["hybrid_rerank"], asked, collection, models=models)
    keys = ("n_answerable", "hit@1", "hit@k", "recall@k", "mrr")
    return {**{k: run.metrics[k] for k in keys}, "k": run.metrics["k"]}


# --- latency -------------------------------------------------------------------------


async def time_turn(socket: Any, pcm: bytes, turn: str) -> dict[str, Any]:
    await socket.send(json.dumps({"type": "listen", "turn": turn}))
    started = time.perf_counter()
    for i in range(0, len(pcm), FRAME_BYTES):
        await socket.send(pcm[i : i + FRAME_BYTES])
        # Keep to the clock, or small delays would add up over the clip.
        due = started + (i + FRAME_BYTES) / (SAMPLE_RATE * 2)
        await asyncio.sleep(max(0.0, due - time.perf_counter()))
    await socket.send(json.dumps({"type": "stop"}))
    stopped = time.perf_counter()

    def since() -> float:
        return round((time.perf_counter() - stopped) * 1000, 1)

    out: dict[str, Any] = {}
    async with asyncio.timeout(120):
        while True:
            message = await socket.recv()
            if isinstance(message, bytes):
                out.setdefault("first_audio_ms", since())
                continue
            event = json.loads(message)
            if event["type"] == "transcript" and event["final"]:
                out["transcript_ms"] = since()
                out["text"] = event["text"]
            elif event["type"] == "answer":
                out["answer_ms"] = since()
                out["status"], out["cache_hit"] = event["status"], event["cache_hit"]
            elif event["type"] == "spoken":
                out["spoken_ms"], out["spoken_kind"] = since(), event["kind"]
            elif event["type"] == "speech_end":
                return out
            elif event["type"] in ("error", "no_speech"):
                return {**out, "error": event.get("code") or event["type"],
                        "message": event.get("message")}  # fmt: skip


async def measure_latency(
    url: str,
    clips: Sequence[Clip],
    *,
    pause_s: float,
    log: Callable[[str], None] = print,
) -> list[dict[str, Any]]:
    """One connection per clip, so every question is a first question."""
    from websockets.asyncio.client import connect

    rows = []
    for i, clip in enumerate(clips):
        pcm = to_pcm(await asyncio.to_thread(read_audio, clip.path))
        async with connect(url, open_timeout=60, max_size=None) as socket:
            # A new guest each time, so the semantic cache never answers.
            await socket.send(json.dumps({"type": "hello", "session": f"latency-{time.time_ns()}"}))
            await socket.recv()  # ready
            row = {"id": clip.case_id, **await time_turn(socket, pcm, f"t{i}")}
        rows.append(row)
        log(f"  [{i + 1}/{len(clips)}] {clip.case_id:<26} {row.get('first_audio_ms')} ms")
        await asyncio.sleep(pause_s)
    return rows


def summarise_latency(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    spoken = [r for r in rows if "first_audio_ms" in r]
    timed = [r for r in spoken if not r.get("cache_hit")]  # a cached answer isn't a fair time
    out: dict[str, Any] = {
        "turns": len(timed),
        "cached": len(spoken) - len(timed),
        "failed": len(rows) - len(spoken),
    }
    for key in ("transcript_ms", "answer_ms", "spoken_ms", "first_audio_ms"):
        values = [r[key] for r in timed if key in r]
        out[key] = {
            "p50": round(percentile(values, 50) or 0.0) if values else None,
            "p95": round(percentile(values, 95) or 0.0) if values else None,
        }
    return out


# --- report ---------------------------------------------------------------------------


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def render_markdown(data: dict[str, Any]) -> str:
    lines = ["# Strata voice evaluation", ""]
    if speech := data.get("speech"):
        clips = speech["clips"]
        lines += [
            f"Generated {speech['generated_at'][:16].replace('T', ' ')} UTC at commit "
            f"`{speech['git_sha']}` by `python -m strata.evals voice`.",
            "",
            f"**Audio: {clips['source']}.** {clips['description']}. {clips['count']} questions "
            f"from the golden set, {clips['speakers']} speakers.",
            "",
            f"## Transcription · `{speech['stt']}`",
            "",
            "| Audio | Word error rate | Transcribed perfectly | Legal terms heard |",
            "| --- | --- | --- | --- |",
        ]
        for name, row in speech["transcription"].items():
            lines.append(
                f"| {name} | {_pct(row['wer'])} | {_pct(row['perfect'])} "
                f"| {_pct(row['legal_term_recall'])} of {row['legal_terms']} |"
            )
        k = speech["retrieval"]["typed"]["k"]
        lines += [
            "",
            "## Retrieval, spoken against typed",
            "",
            f"`hybrid_rerank`, {speech['retrieval']['typed']['n_answerable']} answerable cases.",
            "",
            f"| Question | hit@1 | hit@{k} | recall@{k} | MRR |",
            "| --- | --- | --- | --- | --- |",
        ]
        for name, row in speech["retrieval"].items():
            lines.append(
                f"| {name} | {_pct(row['hit@1'])} | {_pct(row['hit@k'])} "
                f"| {_pct(row['recall@k'])} | {row['mrr']:.3f} |"
            )
        lines += ["", "## Every mistake", "", "| Audio | Said | Heard |", "| --- | --- | --- |"]
        for name, row in speech["transcription"].items():
            lines += [f"| {name} | {m['said']} | {m['heard']} |" for m in row["mistakes"]]
    for run in data.get("latency", {}).values():
        s = run["summary"]
        lines += [
            "",
            f"## Latency · {run['label']}",
            "",
            f"Measured {run['generated_at'][:16].replace('T', ' ')} UTC over {s['turns']} spoken "
            f"questions ({s['failed']} failed, {s['cached']} left out as cached). "
            "Milliseconds since the user stopped talking.",
            "",
            "| Until | Median | 95th percentile |",
            "| --- | --- | --- |",
        ]
        for key, label in (
            ("transcript_ms", "final transcript"),
            ("answer_ms", "checked answer on screen"),
            ("spoken_ms", "spoken version ready"),
            ("first_audio_ms", "**first audio**"),
        ):
            lines.append(f"| {label} | {s[key]['p50']} | {s[key]['p95']} |")
    return "\n".join(lines) + "\n"


def update_report(name: str, **parts: Any) -> Path:
    """Merge new results into the report: speech and latency are measured separately."""
    path = REPORTS_DIR / f"{name}.json"
    data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if latency := parts.pop("latency", None):
        data.setdefault("latency", {}).update(latency)
    data.update(parts)
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    markdown = path.with_suffix(".md")
    markdown.write_text(render_markdown(data), encoding="utf-8")
    return markdown


def describe(manifest: dict[str, Any], clips: Sequence[Clip]) -> dict[str, Any]:
    return {
        "source": manifest["source"],
        "description": manifest["description"],
        "count": len(clips),
        "speakers": len({c.speaker for c in clips}),
    }


def stamp() -> dict[str, str]:
    return {"generated_at": datetime.now(UTC).isoformat(), "git_sha": short_sha(git_sha())}
