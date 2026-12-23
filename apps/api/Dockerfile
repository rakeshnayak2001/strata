# syntax=docker/dockerfile:1.7
# Strata API image. Build from the repository root, so the image also gets the
# demo corpus and the eval datasets/reports:
#   docker build -f apps/api/Dockerfile -t strata-api .
# Used by docker-compose locally and by the Hugging Face Space / Render deploys.
FROM python:3.11-slim AS base

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

COPY --from=ghcr.io/astral-sh/uv:0.5 /uv /usr/local/bin/uv
WORKDIR /app

# Build arg so CI and small hosts can skip torch (~2 GB) and the local
# reranker/embedder: `--build-arg EXTRAS=` builds a slim image.
ARG EXTRAS="--extra local"

# Dependencies first, for layer caching.
COPY apps/api/pyproject.toml apps/api/uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project ${EXTRAS}

COPY apps/api/README.md apps/api/alembic.ini ./
COPY apps/api/strata ./strata
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev ${EXTRAS}

# Demo corpus (python -m strata.demo seed) and eval datasets/reports (/evals/*).
COPY data/demo ./data/demo
COPY evals ./evals

ENV PATH="/app/.venv/bin:$PATH" \
    STRATA_ROOT=/app
EXPOSE 8000

# Apply migrations, then serve. PORT is set by Render / HF Spaces.
CMD ["sh", "-c", "alembic upgrade head && uvicorn strata.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
