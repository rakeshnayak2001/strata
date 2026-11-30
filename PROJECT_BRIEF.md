# PROJECT BRIEF — "Strata": an agentic RAG engine with an MCP server, evals and a 3D vector-space UI

You are building a portfolio project for me, Rakesh Nayak, an AI Application Engineer targeting AI/LLM engineering roles. It has to look and work like a real product, not a tutorial clone. Recruiters and interviewers will open the live demo, read the README and look through the code. I must be able to explain every design decision in an interview, so write clean, well-structured code that a human would write, and document your reasoning.

Work in phases (listed at the bottom). **Before writing code, read this whole brief, then reply with a short implementation plan, the folder structure, and any questions.** After each phase: run the tests, commit with a clear message, and tell me what's done and what's next.

---

## 1. What Strata is (one-liner for the README)

> Strata turns any pile of documents into a queryable knowledge base. A multi-step agent plans, retrieves with hybrid search, reranks, checks its own answer for groundedness and cites sources. Every answer is traced and scored, and the whole knowledge base is exposed as an **MCP server**, so Claude Desktop, Cursor or any MCP client can use it as a tool.

The product angle: *"Your docs, as a tool any AI agent can use, with proof that the answers are grounded."*

---

## 2. Core AI features (these are the point of the project, so build them properly)

### 2.1 Ingestion pipeline
- Upload PDF, DOCX, Markdown, TXT, or paste a URL (fetch and clean the HTML).
- Parsing: `pymupdf` for PDFs, `python-docx`, `trafilatura` for URLs.
- **Chunking strategies, selectable per collection:** fixed-size with overlap, recursive by structure (headings/paragraphs), and semantic chunking (split where embedding similarity between sentences drops). Store the chunk strategy and parameters as metadata.
- Embeddings run through a provider abstraction (see 2.6). Batch the embedding calls, retry with backoff, and make ingestion idempotent (hash the content and skip duplicates).
- Ingestion runs as a background job with status updates (queued → parsing → chunking → embedding → indexed) pushed to the UI over SSE.

### 2.2 Storage: Postgres + pgvector (Supabase)
- Tables: `collections`, `documents`, `chunks` (with a `vector` column and a `tsvector` column), `queries`, `traces`, `eval_runs`, `eval_cases`, `semantic_cache`.
- An HNSW index on embeddings and a GIN index on the tsvector.
- Multi-tenant: every row is scoped to `user_id` / `collection_id`, with row-level security enabled in Supabase.

### 2.3 Hybrid retrieval and reranking
- Run vector similarity search and Postgres full-text (BM25-style) search in parallel, and fuse the results with **Reciprocal Rank Fusion**.
- Rerank the top-N with a cross-encoder (`BAAI/bge-reranker-base` running locally via `sentence-transformers`, or the Cohere/Jina rerank API if one is configured). Make the reranker pluggable.
- Metadata filters (document, date, tag).
- Make vector-only, BM25-only and hybrid+rerank switchable so the benchmark in 2.7 can compare them.

### 2.4 The agent (LangGraph)
Build an explicit state graph, not a single prompt:
1. **Router:** decide whether the question is small talk, a simple lookup, or complex.
2. **Planner:** split a complex question into sub-queries.
3. **Retriever:** hybrid search for each sub-query.
4. **Reranker:** pick the best context and drop near-duplicates.
5. **Generator:** write the answer with inline citations `[1] [2]` mapped to chunk IDs.
6. **Critic / groundedness check:** an LLM-as-judge checks every claim against the retrieved context. If the answer is not grounded, loop back once with a refined query; otherwise say "I don't know based on these documents".
- Stream every node's start, end, duration and output to the frontend over SSE, so the UI can show the agent thinking step by step.
- Give the agent conversation memory (a short summary of the last turns).

### 2.5 MCP server (important for the resume)
- Use the official Python MCP SDK (`FastMCP`). Expose these tools:
  - `search_knowledge(query, collection, top_k)` returns ranked chunks with sources
  - `ask(question, collection)` returns the full agent answer with citations
  - `list_collections()`
  - `ingest_url(url, collection)`
