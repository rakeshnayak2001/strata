#!/usr/bin/env bash
# Push the API to a Hugging Face Space (Docker SDK, free CPU tier: 2 vCPU, 16 GB RAM,
# enough for the local embedder and reranker).
#
#   scripts/deploy_hf_space.sh <hf-username>/<space-name>
#
# Needs `git` and a Hugging Face token with write access (you'll be asked for it as
# the git password, or set up `huggingface-cli login`). Configure the Space's
# variables and secrets in its Settings tab first; see docs/DEPLOY.md.
set -euo pipefail

SPACE="${1:?usage: $0 <hf-username>/<space-name>}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT

git clone --depth 1 "https://huggingface.co/spaces/${SPACE}" "$WORK/space"
cd "$WORK/space"
find . -mindepth 1 -maxdepth 1 ! -name .git -exec rm -rf {} +

# The Space mirrors the repository layout the Dockerfile expects.
mkdir -p apps/api data
rsync -a --exclude .venv --exclude tests --exclude __pycache__ --exclude .env \
  "$ROOT/apps/api/" apps/api/
cp -r "$ROOT/data/demo" data/demo
cp -r "$ROOT/evals" evals
# Spaces build without BuildKit cache mounts; drop them.
sed 's/--mount=type=cache,target=\/root\/.cache\/uv //' "$ROOT/apps/api/Dockerfile" > Dockerfile

cat > README.md <<'MD'
---
title: Strata API
emoji: 🪨
colorFrom: yellow
colorTo: gray
sdk: docker
app_port: 8000
pinned: false
---

The API of [Strata](https://github.com/rakeshnayak2001/strata): agentic RAG with hybrid
retrieval, a groundedness critic, evals and an MCP server at `/mcp/`.
MD

git add -A
git commit -m "Deploy $(git -C "$ROOT" rev-parse --short HEAD)" || { echo "nothing to deploy"; exit 0; }
git push
echo "Pushed. Build logs: https://huggingface.co/spaces/${SPACE}?logs=build"
