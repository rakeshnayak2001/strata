# Design decisions

This file records why Strata is built the way it is, phase by phase: the choices, the alternatives, and the trade-offs. The measured numbers behind several decisions are in [`evals/reports/benchmark.md`](../evals/reports/benchmark.md). [`INTERVIEW_NOTES.md`](INTERVIEW_NOTES.md) condenses it into questions and answers.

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

## Phase 2: ingestion

### Parsers produce structure, not just text

Every parser emits a flat list of `Block`s: headings with a level, and paragraphs with a page number. The chunkers only ever see blocks, so a new format never touches chunking. Parsers work hard to recover headings, because headings power two things:

1. The recursive chunker never lets a chunk cross a heading.
2. Each chunk is embedded as `Title > Part III > Article 21\n\n<text>`, a "contextual header". A chunk saying "No person shall be deprived of his life…" is much easier to retrieve for "what does Article 21 say?" once its embedding carries the heading. The stored `content` stays the raw text, so BM25 and citations show exactly what the document says.

How each parser finds headings: PDF uses font sizes (the most common size is body text; noticeably larger short lines are headings, with levels ranked by size). DOCX uses paragraph styles. Markdown uses `#`. Web pages go through trafilatura, which strips navigation and boilerplate and emits Markdown, which then goes through the Markdown parser.

### Chunking trade-offs

| Strategy | How it splits | Good at | Weak at |
| --- | --- | --- | --- |
| `fixed` (400 tok, 60 overlap) | Sliding window over words | Predictable sizes; a baseline | Cuts mid-sentence; mixes sections; overlap duplicates tokens |
| `recursive` (default) | Heading → paragraph → sentence → word, packing up to the size | Chunks are coherent units (an Article, a clause); no wasted overlap | Uneven sizes; very short sections make small chunks |
| `semantic` | Breaks where neighbouring-sentence similarity drops below the 90th-percentile distance | Unstructured prose (transcripts, essays) | One embedding per sentence at ingest (≈ 20–50× the embedding calls); results depend on the embedder |

Recursive is the default because the target corpora (legislation, circulars, docs) are well structured, and a heading is a better boundary than any learned similarity signal. Phase 6's benchmark measures retrieval quality for each strategy rather than assuming it.

Token counts use a provider-neutral approximation (word pieces of up to 6 characters, plus punctuation, within ~10% of BPE on English). Chunk sizes only need to be consistent, and a vendor tokenizer would tie ingestion to that vendor.

### Idempotent ingestion

The content hash is SHA-256 of the *normalised extracted text* (NFKC, lowercased, whitespace collapsed), not the raw bytes. The same PDF re-exported, or a web page whose markup changed but whose text didn't, is recognised as a duplicate. A unique constraint on `(collection_id, content_hash)` enforces it in the database. The job ends in stage `duplicate`, pointing at the existing document.

Re-running a job is also safe: the final step deletes the document's old chunks and inserts the new ones in one transaction. A retried or crashed job never leaves half a document searchable, or a document indexed twice.

### Jobs, retries and live progress

Uploads return `202 Accepted` immediately. The document row exists from that moment (status `queued`), so the UI can show it, and the bytes wait in `jobs.input_blob` until parsed, then get dropped.

- **Queue:** a Postgres table; workers claim jobs with `FOR UPDATE SKIP LOCKED` (see phase 1). Each stage refreshes `locked_at`, which acts as a heartbeat; a `running` job silent for 10 minutes is assumed dead and can be claimed again.
- **Retries:** only transient failures (provider 429/5xx, timeouts, network errors) are retried, with 10s/40s/160s backoff. A corrupt PDF fails immediately with a readable error, because retrying it would only burn time.
- **Live status:** every state change runs `pg_notify('strata_jobs', …)` *inside the same transaction*. Postgres delivers notifications only on commit, so listeners never see a stage that later rolls back. Each API process holds one `LISTEN` connection and fans events out to SSE clients. Since events travel through Postgres, a browser connected to instance A sees a worker on instance B.
- **SSE over WebSockets:** the stream is one-way, it's plain HTTP (works through every proxy and CDN), and `EventSource` reconnects on its own. The endpoint subscribes *before* reading the current state, so no event can fall into the gap, and sends a keep-alive comment every 15s so idle proxies don't drop the connection.

