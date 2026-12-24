"use client";

import { useQuery } from "@tanstack/react-query";
import { useState, useSyncExternalStore } from "react";

import {
  Badge,
  Card,
  Empty,
  ErrorNote,
  Eyebrow,
  PageTitle,
  Spinner,
  Stat,
} from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { ago, cx, ms, pct, usd } from "@/lib/format";
import type { Span, TraceDetail } from "@/lib/types";

const KIND_COLOR: Record<Span["kind"], string> = {
  request: "bg-paper/30",
  node: "bg-amber",
  llm: "bg-[#6fb3b8]",
  embedding: "bg-[#9aa86b]",
  retrieval: "bg-[#b48ccf]",
  cache: "bg-emerald-400",
  voice: "bg-[#e58f7b]",
};

/** Depth of each span in the parent tree, for indentation. */
function depths(spans: Span[]): Map<string, number> {
  const byId = new Map(spans.map((s) => [s.id, s]));
  const out = new Map<string, number>();
  const depth = (s: Span): number => {
    if (out.has(s.id)) return out.get(s.id)!;
    const parent = s.parent ? byId.get(s.parent) : undefined;
    const d = parent && parent.id !== s.id ? depth(parent) + 1 : 0;
    out.set(s.id, d);
    return d;
  };
  spans.forEach(depth);
  return out;
}

/** Order spans depth-first so children sit under their parent. */
function ordered(spans: Span[]): Span[] {
  const children = new Map<string, Span[]>();
  for (const s of spans) {
    const key = s.parent ?? "";
    if (s.id === "root") continue;
    children.set(key, [...(children.get(key) ?? []), s]);
  }
  const out: Span[] = [];
  const walk = (s: Span) => {
    out.push(s);
    for (const c of (children.get(s.id) ?? []).sort((a, b) => a.start_ms - b.start_ms)) walk(c);
  };
  const root = spans.find((s) => s.id === "root");
  if (root) walk(root);
  return out;
}

function Waterfall({ trace }: { trace: TraceDetail }) {
  const [hover, setHover] = useState<Span | null>(null);
  const spans = ordered(trace.spans);
  const total = Math.max(trace.duration_ms, 1);
  const depth = depths(trace.spans);
  const root = trace.spans[0];
  const ids = (root?.attrs.retrieved_chunk_ids as string[] | undefined) ?? [];
  return (
    <div className="flex flex-col gap-5">
      <div>
        <p className="font-serif text-2xl leading-snug">{trace.question}</p>
        <div className="text-muted mt-2 flex flex-wrap gap-2 font-mono text-[11px]">
          <Badge tone={trace.status === "ok" ? "good" : "bad"}>{trace.status}</Badge>
          {trace.route && <Badge>{trace.route}</Badge>}
          {trace.outcome && (
            <Badge tone={trace.outcome === "answered" ? "good" : "warn"}>{trace.outcome}</Badge>
          )}
          {trace.cache_hit && <Badge tone="good">cache hit</Badge>}
          {root?.attrs.voice === true && <Badge tone="accent">voice</Badge>}
          {root?.attrs.interrupted === true && <Badge tone="warn">interrupted</Badge>}
          {typeof root?.attrs.first_audio_ms === "number" && (
            <span>first audio {ms(root.attrs.first_audio_ms)} ·</span>
          )}
          <span>{ms(trace.duration_ms)}</span>
          <span>· {trace.input_tokens + trace.output_tokens} tokens</span>
          <span>· {usd(trace.cost_usd)}</span>
          <span>· {ids.length} chunks in context</span>
        </div>
      </div>
      <div className="flex flex-col gap-1">
        {spans.map((s) => (
          <div
            key={s.id}
            onMouseEnter={() => setHover(s)}
            onMouseLeave={() => setHover(null)}
            className="grid grid-cols-[minmax(140px,220px)_1fr_64px] items-center gap-3 text-xs"
          >
            <span
              className="truncate font-mono"
              style={{ paddingLeft: (depth.get(s.id) ?? 0) * 12 }}
            >
              {s.name}
            </span>
            <div className="bg-line/40 relative h-3 rounded">
              <div
                className={cx(
                  "absolute inset-y-0 rounded",
                  KIND_COLOR[s.kind] ?? "bg-muted",
                  s.status !== "ok" && "bg-red-500",
                )}
                style={{
                  left: `${Math.min(100, (s.start_ms / total) * 100)}%`,
                  width: `max(2px, ${Math.min(100, (s.duration_ms / total) * 100)}%)`,
                }}
              />
            </div>
            <span className="text-muted text-right font-mono">{ms(s.duration_ms)}</span>
          </div>
        ))}
      </div>
      <div className="text-muted flex flex-wrap gap-3 font-mono text-[10px]">
        {(["node", "llm", "embedding", "retrieval", "cache", "voice"] as const).map((k) => (
          <span key={k} className="flex items-center gap-1.5">
            <span className={cx("size-2 rounded-sm", KIND_COLOR[k])} /> {k}
          </span>
        ))}
      </div>
      <Card className="min-h-28 p-4">
        {hover ? (
          <pre className="text-muted overflow-x-auto font-mono text-[11px] whitespace-pre-wrap">
            {hover.name} · starts at {ms(hover.start_ms)}
            {"\n"}
            {JSON.stringify(hover.attrs, null, 2)}
          </pre>
        ) : (
          <p className="text-muted text-xs">
            Hover a span to see its attributes: tokens, cost, the node&rsquo;s output, retrieval
            queries.
          </p>
        )}
      </Card>
      {trace.answer && (
        <div>
          <Eyebrow className="mb-2">Answer</Eyebrow>
          <p className="text-sm leading-relaxed">{trace.answer}</p>
        </div>
      )}
    </div>
  );
}

