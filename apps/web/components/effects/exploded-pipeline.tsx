"use client";

/**
 * Exploded view: the RAG pipeline as one assembled object (a stack of
 * plates, like a watch movement) that separates along its axis as you
 * scroll, each part labelled. Scrolling back reassembles it.
 *
 * Built with CSS 3D transforms. ScrollTrigger only writes one CSS variable
 * (--p, 0..1) on the stage; every plate derives its own transform from it,
 * so no React renders happen while scrolling.
 */

import gsap from "gsap";
import { ScrollTrigger } from "gsap/ScrollTrigger";
import { useEffect, useRef, useState, type CSSProperties } from "react";

import { cx } from "@/lib/format";
import { useReducedMotion } from "@/lib/motion";

const PARTS = [
  {
    name: "Parser",
    note: "PDF, DOCX, Markdown and web pages become headings and paragraphs.",
    look: "grid",
  },
  {
    name: "Chunker",
    note: "Recursive by heading, fixed windows, or semantic breakpoints.",
    look: "slices",
  },
  {
    name: "Embedder",
    note: "768-dim vectors, each chunk embedded with its heading path.",
    look: "dots",
  },
  {
    name: "Vector + BM25",
    note: "pgvector HNSW and Postgres full-text search, side by side.",
    look: "rings",
  },
  {
    name: "Fusion",
    note: "Reciprocal Rank Fusion merges both rankings without tuning.",
    look: "cross",
  },
  { name: "Reranker", note: "A cross-encoder reads query and passage together.", look: "gear" },
  { name: "Generator", note: "Streams an answer that cites every sentence.", look: "lines" },
  { name: "Critic", note: "Checks each claim against its source, or abstains.", look: "check" },
] as const;

function Plate({ look, index }: { look: (typeof PARTS)[number]["look"]; index: number }) {
  const accent = index === PARTS.length - 1 || index === 5;
  const base = cx(
    "absolute inset-0 rounded-full border",
    accent ? "border-amber/80" : "border-paper/40",
  );
  return (
    <div className={cx(base, "bg-ink/85 overflow-hidden")}>
      {look === "grid" && (
        <div className="absolute inset-6 rounded-full bg-[linear-gradient(var(--color-line)_1px,transparent_1px),linear-gradient(90deg,var(--color-line)_1px,transparent_1px)] bg-[size:14px_14px]" />
      )}
      {look === "slices" && (
        <div className="absolute inset-0 bg-[repeating-conic-gradient(from_0deg,transparent_0deg_20deg,rgba(237,232,223,0.12)_20deg_22deg)]" />
      )}
      {look === "dots" && (
        <div className="absolute inset-5 rounded-full bg-[radial-gradient(rgba(237,232,223,0.5)_1px,transparent_1.5px)] bg-[size:10px_10px]" />
      )}
      {look === "rings" && (
        <>
          <div className="border-paper/30 absolute inset-8 rounded-full border" />
          <div className="border-paper/30 absolute inset-16 rounded-full border" />
          <div className="border-amber/50 absolute inset-24 rounded-full border" />
        </>
      )}
      {look === "cross" && (
        <div className="absolute inset-0 bg-[conic-gradient(from_45deg,transparent_0_25%,rgba(224,168,90,0.18)_0_50%,transparent_0_75%,rgba(224,168,90,0.18)_0)]" />
      )}
      {look === "gear" && (
        <div className="border-amber/70 absolute inset-4 rounded-full border-[6px] border-dashed" />
      )}
      {look === "lines" && (
        <div className="absolute inset-x-10 inset-y-14 bg-[repeating-linear-gradient(transparent_0_8px,rgba(237,232,223,0.25)_8px_10px)]" />
      )}
      {look === "check" && (
        <div className="text-amber absolute inset-0 flex items-center justify-center font-serif text-7xl">
          ✓
        </div>
      )}
    </div>
  );
}

export function ExplodedPipeline() {
  const section = useRef<HTMLElement>(null);
  const stage = useRef<HTMLDivElement>(null);
  const reduced = useReducedMotion();
  const [active, setActive] = useState(reduced ? PARTS.length - 1 : -1);

  useEffect(() => {
    const el = stage.current;
    if (!el || !section.current) return;
    if (reduced) {
      el.style.setProperty("--p", "1");
      return;
    }
    gsap.registerPlugin(ScrollTrigger);
    const trigger = ScrollTrigger.create({
      trigger: section.current,
      start: "top top",
      end: "bottom bottom",
      scrub: 0.6,
      onUpdate: (self) => {
        // Hold assembled for the first 10%, fully exploded for the last 15%.
        const p = gsap.utils.clamp(0, 1, (self.progress - 0.1) / 0.75);
        el.style.setProperty("--p", p.toFixed(4));
        setActive(p <= 0.02 ? -1 : Math.min(PARTS.length - 1, Math.floor(p * PARTS.length)));
      },
    });
    return () => trigger.kill();
  }, [reduced]);

  return (
    <section ref={section} className={cx("relative", reduced ? "py-24" : "h-[320vh]")}>
      <div className={cx("flex items-center overflow-hidden", reduced ? "" : "sticky top-0 h-dvh")}>
        <div className="mx-auto grid w-full max-w-7xl items-center gap-10 px-6 md:grid-cols-[1fr_1.1fr] md:px-10">
          <div className="relative z-10 flex flex-col gap-6">
            <p className="text-muted font-mono text-xs tracking-[0.3em] uppercase">How it works</p>
            <h2 className="font-serif text-5xl leading-[0.95] md:text-7xl">
              Every part, <em className="text-amber">on show.</em>
            </h2>
            <ol className="flex flex-col gap-2.5">
              {PARTS.map((part, i) => (
                <li
                  key={part.name}
                  className={cx(
                    "grid grid-cols-[28px_1fr] gap-2 transition-all duration-500",
                    i <= active ? "opacity-100" : "opacity-25",
                  )}
                >
                  <span
                    className={cx("font-mono text-xs", i === active ? "text-amber" : "text-muted")}
                  >
                    {String(i + 1).padStart(2, "0")}
                  </span>
                  <span>
                    <span className="text-sm">{part.name}</span>
                    <span
                      className={cx(
                        "text-muted block overflow-hidden text-xs transition-all duration-500",
                        i === active || reduced ? "max-h-10" : "max-h-0",
                      )}
                    >
                      {part.note}
                    </span>
                  </span>
                </li>
              ))}
            </ol>
          </div>
          <div className="relative h-[60vh] min-h-[380px] [perspective:1600px]">
            <div
              ref={stage}
              className="absolute top-1/2 left-1/2 [transform-style:preserve-3d]"
              style={
                {
                  "--p": 0,
                  transform: "translate(-50%,-50%) rotateX(58deg) rotateZ(-36deg)",
                } as CSSProperties
              }
            >
              {PARTS.map((part, i) => {
                const offset = i - (PARTS.length - 1) / 2;
                return (
                  <div
                    key={part.name}
                    className="absolute size-[220px] md:size-[300px]"
                    style={{
                      left: "50%",
                      top: "50%",
                      transform: `translate(-50%,-50%) translateZ(calc(${-offset} * (14px + var(--p) * 62px))) rotateZ(calc(var(--p) * ${offset * 9}deg))`,
                    }}
                  >
                    <Plate look={part.look} index={i} />
                  </div>
                );
              })}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