- Expose collections as MCP **resources** too.
- Support both **stdio** (local) and **Streamable HTTP** (remote) transports, with API-key auth for HTTP.
- On the frontend's "Connect" page, generate a ready-to-copy config snippet for Claude Desktop and Cursor using the user's API key.
- In the README, show a screenshot or GIF of Claude Desktop calling Strata's tools.

### 2.6 LLM provider abstraction
- One interface, `LLMProvider` / `EmbeddingProvider`, with implementations for **Gemini** (default, since it has a free tier), **Groq**, **OpenAI** and **Anthropic**, selected through `.env`. I want to be able to run the whole thing on free tiers.
- Use structured outputs (Pydantic models) for the router, planner and critic.
- Log tokens and cost for every call.

### 2.7 Evaluation harness (this is what separates it from tutorial projects)
- A golden dataset: 30–50 question / expected-answer / expected-source triples for the demo corpus. Generate a first draft synthetically with the LLM, then save it as editable JSON.
- Metrics, implemented by me (no black-box library): **retrieval hit-rate@k, MRR, context precision, faithfulness/groundedness (LLM-judge), answer relevance**, plus p50/p95 latency and cost per query.
- `python -m strata.evals run --config hybrid_rerank` writes the results to the `eval_runs` table and to a markdown report.
- A **benchmark script** that compares vector-only, BM25-only, hybrid and hybrid+rerank, and cache on vs off. **The README numbers must come from real runs of this script**, not invented ones. I will use them on my resume.
- GitHub Actions CI runs unit tests plus a small eval subset, and fails if faithfulness drops below a threshold (an eval gate).

### 2.8 Semantic cache and observability
- Semantic cache: if a new query's embedding has cosine similarity ≥ 0.95 with a cached query in the same collection, return the cached answer. Track the hit rate and the latency saved.
- A trace for every request: each agent node, its latency, tokens and cost, and the retrieved chunk IDs. Store traces in the `traces` table and show them in the UI. Optionally add Langfuse export if the keys are present.
- Rate limiting on the public demo endpoints (per IP and per key).

---

## 3. Tech stack
- **Backend:** Python 3.11, FastAPI, LangGraph, Pydantic v2, SQLAlchemy/asyncpg, sentence-transformers, the MCP Python SDK, pytest.
- **DB:** Supabase Postgres + pgvector, Supabase Auth.
- **Frontend:** Next.js 14+ (App Router), TypeScript, Tailwind, **react-three-fiber + drei** for 3D, **GSAP + ScrollTrigger** and **Lenis** for scroll, Framer Motion for UI transitions, TanStack Query.
- **Infra:** Docker + docker-compose for local development (API, a frontend dev container and Postgres with pgvector, so it runs without Supabase too). Deploy the frontend to Vercel and the API to Render or a Hugging Face Space (Docker). Include deploy docs.
- Monorepo layout: `/apps/web`, `/apps/api`, `/packages/mcp-server` (or `/apps/api/strata/mcp`), `/evals`, `/docs`.

---

## 4. UI / UX: make it memorable (this is not a default shadcn dashboard)

The visual effects must **mean something**: each one illustrates a real AI concept in the product. Keep the visual language consistent: a dark, editorial look with an off-black background, one warm accent colour (amber/sand), a serif display font with an italic accent word (e.g. "Nothing is *set in stone*") paired with a clean sans for the UI. Honour `prefers-reduced-motion` with static fallbacks, lazy-load the 3D, and hold 60 fps on a mid-range laptop.

### Effects to implement (inspired by award-style sites):

1. **Particle scatter (landing hero).** The hero object is a 3D document or book, or an abstract bust, made of ~30–60k points. Moving the cursor blows the particles away from it like wind, and they drift back to form the shape again. Tagline idea: *"Every document, broken down to what matters."* Reuse the same effect on the **upload screen**: when a file is ingested, its card dissolves into particles that stream into the collection. That is a visual metaphor for chunking and embedding.

2. **Exploded view ("How it works" section, scroll-driven).** The RAG pipeline is shown as one assembled object, like a watch movement or a stack of rings and discs. As you scroll, it separates along an axis into labelled parts: *Parser → Chunker → Embedder → Vector index + BM25 → Fusion → Reranker → LLM → Critic*, each label carrying a one-line explanation. Scrolling back reassembles it. The title is something like "Every part, on show".

