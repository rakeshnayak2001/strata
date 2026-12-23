"use client";

import Link from "next/link";
import { AnimatePresence, motion } from "motion/react";
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";

import { JellyList } from "@/components/effects/jelly-scroll";
import { Badge, Button, Card, Empty, Eyebrow, Spinner } from "@/components/ui/primitives";
import { ApiError, api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { cx, ms, pct, usd } from "@/lib/format";
import type {
  AgentAnswer,
  AskEvent,
  Citation,
  NodeName,
  NodeOutput,
  RetrievalMode,
} from "@/lib/types";

type NodeRun = {
  node: NodeName;
  state: "running" | "done" | "error";
  duration_ms?: number;
  output?: NodeOutput;
  tokens?: number;
  error?: string;
};

type Turn = {
  id: string;
  question: string;
  nodes: NodeRun[];
  text: string;
  discarded: string[];
  answer: AgentAnswer | null;
  cache: { similarity: number; matched_question: string | null; lookup_ms: number } | null;
  error: string | null;
  done: boolean;
};

const EXAMPLES = [
  "Can a person be tried twice for the same crime?",
  "Compare the retirement ages of Supreme Court and High Court judges.",
  "What duty do citizens have towards the environment?",
  "When can a national emergency be declared?",
  "What is the GST rate on gold jewellery?",
];

const MODES: { value: RetrievalMode; label: string }[] = [
  { value: "hybrid_rerank", label: "Hybrid + rerank" },
  { value: "hybrid", label: "Hybrid (RRF)" },
  { value: "vector_rerank", label: "Vector + rerank" },
  { value: "vector", label: "Vector only" },
  { value: "bm25", label: "Keyword only" },
];

const PIPELINE: NodeName[] = [
  "router",
  "planner",
  "retriever",
  "select",
  "generator",
  "critic",
  "finalize",
];
const LABELS: Record<NodeName, string> = {
  router: "Route",
  planner: "Plan",
  retriever: "Retrieve",
  select: "Select context",
  generator: "Generate",
  critic: "Critique",
  refine: "Refine query",
  finalize: "Finalize",
  abstain: "Abstain",
  small_talk: "Small talk",
};

function reduce(turn: Turn, event: AskEvent): Turn {
  switch (event.type) {
    case "node_start":
      return { ...turn, nodes: [...turn.nodes, { node: event.node, state: "running" }] };
    case "node_end":
    case "node_error": {
      const nodes = [...turn.nodes];
      for (let i = nodes.length - 1; i >= 0; i--) {
        if (nodes[i].node === event.node && nodes[i].state === "running") {
          nodes[i] =
            event.type === "node_end"
              ? {
                  ...nodes[i],
                  state: "done",
                  duration_ms: event.duration_ms,
                  output: event.output,
                  tokens: event.input_tokens + event.output_tokens,
                }
              : { ...nodes[i], state: "error", error: event.error };
          break;
        }
      }
      return { ...turn, nodes };
    }
    case "token":
      return { ...turn, text: turn.text + event.text };
    case "draft_discarded":
      return { ...turn, discarded: [...turn.discarded, turn.text], text: "" };
    case "cache_hit":
      return { ...turn, cache: event };
    case "answer": {
      const { type: _type, ...answer } = event;
      void _type;
      return { ...turn, answer, text: answer.answer, done: true };
    }
    case "error":
      return { ...turn, error: event.message, done: true };
  }
}

/** Render [n] markers as citation chips linked to the sources panel. */
function AnswerText({
  text,
  citations,
  onHover,
  active,
}: {
  text: string;
  citations: Citation[];
  onHover: (n: number | null) => void;
  active: number | null;
}) {
  const known = new Set(citations.map((c) => c.number));
  const parts = text.split(/(\[\d+\])/g);
  return (
    <p className="leading-relaxed whitespace-pre-wrap">
      {parts.map((part, i) => {
        const match = part.match(/^\[(\d+)\]$/);
        if (!match) return <Fragment key={i}>{part}</Fragment>;
        const n = Number(match[1]);
        return (
          <button
            key={i}
            type="button"
            onMouseEnter={() => onHover(n)}
            onMouseLeave={() => onHover(null)}
            onFocus={() => onHover(n)}
            onBlur={() => onHover(null)}
            className={cx(
              "mx-0.5 inline-flex h-5 min-w-5 -translate-y-0.5 items-center justify-center rounded-md px-1 font-mono text-[11px] transition-colors",
              active === n
                ? "bg-amber text-ink"
                : known.has(n)
                  ? "bg-amber/15 text-amber"
                  : "bg-line text-muted",
            )}
          >
            {n}
          </button>
        );
      })}
    </p>
  );
}

function NodeDetail({ run }: { run: NodeRun }) {
  const o = run.output;
  if (run.error) return <p className="text-xs text-red-300">{run.error}</p>;
  if (!o) return null;
  const lines: ReactNode[] = [];
  if (o.route)
    lines.push(
      <>
        route: <span className="text-paper">{o.route}</span>
      </>,
    );
  if (o.standalone_question && run.node === "router") lines.push(<>“{o.standalone_question}”</>);
  if (o.sub_queries && run.node === "planner") lines.push(...o.sub_queries.map((q) => <>→ {q}</>));
  if (o.retrieved)
    lines.push(
      <>
        {`${o.retrieved.reduce((a, b) => a + b, 0)} candidates for ${o.retrieved.length} ${
          o.retrieved.length === 1 ? "query" : "queries"
        }`}
      </>,
    );
  if (o.context) lines.push(<>{o.context.length} passages selected</>);
  if (o.claims)
    lines.push(
      ...o.claims.map((c, i) => (
        <span
          key={i}
          title={c.claim}
          className={cx("line-clamp-2", c.supported ? "text-emerald-300" : "text-red-300")}
        >
          {c.supported ? "✓" : "✗"} {c.claim}
        </span>
      )),
    );
  if (o.refined_query) lines.push(<>refined: “{o.refined_query}”</>);
  if (o.groundedness != null) lines.push(<>groundedness {pct(o.groundedness)}</>);
  return (
    <ul className="text-muted mt-1 flex flex-col gap-0.5 text-[11px] leading-snug">
      {lines.map((l, i) => (
        <li key={i}>{l}</li>
      ))}
    </ul>
  );
}

function Timeline({ turn }: { turn: Turn | null }) {
  if (!turn) {
    return (
      <ol className="flex flex-col gap-2">
        {PIPELINE.map((n) => (
          <li key={n} className="text-muted flex items-center gap-3 text-sm">
            <span className="bg-line size-2 rounded-full" /> {LABELS[n]}
          </li>
        ))}
      </ol>
    );
  }
  if (turn.cache) {
    return (
      <div className="flex flex-col gap-2 text-sm">
        <p className="flex items-center gap-2">
          <span className="size-2 rounded-full bg-emerald-400" /> Semantic cache hit
        </p>
        <p className="text-muted text-xs">
          Cache match at similarity {turn.cache.similarity.toFixed(3)} in {ms(turn.cache.lookup_ms)}
          . No model calls were made.
        </p>
      </div>
    );
  }
  const ran = turn.nodes;
  const seen = new Set(ran.map((r) => r.node));
  const upcoming = turn.done ? [] : PIPELINE.filter((n) => !seen.has(n));
  return (
    <ol className="relative flex flex-col gap-3">
      <span className="bg-line absolute top-2 bottom-2 left-[3px] w-px" aria-hidden />
      {ran.map((r, i) => (
        <motion.li
          key={`${r.node}-${i}`}
          initial={{ opacity: 0, x: -6 }}
          animate={{ opacity: 1, x: 0 }}
          className="relative pl-6"
        >
          <span
            className={cx(
              "absolute top-1.5 left-0 size-2 rounded-full",
              r.state === "running" && "bg-amber animate-ping",
              r.state === "done" && (r.node === "abstain" ? "bg-red-400" : "bg-amber"),
              r.state === "error" && "bg-red-500",
            )}
          />
          <div className="flex items-baseline justify-between gap-2 text-sm">
            <span>{LABELS[r.node]}</span>
            <span className="text-muted font-mono text-[11px]">
              {r.state === "running" ? "…" : ms(r.duration_ms)}
              {r.tokens ? ` · ${r.tokens} tok` : ""}
            </span>
          </div>
          <NodeDetail run={r} />
        </motion.li>
      ))}
      {upcoming.map((n) => (
        <li key={n} className="text-muted relative pl-6 text-sm opacity-50">
          <span className="bg-line absolute top-1.5 left-0 size-2 rounded-full" />
          {LABELS[n]}
        </li>
      ))}
    </ol>
  );
}

function Sources({
  turn,
  active,
  onHover,
}: {
  turn: Turn | null;
  active: number | null;
  onHover: (n: number | null) => void;
}) {
  const citations = turn?.answer?.citations ?? [];
  const context = turn?.nodes.findLast((n) => n.node === "select")?.output?.context ?? [];
  if (!turn) return <p className="text-muted text-sm">Sources appear here with every answer.</p>;
  if (citations.length) {
    return (
      <JellyList className="flex flex-col gap-2">
        {citations.map((c) => (
          <div
            key={c.number}
            onMouseEnter={() => onHover(c.number)}
            onMouseLeave={() => onHover(null)}
            className={cx(
              "rounded-xl border p-3 transition-colors",
              active === c.number ? "border-amber bg-amber/5" : "border-line",
            )}
          >
            <div className="flex items-baseline gap-2">
              <span className="bg-amber/15 text-amber rounded-md px-1.5 font-mono text-[11px]">
                {c.number}
              </span>
              <p className="truncate text-xs">{c.heading_path.at(-1) ?? c.document_title}</p>
            </div>
            <p className="text-muted mt-1 truncate font-mono text-[10px]">{c.document_title}</p>
            <p className="text-muted mt-2 line-clamp-4 text-xs leading-relaxed">{c.snippet}</p>
          </div>
        ))}
      </JellyList>
    );
  }
  if (context.length) {
    return (
      <ul className="flex flex-col gap-1 text-xs">
        {context.map((c) => (
          <li key={c.chunk_id} className="text-muted truncate">
            <span className="font-mono">[{c.n}]</span> {c.heading ?? c.title}
          </li>
        ))}
      </ul>
    );
  }
  return <p className="text-muted text-sm">{turn.done ? "No sources cited." : "Retrieving…"}</p>;
}

function Verdict({ answer }: { answer: AgentAnswer }) {
  if (answer.cache_hit)
    return <Badge tone="good">cached · grounded {pct(answer.groundedness)}</Badge>;
  if (answer.status === "small_talk") return <Badge>small talk</Badge>;
  if (answer.status === "abstained")
    return (
      <Badge tone="warn" title="The critic could not verify an answer in these documents">
        abstained
      </Badge>
    );
  return (
    <Badge
      tone={answer.grounded ? "good" : "bad"}
      title="Share of claims the critic verified against the cited passages"
    >
      {answer.grounded ? "grounded" : "unverified"} · {pct(answer.groundedness)}
    </Badge>
  );
}

export function Chat() {
  const { current } = useCollection();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [mode, setMode] = useState<RetrievalMode>("hybrid_rerank");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [hovered, setHovered] = useState<{ turn: string; n: number } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const busy = turns.some((t) => !t.done);

  useEffect(() => () => abort.current?.abort(), [current?.id]);

  // A new collection starts a new conversation.
  const [lastCollection, setLastCollection] = useState(current?.id);
  if (current?.id !== lastCollection) {
    setLastCollection(current?.id);
    setTurns([]);
    setConversationId(null);
  }

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [turns.length]);

  async function send(text: string) {
    if (!current || !text.trim() || busy) return;
    const id = crypto.randomUUID();
    const turn: Turn = {
      id,
      question: text.trim(),
      nodes: [],
      text: "",
      discarded: [],
      answer: null,
      cache: null,
      error: null,
      done: false,
    };
    setTurns((t) => [...t, turn]);
    setSelected(id);
    setQuestion("");
    const controller = new AbortController();
    abort.current = controller;
    const update = (event: AskEvent) =>
      setTurns((all) => all.map((t) => (t.id === id ? reduce(t, event) : t)));
    try {
      for await (const event of api.ask(
        current.id,
        { question: turn.question, conversation_id: conversationId, mode },
        controller.signal,
      )) {
        if (controller.signal.aborted) return;
        update(event);
        if (event.type === "answer") setConversationId(event.conversation_id);
      }
    } catch (err) {
      const message =
        err instanceof DOMException && err.name === "AbortError"
          ? "Stopped."
          : err instanceof ApiError
            ? err.message
            : "Couldn't reach the API.";
      update({ type: "error", message });
    } finally {
      setTurns((all) => all.map((t) => (t.id === id ? { ...t, done: true } : t)));
    }
  }

  const active = turns.find((t) => t.id === selected) ?? turns.at(-1) ?? null;

  if (!current) return <Empty title="No collection selected" />;

  return (
    <div className="grid gap-8 lg:grid-cols-[minmax(0,1fr)_340px]">
      <section className="flex min-h-[70dvh] flex-col">
        <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <Eyebrow>Chat · {current.name}</Eyebrow>
            <h1 className="mt-2 font-serif text-4xl">
              Ask, and see <em className="text-amber">why.</em>
            </h1>
          </div>
          <div className="flex items-center gap-2">
            <select
              value={mode}
              onChange={(e) => setMode(e.target.value as RetrievalMode)}
              className="border-line bg-ink rounded-full border px-3 py-1.5 text-xs outline-none"
              aria-label="Retrieval mode"
            >
              {MODES.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </select>
            <Button
              variant="ghost"
              onClick={() => {
                setTurns([]);
                setConversationId(null);
              }}
              disabled={busy}
            >
              New chat
            </Button>
          </div>
        </header>

        <div className="flex flex-1 flex-col gap-8">
          {!turns.length && (
            <div className="flex flex-col gap-3">
              <p className="text-muted text-sm">Try one of these:</p>
              <div className="flex flex-wrap gap-2">
                {EXAMPLES.map((q) => (
                  <button
                    key={q}
                    onClick={() => void send(q)}
                    className="border-line hover:border-amber hover:text-paper text-muted rounded-full border px-3 py-1.5 text-left text-sm transition-colors"
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          )}
          <AnimatePresence initial={false}>
            {turns.map((t) => (
              <motion.article
                key={t.id}
                initial={{ opacity: 0, y: 12 }}
                animate={{ opacity: 1, y: 0 }}
                onClick={() => setSelected(t.id)}
                className={cx(
                  "flex flex-col gap-3 rounded-2xl p-1 transition-opacity",
                  active?.id !== t.id && "opacity-70 hover:opacity-100",
                )}
              >
                <p className="font-serif text-2xl leading-snug">{t.question}</p>
                {t.discarded.map((d, i) => (
                  <p key={i} className="text-muted text-sm line-through decoration-red-400/60">
                    {d.slice(0, 240)}
                    {d.length > 240 ? "…" : ""}
                  </p>
                ))}
                {t.text ? (
                  <AnswerText
                    text={t.text}
                    citations={t.answer?.citations ?? []}
                    active={hovered?.turn === t.id ? hovered.n : null}
                    onHover={(n) => {
                      setSelected(t.id);
                      setHovered(n == null ? null : { turn: t.id, n });
                    }}
                  />
                ) : !t.done ? (
                  <p className="text-muted flex items-center gap-2 text-sm">
                    <Spinner /> {t.nodes.at(-1) ? `${LABELS[t.nodes.at(-1)!.node]}…` : "Thinking…"}
                  </p>
                ) : null}
                {t.error && <p className="text-sm text-red-300">{t.error}</p>}
                {t.answer && (
                  <div className="text-muted flex flex-wrap items-center gap-2 font-mono text-[11px]">
                    <Verdict answer={t.answer} />
                    <span>{ms(t.answer.latency_ms)}</span>
                    <span>· {t.answer.input_tokens + t.answer.output_tokens} tokens</span>
                    <span>· {usd(t.answer.cost_usd)}</span>
                    {t.answer.attempts > 1 && <span>· refined once</span>}
                    {t.answer.degraded.length > 0 && (
                      <Badge tone="warn">degraded: {t.answer.degraded.join(", ")}</Badge>
                    )}
                    {t.answer.trace_id && (
                      <Link
                        href={`/app/traces?id=${t.answer.trace_id}`}
                        className="hover:text-amber underline-offset-2 hover:underline"
                      >
                        trace →
                      </Link>
                    )}
                  </div>
                )}
              </motion.article>
            ))}
          </AnimatePresence>
          <div ref={bottom} />
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void send(question);
          }}
          className="bg-ink/90 sticky bottom-4 mt-8 flex items-center gap-2 rounded-full p-1 backdrop-blur"
        >
          <input
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder={`Ask ${current.name}…`}
            maxLength={4000}
            className="border-line focus:border-amber flex-1 rounded-full border bg-transparent px-5 py-3 outline-none"
          />
          {busy ? (
            <Button type="button" onClick={() => abort.current?.abort()}>
              Stop
            </Button>
          ) : (
            <Button type="submit" variant="primary" disabled={!question.trim()}>
              Ask
            </Button>
          )}
        </form>
      </section>

      <aside className="flex flex-col gap-6 lg:sticky lg:top-8 lg:max-h-[calc(100dvh-4rem)] lg:self-start lg:overflow-y-auto">
        <Card className="p-5">
          <Eyebrow className="mb-4">Agent timeline</Eyebrow>
          <Timeline turn={active} />
        </Card>
        <Card className="p-5">
          <Eyebrow className="mb-4">Sources</Eyebrow>
          <Sources
            turn={active}
            active={hovered && active && hovered.turn === active.id ? hovered.n : null}
            onHover={(n) => active && setHovered(n == null ? null : { turn: active.id, n })}
          />
        </Card>
      </aside>
    </div>
  );
}
