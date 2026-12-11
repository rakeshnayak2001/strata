# Interview notes

Fifteen questions an interviewer is likely to ask about Strata, with short answers. Numbers come from [`evals/reports/benchmark.md`](../evals/reports/benchmark.md) (51-question golden set, CPU only). The long-form reasoning is in [`DESIGN_DECISIONS.md`](DESIGN_DECISIONS.md).

### 1. What is Strata, in one breath?

An agentic RAG engine: it ingests documents, retrieves with hybrid search plus a cross-encoder reranker, has a LangGraph agent plan, answer with citations and check every claim with a critic, and exposes the whole thing as an MCP server so Claude Desktop or Cursor can use it as a tool. Every answer is traced, and every retrieval configuration is scored on a golden set in CI.

### 2. Walk me through a request.

`POST /collections/{id}/ask` streams SSE. The semantic cache is checked first (first turns only). Then the LangGraph agent runs: the **router** classifies the turn and rewrites follow-ups into standalone questions; complex questions go to the **planner**, which splits them into sub-queries; the **retriever** runs vector and keyword search concurrently, fuses them with RRF and reranks; **select** round-robins across sub-queries so a comparison gets both sides; the **generator** streams an answer citing `[n]`; the **critic** checks each claim. Grounded answers are finalized, ungrounded ones get one refinement round or an abstention. The query, a trace and the conversation summary are stored after the answer is sent.

### 3. Why hybrid search, if vector-only scored so well?

Honest answer from my own benchmark. With recursive chunking, vector-only reached MRR 0.921, and naive RRF hybrid *dropped* to 0.721: Postgres full-text search (no IDF, an OR query) is weak on paraphrased questions, and RRF gives a weak ranker an equal vote. With the reranker, vector + rerank (0.938) ties hybrid + rerank (0.938), and is faster (1.3 s vs 2.4 s p50), so on this golden set BM25 adds latency and no accuracy. I kept hybrid as the default because the set is deliberately paraphrase-heavy, and real users also type exact tokens (article numbers, circular numbers, acronyms) that embeddings blur. The next step is a golden set with more of those queries, and then letting the numbers pick the default. The point is that the benchmark tells me exactly what each stage costs and buys.

### 4. Why Reciprocal Rank Fusion?

Cosine similarities and `ts_rank_cd` scores aren't on the same scale, so a weighted sum needs per-corpus normalisation and tuning. RRF uses ranks only (`1 / (k + rank)`), needs no tuning, and rewards documents both lists like. Its weakness showed up in my numbers: it treats both lists as equally reliable. Weighted RRF or a learned fusion would fix that, at the cost of tuning.

### 5. How did you pick the reranker?

By measuring. `bge-reranker-base` (278M params) reached MRR 0.948 but took 15.6 s per query (p50) on 2 vCPUs. `ms-marco-MiniLM-L-6-v2` (22M) reached 0.938 at 2.1 s. On a free CPU host, 7x faster for 1% MRR is the right trade, so MiniLM is the default and bge is one environment variable away. On a GPU, I'd flip it.

### 6. Which chunking strategy won, and why?

Recursive (split on headings, then paragraphs and sentences): MRR 0.938 with hybrid + rerank, against 0.838 for fixed 400-token windows and 0.805 for semantic chunking. Legal text is well structured, and a heading is a better boundary than a token count or an embedding-similarity dip. Each chunk is also embedded with its heading path ("Part III > Article 21"), which helps "what does Article 21 say?" questions. Semantic chunking costs one embedding per sentence at ingest and is meant for unstructured prose.

### 7. How do you know answers aren't hallucinated?

Two layers. At runtime, the critic splits the answer into claims and checks each against the passages it cites; below 80% supported, the agent refines its query once or abstains ("I don't know based on these documents"), and uncited answers never count as grounded. Offline, the eval harness grades faithfulness with a *separate* judge prompt (so the agent isn't graded by the rubric that filtered it), plus correctness against reference answers and correct abstention on questions the corpus can't answer.

### 8. Why build your own eval metrics instead of using RAGAS?

So every number in the README traces to about 100 lines I can explain: hit@k, recall@k, MRR, context precision (average precision, the RAGAS idea), and LLM-judged faithfulness, relevance and correctness. The tricky part wasn't the formulas, it was deciding when a chunk "is" Article 21 across three chunking strategies: heading match first, then a word 8-gram overlap fallback for fixed windows that start mid-article.

### 9. What does the CI eval gate do?

It ingests the demo corpus with the free local embedder and fails the build if hybrid retrieval drops below hit@5 0.82 and MRR 0.66, a few points under the committed benchmark: tight enough to catch a broken chunker or tokenizer, loose enough not to flap. With a Gemini key as a repository secret, it also grades real answers on a stratified 20-question subset.

### 10. How does the semantic cache avoid wrong answers?

The danger is near-misses: "retirement age of Supreme Court judges" vs "... High Court judges". I labelled 20 paraphrase pairs and 20 near-miss pairs and measured: with this embedder, near-misses reach a similarity of 0.941, while genuine paraphrases go as low as 0.700. No threshold separates them; the only safe one (0.95) caught no paraphrases at all. So a hit also needs the same key terms (numbers, ids like "21A", proper nouns like "Supreme" or "Governor"), which rejects most near-misses outright. With that guard, 0.88 serves 30.0% of paraphrases with zero false hits. Only first turns and grounded answers are cached, and a collection's cache is cleared when its documents change.

### 11. Why expose it over MCP?

It turns the product from an app you visit into a tool any agent can use: `search_knowledge` for models that want raw passages, `ask` for a checked answer with sources. One implementation serves REST, MCP and the evals, so quality is identical everywhere. Streamable HTTP is stateless (horizontally scalable); auth is a revocable bearer key today, OAuth 2.1 next.

### 12. Why Postgres for everything (vectors, queue, cache, traces)?

At this scale, one service to run and pay for: pgvector HNSW for vectors, a generated `tsvector` for keyword search, `FOR UPDATE SKIP LOCKED` for the job queue, `LISTEN/NOTIFY` for live progress, JSONB for traces. It also keeps job state and chunks in one transaction, so a document can't be "indexed" with half its chunks. I'd move to a dedicated vector DB (Qdrant, Pinecone) at tens of millions of vectors or when I need features like quantisation and multi-tenant sharding, and to Redis for rate limits and events with several API instances.

### 13. What did you do about security?

SSRF checks on URL ingestion (public IPs only, redirects re-checked, size and type limits), tenant scoping in every query plus Supabase row-level security as defence in depth, 404 instead of 403 for other people's collections, hashed API keys shown once, per-caller rate limits on LLM-backed endpoints, and `X-Forwarded-For` trusted only behind a known proxy. The known gap is DNS rebinding between the check and the fetch; the fix is pinning the resolved IP.

### 14. What would you change for production scale?

Redis for rate limits and job fan-out across instances; a hosted reranker or GPU; OpenTelemetry export of the traces I already store; OAuth for MCP; a larger golden set with adversarial and multilingual questions (Odia, Hindi) and a judge from a different model family; contextual retrieval (an LLM-written summary per chunk at ingest).

### 15. What was hardest?

Making the numbers honest. The first benchmark showed that my "obviously better" hybrid search was worse than vector-only without reranking, and that my first reranker was too slow for the host I'd deploy on. Both findings changed the defaults and the story I tell about the system, which is the point of having evals.
