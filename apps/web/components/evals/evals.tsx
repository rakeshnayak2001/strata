"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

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
import { ago, cx, ms, num, pct } from "@/lib/format";
import type { Benchmark, EvalRun, RetrievalMode } from "@/lib/types";

const MODE_LABEL: Record<RetrievalMode, string> = {
  vector: "Vector",
  bm25: "Keyword (BM25)",
  hybrid: "Hybrid (RRF)",
  vector_rerank: "Vector + rerank",
  hybrid_rerank: "Hybrid + rerank",
};

/** Horizontal bars: one group per chunking strategy, one bar per mode. */
function MetricBars({
  bench,
  metric,
  label,
}: {
  bench: Benchmark;
  metric: "mrr" | "hit@1" | "hit@k";
  label: string;
}) {
  const chunkings = [...new Set(bench.results.map((r) => r.chunking))];
  return (
    <Card className="p-5">
      <Eyebrow className="mb-4">{label}</Eyebrow>
      <div className="flex flex-col gap-5">
        {chunkings.map((chunking) => (
          <div key={chunking} className="flex flex-col gap-1.5">
            <p className="text-muted font-mono text-[11px] uppercase">{chunking} chunking</p>
            {bench.results
              .filter((r) => r.chunking === chunking)
              .map((r) => {
                const value = r.metrics[metric] ?? 0;
                return (
                  <div
                    key={r.mode}
                    className="grid grid-cols-[120px_1fr_52px] items-center gap-3 text-xs"
                  >
                    <span className="text-muted truncate">{MODE_LABEL[r.mode]}</span>
                    <div className="bg-line h-2 overflow-hidden rounded-full">
                      <div
                        className={cx(
                          "h-full rounded-full",
                          r.mode === "hybrid_rerank" ? "bg-amber" : "bg-paper/50",
                        )}
                        style={{ width: `${value * 100}%` }}
                      />
                    </div>
                    <span className="text-right font-mono">
                      {metric === "mrr" ? num(value) : pct(value)}
                    </span>
                  </div>
                );
              })}
          </div>
        ))}
      </div>
    </Card>
  );
}

function CacheChart({ cache }: { cache: NonNullable<Benchmark["cache"]> }) {
  const w = 460;
  const h = 190;
  const rows = cache.thresholds;
  const x = (i: number) => 34 + (i / (rows.length - 1)) * (w - 56);
  const y = (v: number) => h - 26 - v * (h - 46);
  const path = (pick: (r: (typeof rows)[number]) => number) =>
    rows.map((r, i) => `${i ? "L" : "M"}${x(i)},${y(pick(r))}`).join(" ");
  const recommended = cache.recommended_threshold;
  return (
    <Card className="p-5">
      <Eyebrow className="mb-2">Semantic cache: choosing the threshold</Eyebrow>
      <p className="text-muted mb-4 text-xs">
        {cache.paraphrase_pairs} paraphrase pairs should hit; {cache.near_miss_pairs} near-misses
        (Supreme Court vs High Court, President vs Vice-President) must not. Near-misses reach a
        similarity of {num(cache.near_miss_similarity_max)}, paraphrases go as low as{" "}
        {num(cache.paraphrase_similarity_min)}, so the cache also requires matching key terms.
      </p>
      <svg
        viewBox={`0 0 ${w} ${h}`}
        className="w-full max-w-2xl"
        role="img"
        aria-label="Paraphrase hit rate and false hits by threshold, with and without the key-term guard"
      >
        {rows.map((r, i) => {
          const falseHits = r.guarded?.false_hits ?? r.false_hits;
          return (
            <g key={r.threshold}>
              {r.threshold === recommended && (
                <rect
                  x={x(i) - 14}
                  y={12}
                  width={28}
                  height={h - 38}
                  rx={6}
                  className="fill-amber/10"
                />
              )}
              <text
                x={x(i)}
                y={h - 8}
                textAnchor="middle"
                className="fill-[#8f877c] font-mono text-[9px]"
              >
                {r.threshold.toFixed(2)}
              </text>
              <text
                x={x(i)}
                y={10}
                textAnchor="middle"
                className={cx(
                  "font-mono text-[9px]",
                  falseHits ? "fill-red-300" : "fill-emerald-300",
                )}
              >
                {falseHits ? `${falseHits}✗` : "0✗"}
              </text>
            </g>
          );
        })}
        <path
          d={path((r) => r.hit_rate_on_paraphrases)}
          fill="none"
          stroke="#8f877c"
          strokeDasharray="4 4"
          strokeWidth={1.5}
        />
        <path
          d={path((r) => r.guarded?.hit_rate_on_paraphrases ?? 0)}
          fill="none"
          stroke="#e0a85a"
          strokeWidth={2}
        />
        {rows.map((r, i) => (
          <circle
            key={r.threshold}
            cx={x(i)}
            cy={y(r.guarded?.hit_rate_on_paraphrases ?? 0)}
            r={3}
            fill="#e0a85a"
          />
        ))}
      </svg>
      <div className="text-muted mt-3 flex flex-wrap gap-4 font-mono text-[10px]">
        <span className="flex items-center gap-1.5">
          <span className="bg-amber h-0.5 w-4" /> hit rate with key-term guard
        </span>
        <span className="flex items-center gap-1.5">
          <span className="border-muted w-4 border-t border-dashed" /> embedding only
        </span>
        <span>top row: false hits with the guard</span>
      </div>
      {recommended != null && (
        <p className="text-muted mt-3 text-xs">
          Calibration result <span className="text-amber font-mono">{recommended.toFixed(2)}</span>:
          best hit rate with zero false hits on this set. Serving default is 0.95.
          {cache.lookup &&
            ` Lookup with ${cache.lookup.entries.toLocaleString()} cached answers: p50 ${ms(cache.lookup.p50_ms)}, p95 ${ms(cache.lookup.p95_ms)} (embedding included).`}
        </p>
      )}
    </Card>
  );
}

