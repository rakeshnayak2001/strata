# syntax=docker/dockerfile:1.7
# Strata API image. Used by docker-compose locally and by the Hugging Face
# Space / Render deployment.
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
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project ${EXTRAS}

COPY README.md alembic.ini ./
COPY strata ./strata
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev ${EXTRAS}

ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000

# Apply migrations, then serve. PORT is set by Render / HF Spaces.
CMD ["sh", "-c", "alembic upgrade head && uvicorn strata.api.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
