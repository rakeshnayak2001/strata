# Strata interview notes

### 1. What can a user verify?

Ask a question, hover over a citation, then open the request trace. The source shows what the model used. The waterfall shows which retrieval and generation steps ran and what they cost.

### 2. Why use a graph?

The router can skip retrieval for greetings. The planner splits comparisons into independent queries. Explicit edges let tests check exactly when a draft is retried, accepted or discarded.

### 3. What does hybrid retrieval buy?

Dense retrieval handles paraphrases. Text search preserves rare identifiers. Compare vector, keyword, fusion and reranked runs on the same corpus before deciding whether the extra stage earns its latency.

### 4. Is the keyword path really BM25?

The mode is called `bm25` for compatibility. PostgreSQL uses `ts_rank_cd` with proximity and length normalization. It lacks BM25’s inverse document frequency term. A true BM25 extension would be a separate experiment.

### 5. Why reciprocal rank fusion?

The two rankers output scores on unrelated scales. RRF adds reciprocal ranks with a smoothing constant. Equal weighting can dilute a strong ranker, so compare against each constituent.

### 6. How are chunks chosen?

Recursive splitting keeps article headings with their paragraphs. Fixed windows are a predictable baseline. Sentence-level embedding changes are useful for unstructured prose but cost more at ingestion. The contextual heading prefix helps retrieval while citations retain the passage itself.

### 7. Why a cross-encoder?

Scoring the query and passage jointly exposes interactions that independent embeddings miss. Restrict this expense to a candidate shortlist. MiniLM is the compact local default. Use the vector-plus-rerank mode to isolate the contribution of keyword search.

### 8. How do you handle hallucinations?

The critic checks claims against cited passages. An unsupported draft can trigger one more search. If verification fails, the agent abstains. A model judge can still err, so preserve citations and review failed cases manually.

### 9. How do you evaluate retrieval across different chunkers?

Use article names as stable labels. Match headings or overlapping word shingles, then measure first relevant rank, top-k coverage and precision at relevant ranks. A hit on one article can hide a missing second article, which recall exposes.

### 10. Can abstaining game the judge?

Faithfulness measures supported claims in answered questions. Track false abstentions, correct abstentions and correctness alongside it. A required metric missing from an entire run fails the CI gate.

### 11. What makes a cache hit risky?

Two legal questions can differ in one article number. Require a matching policy, collection, identifiers and sufficiently high cosine similarity. Skip follow-ups. Replaying exact repeats shows the warm-cache ceiling, while near-miss pairs probe false reuse.

### 12. Where does latency go?

Inspect node and provider spans. Parallel vector and text searches overlap, so adding every duration overstates wall time. Compare p50 with p95. Query cost comes from the request ledger, and the independent judge has its own accounting.

### 13. Why Postgres and pgvector?

Transactions keep documents, jobs and vectors consistent. HNSW provides approximate vector search and GIN indexes text. Consider Qdrant or Pinecone when measured memory pressure, filtering losses or independent scaling justify the added service.

### 14. How do you protect tenants and MCP tools?

Validate the bearer credential, scope queries by principal, and enforce public read-only access in both transports. Store API key hashes. Use RLS for direct Supabase access. URL ingestion still warrants network egress restrictions against DNS rebinding.

### 15. What would you change at scale?

Move rate limits into an atomic shared store, separate ingestion workers, bound trace retention and fit projections in background jobs. Add multilingual and adversarial cases, independent human labels and a judge from a second model family.
