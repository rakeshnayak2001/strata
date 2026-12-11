"use client";

/**
 * Blueprint reveal: the architecture drawn as a white-on-blue technical
 * drawing. A round lens follows the cursor and wipes the blueprint away to
 * show the working product underneath. The lens is a CSS mask driven by two
 * custom properties, so moving it never re-renders React.
 */

import { useRef, type CSSProperties, type ReactNode } from "react";

function Box({
  x,
  y,
  w,
  h,
  label,
  sub,
}: {
  x: number;
  y: number;
  w: number;
  h: number;
  label: string;
  sub?: string;
}) {
  return (
    <g>
      <rect x={x} y={y} width={w} height={h} rx={6} fill="none" stroke="white" strokeWidth={1.5} />
      <rect
        x={x + 4}
        y={y + 4}
        width={w - 8}
        height={h - 8}
        rx={4}
        fill="none"
        stroke="white"
        strokeOpacity={0.25}
      />
      <text
        x={x + w / 2}
        y={y + h / 2 - (sub ? 4 : -4)}
        textAnchor="middle"
        fill="white"
        fontFamily="var(--font-jetbrains-mono)"
        fontSize={13}
      >
        {label}
      </text>
      {sub && (
        <text
          x={x + w / 2}
          y={y + h / 2 + 14}
          textAnchor="middle"
          fill="white"
          fillOpacity={0.6}
          fontFamily="var(--font-jetbrains-mono)"
          fontSize={10}
        >
          {sub}
        </text>
      )}
    </g>
  );
}

function Arrow({ d, label, lx, ly }: { d: string; label?: string; lx?: number; ly?: number }) {
  return (
    <g>
      <path d={d} fill="none" stroke="white" strokeWidth={1.2} markerEnd="url(#arrow)" />
      {label && (
        <text
          x={lx}
          y={ly}
          fill="white"
          fillOpacity={0.7}
          fontFamily="var(--font-jetbrains-mono)"
          fontSize={10}
        >
          {label}
        </text>
      )}
    </g>
  );
}

function Blueprint() {
  return (
    <svg
      viewBox="0 0 960 540"
      className="size-full"
      preserveAspectRatio="xMidYMid slice"
      aria-hidden
    >
      <defs>
        <pattern id="minor" width="16" height="16" patternUnits="userSpaceOnUse">
          <path d="M16 0H0V16" fill="none" stroke="white" strokeOpacity={0.08} />
        </pattern>
        <pattern id="major" width="80" height="80" patternUnits="userSpaceOnUse">
          <rect width="80" height="80" fill="url(#minor)" />
          <path d="M80 0H0V80" fill="none" stroke="white" strokeOpacity={0.18} />
        </pattern>
        <marker
          id="arrow"
          viewBox="0 0 10 10"
          refX="9"
          refY="5"
          markerWidth="7"
          markerHeight="7"
          orient="auto-start-reverse"
        >
          <path d="M0 0L10 5L0 10z" fill="white" />
        </marker>
      </defs>
      <rect width="960" height="540" fill="#1d4f91" />
      <rect width="960" height="540" fill="url(#major)" />

      <Box x={60} y={70} w={170} h={64} label="Next.js web" sub="chat · explore · evals" />
      <Box x={60} y={390} w={170} h={64} label="Claude / Cursor" sub="any MCP client" />
      <Box x={330} y={70} w={190} h={64} label="FastAPI" sub="REST + SSE" />
      <Box x={330} y={390} w={190} h={64} label="MCP server" sub="stdio · streamable HTTP" />
      <Box x={330} y={230} w={190} h={70} label="LangGraph agent" sub="route · plan · critique" />
      <Box x={610} y={150} w={170} h={64} label="Retriever" sub="vector · BM25 · RRF" />
      <Box x={610} y={300} w={170} h={64} label="LLM providers" sub="Gemini · Groq · …" />
      <Box x={820} y={150} w={110} h={64} label="Postgres" sub="pgvector" />
      <Box x={820} y={300} w={110} h={64} label="Evals" sub="golden set" />

      <Arrow d="M230 102H330" label="HTTPS" lx={250} ly={94} />
      <Arrow d="M230 422H330" label="tools/call" lx={240} ly={414} />
      <Arrow d="M425 134V230" />
      <Arrow d="M425 390V300" />
      <Arrow d="M520 250L610 190" />
      <Arrow d="M520 280L610 325" />
      <Arrow d="M780 182H820" />
      <Arrow d="M875 300V214" />

      {/* Title block, as on a real drawing. */}
      <g fontFamily="var(--font-jetbrains-mono)" fill="white">
        <rect x={700} y={450} width={230} height={60} fill="none" stroke="white" />
        <line x1={700} y1={470} x2={930} y2={470} stroke="white" />
        <text x={710} y={464} fontSize={10}>
          STRATA · SYSTEM ARCHITECTURE
        </text>
        <text x={710} y={488} fontSize={9} fillOpacity={0.7}>
          DRAWN: R. NAYAK
        </text>
        <text x={710} y={502} fontSize={9} fillOpacity={0.7}>
          SCALE 1:1 · SHEET 1 OF 1
        </text>
      </g>
      <g stroke="white" strokeOpacity={0.5}>
        <path d="M60 40H520" />
        <path d="M60 34V46M520 34V46" />
      </g>
      <text
        x={290}
        y={32}
        textAnchor="middle"
        fill="white"
        fillOpacity={0.6}
        fontFamily="var(--font-jetbrains-mono)"
        fontSize={10}
      >
        REQUEST PATH
      </text>
    </svg>
  );
}

export function BlueprintReveal({ children }: { children: ReactNode }) {
  const frame = useRef<HTMLDivElement>(null);

  const move = (clientX: number, clientY: number) => {
    const el = frame.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    el.style.setProperty("--x", `${clientX - rect.left}px`);
    el.style.setProperty("--y", `${clientY - rect.top}px`);
    el.style.setProperty("--r", "150px");
  };

  return (
    <div
      ref={frame}
      onPointerMove={(e) => move(e.clientX, e.clientY)}
      onPointerDown={(e) => move(e.clientX, e.clientY)}
      onPointerLeave={() => frame.current?.style.setProperty("--r", "0px")}
      className="border-line relative aspect-[16/9] w-full cursor-none touch-none overflow-hidden rounded-3xl border select-none"
      style={{ "--x": "50%", "--y": "50%", "--r": "0px" } as CSSProperties}
    >
      <div className="absolute inset-0">{children}</div>
      <div
        className="absolute inset-0 transition-[mask-size] duration-300"
        style={{
          maskImage:
            "radial-gradient(circle var(--r) at var(--x) var(--y), transparent 0, transparent calc(var(--r) - 1px), black var(--r))",
          WebkitMaskImage:
            "radial-gradient(circle var(--r) at var(--x) var(--y), transparent 0, transparent calc(var(--r) - 1px), black var(--r))",
        }}
      >
        <Blueprint />
      </div>
      {/* The lens rim. */}
      <div
        aria-hidden
        className="pointer-events-none absolute rounded-full border border-white/70 shadow-[0_0_40px_rgba(255,255,255,0.15)]"
        style={{
          width: "calc(var(--r) * 2)",
          height: "calc(var(--r) * 2)",
          left: "calc(var(--x) - var(--r))",
          top: "calc(var(--y) - var(--r))",
        }}
      />
    </div>
  );
}
