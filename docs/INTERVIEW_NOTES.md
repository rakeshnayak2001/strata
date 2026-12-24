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

## Voice

### 16. Why does voice reuse the agent instead of using a speech-to-speech model?

The product's claim is that answers are checked. A speech-to-speech model produces the answer as sound, so there is nothing to check before it is heard. Turning speech into text first means a spoken question gets the same retrieval, critic, cache, memory, trace and evals as a typed one, and a fix to one fixes both. The price is latency.

### 17. How do you make sure nothing unverified is spoken?

The rule is per sentence. An answer can be "grounded" at 80%, which is fine on screen beside a badge but not aloud. If every claim passed and the answer is short, its own sentences are read. Otherwise the model writes two or three, and each is checked against its cited passages again, after plain code has checked that every number appears there. Failures are dropped. If nothing is left, it says so.

### 18. How do interruptions work?

Silence the speaker in the browser first, since seconds of audio may be queued there. Then the server cancels the turn, which is one asyncio task, and waits for it to stop before sending anything else. Late audio carries an old turn's id and is dropped. The interrupted question stays in memory, so a follow-up still makes sense.

### 19. How does it know the user started talking?

By level: well above the noise floor for 250 ms. Echo cancellation removes the answer's own sound, and the threshold is higher while it plays. A small voice-activity model would cope better with loud rooms. Level alone is good enough for a decision that is cheap to get wrong, and what was said is still up to speech-to-text.

### 20. Where does the delay come from, and what would you do about it?

Mostly the agent. With a language model that is several calls in a row. Without one, on the live demo, it is reranking on a single CPU: 4.4 s to the first audio at the median, of which transcription is 1.0 s. Speech adds the end of transcription, the spoken version and the first sentence of synthesis, each a span in the trace. Next steps are a faster model for the router and critic, a streaming speech-to-text provider, and starting retrieval on the interim transcript, to be thrown away if the final one differs. Speaking before the critic has finished is the fastest option and the one I ruled out.

### 21. How did you evaluate it?

Word error rate and legal-term recall, clean and with noise. Then the number that matters more: retrieval on the transcripts against retrieval on the same questions typed, since a wrong word only costs something if it changes what is found. Latency is measured through the real WebSocket at the speed of speech. The test voices are synthetic, with an Indian English accent. They can't show how real people and rooms behave, so recordings of real speakers are the next thing to add.
