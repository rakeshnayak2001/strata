"use client";

import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import Link from "next/link";
import { useRef } from "react";

import { BlueprintReveal } from "@/components/effects/blueprint-reveal";
import { ExplodedPipeline } from "@/components/effects/exploded-pipeline";
import { LetterPortal } from "@/components/effects/letter-portal";
import { SmoothScroll } from "@/components/effects/smooth-scroll";
import { AppPreview } from "@/components/landing/app-preview";
import { CopyButton } from "@/components/ui/primitives";
import { api, useApiUrl } from "@/lib/api";
import { num, pct } from "@/lib/format";
import { useAnimatedScene } from "@/lib/motion";

const ParticleHero = dynamic(() => import("@/components/effects/particle-hero"), { ssr: false });

const GITHUB = "https://github.com/rakeshnayak2001/strata";

const FEATURES = [
  {
    title: "Hybrid retrieval",
    body: "pgvector and Postgres full-text search run side by side, fused with Reciprocal Rank Fusion and reranked by a cross-encoder.",
  },
  {
    title: "A critic that says no",
    body: "Every claim is checked against the passage it cites. If the documents don't support an answer, Strata abstains instead of guessing.",
  },
  {
    title: "An MCP server",
    body: "Your collections become tools for Claude Desktop, Cursor or any MCP client, over stdio or Streamable HTTP.",
  },
  {
    title: "Evals in CI",
    body: "A hand-checked golden set scores every retrieval config. CI fails if quality drops below the gate.",
  },
  {
    title: "Traces for every answer",
    body: "Each agent node, model call and retrieval stage, with timings, tokens, cost and the chunks it saw.",
  },
  {
    title: "A semantic cache",
    body: "A cache reuses verified answers when meaning and key terms match.",
  },
];

function Numbers() {
  const bench = useQuery({ queryKey: ["benchmark"], queryFn: api.benchmark, retry: false });
  const results = bench.data?.results ?? [];
  const find = (mode: string) =>
    results.find((r) => r.chunking === "recursive" && r.mode === mode)?.metrics;
  const vector = find("vector");
  const best = find("hybrid_rerank");
  const cache = bench.data?.cache;
  const safe = cache?.thresholds.find((t) => t.threshold === cache.recommended_threshold);
  if (!vector || !best) return null;
  const lift = vector.mrr && best.mrr ? ((best.mrr - vector.mrr) / vector.mrr) * 100 : null;
  return (
    <section className="mx-auto max-w-7xl px-6 py-28 md:px-10">
      <p className="text-muted font-mono text-xs tracking-[0.3em] uppercase">Retrieval quality</p>
      <h2 className="mt-4 max-w-3xl font-serif text-5xl leading-[0.95] md:text-6xl">
        Numbers from the <em className="text-amber">last benchmark run.</em>
      </h2>
      <div className="mt-12 grid gap-px overflow-hidden rounded-3xl border border-[var(--color-line)] bg-[var(--color-line)] sm:grid-cols-2 lg:grid-cols-4">
        {[
          [pct(best["hit@1"]), "right source ranked first", `vector only: ${pct(vector["hit@1"])}`],
          [
            lift == null ? "–" : `${lift >= 0 ? "+" : ""}${lift.toFixed(0)}%`,
            "MRR vs vector-only",
            `${num(vector.mrr)} → ${num(best.mrr)}`,
          ],
          [pct(best["hit@k"]), `found in the top ${best.k}`, `${best.n_answerable} questions`],
          safe?.guarded
            ? [
                pct(safe.guarded.hit_rate_on_paraphrases),
                "of paraphrases served from cache",
                `${safe.guarded.false_hits} false hits on near-misses at ${safe.threshold.toFixed(2)}`,
              ]
            : ["–", "cache", ""],
        ].map(([value, label, hint]) => (
          <div key={label} className="bg-ink flex flex-col gap-2 p-8">
            <p className="font-serif text-6xl">{value}</p>
            <p className="text-sm">{label}</p>
            <p className="text-muted font-mono text-[11px]">{hint}</p>
          </div>
        ))}
      </div>
      <Link href="/app/evals" className="text-muted hover:text-amber mt-6 inline-block text-sm">
        See every configuration →
      </Link>
    </section>
  );
}

