# Design decisions

This file records why Strata is built the way it is. Each phase adds to it; the full version (hybrid search, RRF, the critic loop, chunking trade-offs, cost/latency) is completed in phase 10.

## Phase 1: foundations

### One provider interface, with cross-cutting behaviour in the base class

`LLMProvider` and `EmbeddingProvider` (`apps/api/strata/providers/base.py`) expose a few public methods: `complete`, `structured`, `embed`. Those methods own everything that must behave the same for every vendor:

- **Retries** with exponential backoff and jitter, but only for *transient* errors (429, 5xx, timeouts). A 400 or 401 fails immediately, because retrying it only burns quota. Vendor exceptions are mapped onto one `ProviderError(transient=...)` in `providers/errors.py`, using the HTTP status code each SDK exposes, so this logic never imports four SDKs' exception trees.
- **Accounting:** every call records tokens, latency and cost into a `UsageLedger` bound to the current asyncio context (`providers/usage.py`). The agent, traces and evals all read from that ledger, so the numbers can't disagree.
- **Structured output validation:** each provider uses its native schema mode (Gemini `response_json_schema`, OpenAI `json_schema`, Anthropic `messages.parse`; Groq uses JSON mode with the schema in the prompt). The base class then validates the result with Pydantic regardless. If validation fails, it makes one "repair" call that shows the model its output and the error. One repair recovers most malformed outputs; more than one usually means the prompt is wrong.

Concrete providers implement only `_complete` / `_structured` / `_embed`: "turn this request into one SDK call". SDK-level retries are switched off, so retries happen in exactly one place.

**Fallback provider.** `FallbackLLM` wraps a primary and a secondary provider. On free tiers, quota exhaustion is the most likely failure, and a fallback turns that into slower or different answers instead of errors. It delegates at the public-method level, so cost is attributed to the model that actually answered.

**Fake providers.** `FakeLLM` (scriptable) and `HashEmbeddings` (feature hashing of words and bigrams) let the unit tests, CI and a key-less local run exercise the whole pipeline deterministically. Hash embeddings only capture word overlap, which is enough to test retrieval plumbing, and are never used for reported numbers.

### A fixed embedding width: 768

pgvector's HNSW index requires a fixed-dimension `vector(n)` column. Rather than one table per model, every supported embedder is configured to emit 768 dimensions:

- `gemini-embedding-001` with `output_dimensionality=768` (the model is trained with Matryoshka representation learning, so truncated vectors stay useful; we re-normalise them)
- `text-embedding-3-small` with `dimensions=768`
- `BAAI/bge-base-en-v1.5`, natively 768

Vectors from different models are not comparable even at the same width, so each collection records the `embedding_model` it was indexed with, and querying with another model is refused. *Trade-off:* 768 dimensions is slightly below some models' native quality ceiling, in exchange for one index, one schema, and the ability to switch providers per collection. If one model had to win on quality, you'd use its native width, and switching models would mean a migration.

Groq and Anthropic have no embedding API, so with either of them as the LLM, embeddings default to the local bge model. That stays free and works offline.

### Postgres as the job queue

Ingestion jobs live in a `jobs` table and workers claim them with `SELECT … FOR UPDATE SKIP LOCKED`. Progress is pushed to the browser over SSE.

- *Why not Celery/Redis:* one less service to run and pay for on free tiers. Job state lives next to the documents it describes, in the same transaction, so a job can't say "indexed" while its chunks failed to commit.
- *When to switch:* at sustained high throughput, or when you need scheduling, fan-out or cross-service queues, move to a real broker (Redis Streams, SQS, or a durable workflow engine).

### Tenancy: application scoping plus RLS

Every user-owned row has `user_id`, and the API filters on it in every query. In Supabase, migration `0002` also enables row-level security: owners see their rows, everyone can read public (demo) collections, and eval tables deny all non-service roles. The API connects with the service role (which bypasses RLS), so RLS protects against direct PostgREST/supabase-js access with the anon key. That's defence in depth, not the primary check.

The migration only runs its body if an `auth` schema exists. Plain Postgres (docker-compose, CI) has no Supabase auth, so the same migration history works in both places.

### Full-text column maintained by Postgres

`chunks.tsv` is a `GENERATED ALWAYS AS (to_tsvector('english', content)) STORED` column with a GIN index. The database keeps it in sync, so the BM25 side of hybrid search can't drift from the content the vector side sees.
