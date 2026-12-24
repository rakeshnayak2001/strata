"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useState, useSyncExternalStore } from "react";

import { Page } from "@/components/app/app-shell";
import { Empty, ErrorNote, Facts, PageTitle, Spinner, Status } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { ago, cx, ms, pct, usd } from "@/lib/format";
import { layerStyle } from "@/lib/layers";
import type { Span, TraceDetail } from "@/lib/types";

/** Work of the same kind has the same layer. */
const KINDS: Record<Span["kind"], { label: string; layer: number }> = {
  request: { label: "Whole request", layer: 8 },
  node: { label: "Agent step", layer: 1 },
  retrieval: { label: "Search", layer: 4 },
  embedding: { label: "Embedding", layer: 3 },
  llm: { label: "Language model", layer: 5 },
  cache: { label: "Cache", layer: 10 },
  voice: { label: "Voice", layer: 7 },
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

const OUTCOMES: Record<string, { label: string; tone: "good" | "warn" | "neutral" }> = {
  answered: { label: "Answered", tone: "good" },
  abstained: { label: "Not in the documents", tone: "warn" },
  small_talk: { label: "Small talk", tone: "neutral" },
};

function Waterfall({ trace }: { trace: TraceDetail }) {
  const [picked, setPicked] = useState<string | null>(null);
  const spans = ordered(trace.spans);
  const total = Math.max(trace.duration_ms, 1);
  const depth = depths(trace.spans);
  const root = trace.spans[0];
  const passages = (root?.attrs.retrieved_chunk_ids as string[] | undefined) ?? [];
  const used = new Set(spans.map((s) => s.kind));
  const span = spans.find((s) => s.id === picked);
  const outcome = trace.outcome ? OUTCOMES[trace.outcome] : undefined;
  return (
    <div className="flex flex-col gap-6">
      <div className="flex flex-col gap-3">
        <h2 className="text-2xl leading-snug">{trace.question}</h2>
        <div className="flex flex-wrap gap-x-4">
          {trace.status !== "ok" && <Status tone="bad">{trace.status}</Status>}
          {outcome && <Status tone={outcome.tone}>{outcome.label}</Status>}
          {trace.cache_hit && <Status>From the cache</Status>}
          {root?.attrs.voice === true && <Status>Asked by voice</Status>}
          {root?.attrs.interrupted === true && <Status tone="warn">Interrupted</Status>}
        </div>
        {trace.answer && <p className="max-w-[70ch] leading-relaxed">{trace.answer}</p>}
      </div>
      <Facts
        items={[
          { label: "Total time", value: ms(trace.duration_ms) },
          ...(typeof root?.attrs.first_audio_ms === "number"
            ? [{ label: "First sound", value: ms(root.attrs.first_audio_ms) }]
            : []),
          { label: "Passages read", value: passages.length },
          { label: "Tokens", value: trace.input_tokens + trace.output_tokens },
          { label: "Cost", value: usd(trace.cost_usd) },
        ]}
      />
      <div>
        <ul className="text-soft mb-3 flex flex-wrap gap-x-5 gap-y-1 text-sm">
          {Object.entries(KINDS)
            .filter(([kind]) => used.has(kind as Span["kind"]))
            .map(([kind, { label, layer }]) => (
              <li key={kind} className="flex items-center gap-2">
                <span
                  className="border-ink h-3.5 w-5 rounded-sm border"
                  style={layerStyle(layer)}
                />
                {label}
              </li>
            ))}
        </ul>
        <ol className="-mx-2">
          {spans.map((s) => (
            <li key={s.id}>
              <button
                aria-expanded={picked === s.id}
                onClick={() => setPicked(picked === s.id ? null : s.id)}
                className={cx(
                  "hover:bg-tint grid w-full grid-cols-[minmax(110px,200px)_1fr_64px] items-center gap-3 rounded px-2 py-1 text-left text-sm",
                  picked === s.id && "bg-tint",
                )}
              >
                <span
                  className="truncate font-mono"
                  style={{ paddingLeft: (depth.get(s.id) ?? 0) * 12 }}
                >
                  {s.name}
                </span>
                <span className="relative h-4">
                  <span
                    className="border-ink absolute inset-y-0 rounded-sm border"
                    style={{
                      ...(s.status === "ok"
                        ? layerStyle(KINDS[s.kind]?.layer ?? 0)
                        : { background: "var(--color-fail)" }),
                      left: `${Math.min(99, (s.start_ms / total) * 100)}%`,
                      width: `max(4px, ${Math.min(100, (s.duration_ms / total) * 100)}%)`,
                    }}
                  />
                </span>
                <span className="text-soft text-right tabular-nums">{ms(s.duration_ms)}</span>
              </button>
              {picked === s.id && span && (
                <pre className="bg-tint mb-2 max-h-80 overflow-auto rounded-md px-4 py-3 font-mono text-[13px] whitespace-pre-wrap">
                  {`Starts at ${ms(span.start_ms)}\n${JSON.stringify(span.attrs, null, 2)}`}
                </pre>
              )}
            </li>
          ))}
        </ol>
        <p className="text-soft mt-2 text-sm">Open a row to see what went in and came out.</p>
      </div>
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
    <Page>
      <PageTitle title="Traces">
        Every question you ask leaves a record: each step, what it cost, how long it took and which
        passages it read.
      </PageTitle>
      <ErrorNote error={stats.error ?? list.error} />
      {s && s.queries > 0 && (
        <Facts
          className="mb-8"
          items={[
            { label: "Questions", value: s.queries, note: `${usd(s.total_cost_usd)} in total` },
            {
              label: "Typical time",
              value: ms(s.latency_p50_uncached_ms ?? s.latency_p50_ms),
              note:
                s.latency_p50_cached_ms != null
                  ? `${ms(s.latency_p50_cached_ms)} from the cache`
                  : undefined,
            },
            { label: "From the cache", value: pct(s.cache_hit_rate) },
            {
              label: "Supported answers",
              value: pct(s.grounded_rate),
              note: `${pct(s.abstention_rate)} declined`,
            },
          ]}
        />
      )}
      {list.isLoading ? (
        <Spinner />
      ) : !list.data?.length && !active ? (
        <Empty title="Nothing here yet">
          <Link href="/app/chat" className="text-ink font-semibold underline underline-offset-4">
            Ask a question
          </Link>{" "}
          and its trace appears here. Only you can see your traces.
        </Empty>
      ) : (
        <div className="grid grid-cols-1 items-start gap-8 lg:grid-cols-[320px_minmax(0,1fr)]">
          <ol className="bg-tint max-h-[70dvh] overflow-y-auto rounded-lg p-2">
            {list.data?.map((t) => (
              <li key={t.id}>
                <button
                  aria-current={active === t.id || undefined}
                  onClick={() => setSelected(t.id)}
                  className={cx(
                    "flex w-full flex-col gap-0.5 rounded-md px-3 py-2 text-left",
                    active === t.id ? "bg-ground" : "hover:bg-ground/60",
                  )}
                >
                  <span className="line-clamp-2 leading-snug font-semibold">
                    {t.question ?? "(no question)"}
                  </span>
                  <span className="text-soft flex gap-3 text-sm tabular-nums">
                    <span className={t.status === "ok" ? "" : "text-fail"}>
                      {ms(t.duration_ms)}
                    </span>
                    {t.cache_hit && <span>cached</span>}
                    <span>{ago(t.started_at)}</span>
                  </span>
                </button>
              </li>
            ))}
          </ol>
          {detail.isLoading ? (
            <Spinner />
          ) : detail.data ? (
            <Waterfall key={detail.data.id} trace={detail.data} />
          ) : (
            <ErrorNote error={detail.error} />
          )}
        </div>
      )}
    </Page>
  );
}
