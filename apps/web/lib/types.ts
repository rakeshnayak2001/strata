/** Types mirroring the Strata API's response models (apps/api/strata/api). */

export type RetrievalMode = "vector" | "bm25" | "hybrid" | "vector_rerank" | "hybrid_rerank";

export type Collection = {
  id: string;
  name: string;
  slug: string;
  description: string | null;
  chunk_strategy: "fixed" | "recursive" | "semantic";
  chunk_params: Record<string, unknown>;
  embedding_model: string;
  is_public: boolean;
  created_at: string;
  document_count: number;
  chunk_count: number;
};

export type DocumentRow = {
  id: string;
  collection_id: string;
  title: string;
  source_type: string;
  source_uri: string | null;
  status: "queued" | "running" | "indexed" | "failed" | string;
  error: string | null;
  tags: string[];
  doc_date: string | null;
  chunk_count: number;
  created_at: string;
};

export type IngestAccepted = { job_id: string; document_id: string; events_url: string };

export type JobEvent = {
  job_id: string;
  document_id: string | null;
  status: "queued" | "running" | "done" | "failed";
  stage: "queued" | "parsing" | "chunking" | "embedding" | "indexed" | "duplicate" | "failed";
  progress: number;
  error: string | null;
  result: Record<string, unknown>;
};

export type Citation = {
  number: number;
  chunk_id: string;
  document_id: string;
  document_title: string;
  heading_path: string[];
  page_start: number | null;
  page_end: number | null;
  source_uri: string | null;
  snippet: string;
};

export type AgentAnswer = {
  answer: string;
  status: "answered" | "abstained" | "small_talk";
  citations: Citation[];
  grounded: boolean | null;
  groundedness: number | null;
  route: "small_talk" | "lookup" | "complex";
  sub_queries: string[];
  attempts: number;
  conversation_id: string;
  query_id: string | null;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  degraded: string[];
  cache_hit: boolean;
  cached_question: string | null;
  trace_id: string | null;
};

export type NodeName =
  | "router"
  | "planner"
  | "retriever"
  | "select"
  | "generator"
  | "critic"
  | "refine"
  | "finalize"
  | "abstain"
  | "small_talk";

export type ClaimVerdict = { claim: string; supported: boolean; citations: number[] };

export type NodeOutput = {
  route?: string;
  standalone_question?: string;
  sub_queries?: string[];
  pending_queries?: string[];
  retrieved?: number[];
  context?: { n: number; chunk_id: string; title: string; heading: string | null }[];
  claims?: ClaimVerdict[];
  refined_query?: string | null;
  groundedness?: number | null;
  grounded?: boolean | null;
  status?: string;
  answer_chars?: number;
  retrieval_timings?: Record<string, number | string>[];
};

export type AskEvent =
  | { type: "node_start"; node: NodeName; ts: number }
  | {
      type: "node_end";
      node: NodeName;
      duration_ms: number;
      input_tokens: number;
      output_tokens: number;
      cost_usd: number;
      output: NodeOutput;
    }
  | { type: "node_error"; node: NodeName; error: string }
  | { type: "token"; text: string }
  | { type: "draft_discarded"; reason: string }
  | { type: "cache_hit"; similarity: number; matched_question: string | null; lookup_ms: number }
  | ({ type: "answer" } & AgentAnswer)
  | { type: "error"; message: string };

export type VoiceInfo = {
  enabled: boolean;
  max_recording_s: number;
  sample_rate: number;
  stt: string | null;
  tts: string | null;
  third_party: boolean;
};

export type SpokenAnswer = {
  kind: "verbatim" | "rewritten" | "fallback" | "declined" | "greeting";
  sentences: { text: string; source: string | null; chunk_ids: string[] }[];
};

export type SearchHit = {
  chunk_id: string;
  document_id: string;
  document_title: string;
  content: string;
  heading_path: string[];
  page_start: number | null;
  page_end: number | null;
  source_uri: string | null;
  score: number;
  signals: Record<string, number>;
};

export type ProjectionPoint = {
  chunk_id: string;
  document_id: string;
  doc: number;
  ordinal: number;
  tokens: number;
  heading: string | null;
  x: number;
  y: number;
  z: number;
};

export type Projection = {
  collection_id: string;
  method: string;
  explained_variance: number[];
  documents: { id: string; title: string; index: number }[];
  points: ProjectionPoint[];
};

