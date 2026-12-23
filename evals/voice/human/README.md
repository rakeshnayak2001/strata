# Recordings of real speakers

The synthetic clips next door test the pipeline. They can't show how it copes
with real people, rooms and microphones. To measure that:

1. Record yourself and a few others reading questions from
   `evals/datasets/constitution.json`. Aim for 30 or more clips from at least
   three speakers, some with a fan or traffic in the background. Get each
   speaker's permission before committing their voice to a public repository.
2. Save each clip here as `<case id>.<ext>`, for example `sc-retirement.m4a`. Any
   format ffmpeg reads is fine.
3. List them in `manifest.json`, in the format of `../synthetic/manifest.json`,
   with `"source": "human"` and each speaker's accent.
4. Run `python -m strata.evals voice --set human`.

Until then the README reports synthetic speech, and says so.