### URL ingestion is an SSRF risk, handled explicitly

`ingest_url` is reachable from the public demo and from MCP clients, so the server fetches URLs chosen by strangers. `strata/ingestion/fetch.py` therefore:

- allows only http(s) on standard ports and rejects URLs with embedded credentials;
- resolves the hostname and requires every address to be public (blocking `localhost`, `10.x`, `169.254.169.254` cloud metadata, IPv6 loopback, …);
- follows redirects by hand, re-checking each hop;
- caps the body at 10 MB and accepts only HTML, text and PDF.

The remaining gap is DNS rebinding between our lookup and the HTTP client's. The fix is to pin the checked IP for the connection; that's listed under "what I'd do next".

### Auth

Requests carry a Supabase JWT, verified against the project's JWKS (asymmetric keys) or the legacy HS256 secret. With no token, a caller is anonymous and acts as the demo user: they can read public collections, and outside production they can also write, so local development needs no Supabase project. Someone else's collection returns 404, not 403, so ids can't be probed.

## Phase 3: retrieval

### Why hybrid search

Dense vectors and keyword search fail in opposite ways:

- **Embeddings** match meaning: "can the police detain me without a reason?" finds Article 22 even though it shares almost no words with it. But they blur exact tokens. "Article 21" and "Article 12" embed almost identically, and acronyms ("CRR", "LCR"), circular numbers and names are often poorly represented.
- **Keyword search** nails exact tokens but misses paraphrase and synonyms.

Legal and regulatory text is full of both kinds of question, so Strata runs both searches and fuses them. Each search is a mode of its own (`vector`, `bm25`, `hybrid`, `hybrid_rerank`), so phase 6's benchmark measures what each layer adds instead of asserting it.

**What the benchmark showed.** Phase 6 measured this instead of assuming it (`evals/reports/benchmark.md`). On the golden set, which is mostly paraphrased questions by design, Postgres keyword search was weak (MRR 0.39 with recursive chunking), and plain RRF hybrid scored *below* vector-only (0.721 vs 0.921): RRF gave the weak ranker an equal vote. With a reranker on top, vector + rerank and hybrid + rerank tied (MRR 0.938), and the hybrid version was slower because the reranker scores more candidates. Hybrid stays the default because real users also type exact tokens (article and circular numbers, acronyms) that the golden set under-represents, but that's now a stated bet with a measured cost, and `vector_rerank` is one setting away. Next step: add exact-token questions to the golden set and let the numbers decide.

### Why Reciprocal Rank Fusion

