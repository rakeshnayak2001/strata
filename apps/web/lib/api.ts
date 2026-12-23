/**
 * Typed client for the Strata API.
 *
 * Auth: if Supabase is configured (see lib/auth.tsx), the current session's
 * access token is sent as a Bearer token. Without it, requests are anonymous
 * and act as the demo user: the public demo collection is readable by
 * everyone, and in local development anonymous callers can also write.
 *
 * Streaming endpoints (ask, job progress) are Server-Sent Events. They are
 * read with fetch + a stream reader instead of EventSource, because
 * EventSource can't send an Authorization header or a POST body.
 */

import { useSyncExternalStore } from "react";

import type {
  AgentAnswer,
  ApiKey,
  ApiKeyCreated,
  AskEvent,
  Benchmark,
  ChunkDetail,
  Collection,
  DocumentRow,
  EvalRun,
  EvalRunDetail,
  IngestAccepted,
  JobEvent,
  ProjectedQuery,
  Projection,
  RetrievalMode,
  SearchHit,
  Stats,
  TraceDetail,
  TraceSummary,
  VoiceInfo,
} from "@/lib/types";

/** Empty when the API serves this app itself, so that requests are relative. */
const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000").replace(/\/$/, "");

const noChanges = () => () => {};

/** The API's full address, for instructions people copy. */
export function useApiUrl(): string {
  return useSyncExternalStore(
    noChanges,
    () => API_URL || window.location.origin,
    () => API_URL,
  );
}

export function socketUrl(path: string): string {
  return new URL(`${API_URL}${path}`, window.location.href).href.replace(/^http/, "ws");
}

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

type TokenGetter = () => Promise<string | null>;
let getToken: TokenGetter = async () => null;

/** Called by the auth provider so every request carries the session token. */
export function setTokenGetter(fn: TokenGetter) {
  getToken = fn;
}

/** Who the caller is: a signed-in user's token, or this tab's guest session. */
export async function credentials(): Promise<{ token?: string; session?: string }> {
  const token = await getToken();
  if (token) return { token };
  if (typeof window === "undefined") return {};
  const key = "strata:guest";
  const session = sessionStorage.getItem(key) ?? crypto.randomUUID();
  sessionStorage.setItem(key, session);
  return { session };
}

async function headers(extra?: HeadersInit, json = true): Promise<Headers> {
  const h = new Headers(extra);
  if (json && !h.has("Content-Type")) h.set("Content-Type", "application/json");
  const { token, session } = await credentials();
  if (token) h.set("Authorization", `Bearer ${token}`);
  else if (session) h.set("X-Strata-Session", session);
  return h;
}

/** FastAPI errors look like {"detail": "..."} or {"detail": [{msg, loc}, ...]}. */
function errorMessage(status: number, body: string): string {
  try {
    const parsed = JSON.parse(body) as { detail?: unknown };
    if (typeof parsed.detail === "string") return parsed.detail;
    if (Array.isArray(parsed.detail)) {
      return parsed.detail.map((d: { msg?: string }) => d.msg ?? "invalid request").join("; ");
    }
  } catch {
    // not JSON
  }
  if (status === 401) return "Sign in to do that.";
  if (status === 403) return "You don't have permission to do that.";
  return body || `Request failed (${status})`;
}