export function Landing() {
  const hero = useRef<HTMLElement>(null);
  const animated = useAnimatedScene();
  const apiUrl = useApiUrl();
  const mcpConfig = JSON.stringify(
    {
      mcpServers: {
        strata: { url: `${apiUrl}/mcp/`, headers: { Authorization: "Bearer sk_strata_…" } },
      },
    },
    null,
    2,
  );

  return (
    <div className="overflow-x-clip">
      <SmoothScroll />
      <header className="fixed inset-x-0 top-0 z-50 mix-blend-difference">
        <nav className="mx-auto flex max-w-7xl items-center justify-between px-6 py-5 md:px-10">
          <Link href="/" className="font-serif text-2xl">
            Strata<span className="text-amber">.</span>
          </Link>
          <div className="flex items-center gap-6 text-sm">
            <Link href="/app/evals" className="hidden sm:inline">
              Evals
            </Link>
            <a href={GITHUB} className="hidden sm:inline">
              GitHub
            </a>
            <Link href="/app/chat" className="rounded-full border border-white/60 px-4 py-1.5">
              Try the demo
            </Link>
          </div>
        </nav>
      </header>

      {/* Hero: particle strata */}
      <section ref={hero} className="relative h-dvh min-h-[740px]">
        <div className="hero-art absolute inset-0">
          {animated ? (
            <ParticleHero eventSource={hero} />
          ) : (
            <svg
              aria-hidden="true"
              className="absolute top-[8%] right-[6%] w-[48%] max-w-[680px]"
              viewBox="0 0 500 410"
            >
              {Array.from({ length: 9 }, (_, i) => (
                <g key={i} transform={"translate(0 " + (152 - 19 * i) + ")"}>
                  <path
                    d="M22 105 275 10 478 115 225 224Z"
                    stroke={i % 3 === 0 ? "#e0a85a" : "#ede8df"}
                    strokeDasharray="1 3"
                    strokeWidth="2"
                    fill="#151311"
                  />
                  <path
                    d="M105 106 278 40 M124 116 297 50 M143 126 316 60 M163 136 253 102"
                    stroke="#e0a85a"
                    strokeDasharray="1 3"
                    strokeWidth="4"
                  />
                </g>
              ))}
            </svg>
          )}
        </div>
        <div className="pointer-events-none relative mx-auto flex h-full max-w-7xl flex-col justify-end px-6 pb-16 md:px-10 md:pb-20">
          <p className="text-muted font-mono text-xs tracking-[0.3em] uppercase">
            Agentic RAG · MCP server · Evals
          </p>
          <h1 className="mt-5 max-w-4xl font-serif text-[clamp(2.9rem,12vw,5rem)] leading-[0.96] lg:max-w-[57%] lg:text-[min(8.2vw,7.6rem)]">
            Every document, broken down to <em className="text-amber">what matters.</em>
          </h1>
          <div className="mt-8 flex flex-wrap items-end justify-between gap-6">
            <p className="text-muted max-w-xl text-base md:text-lg">
              Search your documents, check each claim against its source, and share the same
              knowledge with AI agents through MCP.
            </p>
            <div className="pointer-events-auto flex flex-wrap gap-3">
              <Link
                href="/app/chat"
                className="bg-amber text-ink rounded-full px-6 py-3 font-medium"
              >
                Ask the Constitution
              </Link>
              <a href={GITHUB} className="border-line rounded-full border px-6 py-3">
                Source
              </a>
            </div>
          </div>
          <p className="text-muted mt-10 hidden font-mono text-[11px] md:block">
            {animated && "Move your cursor through the pages ↑"}
          </p>
        </div>
      </section>

      <ExplodedPipeline />

      {/* Features */}
      <section className="mx-auto max-w-7xl px-6 py-28 md:px-10">
        <p className="text-muted font-mono text-xs tracking-[0.3em] uppercase">What you get</p>
        <h2 className="mt-4 max-w-3xl font-serif text-5xl leading-[0.95] md:text-6xl">
          Answers with <em className="text-amber">receipts.</em>
        </h2>
        <div className="mt-14 grid gap-px overflow-hidden rounded-3xl border border-[var(--color-line)] bg-[var(--color-line)] md:grid-cols-3">
          {FEATURES.map((f, i) => (
            <div key={f.title} className="bg-ink flex flex-col gap-3 p-8">
              <span className="text-amber font-mono text-xs">{String(i + 1).padStart(2, "0")}</span>
              <h3 className="font-serif text-3xl">{f.title}</h3>
              <p className="text-muted text-sm leading-relaxed">{f.body}</p>
            </div>
          ))}
        </div>
      </section>

      {/* Architecture: blueprint lens */}
      <section className="mx-auto max-w-7xl px-6 py-20 md:px-10">
        <div className="mb-10 flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="text-muted font-mono text-xs tracking-[0.3em] uppercase">Architecture</p>
            <h2 className="mt-4 font-serif text-5xl leading-[0.95] md:text-6xl">
              We drew it. <em className="text-amber">You use it.</em>
            </h2>
          </div>
          <p className="text-muted max-w-sm text-sm">
            Move the lens over the drawing to see the product underneath.
          </p>
        </div>
        <BlueprintReveal>
          <AppPreview />
        </BlueprintReveal>
      </section>

      <Numbers />

      {/* MCP */}
      <section className="mx-auto grid max-w-7xl items-center gap-12 px-6 py-28 md:grid-cols-2 md:px-10">
        <div>
          <p className="text-muted font-mono text-xs tracking-[0.3em] uppercase">
            Model Context Protocol
          </p>
          <h2 className="mt-4 font-serif text-5xl leading-[0.95] md:text-6xl">
            Your docs, as a tool <em className="text-amber">any agent can use.</em>
          </h2>
          <p className="text-muted mt-6 max-w-md">
            Paste this into Cursor (or use the Connect page for Claude Desktop) and the model gets
            <span className="text-paper font-mono"> search_knowledge</span>,
            <span className="text-paper font-mono"> ask</span> and
            <span className="text-paper font-mono"> ingest_url</span>, backed by the same retrieval
            and critic as this site.
          </p>
        </div>
        <div className="relative">
          <pre className="border-line bg-ink-soft overflow-x-auto rounded-2xl border p-6 font-mono text-xs leading-relaxed">
            {mcpConfig}
          </pre>
          <div className="absolute top-4 right-4">
            <CopyButton text={mcpConfig} />
          </div>
        </div>
      </section>

      <LetterPortal>
        <div className="flex flex-col items-center gap-6 px-6 text-center">
          <p className="text-paper/80 font-mono text-xs tracking-[0.3em] uppercase">
            You&rsquo;re in
          </p>
          <h2 className="font-serif text-5xl leading-[0.95] md:text-7xl">
            Ask a question. <em className="text-amber">Check the answer.</em>
          </h2>
          <div className="flex flex-wrap justify-center gap-3">
            <Link href="/app/chat" className="bg-amber text-ink rounded-full px-6 py-3 font-medium">
              Open the demo
            </Link>
            <Link
              href="/app/explore"
              className="bg-ink/60 rounded-full border border-white/30 px-6 py-3"
            >
              Fly through the vectors
            </Link>
          </div>
        </div>
      </LetterPortal>

      <footer className="border-line border-t">
        <div className="text-muted mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-10 text-sm md:px-10">
          <p>
            Built by <span className="text-paper">Rakesh Nayak</span> · FastAPI, LangGraph,
            pgvector, Next.js, three.js
          </p>
          <div className="flex gap-5">
            <a href={GITHUB} className="hover:text-paper">
              GitHub
            </a>
            <Link href="/app" className="hover:text-paper">
              Workspace
            </Link>
          </div>
        </div>
      </footer>
    </div>
  );
}