3. **Vector-space tunnel ("Explore" page, real data).** Project the user's actual chunk embeddings to 3D with UMAP or PCA (compute this in the backend and cache it). Render each chunk as a point or small card, coloured by document, and let the user fly through the cloud with scroll or drag. When a query runs, the query point appears and lines connect it to the retrieved chunks, which glow. Clicking a point opens the chunk text. This is both a visual effect and a genuinely useful debugging tool for retrieval.

4. **Blueprint reveal ("Architecture" section or page).** The system architecture is drawn as a white-on-blue technical blueprint (SVG line art of the services, DB and MCP clients). A circular "lens" follows the cursor and wipes the blueprint away to reveal the real, living UI or screenshot underneath. The caption reads something like "We drew it. You use it."

5. **Jelly scroll (sources and documents lists).** On fast scroll, grids of citation and source cards skew and stretch slightly according to scroll velocity, then settle back. Keep it subtle.

6. **Letter portal (optional transition into the app).** A giant word, "STRATA" or "INSIDE", is masked with an image or video, and scrolling zooms through one of its letters into the app workspace.

### Pages
- `/` landing page: effects 1, 2, 4 and 6, a live demo CTA and a GitHub link.
- `/app` workspace: a collections sidebar, upload with ingestion progress, the document list (jelly scroll).
- `/app/chat` chat: a streaming answer, a **live agent timeline** (nodes light up as they run, with durations), a citations panel (hovering `[2]` highlights the source chunk), and a groundedness badge on each answer.
- `/app/explore` the vector-space tunnel (effect 3).
- `/app/evals` an evals dashboard: a table of runs, metric charts that compare retrieval configs, and drill-down into failed cases.
- `/app/traces` a request trace list, and a waterfall view per trace.
- `/app/connect` MCP setup: API key management and copy-paste configs for Claude Desktop and Cursor.

### Public demo mode
Recruiters will not sign up. Ship a **read-only demo collection** preloaded with a public corpus (suggestion: Indian public-domain documents, e.g. the Constitution of India plus a few RBI public circulars, or another public-domain set you think demos well). It should be usable without login and rate-limited. Logged-in users get their own collections.

---

## 5. Quality bar
- Type hints everywhere, ruff + mypy for Python, ESLint + Prettier for the web app.
- pytest coverage for the chunkers, RRF fusion, the cache, the eval metrics and the API routes (mock the LLM calls).
- `.env.example` with every variable documented. Never commit secrets.
- Proper error handling: provider failures fall back gracefully, and the UI shows useful errors.
- **README.md**: a hero GIF, the live link, features, a Mermaid architecture diagram, a **benchmark table filled with real numbers from the benchmark script**, a screenshot of the MCP tools working in Claude Desktop, quick start (docker compose up), and the tech stack.
- **docs/DESIGN_DECISIONS.md**: why hybrid search, why RRF, why a critic loop, why pgvector over a dedicated vector DB (and when you would switch to Qdrant or Pinecone), chunking trade-offs, cost and latency trade-offs, what I'd do next. Write it so I can learn from it before interviews.
- **docs/INTERVIEW_NOTES.md**: 15 likely interview questions about this project, with concise answers.

---

## 6. Phases (commit and report after each one)
1. **Scaffold:** monorepo, docker-compose, DB schema and migrations, provider abstraction, health checks, CI skeleton.
2. **Ingestion:** parsers, the three chunkers, embeddings, background jobs with SSE status, plus tests.
3. **Retrieval:** vector, BM25, RRF, reranker, filters, plus tests.
4. **Agent:** the LangGraph graph with streaming node events, citations, the critic loop and memory.
5. **MCP server:** tools, resources, stdio + HTTP, auth. Verify it with the MCP Inspector and document the steps.
6. **Evals and benchmark:** golden set, metrics, CLI, benchmark script, CI eval gate. **Run it and record the real numbers.**
7. **Cache, traces, rate limiting.**
8. **Frontend app pages:** workspace, chat with the agent timeline, evals, traces, connect.
9. **Frontend wow layer:** landing page effects 1, 2, 4, 6, the explore tunnel (3), jelly scroll (5), and the reduced-motion fallbacks.
10. **Demo corpus, deployment, README, docs, final polish.**

Start by giving me the plan and your questions. Don't skip ahead.