Cosine similarity (0–1) and `ts_rank_cd` (unbounded, corpus-dependent) aren't on the same scale, so a weighted sum of raw scores needs per-corpus normalisation and tuning that silently breaks when the corpus changes. RRF uses only ranks: `score(d) = Σ 1 / (k + rank_i(d))`. It needs no tuning, it's robust, and a document that both searches rank highly beats one that only one of them loves. `k = 60` (from the original paper) flattens the advantage of the very top ranks; a small `k` makes fusion behave like "take each list's #1" (there's a test showing the difference).

### Keyword search in Postgres, and its limits

Strata's keyword side uses Postgres full-text search (`ts_rank_cd` with length normalisation) on a generated `tsvector`. Two details matter:

- **OR, not AND.** `plainto_tsquery` ANDs every word, so a natural-language question rarely matches anything. The query is rewritten as an OR of its terms (stop words drop out), and ranking does the rest. The rewrite also strips tsquery operators, so user input can't inject query syntax.
- **It isn't true BM25.** `ts_rank_cd` scores term frequency and proximity but has no inverse document frequency, so a rare term isn't weighted above a common one. That's acceptable here because the reranker reorders the candidates anyway. If it weren't, ParadeDB's `pg_search` extension adds real BM25 to Postgres without adding a service.

### Filters inside the searches, not after

Document, tag and date filters are `WHERE` clauses in both first-stage queries. Filtering after fusion would return fewer than `top_k` results for a selective filter. HNSW is approximate and filters during the graph walk, so a very selective filter can also starve it of candidates. Strata raises `hnsw.ef_search` to twice the requested depth, and on pgvector ≥ 0.8 enables `hnsw.iterative_scan`, which keeps walking the graph until enough rows pass the filter.

### Reranking

Both first-stage searches score the query and each chunk *independently* (a bi-encoder, so chunk vectors can be precomputed and indexed). A cross-encoder reads the query and a passage *together*, which is far more accurate and far too slow for a whole corpus, but affordable for 30 candidates. Which cross-encoder was decided by measurement in phase 6 (see "Choosing the reranker by measurement"). The reranker is an interface with local, Cohere, Jina and no-op implementations. If it fails, the request still succeeds with the fused order, and the result is marked `degraded: ["rerank"]` so traces and evals can see it happened. The model loads in the background at startup, because the first load takes about 20s.

### Near-duplicate removal

Overlapping fixed-size chunks, or the same paragraph in two near-identical circulars, can fill the context window with one fact. After ranking, any chunk whose word-bigram Jaccard similarity with a *better-ranked* chunk is ≥ 0.7 is dropped. A one-word edit to a short paragraph scores about 0.8; adjacent fixed-size chunks (sharing only the overlap) score far lower.

## Phase 4: the agent

### An explicit graph, not one big prompt

The agent is a LangGraph `StateGraph` (`strata/agent/graph.py`) with one node per responsibility: router → (planner) → retriever → select → generator → critic → finalize / refine / abstain. A single "answer with these documents" prompt is simpler, but you can't see, test or measure its steps. With a graph:

- **Every decision is data.** The router, planner and critic return Pydantic models (`RouteDecision`, `Plan`, `Critique`) through `LLMProvider.structured`, and edges branch on those fields, never on regex-parsing prose.
- **Each node is observable.** A decorator emits `node_start` / `node_end` with duration, tokens, cost and an output summary, which drives the UI's live timeline and (in phase 7) the stored traces.
- **Each path is testable.** The tests drive the graph with a stub retriever and a scripted LLM, and assert the exact node sequence for lookup, complex, small-talk, refine and abstain paths.

### Router and planner

The router does two jobs in one cheap call: it classifies the turn (`small_talk` / `lookup` / `complex`) and rewrites it as a standalone question using the conversation summary. "What about Article 14?" becomes "What does Article 14 say?", which is what retrieval needs. Small talk skips retrieval entirely. Only complex questions pay for a planner call, which splits them into 2–4 sub-queries that are retrieved concurrently.

The `select` node then **round-robins** over the per-query rankings: each sub-query's best chunk goes in before any sub-query gets its second. With a plain global top-k, "compare Article 14 and Article 21" can end up with five chunks about one article and none about the other.

### Citations

The generator sees passages numbered `[1]..[n]` and must cite every factual sentence. Citation numbers are mapped back to chunk ids in code, and out-of-range numbers are ignored. The answer carries a `Citation` list (chunk id, document, heading path, page, snippet), so the UI can highlight the exact source chunk when you hover over `[2]`.

### Why a critic loop

Retrieval-augmented models still hallucinate: they blend in prior knowledge, over-generalise a passage, or cite a passage that doesn't say what they claim. The critic is an LLM-as-judge that splits the answer into claims and checks each one against its cited passages. The graph then:

1. **accepts** the answer if at least `CRITIC_THRESHOLD` (0.8) of its claims are supported *and* it cites at least one passage (an uncited answer can't be traced, so it never counts as grounded);
2. otherwise, if the critic thinks the information exists but wasn't retrieved, **retrieves once more** with its `refined_query` and regenerates (adding context instead of replacing it);
3. otherwise **abstains**: "I don't know based on these documents."

Abstaining is a feature: for legal and regulatory questions, a confident wrong answer costs far more than an honest "not in these documents". The loop is capped at one refinement because each round adds two LLM calls of latency, and in practice a second refinement rarely finds what the first missed. Phase 6 measures faithfulness with and without the critic.

*Trade-off:* the critic roughly doubles LLM cost per answer. Its own judgement can be wrong too, so the threshold is configurable and the eval harness uses a separate judge prompt.

### Streaming before the verdict

The generator streams tokens to the UI immediately, and the critic runs afterwards. That makes the draft visible within a second instead of after the whole pipeline. If the critic rejects the draft, the stream sends `draft_discarded` and the UI replaces it, either with the regenerated answer or with the abstention. Each answer is badged with its groundedness score, so users can see how much to trust it.

### Memory: a rolling summary

Conversation memory is a short LLM-written summary per conversation (`conversations` table), not the full transcript. The router's prompt stays small and its cost flat however long the chat runs. The summary is updated *after* the final answer is sent, so the user never waits for it. A conversation id that belongs to another user or collection silently starts a new conversation, so memory can't leak.

### Provider streaming

`LLMProvider.stream()` was added across Gemini, OpenAI, Groq and Anthropic. Transient errors are retried only *before* the first token: after that, a retry would show the user duplicated text. For the same reason, the fallback provider takes over only if the primary fails before streaming anything.

### Offline mode

With `LLM_PROVIDER=fake`, a rule-based "offline brain" (`strata/agent/offline.py`) answers each prompt: greetings are small talk, "X and Y" questions are complex, answers are extracted sentences with citations, and the critic checks word overlap. The whole product, streaming timeline included, runs with no API key. It is never used for reported numbers.

## Phase 5: the MCP server

See [`docs/MCP.md`](MCP.md) for the tools, client configs and verification steps. The main decisions:

- **Why MCP at all.** A RAG system is usually an app you visit. Exposed over MCP, the same knowledge base becomes a tool that any agent (Claude Desktop, Cursor, a custom agent) can call, with grounded, cited answers and no glue code. That's the product angle: "your docs, as a tool any AI agent can use".
- **Two tools for two kinds of caller.** `search_knowledge` returns raw ranked passages for a capable model that wants to reason over sources itself. `ask` returns Strata's checked answer, for callers that want a grounded result and its sources. Both reuse the exact services behind the web app, so retrieval quality is identical everywhere.
- **Stateless Streamable HTTP.** No sessions in memory, so it scales horizontally behind any load balancer; credentials travel with every request.
- **API keys, not OAuth (yet).** MCP's spec supports OAuth 2.1 for remote servers, which is what you'd want for third-party clients acting on a user's behalf. For a personal knowledge base, a revocable bearer key is much simpler to set up in Claude Desktop and Cursor, and the middleware already accepts Supabase JWTs, so moving to OAuth means adding a token verifier, not changing the tools.
- **Errors the model can act on.** Expected failures (unknown collection, read-only collection, private URL, LLM outage) are raised as `ToolError`s with a readable message, such as "no collection 'x'; available: Rights, Demo", so the calling model can correct itself. Unexpected exceptions reach the client only as a generic error, so internals don't leak.

## Phase 6: evaluation

### A hand-checked golden set, written in human terms

`evals/datasets/constitution.json` has 51 questions about the demo corpus: 42 paraphrases (no article number in the question, so keyword search can't cheat), 3 that name the article, 3 that need two articles, and 3 that the corpus can't answer (the agent should abstain). Every expected source was checked against the text (a test enforces it).

Expected sources are written as a person would cite them ("Article 21"), not as chunk ids. Chunk ids change whenever chunking changes, and the benchmark compares three chunkers on the same questions. `SourceMatcher` decides whether a chunk counts as "Article 21" by heading path first, and falls back to text overlap (at least ten shared word 8-grams, or all of a short article's) for fixed-size chunks that start mid-way through the previous article. The fallback is what makes the fixed chunker's numbers fair instead of artificially low.

The brief suggested generating the set with an LLM. `python -m strata.evals generate` does that for new corpora, but generated questions tend to copy the passage's wording, which flatters keyword search. For the committed set, quality mattered more than volume.

### Metrics I wrote myself

`strata/evals/metrics.py` implements hit@1, hit@k, recall@k, MRR and context precision (average precision over the top k, the same idea as RAGAS) in about 100 lines. A library would have been faster to adopt, but every number in the README has to be explainable in an interview, down to the line that computed it. Aggregates ignore unanswerable questions (retrieval metrics are undefined without a right answer), and report a per-type breakdown, because an average can hide a failing category.

### Retrieval evals are free; generation evals need a judge

Retrieval configs (`vector`, `bm25`, `hybrid`, `hybrid_rerank`) only need the embedder and reranker, so with the local models they cost nothing and are deterministic. That makes them the CI gate.

The `agent` config runs the real `AgentService` (the same code path as the API and MCP) and an LLM judge grades faithfulness (are the answer's claims in the retrieved context?), answer relevance, and correctness against the reference. The judge's prompts are deliberately different from the agent's critic: grading the agent with the rubric that already filtered its answers would inflate faithfulness. The judge defaults to the same model family as the agent, which is lenient towards its own outputs, so `--judge-model` lets you grade with a different one. With the offline fake LLM, generation metrics are skipped rather than reported, because they would be meaningless.

### Choosing the reranker by measurement

The first reranker was `BAAI/bge-reranker-base` (278M parameters). On the golden set it is the most accurate configuration, but on a 2-vCPU container (the size of a free Hugging Face Space) it took about 15 seconds per query to score 30 candidates. A 22M-parameter `cross-encoder/ms-marco-MiniLM-L-6-v2` lost 0.01 MRR and ran about 7x faster (`evals/reports/reranker-*.md`). For a public demo on free CPUs, a 2-second answer beats a 15-second one that is 1% better, so MiniLM is the default and bge is one setting away (`RERANKER_MODEL`). On a GPU host, the decision flips.

### The CI gate

CI ingests the corpus with the local embedder and fails if `hybrid` retrieval drops below thresholds set a few points under the committed benchmark: tight enough to catch a broken tokenizer, chunker or query rewrite, loose enough not to flap. The slack is needed: HNSW is approximate and its graph depends on insertion order, so CI's freshly built index scored hybrid MRR 0.711 while the benchmark's older index scored 0.721 on identical code. The reranker is left out of the gate to keep CI fast; it's covered by the benchmark. With a `GEMINI_API_KEY` secret, CI also grades real answers on a stratified 20-question subset (round-robin across question types, so it always includes multi-part and unanswerable questions).

## Phase 7: cache, traces, rate limits

### Semantic cache, calibrated for precision

A semantic cache reuses an answer when a new question means the same thing as one already answered. The risk is a false hit: "What is the retirement age of Supreme Court judges?" and "... High Court judges?" have different answers. I labelled 40 pairs (`evals/datasets/cache_pairs.json`): 20 paraphrases that should hit, and 20 near-misses that differ in one detail (court, office, article number), and measured.

The finding: embedding similarity alone can't do this job. With `bge-base-en-v1.5`, near-misses reached a cosine similarity of 0.941, while genuine paraphrases went as low as 0.700. The only threshold with zero false hits was 0.95, which caught *no* paraphrases, only verbatim repeats. So a hit also needs the same **key terms**: numbers, ids ("21A") and capitalised words ("Supreme", "Governor", "Vice-President"). That guard alone rejects 17 of the 20 near-misses, and with it a threshold of 0.88 serves 30% of paraphrases with zero false hits (table in `evals/reports/benchmark.md`). It's deliberately conservative: a lower-case "what is the minimum age to become president" won't match "... President of India?", which costs a cache miss, never a wrong answer.

Other safety rules: only first turns are cached (a follow-up depends on the conversation), only grounded answers are stored (never abstentions or drafts), the key hashes everything that changes an answer (embedding model, chunking, retrieval mode, filters, LLM, prompt version), and a collection's entries are deleted whenever its documents change. The cache lives in Postgres with an HNSW index, so it needs no extra service.

### Traces as data, not logs

Every request stores one `traces` row: a flat list of spans (request → agent nodes → model calls and retrieval stages), each with a start offset, duration, tokens and cost, plus the ids of the chunks that went into the context. Flat spans with parent ids are trivial to store as JSONB and to draw as a waterfall, and the context chunk ids answer the first debugging question ("was the right passage even retrieved?"). The spans come from data the system already produced: the agent's `node_start`/`node_end` events, the usage ledger's model calls, and the retriever's stage timings. Tracing never fails a request; storage errors are logged.

Why not only Langfuse or OpenTelemetry? They're the right tools at scale, and the span shape maps onto OTel directly. But storing traces next to the queries keeps the demo self-contained, lets the UI join a trace to its answer, and costs nothing.

### Rate limits: token buckets in memory

Anonymous visitors can trigger LLM calls, so `ask`, `search` and ingestion are limited per caller (API key or user when signed in, IP otherwise). A token bucket allows short bursts and caps the sustained rate without the double-spend at fixed-window boundaries. Buckets live in process memory: correct for one instance, and the docstring says what to change (Redis) for several. `X-Forwarded-For` is only trusted when `TRUST_PROXY_HEADERS` is set, because otherwise any caller could pick their own IP.

### The explorer's projection: PCA, not UMAP

The 3D view projects chunk embeddings with PCA. UMAP draws nicer clusters, but PCA is a fixed linear map: a new query lands exactly where it would have in the original fit (UMAP's transform is approximate), it's deterministic, and it needs only numpy. The UI shows how much variance the three axes keep, and the lines from a query to its hits come from the real search, so the picture never pretends distances in 3D are the retrieval truth.

## Phases 8-9: the web app and its visual layer

### A client-rendered app over a separate API

The product pages are client components that talk to the FastAPI service directly. The API already streams over SSE, owns auth and rate limits, and also serves MCP clients, so a Next.js backend-for-frontend would only duplicate it. Streaming endpoints are read with `fetch` and a stream reader rather than `EventSource`, because `EventSource` can't send an `Authorization` header or a POST body.

### Effects that explain something

Each effect on the landing page illustrates a real part of the system: particles blown off a stack of pages (documents broken into chunks), the exploded pipeline (each stage named, in order), the blueprint lens (the architecture over the working product), the vector tunnel (the actual embeddings), jelly lists, and a letter portal into the app. Engineering rules:

- **No React renders per frame.** The particle hero moves 45,000 points in a vertex shader; the CPU only updates a few uniforms. The exploded view and blueprint lens write CSS custom properties; ScrollTrigger and pointer events never touch React state in the hot path.
- **Heavy code loads late.** three.js scenes are dynamically imported, client-only, after first paint.
- **Reduced motion is a real mode.** With `prefers-reduced-motion`, the hero is static, the pipeline is shown already exploded with all labels, the portal becomes a plain section, and Lenis smooth scrolling is off.

## What I'd do next

- **Contextual retrieval at ingest:** prepend an LLM-written one-line summary of each chunk's place in its document before embedding (beyond the heading path Strata already adds).
- **True BM25** via ParadeDB `pg_search`, which adds IDF weighting without a new service.
- **OAuth 2.1 for remote MCP**, so third-party clients can act on a user's behalf without pasting keys.
- **Pin the resolved IP** when fetching URLs, closing the DNS-rebinding gap in the SSRF checks.
- **Redis-backed rate limits** and job events once there's more than one API instance.
- **A larger, harder golden set** with adversarial and multilingual (Odia, Hindi) questions, and a judge from a different model family in CI.