export type ProjectedQuery = {
  query: string;
  point: { x: number; y: number; z: number } | null;
  hits: {
    chunk_id: string;
    rank: number;
    score: number;
    heading: string | null;
    document_title: string;
  }[];
  timings_ms: Record<string, number>;
};

export type ChunkDetail = {
  id: string;
  document_id: string;
  document_title: string;
  collection_id: string;
  ordinal: number;
  token_count: number;
  heading_path: string[];
  page_start: number | null;
  page_end: number | null;
  content: string;
  previous_id: string | null;
  next_id: string | null;
};

export type Span = {
  id: string;
  parent?: string | null;
  name: string;
  kind: "request" | "node" | "llm" | "embedding" | "retrieval" | "cache" | "voice";
  start_ms: number;
  duration_ms: number;
  status: string;
  attrs: Record<string, unknown>;
};

export type TraceSummary = {
  id: string;
  query_id: string | null;
  collection_id: string | null;
  question: string | null;
  route: string | null;
  outcome: string | null;
  grounded: boolean | null;
  cache_hit: boolean;
  status: string;
  started_at: string;
  duration_ms: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
};

export type TraceDetail = TraceSummary & {
  spans: Span[];
  answer: string | null;
  groundedness: number | null;
};

export type Stats = {
  queries: number;
  cache_hits: number;
  cache_hit_rate: number | null;
  grounded_rate: number | null;
  abstention_rate: number | null;
  avg_groundedness: number | null;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  latency_p50_uncached_ms: number | null;
  latency_p50_cached_ms: number | null;
  latency_saved_ms: number | null;
  avg_cost_usd: number | null;
  total_cost_usd: number;
  total_tokens: number;
  routes: Record<string, number>;
  cache_entries: number;
};

export type EvalMetrics = {
  n_cases: number;
  n_answerable: number;
  k: number;
  "hit@1": number | null;
  "hit@k": number | null;
  "recall@k": number | null;
  mrr: number | null;
  context_precision: number | null;
  by_type: Record<string, { n: number; "hit@k": number | null; mrr: number | null }>;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
  cost_usd_total: number;
  cost_usd_per_query: number;
  faithfulness?: number | null;
  answer_relevance?: number | null;
  correctness?: number | null;
  correct_abstention_rate?: number | null;
  false_abstention_rate?: number | null;
  pass_rate?: number | null;
};

export type EvalRun = {
  id: string;
  config_name: string;
  config: {
    name: string;
    kind: string;
    mode: RetrievalMode;
    top_k: number;
    collection?: { name: string; chunk_strategy: string };
    models?: Record<string, string>;
  };
  dataset: string;
  git_sha: string | null;
  status: string;
  n_cases: number;
  metrics: EvalMetrics;
  started_at: string;
  finished_at: string | null;
};

export type EvalCaseRow = {
  case_id: string;
  question: string;
  expected_answer: string | null;
  expected_sources: string[];
  answer: string | null;
  retrieved: { rank: number; heading: string | null; document: string; matched: string[] }[];
  metrics: Record<string, unknown>;
  passed: boolean | null;
  latency_ms: number | null;
  cost_usd: number;
};

export type EvalRunDetail = EvalRun & { cases: EvalCaseRow[] };

export type Benchmark = {
  replay?: Record<
    string,
    { requests: number; hit_rate: number; p50_ms: number; p95_ms: number; usd_per_query: number }
  >;
  generated_at: string;
  git_sha: string | null;
  dataset: string;
  models: Record<string, string>;
  corpora: {
    chunking: string;
    documents: number;
    chunks: number;
    ingest_seconds: number | null;
  }[];
  results: { chunking: string; mode: RetrievalMode; run_id: string; metrics: EvalMetrics }[];
  cache: {
    pairs: number;
    paraphrase_pairs: number;
    near_miss_pairs: number;
    paraphrase_similarity_min: number | null;
    near_miss_similarity_max: number | null;
    near_misses_caught_by_guard?: number;
    recommended_threshold?: number;
    thresholds: {
      threshold: number;
      hit_rate_on_paraphrases: number;
      false_hits: number;
      precision: number | null;
      guarded?: { hit_rate_on_paraphrases: number; false_hits: number; precision: number | null };
    }[];
    lookup?: { entries: number; p50_ms: number; p95_ms: number };
  } | null;
};

export type ApiKey = {
  id: string;
  name: string;
  prefix: string;
  created_at: string;
  last_used_at: string | null;
};

export type ApiKeyCreated = ApiKey & { key: string };