export function Traces() {
  const { current } = useCollection();
  const [selected, setSelected] = useState<string | null>(null);
  // /app/traces?id=... (linked from chat answers) opens that trace.
  const linked = useSyncExternalStore(
    () => () => {},
    () => new URLSearchParams(window.location.search).get("id"),
    () => null,
  );

  const stats = useQuery({
    queryKey: ["stats", current?.id],
    queryFn: () => api.stats(current?.id),
    enabled: Boolean(current),
    refetchInterval: 15_000,
  });
  const list = useQuery({
    queryKey: ["traces", current?.id],
    queryFn: () => api.traces(current?.id),
    enabled: Boolean(current),
    refetchInterval: 15_000,
  });
  const active = selected ?? linked ?? list.data?.[0]?.id ?? null;
  const detail = useQuery({
    queryKey: ["trace", active],
    queryFn: () => api.trace(active!),
    enabled: Boolean(active),
  });
  const s = stats.data;

  return (
    <>
      <PageTitle
        eyebrow="Traces"
        title={
          <>
            Every request, <em className="text-amber">on show.</em>
          </>
        }
      >
        Each answer stores a trace: every agent node, model call and retrieval stage with its
        timing, tokens and cost, plus the chunks that went into the context.
      </PageTitle>
      <ErrorNote error={stats.error ?? list.error} />
      <div className="mb-8 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="Queries"
          value={s?.queries ?? "–"}
          hint={s ? `${usd(s.total_cost_usd)} total` : undefined}
        />
        <Stat
          label="Cache hit rate"
          value={pct(s?.cache_hit_rate)}
          hint={
            s
              ? `${s.cache_entries} cached ${s.cache_entries === 1 ? "answer" : "answers"}`
              : undefined
          }
        />
        <Stat
          label="p50 latency"
          value={ms(s?.latency_p50_uncached_ms ?? s?.latency_p50_ms)}
          hint={
            s?.latency_p50_cached_ms != null
              ? `cache hits: ${ms(s.latency_p50_cached_ms)}${s.latency_saved_ms == null ? "" : " · median difference " + ms(s.latency_saved_ms)}`
              : "uncached answers"
          }
        />
        <Stat
          label="Grounded answers"
          value={pct(s?.grounded_rate)}
          hint={s ? `abstained on ${pct(s.abstention_rate)}` : undefined}
        />
      </div>
      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[340px_minmax(0,1fr)]">
        <Card className="max-h-[70dvh] overflow-y-auto p-2">
          {list.isLoading ? (
            <div className="p-4">
              <Spinner />
            </div>
          ) : !list.data?.length ? (
            <p className="text-muted p-4 text-sm">No traces yet. Ask something in Chat.</p>
          ) : (
            list.data.map((t) => (
              <button
                key={t.id}
                onClick={() => setSelected(t.id)}
                className={cx(
                  "flex w-full flex-col gap-1 rounded-xl px-3 py-2.5 text-left transition-colors",
                  active === t.id ? "bg-ink" : "hover:bg-ink/60",
                )}
              >
                <span className="line-clamp-2 text-sm">{t.question ?? "(no question)"}</span>
                <span className="text-muted flex gap-2 font-mono text-[10px]">
                  <span className={t.status === "ok" ? "" : "text-red-300"}>
                    {ms(t.duration_ms)}
                  </span>
                  {t.cache_hit && <span className="text-emerald-300">cached</span>}
                  {t.outcome && <span>{t.outcome}</span>}
                  <span>{ago(t.started_at)}</span>
                </span>
              </button>
            ))
          )}
        </Card>
        <Card className="p-6">
          {!active ? (
            <Empty title="Pick a trace" />
          ) : detail.isLoading ? (
            <Spinner />
          ) : detail.data ? (
            <Waterfall trace={detail.data} />
          ) : (
            <ErrorNote error={detail.error} />
          )}
        </Card>
      </div>
    </>
  );
}
