# Design decisions

These notes explain the architecture, the alternatives considered and the limits of the current deployment.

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

Requests carry a Supabase JWT, verified against the project's JWKS (asymmetric keys) or the legacy HS256 secret. With no token, a caller is anonymous. Production browser sessions have separate trace identities. In development guests share the demo owner identity, so they can read public collections, and outside production they can also write, so local development needs no Supabase project. Someone else's collection returns 404, not 403, so ids can't be probed.

## Phase 3: retrieval

### Why hybrid search

Dense vectors and keyword search fail in opposite ways:

- **Embeddings** match meaning: "can the police detain me without a reason?" finds Article 22 even though it shares almost no words with it. But they blur exact tokens. "Article 21" and "Article 12" embed almost identically, and acronyms ("CRR", "LCR"), circular numbers and names are often poorly represented.
- **Keyword search** nails exact tokens but misses paraphrase and synonyms.

Legal and regulatory text is full of both kinds of question, so Strata runs both searches and fuses them. Each search is a mode of its own (`vector`, `bm25`, `hybrid`, `hybrid_rerank`), so phase 6's benchmark measures what each layer adds instead of asserting it.

### Why Reciprocal Rank Fusion

Cosine similarity (0–1) and `ts_rank_cd` (unbounded, corpus-dependent) aren't on the same scale, so a weighted sum of raw scores needs per-corpus normalisation and tuning that silently breaks when the corpus changes. RRF uses only ranks: `score(d) = Σ 1 / (k + rank_i(d))`. It needs no tuning, it's robust, and a document that both searches rank highly beats one that only one of them loves. `k = 60` (from the original paper) flattens the advantage of the very top ranks; a small `k` makes fusion behave like "take each list's #1" (there's a test showing the difference).

### Keyword search in Postgres, and its limits

Strata's keyword side uses Postgres full-text search (`ts_rank_cd` with length normalisation) on a generated `tsvector`. Two details matter:

- **OR, not AND.** `plainto_tsquery` ANDs every word, so a natural-language question rarely matches anything. The query is rewritten as an OR of its terms (stop words drop out), and ranking does the rest. The rewrite also strips tsquery operators, so user input can't inject query syntax.
- **It isn't true BM25.** `ts_rank_cd` scores term frequency and proximity but has no inverse document frequency, so a rare term isn't weighted above a common one. That's acceptable here because the reranker reorders the candidates anyway. If it weren't, ParadeDB's `pg_search` extension adds real BM25 to Postgres without adding a service.

### Filters inside the searches, not after

Document, tag and date filters are `WHERE` clauses in both first-stage queries. Filtering after fusion would return fewer than `top_k` results for a selective filter. HNSW is approximate and filters during the graph walk, so a very selective filter can also starve it of candidates. Strata raises `hnsw.ef_search` to twice the requested depth, and on pgvector ≥ 0.8 enables `hnsw.iterative_scan`, which keeps walking the graph until enough rows pass the filter.

### Reranking

Vector retrieval precomputes passage embeddings. The reranker reads a query and a passage together, so it runs only on a shortlist. MiniLM is the compact local default. BGE, Cohere and Jina are alternatives. A provider failure preserves the fused ranking and adds a degradation flag. The benchmark rejects degraded rankings to avoid attributing the baseline to a failed reranker.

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

Abstaining is a feature: for legal and regulatory questions, a confident wrong answer costs far more than an honest "not in these documents". The loop is capped at one refinement because each round adds two LLM calls of latency, and in practice a second refinement rarely finds what the first missed. The eval runner judges the final answer with a separate prompt.

*Trade-off:* the critic roughly doubles LLM cost per answer. Its own judgement can be wrong too, so the threshold is configurable and the eval harness uses a separate judge prompt.

### Streaming before the verdict

The generator streams tokens to the UI immediately, and the critic runs afterwards. That makes the draft visible within a second instead of after the whole pipeline. If the critic rejects the draft, the stream sends `draft_discarded` and the UI replaces it, either with the regenerated answer or with the abstention. Each answer is badged with its groundedness score, so users can see how much to trust it.

### Memory: a rolling summary

Conversation memory is a short LLM-written summary per conversation (`conversations` table), not the full transcript. The router's prompt stays small and its cost flat however long the chat runs. The summary is updated *after* the final answer is sent, so the user never waits for it. A conversation id belonging to another user or collection starts a new conversation.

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

## Phase 6 · Evaluation

The editable Constitution set uses article labels because chunk IDs change with
each ingestion. Heading matches work for recursive chunks. For fixed windows
we also compare text shingles against the source article. Multi-source recall
exposes partial answers that hit rate alone would accept.

Retrieval configurations isolate ranking. The agent configuration judges the
actual context and final answer with independent prompts. Abstentions are
scored separately so an empty answer cannot pass as faithful. The gate fails
if a required metric is absent. Query cost excludes judge calls, which
have their own ledger delta. The CLI refuses hash embeddings and fake generation.
Cache calibration compares paraphrases with near misses. Measuring saved
latency also requires replay through the serving cache in phase 7.

## Phase 7 · Reuse, isolation and observability

A hit needs cosine similarity of at least 0.95, a matching principal, collection and
generation policy, and matching identifiers and capitalized terms by default.
This favours precision. A changed article number can invert an answer even
when the sentences are nearly identical. Follow-ups, degraded retrieval and
abstentions bypass storage. Document changes invalidate entries transactionally.
A replay uses the eval owner and runs the same questions with caching disabled,
then cold, then warm. Exact repeats measure the best case for reuse.

Postgres keeps the request, node and model spans together. Retrieval stage
offsets are reconstructed from durations because keyword and vector queries
overlap. Optional [Langfuse OTLP export](https://langfuse.com/integrations/native/opentelemetry)
batches numeric attributes and timing. Questions and passage text stay local.
Production guests have distinct trace histories via an opaque browser session.
Treat that random session value as a bearer credential.

REST and HTTP MCP share process-local token buckets per credential, signed-in
user or guest IP. Continuous refill avoids a burst at the minute boundary.
Deploy a single worker or use shared atomic buckets before horizontal scaling.
Only trust forwarded addresses behind a proxy that overwrites the header.

## Phase 8 · Browser state and streaming

The nested App Router layout keeps the selected collection across pages.
A fresh TanStack Query client per identity prevents an old account's cached
collections or keys from appearing on the next sign-in. The guest session
is random and scoped to the tab. Access tokens come from Supabase.

Fetch streams support POST and bearer headers for chat. The UI treats tokens
as a draft until the final agent event arrives, removes rejected drafts and
aborts the reader on collection changes. The selected turn controls both
the node timeline and numbered source panel. The Connect page keeps a new
key in component memory and clears the displayed value on revocation.

The Playwright test creates a uniquely named collection and key, exercises
upload, chat, traces and both setup views, then removes its own test data.
Run it against a disposable local API with offline providers.

## Phase 9 · Visualizing retrieval

The first version of the interface was near-black with an amber accent, an
italic serif and four scroll effects. It could have belonged to any AI product,
and the effects explained nothing about this one. The replacement draws the
collection as a stratigraphic column: one layer per document, as thick as its
passages. The same colour and hatch identify a document in the column, the
citations, the sources, the 3D view and the document list, so an answer can be
matched to its source by eye. The landing page is the Constitution drawn that
way from its real passage counts, and its example answers are recorded from the
live demo. The effects and three animation libraries are gone. The system is
described in [apps/web/DESIGN.md](../apps/web/DESIGN.md).

In the sources, the words an answer repeats are marked in the passage. The
interface finds them itself by matching text, so a mark can't appear on words
that aren't there. A paraphrased answer gets no mark.

PCA lets the API reuse the same mean, axes and scale for new queries. A
query can therefore appear immediately without refitting. The retrieval
links come from full-dimensional search. Apparent proximity in three
dimensions can mislead, so the explorer also reports retained variance.
The fit runs off the event loop. Its cache holds at most 16 collections,
each sampled by stable UUID order up to 5,000 points. A count or newest
chunk change invalidates the fit. Missing axes are zero for tiny collections.

Reduced motion and browsers without WebGL get a
keyboard-accessible two-axis projection with the same retrieval links.


## Phase 10 · Operating the demo

A public corpus is immutable through REST and MCP, even when a development
caller shares the seeder’s account. Production guests can inspect the public
documents and ask questions but cannot mint credentials, upload or delete.
The API advertises write access so the browser can hide unavailable actions.
Authorization is enforced again on the server. A private collection with the
same slug cannot be promoted by a seed command. Anonymous MCP requests in
production receive independent guest identities. A key provides continuity
for multi-turn MCP clients.

Corpus loading reuses ingestion jobs. A seeding worker claims only its own job
IDs and waits for running or delayed retries. A source digest catches changed
files. A missing document or failed job stops the run so partial ingestion
cannot silently lower the evaluation score.

### When to split up Postgres

Postgres currently lets a single transaction publish chunks and invalidate old
cache entries. A separate vector service would require coordinating updates,
retries and deletion across two stores. Track filtered recall, index memory,
write amplification and tail latency under concurrent ingestion. If the vector
workload disrupts ordinary queries even with tuning and partitioning, test
Qdrant for independent scaling and filtering or Pinecone for managed operations.
Keep Postgres as the owner of permissions and document versions.

### Concurrent updates

Migration 0005 adds a content revision to each collection. A change increments
the revision and clears the cache in one transaction. A late generator takes
a shared row lock and checks its original revision before inserting. An old
answer cannot refill a newly cleared cache. The lock lasts only for the write,
so ingestion can proceed while a model is generating.

### Explicit section references

A full-corpus MCP test exposed a gap that small upload fixtures hid. The body
of Article 21 describes personal liberty without repeating its number. Other
articles mention the word “article” many times. Searching body text alone
could therefore put an unrelated provision first.

Migration 0006 derives a numbered reference from the final heading and indexes
it with the collection ID. Keyword search includes exact heading matches even
when the body contains none of the search terms. Hybrid search preserves them
as a priority tier after fusion and reranking. The original scores remain
available within each tier. The vector-only baseline is unchanged. Direct
references can be ambiguous across documents, so use a document filter when
several documents share the same numbering scheme. The offline extractor
abstains on a missing numbered heading instead of citing a stray mention.

### Latency and cost

On a cache miss, reuse the question vector when the router leaves the query
unchanged. Rewrites and subqueries need their own embeddings. A cache hit
skips generation and critique. The post-answer conversation summary still
uses the LLM. The user-facing ledger ends at the answer, so compare it with
provider billing before projecting operating costs. The stats endpoint reports
the difference between cached and uncached medians. Traffic composition can
bias that comparison. Use paired replay for a controlled experiment.

### Next engineering work

- Pin URL fetches to validated addresses and enforce outbound network policy.
- Move quotas to a shared atomic store when adding API workers. Add trace
  retention limits and an authenticated per-tenant evaluation catalog.
- Evaluate a true BM25 extension and multilingual questions with independent
  human labels. Keep the baseline and experimental configurations reproducible.

## Phase 11: voice

### Voice is a way in and out, not a second agent

```
microphone → speech-to-text → AgentService.stream() → spoken version → text-to-speech → speaker
```

A spoken question becomes text and goes to the same `AgentService` as a typed one. Router, retrieval, reranking, critic, cache, memory and trace are the same code, so voice inherits every fix and every eval, and there is no second path that could answer differently. What `strata/voice/` adds is at the edges: hearing the question, and deciding what may be said aloud.

*The alternative* is a speech-to-speech model that takes audio and answers in audio. It is faster and sounds more natural, but the answer exists only as sound the model is already saying. There is no draft for the critic to reject. For questions about law, being checkable is worth more than being quick.

### Grounded before spoken

On screen, tokens stream before the verdict, and a rejected draft is replaced in front of the reader. Sound can't be taken back, so voice waits for the critic. It is also stricter than the screen. An answer counts as grounded when 80% of its claims are supported, and the badge says so. A listener sees no badge. So the rule is per sentence: **a sentence is spoken only if that exact sentence passed the check** (`strata/voice/spoken.py`).

- *Every claim passed and the answer is short.* Its own sentences are read, without the markers. No extra model call.
- *Otherwise* the model writes two or three sentences, and each is checked again against the passages it cites. A rewrite can drop an exception or turn "may" into "must", which is why passing once isn't enough. Failing sentences are dropped, and a missing verdict counts as a failure.
- Before that check, plain code requires every number and article reference in the sentence to appear in the cited passages.
- *Nothing passed, or the agent abstained:* fixed wording says so. Small talk is never checked against anything, so it isn't read out either.

"According to Article 21" is added in code from the citation, not by the model, so a sentence can't be credited to the wrong article.

### One WebSocket

`/ask` stays on SSE. Voice needs both directions at once: audio goes up while transcripts come down, and an interruption must arrive in the middle of an answer. Agent events have the same names and shape on both, so the interface reduces them with the same code.

Audio is raw 16-bit PCM both ways. Any chunk boundary is valid, so nothing waits for a container to finish. At 32 kB/s it is about ten times the size of Opus, which is acceptable for a question of a few seconds. Opus would be the first change for poor mobile networks.

Browsers can't set headers on a WebSocket, so credentials travel in the first message. A URL would put them in access logs. CORS doesn't cover WebSockets either, so the route checks `Origin` itself.

One clause of a statute can take a minute to read. When a sentence is longer than 70 words, only its opening is spoken, up to a colon or semicolon, and the listener is told that there is more on the screen, since what follows may be an exception. The opening counts as a new sentence, so it has to pass the check itself.

### Interruptions

"Stop" has to reach four places, and the order matters:

1. **The speaker, locally.** The server sends audio faster than it plays, so seconds of it may be queued in the browser. The player stops its scheduled sources at once, before any network traffic.
2. **The server.** A new `listen` implies an interrupt. Each turn is one asyncio task, and cancelling it unwinds whatever is running: retrieval, generation, a TTS request.
3. **Audio already on its way.** The server waits until the old task has stopped before it sends anything else, and the browser drops audio that belongs to any turn but the current one.
4. **Memory.** If the question was cut off before its answer, it is still written to the conversation as interrupted, so "and for High Court judges?" has something to refer to.

The user can press the button or just start talking. For the second, the browser keeps the microphone open during the answer and watches the level: well above the noise floor for a quarter of a second counts as talking. Echo cancellation keeps the answer from interrupting itself, and the threshold is higher while audio plays. Half a second of audio is kept from before the trigger, so the first syllable isn't lost. A loud room can still set it off, so it has a switch.

This exposed an older bug. The conversation summary was written after the answer had been sent, by the request itself. A client that left on the answer lost the turn, and one that followed up at once raced it. The summary now runs in its own task, and the next turn waits for the pending one.

### Where the delay comes from

The clock starts when the user stops talking. Traces show each part as a span in the same waterfall as the agent.

| Span | What happens | How it is kept short |
| --- | --- | --- |
| `voice:stt` | Finish the transcript | Streaming providers have done most of it by then. Local Whisper decodes repeatedly while you talk, and reuses the last pass if it covered everything |
| agent nodes | Route, retrieve, rerank, generate, check | The same as typing. This is most of the wait |
| `voice:spoken_version` | Decide what may be said | Free for short, fully supported answers. Otherwise two small model calls |
| `voice:first_audio` | Synthesise the first sentence | One sentence at a time, so playback starts before the second exists |

Over 50 spoken questions without a language model, the first audio came after a median of 2.4 s on 2 vCPUs and 4.4 s on the live demo's single vCPU. The transcript took 0.5 s and 1.0 s of that. Nearly all the rest is the cross-encoder scoring passages on a CPU. A language model adds its own time on top.

The wait is filled with what is really happening ("Searching the documents", "Checking sources"), taken from the agent's own events. A filler such as "Great question" would hide the delay and say nothing true.

Speaking each sentence as it is generated would save the critic's time, and it's the obvious optimisation. It would also mean speaking before checking, so it's the one this design rules out.

### Speech providers

`SpeechToText` and `TextToSpeech` are two small interfaces, both async iterators, so streaming and one-shot providers look alike. Reviewed in December 2026:

| Provider | Listening | Speaking | Streams | List price |
| --- | --- | --- | --- | --- |
| `local` | faster-whisper `base.en` | Piper | Interim text by re-decoding; audio by sentence | Free, on your CPU |
| `deepgram` | `nova-3` | `aura-2` | Both ways | $0.0077 per minute (promotional $0.0048), $0.030 per 1,000 characters |
| `gateway` | `openai/gpt-transcribe` | `openai/tts-1` | No: one request per recording and per sentence | $0.0045 per minute, $0.015 per 1,000 characters |
| `fake` | Canned | A tone | Yes | For tests |

`local` is tested with real models. `deepgram` is tested against a stand-in that speaks its protocol, not against the live service. Piper is GPL-3.0 and is an optional dependency for that reason.

The browser's built-in speech recognition is free too, but Chrome sends the audio to Google, Firefox doesn't have it, and its quality can't be measured from here.

Three things were measured on the 50-clip set before settling on the local setup:

- **Speaking by clause.** Piper returns a whole sentence at once, and legal sentences are long. Splitting them at clauses brought the first audio of a sentence from about 0.8 s to 0.14 s.
- **No decoding retries.** Whisper repeats a doubtful decode at higher temperatures, which caused pauses of 4 to 13 seconds. One pass is enough, since low confidence already asks the user to repeat.
- **No vocabulary hint.** Giving Whisper the article titles was meant to help with legal terms. Word error rate got worse, 5.7% against 5.1%, so it isn't used.

`small.en` hears better, 3.5% word error rate against 5.1% and 6.8% against 10.4% with noise, but takes about three times as long to decode. Set `STT_MODEL=small.en` where the CPU can afford it.

### Privacy and abuse

Audio lives in memory for one turn and is never written anywhere. The transcript is stored like a typed question. The interface says whether audio stays on the server or goes to a provider. Recordings stop at 30 seconds, a spoken turn spends from both the `ask` and `voice` budgets, idle sockets are closed, and silence is recognised from its level before it reaches the agent.

### Mishearing

Speech-to-text fails where legal questions are least forgiving: numbers and names. The transcript is shown before the answer and can be corrected and asked again. Low confidence stops and asks instead of answering the wrong question. "Article 21-A" and "Article 243 ZH" are joined back to the form the headings use, because retrieval matches those exactly.

### A public demo without a key

A demo that depends on someone's API credit stops working when the credit does. The public one runs entirely on small open models inside a serverless function with 2 GB of memory. PyTorch alone put the API above that, so the embedder and the reranker also exist as 8-bit ONNX models run by ONNX Runtime, which Whisper's voice detection and Piper already need.

| Models | Vector MRR | Hybrid + rerank MRR | hit@1 | Memory of the API |
| --- | --- | --- | --- | --- |
| PyTorch (`local`) | 0.919 | 0.957 | 93.6% | 2.3 GB with speech |
| ONNX int8 (`onnx`) | 0.911 | 0.957 | 93.6% | 1.4 GB peak with speech |

Quantising costs a little in vector search, and the reranker makes up for it on this golden set ([report](../evals/reports/benchmark-onnx.md)). The vectors differ, so the model has its own name and a collection indexed with one can't be searched with the other.

What the demo lacks is a language model. Its answers are sentences quoted from the retrieved passages, and the interface says so instead of letting them pass for written answers. Follow-ups are resolved by a rule that covers "what about X?" and nothing cleverer. On the 50 golden questions this mode cites the expected article, or rightly declines, 42 times.

The web app is exported to plain files and served from the API's address, so there is one deployment and no cross-origin setup. One trap: Vercel's CDN answers any path without an HTTP route with the 404 page if there is one, and that includes a WebSocket handshake. Voice worked in every test and failed on the live site until the fallback page was removed.
