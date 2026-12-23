# Strata

> Strata turns any pile of documents into a queryable knowledge base. A multi-step agent plans, retrieves with hybrid search, reranks, checks its own answer for groundedness and cites sources. Every answer is traced and scored, and the whole knowledge base is exposed as an **MCP server**, so Claude Desktop, Cursor or any MCP client can use it as a tool.

**Status: under construction.** It is being built in phases (see `PROJECT_BRIEF.md`, section 6). The full README, with the architecture diagram, benchmark table from real runs, and the MCP demo, arrives in phase 10.

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Scaffold: monorepo, docker-compose, schema + migrations, provider abstraction, health checks, CI | ✅ |
| 2 | Ingestion: parsers, 3 chunkers, idempotent embedding, background jobs with SSE | ✅ |
| 3 | Retrieval: vector + BM25, RRF, pluggable reranker, filters | ✅ |
| 4 | Agent: LangGraph router → planner → retrieve → generate → critic loop, streaming, memory | ✅ (offline brain; live LLM run pending a Gemini key) |
| 5 | MCP server: 4 tools + resources, stdio and Streamable HTTP, API keys, verified with MCP Inspector | ✅ |
| 6 | Evals and benchmark | ✅ Harness and gate · live results pending |
| 7 | Cache, traces, rate limiting | ✅ |
| 8 | Workspace, chat, evals, traces, MCP setup | ✅ |
| 9 | Landing page and explorer | ✅ |
| 10 | Demo corpus, deployment, docs | |

## Quick start

```bash
cp .env.example .env        # add GEMINI_API_KEY (free tier), or set LLM_PROVIDER=fake
docker compose up           # Postgres+pgvector, API on :8000, web on :3000
curl localhost:8000/readyz  # database, pgvector and provider checks
```

### Without Docker

```bash
# API (Python 3.11, uv)
cd apps/api
uv sync                      # add `--extra local` for the local embedder/reranker
uv run alembic upgrade head  # needs Postgres with pgvector at DATABASE_URL
uv run uvicorn strata.api.main:app --reload
uv run pytest                # DB tests are skipped if Postgres is not reachable

# Web (Node 22)
cd apps/web
npm install && npm run dev
```

## Repository layout

```
apps/api      FastAPI service and the `strata` Python package (agent, retrieval, MCP, evals)
apps/web      Next.js app (App Router, Tailwind, react-three-fiber)
evals/        Golden datasets and generated eval reports
docs/         Design decisions, interview notes, deployment guides
```