export async function apiFetch<T>(
  path: string,
  init?: RequestInit & { json?: boolean },
): Promise<T> {
  const response = await fetch(`${API_URL}${path}`, {
    ...init,
    headers: await headers(init?.headers, init?.json ?? !(init?.body instanceof FormData)),
  });
  if (!response.ok) {
    throw new ApiError(response.status, errorMessage(response.status, await response.text()));
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

/** Parse an SSE byte stream into {event, data} pairs. */
export async function* readSSE(
  response: Response,
): AsyncGenerator<{ event: string; data: unknown }> {
  if (!response.body) return;
  const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += value;
    let boundary: number;
    while ((boundary = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      let event = "message";
      const data: string[] = [];
      for (const line of block.split("\n")) {
        if (line.startsWith(":")) continue; // keep-alive comment
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
      }
      if (data.length) yield { event, data: JSON.parse(data.join("\n")) };
    }
  }
}

export type Health = { status: string; version: string };

export const api = {
  capabilities: () => apiFetch<{ can_write: boolean; quotes_only: boolean }>("/capabilities"),
  health: () => apiFetch<Health>("/healthz"),
  voice: () => apiFetch<VoiceInfo>("/voice"),

  // collections and documents
  collections: () => apiFetch<Collection[]>("/collections"),
  collection: (id: string) => apiFetch<Collection>(`/collections/${id}`),
  createCollection: (body: {
    name: string;
    description?: string;
    chunking?: Record<string, unknown>;
  }) => apiFetch<Collection>("/collections", { method: "POST", body: JSON.stringify(body) }),
  deleteCollection: (id: string) => apiFetch<void>(`/collections/${id}`, { method: "DELETE" }),
  documents: (collectionId: string) =>
    apiFetch<DocumentRow[]>(`/collections/${collectionId}/documents`),
  upload: (collectionId: string, file: File, tags = "") => {
    const form = new FormData();
    form.append("file", file);
    if (tags) form.append("tags", tags);
    return apiFetch<IngestAccepted>(`/collections/${collectionId}/documents`, {
      method: "POST",
      body: form,
    });
  },
  ingestUrl: (collectionId: string, url: string) =>
    apiFetch<IngestAccepted>(`/collections/${collectionId}/documents/url`, {
      method: "POST",
      body: JSON.stringify({ url }),
    }),
  deleteDocument: (id: string) => apiFetch<void>(`/documents/${id}`, { method: "DELETE" }),

  /** Follow a job until it finishes, calling `onEvent` for every update. */
  async watchJob(jobId: string, onEvent: (e: JobEvent) => void, signal?: AbortSignal) {
    const response = await fetch(`${API_URL}/jobs/${jobId}/events`, {
      headers: await headers(undefined, false),
      signal,
    });
    if (!response.ok) throw new ApiError(response.status, await response.text());
    for await (const { data } of readSSE(response)) onEvent(data as JobEvent);
  },

  // retrieval and the agent
  search: (collectionId: string, query: string, mode: RetrievalMode = "hybrid_rerank", topK = 8) =>
    apiFetch<{ hits: SearchHit[]; timings_ms: Record<string, number> }>(
      `/collections/${collectionId}/search`,
      { method: "POST", body: JSON.stringify({ query, mode, top_k: topK }) },
    ),

  async *ask(
    collectionId: string,
    body: { question: string; conversation_id?: string | null; mode?: RetrievalMode },
    signal?: AbortSignal,
  ): AsyncGenerator<AskEvent> {
    const response = await fetch(`${API_URL}/collections/${collectionId}/ask`, {
      method: "POST",
      headers: await headers(),
      body: JSON.stringify({ ...body, stream: true }),
      signal,
    });
    if (!response.ok) {
      throw new ApiError(response.status, errorMessage(response.status, await response.text()));
    }
    for await (const { event, data } of readSSE(response)) {
      yield { type: event, ...(data as object) } as AskEvent;
    }
  },

  askOnce: (collectionId: string, question: string) =>
    apiFetch<AgentAnswer>(`/collections/${collectionId}/ask`, {
      method: "POST",
      body: JSON.stringify({ question, stream: false }),
    }),

  // explorer
  projection: (collectionId: string) =>
    apiFetch<Projection>(`/collections/${collectionId}/projection`),
  projectQuery: (collectionId: string, query: string, mode: RetrievalMode, topK = 8) =>
    apiFetch<ProjectedQuery>(`/collections/${collectionId}/projection/query`, {
      method: "POST",
      body: JSON.stringify({ query, mode, top_k: topK }),
    }),
  chunk: (id: string) => apiFetch<ChunkDetail>(`/chunks/${id}`),

  // observability
  traces: (collectionId?: string) =>
    apiFetch<TraceSummary[]>(`/traces${collectionId ? `?collection_id=${collectionId}` : ""}`),
  trace: (id: string) => apiFetch<TraceDetail>(`/traces/${id}`),
  stats: (collectionId?: string) =>
    apiFetch<Stats>(`/stats${collectionId ? `?collection_id=${collectionId}` : ""}`),

  // evals
  benchmark: () => apiFetch<Benchmark>("/evals/benchmark"),
  evalRuns: () => apiFetch<EvalRun[]>("/evals/runs?limit=100"),
  evalRun: (id: string) => apiFetch<EvalRunDetail>(`/evals/runs/${id}`),

  // API keys (MCP)
  apiKeys: () => apiFetch<ApiKey[]>("/api-keys"),
  createApiKey: (name: string) =>
    apiFetch<ApiKeyCreated>("/api-keys", { method: "POST", body: JSON.stringify({ name }) }),
  revokeApiKey: (id: string) => apiFetch<void>(`/api-keys/${id}`, { method: "DELETE" }),
};
