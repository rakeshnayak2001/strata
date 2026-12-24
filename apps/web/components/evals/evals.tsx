"use client";

import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { Page } from "@/components/app/app-shell";
import { Empty, ErrorNote, Facts, PageTitle, Spinner, Status } from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { ago, cx, ms, num, pct } from "@/lib/format";
import { layerStyle } from "@/lib/layers";
import type { Benchmark, EvalRun, RetrievalMode } from "@/lib/types";

const MODES: { mode: RetrievalMode; label: string; layer: number }[] = [
  { mode: "bm25", label: "Keyword only", layer: 8 },
  { mode: "vector", label: "Vector only", layer: 13 },
  { mode: "hybrid", label: "Hybrid", layer: 1 },
  { mode: "vector_rerank", label: "Vector + rerank", layer: 3 },
  { mode: "hybrid_rerank", label: "Hybrid + rerank", layer: 4 },
];
const modeLabel = (mode: RetrievalMode) => MODES.find((m) => m.mode === mode)?.label ?? mode;

const SPLITS: Record<string, string> = {
  recursive: "Split by structure",
  fixed: "Split at a fixed size",
  semantic: "Split by meaning",
};

/** How often the right article came first, for every way of splitting and searching. */
function FirstPlace({ bench }: { bench: Benchmark }) {
  const splits = [...new Set(bench.results.map((r) => r.chunking))].sort(
    (a, b) => Number(b === "recursive") - Number(a === "recursive"),
  );
  return (
    <div className="grid grid-cols-1 gap-x-12 gap-y-10 lg:grid-cols-[1.6fr_1fr]">
      {splits.map((split, i) => (
        <figure key={split} className={cx(i === 0 && "lg:row-span-2")}>
          <figcaption className="mb-3 font-semibold">
            {SPLITS[split] ?? split}
            {i === 0 && <span className="text-soft font-normal">, used by the demo</span>}
          </figcaption>
          <ul className={cx("flex flex-col", i === 0 ? "gap-3" : "gap-1.5")}>
            {MODES.map(({ mode, label, layer }) => {
              const value = bench.results.find((r) => r.chunking === split && r.mode === mode)
                ?.metrics["hit@1"];
              if (value == null) return null;
              return (
                <li key={mode} className="grid grid-cols-[8.5rem_1fr] items-center gap-3">
                  <span className="text-[15px]">{label}</span>
                  <span className="flex items-center gap-2.5">
                    <span
                      className={cx("border-ink rounded-sm border", i === 0 ? "h-9" : "h-5")}
                      style={{ ...layerStyle(layer), width: `${value * 82}%` }}
                    />
                    <span
                      className={cx("font-semibold tabular-nums", i === 0 ? "text-lg" : "text-sm")}
                    >
                      {pct(value)}
                    </span>
                  </span>
                </li>
              );
            })}
          </ul>
        </figure>
      ))}
    </div>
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
    <section className="flex max-w-[760px] flex-col gap-3">
      <h2 className="text-2xl">When is a cached answer safe to reuse?</h2>
      <p>
        {cache.paraphrase_pairs} pairs of questions mean the same and should share an answer.{" "}
        {cache.near_miss_pairs} only look alike, such as Supreme Court and High Court, and must not.
        Lookalikes score up to {num(cache.near_miss_similarity_max)} while true pairs go as low as{" "}
        {num(cache.paraphrase_similarity_min)}, so similarity alone can&rsquo;t tell them apart. The
        cache also needs the same names and numbers in both.
      </p>
      <svg
        viewBox={`0 0 ${w} ${h}`}
        className="w-full"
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
                  rx={3}
                  className="fill-evidence"
                />
              )}
              <text x={x(i)} y={h - 8} textAnchor="middle" className="fill-soft text-[11px]">
                {r.threshold.toFixed(2)}
              </text>
              <text
                x={x(i)}
                y={10}
                textAnchor="middle"
                className={cx("text-[11px] font-semibold", falseHits ? "fill-fail" : "fill-pass")}
              >
                {falseHits}
              </text>
            </g>
          );
        })}
        <path
          d={path((r) => r.hit_rate_on_paraphrases)}
          fill="none"
          stroke="#4d5c58"
          strokeDasharray="4 4"
          strokeWidth={1.5}
        />
        <path
          d={path((r) => r.guarded?.hit_rate_on_paraphrases ?? 0)}
          fill="none"
          stroke="#16211f"
          strokeWidth={2.5}
        />
        {rows.map((r, i) => (
          <circle
            key={r.threshold}
            cx={x(i)}
            cy={y(r.guarded?.hit_rate_on_paraphrases ?? 0)}
            r={3}
            fill="#16211f"
          />
        ))}
      </svg>
      <ul className="text-soft flex flex-wrap gap-x-6 gap-y-1 text-sm">
        <li className="flex items-center gap-2">
          <span className="bg-ink h-0.5 w-6" /> Answers reused, names and numbers matching
        </li>
        <li className="flex items-center gap-2">
          <span className="border-soft w-6 border-t-2 border-dashed" /> Similarity alone
        </li>
        <li>Top row: wrong answers reused</li>
      </ul>
      {recommended != null && (
        <p className="text-soft text-[15px]">
          {recommended.toFixed(2)} reuses the most answers with no wrong ones on this set. The live
          setting is stricter, 0.95.
          {cache.lookup &&
            ` Finding a match among ${cache.lookup.entries.toLocaleString()} answers takes ${ms(cache.lookup.p50_ms)}.`}
        </p>
      )}
    </section>
  );
}

