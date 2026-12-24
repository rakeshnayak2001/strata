"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";

import { Hero } from "@/components/landing/hero";
import { CopyButton } from "@/components/ui/primitives";
import { api, useApiUrl } from "@/lib/api";
import { pct } from "@/lib/format";
import { layerStyle } from "@/lib/layers";
import type { RetrievalMode } from "@/lib/types";

const GITHUB = "https://github.com/rakeshnayak2001/strata";
const WRAP = "mx-auto max-w-[1240px] px-5 md:px-8";
const HEADING = "text-[clamp(2.1rem,4.6vw,3.6rem)] leading-[1.02] tracking-[-0.03em]";
const LINK = "font-semibold underline underline-offset-4 hover:decoration-2";

const SEARCHES: { mode: RetrievalMode; label: string; layer: number }[] = [
  { mode: "bm25", label: "Matching words", layer: 8 },
  { mode: "vector", label: "Matching meaning", layer: 13 },
  { mode: "hybrid", label: "Both, merged", layer: 1 },
  { mode: "hybrid_rerank", label: "Both, then reread", layer: 4 },
];

/** Drawn from the benchmark file the API serves, so it can't drift from the real run. */
function Searches() {
  const bench = useQuery({ queryKey: ["benchmark"], queryFn: api.benchmark, retry: false });
  const rows = bench.data?.results.filter((r) => r.chunking === "recursive") ?? [];
  if (!rows.length) return null;
  return (
    <figure className="mt-10">
      <ul className="flex flex-col gap-3">
        {SEARCHES.map(({ mode, label, layer }) => {
          const value = rows.find((r) => r.mode === mode)?.metrics["hit@1"];
          if (value == null) return null;
          return (
            <li key={mode} className="flex items-center gap-4">
              <span
                className="border-ink flex h-14 min-w-fit items-center rounded-sm border-2 md:h-16"
                style={{ ...layerStyle(layer), width: `${value * 86}%` }}
              >
                <span className="bg-ground ml-3 rounded-sm px-2 py-0.5 font-semibold whitespace-nowrap">
                  {label}
                </span>
              </span>
              <span className="font-sign text-2xl font-extrabold tabular-nums">{pct(value)}</span>
            </li>
          );
        })}
      </ul>
      <figcaption className="text-soft mt-4 max-w-[70ch]">
        How often the right article came first, over {rows[0].metrics.n_answerable} hand-checked
        questions.{" "}
        <Link href="/app/evals" className={LINK}>
          See every result
        </Link>
      </figcaption>
    </figure>
  );
}

export function Landing() {
  const apiUrl = useApiUrl();
  const config = JSON.stringify({ mcpServers: { strata: { url: `${apiUrl}/mcp/` } } }, null, 2);
  return (
    <>
      <header className={`${WRAP} flex items-center justify-between gap-6 py-5`}>
        <Link href="/" className="font-sign text-3xl leading-none font-extrabold tracking-tight">
          Strata
        </Link>
        <nav aria-label="Main" className="flex items-center gap-5 text-[17px] md:gap-8">
          <Link href="/app/explore" className="hover:underline max-sm:hidden">
            Explore
          </Link>
          <Link href="/app/evals" className="hover:underline max-sm:hidden">
            Evals
          </Link>
          <a href={GITHUB} className="hover:underline">
            Source
          </a>
          <Link href="/app/chat" className={LINK}>
            Open the app
          </Link>
        </nav>
      </header>

      <main>
        <Hero />

        <section className="bg-ink text-white">
          <div className={`${WRAP} pt-6 pb-24 md:pb-32`}>
            <h2 className={`${HEADING} max-w-[20ch]`}>Below the last layer, it stops</h2>
            <p className="mt-5 max-w-[50ch] text-lg md:text-xl">
              Most assistants fill a gap with a guess. Strata has a rule instead: a sentence needs a
              passage that supports it. If none of the documents do, the answer is that they
              don&rsquo;t say.
            </p>
          </div>
        </section>

        <section style={{ backgroundColor: "#34b2c9" }}>
          <div
            className={`${WRAP} grid items-center gap-x-14 gap-y-10 py-20 md:py-28 lg:grid-cols-[5fr_7fr]`}
          >
            <div>
              <h2 className={HEADING}>Ask out loud. Cut it off.</h2>
              <p className="mt-5 max-w-[48ch] text-lg">
                Hold the button and talk. Strata reads back only sentences that passed the check,
                and names the article as it goes. Start talking again and it stops to listen, with
                your last question still in mind.
              </p>
              <p className="mt-4 max-w-[48ch] text-lg">
                Speech runs on open models on the same server. Your voice isn&rsquo;t stored.
              </p>
              <p className="mt-6 text-lg">
                <Link href="/app/chat" className={LINK}>
                  Try it by voice
                </Link>
              </p>
            </div>
            <video
              src="/voice.mp4"
              poster="/voice.jpg"
              controls
              playsInline
              preload="none"
              aria-label="Recording with sound: a spoken question, an interruption and a follow-up"
              className="border-ink bg-ground w-full rounded-lg border-2"
            />
          </div>
        </section>

        <section className={`${WRAP} py-20 md:py-28`}>
          <h2 className={`${HEADING} max-w-[18ch]`}>Two searches, then a closer read</h2>
          <p className="mt-5 max-w-[50ch] text-lg">
            One search matches meaning, the other matches words, because &ldquo;Article 21A&rdquo;
            has no synonym. A second model then reads the best candidates against the question and
            puts them in order.
          </p>
          <Searches />
        </section>

        <section style={{ backgroundColor: "#b9e4bb" }}>
          <div
            className={`${WRAP} grid items-start gap-x-14 gap-y-10 py-20 md:py-28 lg:grid-cols-[7fr_5fr]`}
          >
            <div className="bg-ink relative min-w-0 rounded-lg text-white lg:order-first">
              <pre className="overflow-x-auto p-6 pr-24 font-mono text-[15px] leading-relaxed">
                {config}
              </pre>
              <div className="text-ink absolute top-4 right-4">
                <CopyButton text={config} />
              </div>
            </div>
            <div className="max-lg:order-first">
              <h2 className={HEADING}>Your AI agent can ask too</h2>
              <p className="mt-5 max-w-[48ch] text-lg">
                Strata is an MCP server. Paste this into Cursor and the model can search the same
                collections and get the same checked answers.
              </p>
              <p className="mt-6 text-lg">
                <Link href="/app/connect" className={LINK}>
                  Set up Claude Desktop or another client
                </Link>
              </p>
            </div>
          </div>
        </section>
      </main>

      <footer className={`${WRAP} grid gap-x-14 gap-y-8 py-16 text-lg md:grid-cols-[5fr_7fr]`}>
        <p className="font-sign text-3xl leading-tight font-extrabold">
          Designed and built by Rakesh Nayak
        </p>
        <div className="flex flex-col gap-4">
          <p className="max-w-[56ch]">
            FastAPI, LangGraph and Postgres behind a Next.js app. Every choice is written down,
            including the experiments that failed.
          </p>
          <p className="flex flex-wrap gap-x-7 gap-y-2">
            <a href={GITHUB} className={LINK}>
              Source code
            </a>
            <a href={`${GITHUB}/blob/main/docs/DESIGN_DECISIONS.md`} className={LINK}>
              Design decisions
            </a>
            <Link href="/app/traces" className={LINK}>
              Traces
            </Link>
          </p>
        </div>
      </footer>
    </>
  );
}
