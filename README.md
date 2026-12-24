# Strata

**Ask a question, inspect the evidence, and give another agent access to the same documents.** Strata indexes files and URLs, combines semantic and keyword retrieval, and streams a cited answer. A critic checks each draft against the retrieved passages. The same services power the browser and an MCP server.

![The Constitution of India drawn as layers of ground. A question drills down to the article that answers it, and stops at the surface when no article does](docs/images/hero.gif)

**[Live demo](https://strata-api-beta.vercel.app/app/chat)** · [MCP setup](docs/MCP.md) · [Deploy](docs/DEPLOY.md) · [Design decisions](docs/DESIGN_DECISIONS.md) · [Interview notes](docs/INTERVIEW_NOTES.md)

The live demo needs no sign-in and accepts voice. It runs without a language model, so its answers are sentences quoted from the documents, and the source check compares words instead of asking a model. Retrieval, reranking and speech use real models.

## Quick start

Copy the configuration in the repository root.

```sh
cp .env.example .env
```

For a keyless local demo, set these values in `.env`. The offline provider extracts sentences and uses word hashes for retrieval. It exercises the UI, database, agent and MCP transports. Published evaluations require real providers.

```dotenv
LLM_PROVIDER=fake
EMBEDDING_PROVIDER=fake
RERANKER=none
API_EXTRAS=
```

For real answers, set `GEMINI_API_KEY`, `LLM_PROVIDER=gemini`, `EMBEDDING_PROVIDER=local`, `RERANKER=local` and `API_EXTRAS=--extra local`. This uses local embedding and ranking weights and sends generation requests to Gemini. Choose the embedding model before seeding. Changing it requires reindexing.

```sh
docker compose up --build
```

Compose migrates Postgres, seeds the Constitution of India and starts the API and web app. Local model downloads can delay first startup. Visit [Chat](http://localhost:3000/app/chat) and ask “What does Article 21 protect?” Hover over a citation, then open [Traces](http://localhost:3000/app/traces) and [Explore](http://localhost:3000/app/explore). Check [readiness](http://localhost:8000/readyz) if the API is unavailable.

The [demo corpus](data/demo/constitution) is a snapshot of the Preamble and articles, organized by Part from the [civictech-India transcription](https://github.com/civictech-India/constitution-of-india). See [source and reproduction notes](https://commons.wikimedia.org/wiki/File:Constitution_of_India,_as_amended.pdf) and the [conversion script](scripts/build_demo_corpus.py). This retrieval demo does not track subsequent amendments. The collection is read-only. Local dev also supports private uploads without authentication. Use `ENV=prod` for public hosting.

## Architecture

```mermaid
flowchart LR
  UI[Next.js workspace] -->|REST and SSE| API[FastAPI]
  Mic[Microphone and speaker] <-->|WebSocket: audio and events| Voice[Speech-to-text and text-to-speech]
  Voice <-->|transcript in, checked sentences out| API
  Clients[Claude Desktop or Cursor] -->|stdio or HTTP| MCP[MCP server]
  API --> Jobs[Postgres job queue]
  MCP --> Jobs
  Jobs --> Worker[Parse, chunk, embed]
  Worker --> DB[(Postgres and pgvector)]
  API --> Cache{Verified cache hit?}
  MCP --> Cache
  Cache -->|yes| Answer[Cited answer]
  Cache -->|no| Graph[Router and planner]
  Graph --> Search[Vector and text search]
  Search <--> DB
  Search --> Rank[RRF and cross-encoder]
  Rank --> Draft[Generator]
  Draft --> Critic{Supported?}
  Critic -->|refine once| Search
  Critic -->|yes| Answer
  Critic -->|insufficient evidence| Abstain[Abstain]
  Graph --> Trace[Request spans and usage]
  Trace --> DB
  Evals[Golden cases and judge] --> Graph
  Evals --> DB
```

- **Documents** accepts PDF, DOCX, Markdown, plain text and URLs. Choose fixed, recursive or semantic chunking. Follow the ingestion job through indexing over server-sent events.
- **Chat** shows the graph timeline, draft replacement, groundedness and numbered citations. Follow-ups use a rolling summary. Standalone verified answers can be reused above a cosine floor of 0.95 with a key-term guard.
- **Voice** takes the same question aloud and answers aloud, through the same agent. Hold or tap to talk, correct the transcript, and interrupt by talking over the answer. See [Voice](#voice).
- **Explore** projects stored embeddings with PCA. Select a chunk or query the cloud. Lines show actual retrieval results. A static two-axis view works with reduced motion or WebGL unavailable.
- **Evals and traces** compare retrieval modes, expose failed cases and show per-node timing, token usage, cache statistics and costs. Optional Langfuse export uses OpenTelemetry.
- **Connect** creates and revokes API keys and renders Claude Desktop and Cursor configurations. MCP offers `list_collections`, `search_knowledge`, `ask`, `ingest_url` and `strata://collections/{collection}`. See [transport verification](docs/MCP.md).

## Voice

A spoken question becomes text and goes to the same agent as a typed one. The answer comes back as two or three sentences.

![A spoken question about the President's term, an interruption with “What about the Vice President?”, and Article 67 marked in the passage while it is read aloud](docs/images/voice.gif)

*The question is a synthetic voice. [Watch it with sound](https://strata-api-beta.vercel.app/voice.mp4).*

- **Nothing unverified is spoken.** A sentence is read aloud only if that exact sentence passed the groundedness check. If the documents don't have the answer, it says so. Citation markers and URLs are never read. Sources are named: "According to Article 21, ...".
- **Interrupt it.** Press the button or just start talking. The audio stops at once, the running request is cancelled, and your follow-up still knows what you had asked.
- **See the source.** While a sentence plays, its source lights up in the source list and in the vector space.
- **Private.** Audio is never stored. With the local models it doesn't leave the server.

To run it free, with no speech key, add these to `.env`. Without them the talk button doesn't appear and everything else works as before.

```dotenv
STT_PROVIDER=local
TTS_PROVIDER=local
API_EXTRAS=--extra local --extra voice
```

Deepgram (streaming) and Vercel AI Gateway are the hosted options. [Why it works this way](docs/DESIGN_DECISIONS.md#phase-11-voice).

### Measured

50 questions from the golden set, spoken by three synthetic voices with Indian accents (Piper, VCTK). Whisper `base.en` on 2 vCPUs. No human recordings yet: [add yours](evals/voice/human/README.md).

| Question asked | Word error rate | Legal terms heard | hit@1 | hit@5 | MRR |
| --- | --- | --- | --- | --- | --- |
| Typed | | | 93.6% | 97.9% | 0.957 |
| Spoken | 5.1% | 89.4% | 93.6% | 97.9% | 0.957 |
| Spoken, with noise at 10 dB SNR | 10.4% | 83.3% | 83.0% | 93.6% | 0.879 |

| After the speaker stops | Local, 2 vCPUs | Live demo, 1 vCPU |
| --- | --- | --- |
| Final transcript, median (95th percentile) | 0.5 s (0.7 s) | 1.0 s (1.7 s) |
| **First audio, median (95th percentile)** | **2.4 s (4.0 s)** | **4.4 s (7.1 s)** |

- **Clean speech finds the same passages as typing,** because the misheard words are mostly small ones. Noise costs about ten points of hit@1.
- **The waiting time has no language model in it.** In both columns the answers were quoted sentences. A real model adds its own time.

[Full report, with every misheard question](evals/reports/voice.md).

## Benchmark

Retrieval on 47 answerable questions about the Constitution of India, top 5, recursive chunking. Local models on 2 vCPUs: `bge-base-en-v1.5` embeddings and a MiniLM cross-encoder.

| Retrieval | hit@1 | hit@5 | MRR | p50 latency |
| --- | --- | --- | --- | --- |
| Vector | 87.2% | 97.9% | 0.919 | 92 ms |
| Keyword | 36.2% | 63.8% | 0.453 | 18 ms |
| Hybrid (RRF) | 68.1% | 87.2% | 0.745 | 118 ms |
| Vector + rerank | 89.4% | 97.9% | 0.936 | 1.7 s |
| **Hybrid + rerank** | **93.6%** | **97.9%** | **0.957** | 2.6 s |

- **Hybrid search alone is worse than vector search here.** Most questions are paraphrases, keyword search is weak on those, and RRF gives it an equal vote. It pays off once a reranker can sort the candidates.
- **Reranking costs seconds on a CPU.** Use a hosted reranker, or vector search alone, where speed matters more than the first result.
- **At its 0.95 threshold the semantic cache only answers near-identical repeats:** it reused none of the 20 paraphrases in the test set. 0.88 would reuse 30% with no wrong hits. The stricter value is deliberate, since a wrong hit in a legal answer costs more than a miss.

The [full report](evals/reports/benchmark.md) covers all three chunking strategies and the cache study. **Not measured yet:** faithfulness, correctness and cost of complete answers, which need a real LLM.

The keyword mode is named `bm25` in the CLI. It uses PostgreSQL `ts_rank_cd`, a proximity-based ranking function. Explicit numbered headings such as Article 21A receive priority in keyword and hybrid searches. The [editable golden set](evals/datasets/constitution.json) includes single-article, multi-article and unanswerable cases. [Cache pairs](evals/datasets/cache_pairs.json) distinguish paraphrases from near misses.

Run from a checkout with Python 3.11, uv, a dedicated pgvector database and the real-provider configuration above. Export `DATABASE_URL` for that database. These commands make paid or quota-consuming requests.

```sh
cd apps/api
uv sync --frozen --extra local
uv run alembic upgrade head
uv run python -m strata.demo seed
uv run python -m strata.evals run --config hybrid_rerank
uv run python -m strata.evals run --config agent
uv run python -m strata.evals benchmark --replay 50
```

Voice has its own evaluation, `python -m strata.evals voice`, on the clips in [`evals/voice`](evals/voice).

The CLI writes `eval_runs` and `eval_cases` and produces Markdown and JSON under `evals/reports/`. Use `--chunkings recursive` to restrict the retrieval sweep. Replay uses the recursive collection and repeats the same questions with the cache off, empty and populated. Compare warm latency with the off pass, and review near misses before changing any policy. A separate judge prompt scores answers. Its cost is excluded from serving cost. Pricing uses the provider ledger and configured model prices.

CI runs an independent local-model retrieval gate. With `GEMINI_API_KEY` in GitHub Actions secrets it also grades a stratified subset. Missing or below-threshold required metrics fail that gate. Without the secret the answer step skips.

## Development

Use a disposable **test database** with pgvector. The database fixtures truncate application tables. Keep it separate from demo and production data.

```sh
cd apps/api
uv sync --frozen
uv run ruff format --check .
uv run ruff check .
uv run mypy strata tests
uv run alembic upgrade head
uv run pytest
```

Run the web checks with Node 22. For browser tests start a seeded offline API on port 8000 with `STT_PROVIDER=fake` and `TTS_PROVIDER=fake`, keep port 3000 free and use an isolated development database. Playwright creates and removes a test collection and API key.

```sh
cd apps/web
npm ci
npm run lint
npm run typecheck
npm run format:check
npm run build
npx playwright install chromium
npx playwright test
```

## Stack and implementation status

Python 3.11, FastAPI, Pydantic, SQLAlchemy, Alembic, PostgreSQL, pgvector, LangGraph, MCP, sentence-transformers, Gemini, Groq, OpenAI and Anthropic. Next.js 16, React 19, TypeScript, Tailwind 4, TanStack Query, Supabase Auth, React Three Fiber and drei.

| Phase | Scope | Status |
| --- | --- | --- |
| 1 | Scaffold, database, providers and CI | Implemented |
| 2 | Ingestion and progress | Implemented |
| 3 | Retrieval and reranking | Implemented |
| 4 | Agent, critic and memory | Offline verified, live run pending |
| 5 | MCP transports and keys | SDK tested, Claude Desktop capture pending |
| 6 | Evals, benchmark and CI | Retrieval measured, answer quality pending a real LLM |
| 7 | Cache, traces and limits | Implemented, live Langfuse delivery unverified |
| 8 | Workspace and dashboards | Implemented |
| 9 | Landing page and explorer | Implemented |
| 10 | Demo, deployment guide and documentation | [Live](https://strata-api-beta.vercel.app/app/chat), without a language model |
| 11 | Voice | Live and measured with synthetic voices, human recordings and a language model pending |