function BenchmarkView({ bench }: { bench: Benchmark }) {
  const find = (chunking: string, mode: RetrievalMode) =>
    bench.results.find((r) => r.chunking === chunking && r.mode === mode)?.metrics;
  const base = find("recursive", "vector");
  const best = find("recursive", "hybrid_rerank");
  const lift = base?.mrr && best?.mrr ? (best.mrr - base.mrr) / base.mrr : null;
  return (
    <div className="flex flex-col gap-16">
      <section className="flex flex-col gap-6">
        <div>
          <h2 className="text-2xl">How often the right article comes first</h2>
          <p className="text-soft">
            {best?.n_answerable ?? "–"} questions with a known answer in the Constitution.
          </p>
        </div>
        <FirstPlace bench={bench} />
        <Facts
          items={[
            { label: `Right article in the top ${best?.k ?? 5}`, value: pct(best?.["hit@k"]) },
            {
              label: "Mean reciprocal rank",
              value: num(best?.mrr),
              note:
                lift == null
                  ? undefined
                  : `${lift >= 0 ? "+" : ""}${(lift * 100).toFixed(1)}% on vector only`,
            },
            {
              label: "Typical search time",
              value: ms(best?.latency_p50_ms),
              note: "reranking on two CPU cores",
            },
          ]}
        />
      </section>
      <section>
        <h2 className="mb-3 text-2xl">All results</h2>
        <div className="overflow-x-auto">
          <table className="w-full min-w-[720px] text-left text-[15px] tabular-nums">
            <thead className="border-ink border-b-2">
              <tr>
                {[
                  "Split",
                  "Search",
                  "First",
                  `Top ${best?.k ?? 5}`,
                  "Recall",
                  "MRR",
                  "Precision",
                  "Median",
                  "95th pct",
                ].map((h, i) => (
                  <th key={h} className={cx("py-2 pr-4 font-semibold", i > 1 && "text-right")}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {bench.results.map((r) => (
                <tr
                  key={`${r.chunking}-${r.mode}`}
                  className={cx(
                    "border-line border-b",
                    r.metrics === best && "bg-evidence/40 font-semibold",
                  )}
                >
                  <td className="py-1.5 pr-4 pl-1">{r.chunking}</td>
                  <td className="pr-4">{modeLabel(r.mode)}</td>
                  {[
                    pct(r.metrics["hit@1"], 1),
                    pct(r.metrics["hit@k"], 1),
                    pct(r.metrics["recall@k"], 1),
                    num(r.metrics.mrr),
                    num(r.metrics.context_precision),
                    ms(r.metrics.latency_p50_ms),
                    ms(r.metrics.latency_p95_ms),
                  ].map((value, i) => (
                    <td key={i} className="pr-4 text-right">
                      {value}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p className="text-soft mt-3 max-w-[90ch] text-sm">
          Measured {ago(bench.generated_at)} at commit{" "}
          <span className="font-mono">{bench.git_sha?.slice(0, 8) ?? "unknown"}</span> with{" "}
          {Object.values(bench.models).join(", ")}.
        </p>
      </section>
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
      <label className="flex items-center gap-2 text-[15px]">
        <input
          type="checkbox"
          checked={failuresOnly}
          onChange={(e) => setFailuresOnly(e.target.checked)}
        />
        Only failed questions
      </label>
      {cases.length === 0 && <p className="text-soft">None failed.</p>}
      {cases.map((c) => (
        <div key={c.case_id} className="border-line border-t pt-3">
          <div className="flex items-start justify-between gap-3">
            <p>{c.question}</p>
            <Status tone={c.passed ? "good" : c.passed === false ? "bad" : "neutral"}>
              {c.passed ? "Passed" : c.passed === false ? "Failed" : "Not scored"}
            </Status>
          </div>
          <p className="text-soft mt-1 text-sm">
            Expected {c.expected_sources.length ? c.expected_sources.join(", ") : "no answer"},
            found{" "}
            {c.retrieved
              .slice(0, 3)
              .map((r) => (r.heading ?? r.document).split(".")[0])
              .join(", ") || "nothing"}
          </p>
          {c.answer && <p className="mt-1 text-[15px]">{c.answer}</p>}
        </div>
      ))}
    </div>
  );
}

function Runs({ runs }: { runs: EvalRun[] }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <section className="mt-16 overflow-x-auto">
      <h2 className="mb-3 text-2xl">Earlier runs</h2>
      <table className="w-full min-w-[640px] text-left text-[15px] tabular-nums">
        <thead className="border-ink border-b-2">
          <tr>
            {["When", "Config", "Chunking", "Cases", "hit@1", "MRR", "Faithfulness", "Commit"].map(
              (h) => (
                <th key={h} className="py-2 pr-4 font-semibold">
                  {h}
                </th>
              ),
            )}
          </tr>
        </thead>
        <tbody>
          {runs.map((r) => (
            <tr
              key={r.id}
              onClick={() => setOpen(open === r.id ? null : r.id)}
              className={cx(
                "border-line hover:bg-tint cursor-pointer border-b",
                open === r.id && "bg-tint",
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
    </section>
  );
}

export function Evals() {
  const bench = useQuery({ queryKey: ["benchmark"], queryFn: api.benchmark, retry: false });
  const runs = useQuery({ queryKey: ["eval-runs"], queryFn: api.evalRuns });
  return (
    <Page>
      <PageTitle title="Retrieval quality">
        Each way of splitting and searching the documents, scored on the same hand-checked questions
        about the Constitution of India. These are the figures from the last benchmark run,
        unedited.
      </PageTitle>
      {bench.isLoading ? (
        <Spinner />
      ) : bench.data ? (
        <BenchmarkView bench={bench.data} />
      ) : (
        <Empty title="No benchmark yet">
          Run <span className="font-mono">python -m strata.evals benchmark</span> in apps/api, then
          reload this page.
        </Empty>
      )}
      {bench.data?.replay && (
        <section className="mt-16">
          <h2 className="mb-3 text-2xl">Whole answers, replayed</h2>
          {Object.entries(bench.data.replay).map(([mode, row]) => (
            <p key={mode}>
              {mode}: {row.requests} requests, {pct(row.hit_rate)} from the cache, {ms(row.p50_ms)}{" "}
              median, {ms(row.p95_ms)} at the 95th percentile, ${row.usd_per_query.toFixed(6)} each
            </p>
          ))}
        </section>
      )}
      <ErrorNote error={runs.error} />
      {runs.data?.length ? <Runs runs={runs.data} /> : null}
    </Page>
  );
}
