"""Speak the golden questions with synthetic voices: evals/voice/synthetic/.

    cd apps/api && uv run --extra voice python ../../scripts/build_voice_set.py

The voices are Piper's VCTK model (CC BY 4.0), using the three VCTK speakers
whose accent is recorded as Indian. That gives an Indian-English accent and a
repeatable test set, but these are not recordings of people talking: they have
no hesitation, no room and no microphone. Report them as synthetic. Recordings
of real speakers go in evals/voice/human/ (see the README there).

Needs ffmpeg, to store the clips as Opus.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from huggingface_hub import hf_hub_download
from piper_tts import PiperVoice, SynthesisConfig

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "evals" / "voice" / "synthetic"
VOICE = "en/en_GB/vctk/medium/en_GB-vctk-medium.onnx"
# VCTK speaker -> gender. Accent "Indian" in VCTK's speaker-info.txt.
SPEAKERS = {"p248": "female", "p251": "male", "p376": "male"}


def main() -> None:
    dataset = json.loads((ROOT / "evals/datasets/constitution.json").read_text(encoding="utf-8"))
    config = hf_hub_download("rhasspy/piper-voices", f"{VOICE}.json")
    voice = PiperVoice.load(hf_hub_download("rhasspy/piper-voices", VOICE), config_path=config)
    OUT.mkdir(parents=True, exist_ok=True)
    clips = []
    for i, case in enumerate(dataset["cases"]):
        speaker = list(SPEAKERS)[i % len(SPEAKERS)]
        settings = SynthesisConfig(speaker_id=voice.config.speaker_id_map[speaker])
        pcm = b"".join(c.audio_int16_bytes for c in voice.synthesize(case["question"], settings))
        path = OUT / f"{case['id']}.ogg"
        subprocess.run(
            ["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(voice.config.sample_rate),
             "-ac", "1", "-i", "-", "-ar", "16000", "-c:a", "libopus", "-b:a", "24k",
             "-fflags", "+bitexact", str(path)],
            input=pcm, check=True,
        )  # fmt: skip
        clips.append({"id": case["id"], "file": path.name, "speaker": speaker, "accent": "Indian"})
    manifest = {
        "source": "synthetic",
        "description": "Piper en_GB-vctk-medium, VCTK speakers with an Indian accent",
        "clips": clips,
    }
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"{len(clips)} clips in {OUT}")


if __name__ == "__main__":
    main()