function BenchmarkView({ bench }: { bench: Benchmark }) {
  const find = (chunking: string, mode: RetrievalMode) =>
    bench.results.find((r) => r.chunking === chunking && r.mode === mode)?.metrics;
  const base = find("recursive", "vector");
  const best = find("recursive", "hybrid_rerank");
  const lift = base?.mrr && best?.mrr ? (best.mrr - base.mrr) / base.mrr : null;
  return (
    <div className="flex flex-col gap-6">
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <Stat
          label="hit@1 · hybrid+rerank"
          value={pct(best?.["hit@1"])}
          hint={`vector only: ${pct(base?.["hit@1"])}`}
        />
        <Stat
          label="MRR lift vs vector"
          value={lift == null ? "–" : `${lift >= 0 ? "+" : ""}${(lift * 100).toFixed(1)}%`}
          hint={`${num(base?.mrr)} → ${num(best?.mrr)}`}
        />
        <Stat
          label={`hit@${best?.k ?? 5}`}
          value={pct(best?.["hit@k"])}
          hint={`${best?.n_answerable ?? "–"} answerable questions`}
        />
        <Stat label="p50 latency" value={ms(best?.latency_p50_ms)} hint="CPU-only cross-encoder" />
      </div>
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <MetricBars bench={bench} metric="mrr" label="Mean reciprocal rank" />
        <MetricBars bench={bench} metric="hit@1" label="Right source ranked first (hit@1)" />
      </div>
      <Card className="overflow-x-auto p-5">
        <Eyebrow className="mb-4">All configurations</Eyebrow>
        <table className="w-full min-w-[640px] text-left text-sm">
          <thead className="text-muted font-mono text-[11px] uppercase">
            <tr>
              {[
                "Chunking",
                "Mode",
                "hit@1",
                "hit@k",
                "recall@k",
                "MRR",
                "Ctx precision",
                "p50",
                "p95",
              ].map((h) => (
                <th key={h} className="pb-2 font-normal">
                  {h}
                </th>
              ))}
            </tr>
          </thead>
          <tbody className="font-mono text-xs">
            {bench.results.map((r) => (
              <tr key={`${r.chunking}-${r.mode}`} className="border-line border-t">
                <td className="py-2">{r.chunking}</td>
                <td>{MODE_LABEL[r.mode]}</td>
                <td>{pct(r.metrics["hit@1"], 1)}</td>
                <td>{pct(r.metrics["hit@k"], 1)}</td>
                <td>{pct(r.metrics["recall@k"], 1)}</td>
                <td>{num(r.metrics.mrr)}</td>
                <td>{num(r.metrics.context_precision)}</td>
                <td>{ms(r.metrics.latency_p50_ms)}</td>
                <td>{ms(r.metrics.latency_p95_ms)}</td>
              </tr>
            ))}
          </tbody>
        </table>
        <p className="text-muted mt-4 text-xs">
          {bench.dataset} golden set · generated {ago(bench.generated_at)} at{" "}
          <span className="font-mono">{bench.git_sha?.slice(0, 8) ?? "unknown"}</span> ·{" "}
          {Object.entries(bench.models)
            .map(([k, v]) => `${k}: ${v}`)
            .join(" · ")}
        </p>
      </Card>
      {bench.cache && <CacheChart cache={bench.cache} />}
    </div>
  );
}

