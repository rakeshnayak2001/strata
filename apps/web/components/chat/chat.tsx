"use client";

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { Fragment, useEffect, useRef, useState, type ReactNode } from "react";

import { Icon } from "@/components/ui/icons";
import { Button, Empty, Input, Spinner, Status } from "@/components/ui/primitives";
import { SourceSpace } from "@/components/voice/source-space";
import { TalkButton, VoiceStatus } from "@/components/voice/talk-button";
import { ApiError, api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { evidenceIn } from "@/lib/evidence";
import { cx, ms, pct, usd } from "@/lib/format";
import { layerOf, layerStyle, shortSource } from "@/lib/layers";
import { useLayers, useMarks } from "@/lib/layers-context";
import type {
  AgentAnswer,
  AskEvent,
  Citation,
  NodeName,
  NodeOutput,
  RetrievalMode,
  SpokenAnswer,
} from "@/lib/types";
import type { VoiceEvent } from "@/lib/voice/controller";
import { useVoice } from "@/lib/voice/use-voice";

type NodeRun = {
  node: NodeName;
  state: "running" | "done" | "error";
  duration_ms?: number;
  output?: NodeOutput;
  tokens?: number;
  error?: string;
};

/** What only a spoken turn has. */
type VoiceTurn = {
  /** False while the question is still being heard. */
  heard: boolean;
  needsConfirmation: boolean;
  /** Shown instead of an answer, e.g. "I didn't hear anything." */
  notice: string | null;
  preparingSpeech: boolean;
  spoken: SpokenAnswer | null;
  /** The sentence being heard right now. */
  speaking: number | null;
  firstAudioMs: number | null;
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
  voice: VoiceTurn | null;
};

function newTurn(id: string, question: string, voice: VoiceTurn | null = null): Turn {
  return {
    id,
    question,
    nodes: [],
    text: "",
    discarded: [],
    answer: null,
    cache: null,
    error: null,
    done: false,
    voice,
  };
}

const EXAMPLES = [
  "Can a person be tried twice for the same crime?",
  "Who appoints the Governor of a State?",
  "What is the official language of the Union?",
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
  router: "Read the question",
  planner: "Plan the search",
  retriever: "Search",
  select: "Choose passages",
  generator: "Write the answer",
  critic: "Check every sentence",
  refine: "Search again",
  finalize: "Attach sources",
  abstain: "Decline to answer",
  small_talk: "Small talk",
};

/** The current step in words a listener can follow. */
const STEPS: Record<NodeName, string> = {
  router: "Understanding the question…",
  planner: "Planning the search…",
  retriever: "Searching the documents…",
  select: "Choosing passages…",
  generator: "Writing the answer…",
  critic: "Checking sources…",
  refine: "Searching again…",
  finalize: "Checking sources…",
  abstain: "Checking sources…",
  small_talk: "Thinking…",
};

function currentStep(turn: Turn | undefined): string {
  if (!turn?.voice?.heard) return "Transcribing…";
  if (turn.voice.preparingSpeech) return "Preparing to speak…";
  const node = turn.nodes.at(-1)?.node;
  return node ? STEPS[node] : "Thinking…";
}

/** Voice events change the turn's voice part; everything else is an ordinary agent event. */
function reduceVoice(turn: Turn, event: VoiceEvent): Turn {
  const update = (voice: Partial<VoiceTurn>, rest: Partial<Turn> = {}): Turn => ({
    ...turn,
    ...rest,
    voice: turn.voice && { ...turn.voice, ...voice },
  });
  switch (event.type) {
    case "transcript": {
      const needsConfirmation = Boolean(event.needs_confirmation);
      return update(
        { heard: event.final, needsConfirmation },
        { question: event.text, done: needsConfirmation },
      );
    }
    case "no_speech":
      // Whatever was guessed while listening wasn't there.
      return update({ notice: event.message }, { done: true, question: "" });
    case "recording_limit":
      return update({ notice: `Recordings stop after ${event.seconds} seconds.` });
    case "step":
      return update({ preparingSpeech: true });
    case "spoken":
      return update({ spoken: { kind: event.kind, sentences: event.sentences } });
    case "interrupted":
      // Arrives twice: at once from this page, then from the server.
      return update({ speaking: null, notice: "Interrupted." }, { done: true });
    default:
      return reduce(turn, event);
  }
}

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

/** A source's number on its layer: the same colour and hatch as in the column. */
function LayerNumber({ n, documentId }: { n: number; documentId: string }) {
  const index = useLayers().indexOf(documentId);
  return (
    <span
      className={cx(
        "border-ink inline-flex size-7 shrink-0 items-center justify-center rounded border",
      )}
      style={layerStyle(index)}
    >
      <span className="bg-ground text-ink rounded-sm px-1 text-[13px] leading-[1.2] font-bold">
        {n}
      </span>
    </span>
  );
}

/** The answer, with its [n] markers as buttons that point at their source. */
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
  const { indexOf } = useLayers();
  const known = new Map(citations.map((c) => [c.number, c]));
  const parts = text.split(/(\s*\[\d+\])/g);
  return (
    <p className="text-lg leading-relaxed whitespace-pre-wrap">
      {parts.map((part, i) => {
        const match = part.match(/^\s*\[(\d+)\]$/);
        if (!match) return <Fragment key={i}>{part}</Fragment>;
        const n = Number(match[1]);
        const source = known.get(n);
        const layer = source && layerOf(indexOf(source.document_id));
        return (
          <button
            key={i}
            type="button"
            aria-label={
              source
                ? `Source ${n}: ${source.heading_path.at(-1) ?? source.document_title}`
                : `Source ${n}`
            }
            onMouseEnter={() => onHover(n)}
            onMouseLeave={() => onHover(null)}
            onFocus={() => onHover(n)}
            onBlur={() => onHover(null)}
            className={cx(
              "border-ink ml-1 inline-flex h-6 min-w-6 -translate-y-px items-center justify-center rounded border px-1 text-sm leading-none font-bold transition-transform",
              !layer && "bg-tint",
              layer?.dark && "text-white",
              active === n && "scale-125",
            )}
            style={layer && { backgroundColor: layer.color }}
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
  if (run.error) return <p className="text-fail text-sm">{run.error}</p>;
  if (!o) return null;
  const lines: ReactNode[] = [];
  if (o.standalone_question && run.node === "router") lines.push(<>“{o.standalone_question}”</>);
  if (o.sub_queries && run.node === "planner") lines.push(...o.sub_queries.map((q) => <>“{q}”</>));
  if (o.retrieved?.length) {
    const found = o.retrieved.reduce((a, b) => a + b, 0);
    lines.push(
      <>{`${found} candidates from ${o.retrieved.length} ${o.retrieved.length === 1 ? "search" : "searches"}`}</>,
    );
  }
  if (o.context) lines.push(<>{o.context.length} passages kept</>);
  if (o.claims)
    lines.push(
      ...o.claims.map((c, i) => (
        <span
          key={i}
          title={c.claim}
          className={cx("flex gap-1.5", c.supported ? "text-pass" : "text-fail")}
        >
          <Icon name={c.supported ? "check" : "cross"} className="mt-0.5" />
          <span className="line-clamp-2">{c.claim}</span>
        </span>
      )),
    );
  if (o.refined_query) lines.push(<>New search: “{o.refined_query}”</>);
  if (!lines.length) return null;
  return (
    <ul className="text-soft flex flex-col gap-1 text-sm leading-snug">
      {lines.map((l, i) => (
        <li key={i}>{l}</li>
      ))}
    </ul>
  );
}

function Steps({ turn }: { turn: Turn }) {
  if (turn.cache)
    return (
      <p className="text-soft text-[15px]">
        Answered from the cache in {ms(turn.cache.lookup_ms)}. The same question had already been
        checked.
      </p>
    );
  const seen = new Set(turn.nodes.map((r) => r.node));
  const upcoming = turn.done ? [] : PIPELINE.filter((n) => !seen.has(n));
  return (
    <ol className="flex flex-col gap-3">
      {turn.nodes.map((r, i) => (
        <li key={`${r.node}-${i}`} className="flex flex-col gap-1">
          <div className="flex items-center justify-between gap-3 text-[15px]">
            <span className="font-semibold">{LABELS[r.node]}</span>
            {r.state === "running" ? (
              <Spinner />
            ) : (
              <span className="text-soft text-sm tabular-nums">{ms(r.duration_ms)}</span>
            )}
          </div>
          <NodeDetail run={r} />
        </li>
      ))}
      {upcoming.map((n) => (
        <li key={n} className="text-soft text-[15px]">
          {LABELS[n]}
        </li>
      ))}
    </ol>
  );
}

function Sources({
  turn,
  active,
  speaking,
  onHover,
}: {
  turn: Turn;
  active: number | null;
  /** Passages being read aloud. */
  speaking: string[];
  onHover: (n: number | null) => void;
}) {
  const citations = turn.answer?.citations ?? [];
  const context = turn.nodes.findLast((n) => n.node === "select")?.output?.context ?? [];
  if (citations.length)
    return (
      <ol className="-mx-3 flex flex-col gap-1">
        {citations.map((c) => {
          const reading = speaking.includes(c.chunk_id);
          return (
            <li
              key={c.number}
              onMouseEnter={() => onHover(c.number)}
              onMouseLeave={() => onHover(null)}
              className={cx(
                "flex gap-3 rounded-md p-3 transition-colors",
                (active === c.number || reading) && "bg-ground",
              )}
            >
              <LayerNumber n={c.number} documentId={c.document_id} />
              <div className="min-w-0">
                <p className="leading-snug font-semibold">
                  {c.heading_path.at(-1) ?? c.document_title}
                </p>
                <p className="text-soft text-sm">
                  {c.document_title}
                  {reading && ". Being read now."}
                </p>
                <p className="mt-2 text-[15px] leading-relaxed">
                  {evidenceIn(c.snippet, turn.text, c.number).map((part, i) =>
                    part.cited ? (
                      <mark key={i} className="evidence">
                        {part.text}
                      </mark>
                    ) : (
                      <Fragment key={i}>{part.text}</Fragment>
                    ),
                  )}
                </p>
              </div>
            </li>
          );
        })}
      </ol>
    );
  if (context.length && !turn.done)
    return (
      <ul className="text-soft flex flex-col gap-1 text-[15px]">
        {context.map((c) => (
          <li key={c.chunk_id} className="truncate">
            {c.heading ?? c.title}
          </li>
        ))}
      </ul>
    );
  return (
    <p className="text-soft text-[15px]">
      {turn.done ? "Nothing in these documents was cited." : "Searching…"}
    </p>
  );
}

function Verdict({ answer }: { answer: AgentAnswer }) {
  if (answer.status === "small_talk") return null;
  if (answer.status === "abstained")
    return (
      <Status tone="warn" title="No passage supports an answer, so none is given">
        Not in these documents
      </Status>
    );
  return (
    <Status
      tone={answer.grounded ? "good" : "bad"}
      title="Share of the answer's sentences that their cited passages support"
    >
      {pct(answer.groundedness)} supported by its sources
    </Status>
  );
}

/** What is said aloud, sentence by sentence, with the current one marked. */
function SpokenText({ voice }: { voice: VoiceTurn }) {
  if (!voice.spoken) return null;
  return (
    <p className="text-soft text-[15px] leading-relaxed" data-spoken>
      <span className="font-semibold">Read aloud: </span>
      {voice.spoken.sentences.map((s, i) => (
        <span
          key={i}
          className={cx("transition-colors", voice.speaking === i && "bg-evidence text-ink")}
          aria-current={voice.speaking === i || undefined}
        >
          {s.text}{" "}
        </span>
      ))}
    </p>
  );
}

const QUESTION = "font-sign text-[1.7rem] leading-tight font-extrabold tracking-tight text-balance";

/** The transcript, editable: speech-to-text gets names and numbers wrong. */
function SpokenQuestion({ turn, onAsk }: { turn: Turn; onAsk: (question: string) => void }) {
  const [draft, setDraft] = useState<string | null>(null);
  const editing = draft !== null || turn.voice?.needsConfirmation;
  if (!turn.voice?.heard || !editing) {
    return (
      <div className="flex items-baseline gap-3">
        <h2 className={cx(QUESTION, !turn.voice?.heard && "text-soft")}>
          {turn.question || (turn.done ? "" : "…")}
        </h2>
        {turn.voice?.heard && (
          <button
            type="button"
            onClick={() => setDraft(turn.question)}
            className="text-soft hover:text-ink shrink-0 text-[15px] underline underline-offset-4"
          >
            Edit
          </button>
        )}
      </div>
    );
  }
  const value = draft ?? turn.question;
  return (
    <form
      className="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (!value.trim()) return;
        setDraft(null);
        onAsk(value.trim());
      }}
    >
      {turn.voice.needsConfirmation && draft === null && (
        <p className="text-warn font-semibold">
          I&rsquo;m not sure I heard that right. Is this it?
        </p>
      )}
      <div className="flex flex-wrap items-center gap-2">
        <Input
          autoFocus
          value={value}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => e.key === "Escape" && setDraft(null)}
          aria-label="Correct the transcript"
          maxLength={4000}
          className="flex-1 text-lg"
        />
        <Button type="submit" variant="primary" disabled={!value.trim()}>
          Ask again
        </Button>
      </div>
    </form>
  );
}

export function Chat() {
  const { current } = useCollection();
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const access = useQuery({ queryKey: ["capabilities"], queryFn: api.capabilities });
  const [mode, setMode] = useState<RetrievalMode>("hybrid_rerank");
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [hovered, setHovered] = useState<{ turn: string; n: number } | null>(null);
  const abort = useRef<AbortController | null>(null);
  const newest = useRef<HTMLElement>(null);
  const busy = turns.some((t) => !t.done);

  const change = (id: string, fn: (turn: Turn) => Turn) =>
    setTurns((all) => all.map((t) => (t.id === id ? fn(t) : t)));
  const changeVoice = (id: string, voice: Partial<VoiceTurn>) =>
    change(id, (t) => ({ ...t, voice: t.voice && { ...t.voice, ...voice } }));

  const voice = useVoice(
    current?.id,
    { conversationId, mode },
    {
      turn: (id, asked) => {
        abort.current?.abort(); // speaking interrupts a typed answer too
        setTurns((all) => [
          // A turn cut off while listening has nothing to show.
          ...all.filter((t) => t.done || t.question),
          newTurn(id, asked ?? "", {
            heard: asked !== null,
            needsConfirmation: false,
            notice: null,
            preparingSpeech: false,
            spoken: null,
            speaking: null,
            firstAudioMs: null,
          }),
        ]);
        setSelected(id);
      },
      event: (id, event) => {
        change(id, (t) => reduceVoice(t, event));
        if (event.type === "answer" || (event.type === "interrupted" && event.conversation_id))
          setConversationId(event.conversation_id);
      },
      sentence: (id, index) => changeVoice(id, { speaking: index }),
      firstAudio: (id, elapsed) => changeVoice(id, { firstAudioMs: elapsed }),
    },
  );

  useEffect(() => () => abort.current?.abort(), [current?.id]);

  // A new collection starts a new conversation.
  const [lastCollection, setLastCollection] = useState(current?.id);
  if (current?.id !== lastCollection) {
    setLastCollection(current?.id);
    setTurns([]);
    setConversationId(null);
  }

  // Bring a follow-up to the top when it is asked, and again when its answer has
  // made the page long enough to get there. The first question is already in view.
  const answered = Boolean(turns.at(-1)?.answer);
  useEffect(() => {
    if (turns.length > 1) newest.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [turns.length, answered]);

  async function send(text: string) {
    if (!current || !text.trim() || busy) return;
    voice.cancel(); // typing a question ends the spoken answer
    const id = crypto.randomUUID();
    const turn = newTurn(id, text.trim());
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
  const talking = turns.findLast((t) => t.voice);
  const sentence =
    talking?.voice?.speaking != null
      ? talking.voice.spoken?.sentences[talking.voice.speaking]
      : undefined;
  const speakingChunks = sentence?.chunk_ids ?? [];

  useMarks(
    (active?.answer?.citations ?? []).map((c) => ({
      documentId: c.document_id,
      label: shortSource(c.heading_path.at(-1) ?? c.document_title),
      reading: speakingChunks.includes(c.chunk_id),
    })),
  );

  // The landing page hands its question over in the address.
  const handedOver = useRef(false);
  useEffect(() => {
    if (!current || handedOver.current) return;
    handedOver.current = true;
    const asked = new URLSearchParams(window.location.search).get("q");
    if (!asked) return;
    window.history.replaceState(null, "", window.location.pathname);
    queueMicrotask(() => void send(asked));
  });

  if (!current)
    return (
      <div className="p-8">
        <Empty title="No collection yet">
          Add documents under <Link href="/app">Documents</Link>, then ask about them here.
        </Empty>
      </div>
    );

  const empty = turns.length === 0;

  return (
    <div className={cx(!empty && "lg:grid lg:grid-cols-[minmax(0,1fr)_minmax(340px,30vw)]")}>
      <section
        className={cx(
          "mx-auto flex w-full max-w-[860px] flex-col px-5 md:px-8 lg:pl-28",
          empty ? "pt-10 pb-16 lg:pt-[14dvh]" : "pt-8 lg:min-h-[calc(100dvh-4rem)]",
        )}
      >
        {empty ? (
          <header className="mb-7">
            <h1 className="text-[clamp(2.1rem,5vw,3.25rem)] leading-[1.03]">
              Ask {current.is_public && "the "}
              {current.name}
            </h1>
            <p className="text-soft mt-3 max-w-[56ch] text-lg">
              The answer comes with the passage behind it. If the documents don&rsquo;t say,
              you&rsquo;ll be told that instead.
            </p>
          </header>
        ) : (
          <>
            <h1 className="sr-only">Ask {current.name}</h1>
            <div className="flex flex-1 flex-col gap-12 pb-10">
              {turns.map((t) => (
                <article
                  key={t.id}
                  ref={t === turns.at(-1) ? newest : undefined}
                  onClick={() => setSelected(t.id)}
                  className={cx(
                    "flex scroll-mt-28 flex-col gap-4 transition-opacity md:scroll-mt-24",
                    active?.id !== t.id && "opacity-60 hover:opacity-100",
                  )}
                >
                  {t.voice ? (
                    <SpokenQuestion turn={t} onAsk={voice.ask} />
                  ) : (
                    <h2 className={QUESTION}>{t.question}</h2>
                  )}
                  {t.discarded.map((d, i) => (
                    <p key={i} className="text-soft decoration-fail line-through">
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
                  ) : !t.done && (!t.voice || t.voice.heard) ? (
                    <p className="text-soft flex items-center gap-2">
                      <Spinner /> {t.nodes.at(-1) ? STEPS[t.nodes.at(-1)!.node] : "Thinking…"}
                    </p>
                  ) : null}
                  {t.voice && <SpokenText voice={t.voice} />}
                  {t.voice?.notice && <p className="text-soft">{t.voice.notice}</p>}
                  {t.error && <p className="text-fail">{t.error}</p>}
                  {t.answer && (
                    <div className="text-soft flex flex-wrap items-center gap-x-4 gap-y-1 text-sm tabular-nums">
                      <Verdict answer={t.answer} />
                      <span>
                        {t.answer.cache_hit ? "from the cache in" : "answered in"}{" "}
                        {ms(t.answer.latency_ms)}
                      </span>
                      {t.voice?.firstAudioMs != null && (
                        <span title="From the end of your question to the first sound">
                          spoke after {ms(t.voice.firstAudioMs)}
                        </span>
                      )}
                      {t.answer.cost_usd > 0 && <span>{usd(t.answer.cost_usd)}</span>}
                      {t.answer.attempts > 1 && <span>searched twice</span>}
                      {t.answer.degraded.length > 0 && (
                        <Status tone="warn">without {t.answer.degraded.join(", ")}</Status>
                      )}
                      {t.answer.trace_id && (
                        <Link
                          href={`/app/traces?id=${t.answer.trace_id}`}
                          className="hover:text-ink underline underline-offset-4"
                        >
                          See the trace
                        </Link>
                      )}
                    </div>
                  )}
                </article>
              ))}
            </div>
          </>
        )}

        <div className={cx("bg-ground flex flex-col gap-2", !empty && "sticky bottom-0 pt-2 pb-4")}>
          <VoiceStatus voice={voice} step={currentStep(talking)} />
          <form
            onSubmit={(e) => {
              e.preventDefault();
              void send(question);
            }}
            className="border-ink focus-within:outline-ink flex items-center gap-1.5 rounded-lg border-2 p-1.5 focus-within:outline-2"
          >
            <input
              value={question}
              onChange={(e) => setQuestion(e.target.value)}
              placeholder={`Ask ${current.name}…`}
              aria-label="Your question"
              maxLength={4000}
              className="placeholder:text-soft min-w-0 flex-1 bg-transparent px-3 py-2 text-lg outline-none"
            />
            {voice.info && !voice.unsupported && <TalkButton voice={voice} />}
            {busy ? (
              <Button
                type="button"
                className="min-h-11"
                onClick={() => {
                  abort.current?.abort();
                  voice.cancel();
                }}
              >
                Stop
              </Button>
            ) : (
              <Button
                type="submit"
                variant="primary"
                className="min-h-11 px-5"
                disabled={!question.trim()}
              >
                Ask
              </Button>
            )}
          </form>
          <div className="text-soft flex flex-wrap items-center gap-x-5 gap-y-1 text-sm">
            <label className="flex items-center gap-1.5">
              Search with
              <select
                value={mode}
                onChange={(e) => setMode(e.target.value as RetrievalMode)}
                className="text-ink bg-transparent py-1 font-semibold underline decoration-dotted underline-offset-4"
              >
                {MODES.map((m) => (
                  <option key={m.value} value={m.value}>
                    {m.label}
                  </option>
                ))}
              </select>
            </label>
            {voice.info && !voice.unsupported && (
              <label className="flex cursor-pointer items-center gap-1.5">
                <input
                  type="checkbox"
                  className="size-4"
                  checked={voice.interruptBySpeaking}
                  onChange={(e) => voice.setInterruptBySpeaking(e.target.checked)}
                />
                Interrupt by speaking
              </label>
            )}
            {!empty && (
              <button
                type="button"
                disabled={busy}
                className="text-ink ml-auto font-semibold underline underline-offset-4 disabled:opacity-45"
                onClick={() => {
                  setTurns([]);
                  setConversationId(null);
                }}
              >
                New chat
              </button>
            )}
          </div>
          {voice.info && voice.unsupported && (
            <p className="text-soft text-sm">{voice.unsupported} Typing works as usual.</p>
          )}
          {empty && (
            <p className="text-soft max-w-[70ch] text-sm">
              {access.data?.quotes_only &&
                "No language model is running here, so answers are quoted from the documents. "}
              {voice.info &&
                !voice.unsupported &&
                (voice.info.third_party
                  ? "Your voice goes to a speech provider and isn't stored by Strata."
                  : "Your voice is processed on this server and isn't stored.")}
            </p>
          )}
        </div>

        {empty && current.is_public && (
          <ul aria-label="Questions to try" className="border-line mt-9 border-t">
            {EXAMPLES.map((q) => (
              <li key={q} className="border-line border-b">
                <button
                  type="button"
                  onClick={() => void send(q)}
                  className="group hover:bg-tint flex w-full items-center justify-between gap-4 px-2 py-3 text-left text-[17px] transition-colors"
                >
                  {q}
                  <Icon
                    name="arrow"
                    className="text-soft group-hover:text-ink size-5 transition-transform group-hover:translate-x-1"
                  />
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <aside
        aria-label="Evidence"
        className={cx(
          "bg-tint flex-col gap-8 p-5 md:p-8 lg:sticky lg:top-16 lg:h-[calc(100dvh-4rem)] lg:self-start lg:overflow-y-auto",
          empty ? "hidden" : "flex",
        )}
      >
        {talking && (
          <SourceSpace
            collectionId={current.id}
            spotlight={speakingChunks}
            label={sentence?.source ?? null}
          />
        )}
        <section className="flex flex-col gap-3">
          <h2 className="text-xl">Evidence</h2>
          {active && (
            <Sources
              turn={active}
              speaking={speakingChunks}
              active={hovered && hovered.turn === active.id ? hovered.n : null}
              onHover={(n) => setHovered(n == null ? null : { turn: active.id, n })}
            />
          )}
        </section>
        {active && (
          <section className="flex flex-col gap-3">
            <h2 className="text-xl">How it got there</h2>
            <Steps turn={active} />
          </section>
        )}
      </aside>
    </div>
  );
}