function RunDetail({ id }: { id: string }) {
  const run = useQuery({ queryKey: ["eval-run", id], queryFn: () => api.evalRun(id) });
  const [failuresOnly, setFailuresOnly] = useState(true);
  if (run.isLoading) return <Spinner />;
  if (run.error) return <ErrorNote error={run.error} />;
  const cases = (run.data?.cases ?? []).filter((c) => !failuresOnly || c.passed === false);
  return (
    <div className="flex flex-col gap-3">
      <label className="text-muted flex items-center gap-2 text-xs">
        <input
          type="checkbox"
          checked={failuresOnly}
          onChange={(e) => setFailuresOnly(e.target.checked)}
        />
        Failures only
      </label>
      {cases.length === 0 && <p className="text-muted text-sm">No failed cases.</p>}
      {cases.map((c) => (
        <div key={c.case_id} className="border-line rounded-xl border p-3 text-sm">
          <div className="flex items-start justify-between gap-3">
            <p>{c.question}</p>
            <Badge tone={c.passed ? "good" : c.passed === false ? "bad" : "neutral"}>
              {c.passed ? "pass" : c.passed === false ? "fail" : "n/a"}
            </Badge>
          </div>
          <p className="text-muted mt-1 font-mono text-[11px]">
            expected {c.expected_sources.length ? c.expected_sources.join(", ") : "an abstention"} ·
            retrieved{" "}
            {c.retrieved
              .slice(0, 3)
              .map((r) => (r.heading ?? r.document).split(".")[0])
              .join(", ") || "nothing"}
          </p>
          {c.answer && <p className="text-muted mt-2 text-xs">{c.answer}</p>}
        </div>
      ))}
    </div>
  );
}

function Runs({ runs }: { runs: EvalRun[] }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Card className="overflow-x-auto p-5">
      <Eyebrow className="mb-4">Run history</Eyebrow>
      <table className="w-full min-w-[640px] text-left text-sm">
        <thead className="text-muted font-mono text-[11px] uppercase">
          <tr>
            {["When", "Config", "Chunking", "Cases", "hit@1", "MRR", "Faithfulness", "Commit"].map(
              (h) => (
                <th key={h} className="pb-2 font-normal">
                  {h}
                </th>
              ),
            )}
          </tr>
        </thead>
        <tbody className="font-mono text-xs">
          {runs.map((r) => (
            <tr
              key={r.id}
              onClick={() => setOpen(open === r.id ? null : r.id)}
              className={cx(
                "border-line hover:bg-ink-soft cursor-pointer border-t",
                open === r.id && "bg-ink-soft",
              )}
            >
              <td className="py-2">{ago(r.started_at)}</td>
              <td>{r.config_name}</td>
              <td>{r.config.collection?.chunk_strategy ?? "–"}</td>
              <td>{r.n_cases}</td>
              <td>{pct(r.metrics["hit@1"], 1)}</td>
              <td>{num(r.metrics.mrr)}</td>
              <td>{r.metrics.faithfulness == null ? "–" : pct(r.metrics.faithfulness, 1)}</td>
              <td>{r.git_sha?.slice(0, 7) ?? "–"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {open && (
        <div className="mt-6">
          <RunDetail id={open} />
        </div>
      )}
    </Card>
  );
}

export function Evals() {
  const bench = useQuery({ queryKey: ["benchmark"], queryFn: api.benchmark, retry: false });
  const runs = useQuery({ queryKey: ["eval-runs"], queryFn: api.evalRuns });
  return (
    <>
      <PageTitle
        eyebrow="Evals"
        title={
          <>
            Retrieval <em className="text-amber">quality.</em>
          </>
        }
      >
        Every retrieval configuration is scored on a hand-checked golden set of questions about the
        Constitution of India. These are the results of the last{" "}
        <span className="font-mono">python -m strata.evals benchmark</span> run, unedited.
      </PageTitle>
      {bench.isLoading ? (
        <Spinner />
      ) : bench.data ? (
        <>
          <BenchmarkView bench={bench.data} />
          {bench.data.replay && (
            <Card>
              <Eyebrow>Agent replay</Eyebrow>
              {Object.entries(bench.data.replay).map(([mode, row]) => (
                <p key={mode} className="mt-3 text-sm">
                  {mode} · {row.requests} requests · {pct(row.hit_rate)} hits · p50 {ms(row.p50_ms)}{" "}
                  · p95 {ms(row.p95_ms)} · ${row.usd_per_query.toFixed(6)}/query
                </p>
              ))}
            </Card>
          )}
        </>
      ) : (
        <Empty title="No benchmark yet">
          Run <span className="font-mono">python -m strata.evals benchmark</span> in apps/api.
        </Empty>
      )}
      <div className="mt-10">
        {runs.error ? (
          <ErrorNote error={runs.error} />
        ) : runs.data?.length ? (
          <Runs runs={runs.data} />
        ) : null}
      </div>
    </>
  );
}
