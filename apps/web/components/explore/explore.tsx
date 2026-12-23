"use client";

import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";

import {
  Badge,
  Button,
  Card,
  Empty,
  ErrorNote,
  Eyebrow,
  Spinner,
} from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { cx, docColor, ms, pct } from "@/lib/format";
import { useAnimatedScene } from "@/lib/motion";
import type { ProjectedQuery, RetrievalMode } from "@/lib/types";

// three.js needs the browser; load the scene only on the client, after first paint.
const VectorSpace = dynamic(() => import("@/components/explore/vector-space"), {
  ssr: false,
  loading: () => (
    <div className="flex size-full items-center justify-center">
      <Spinner />
    </div>
  ),
});

function ChunkPanel({ id, onSelect }: { id: string; onSelect: (id: string) => void }) {
  const chunk = useQuery({ queryKey: ["chunk", id], queryFn: () => api.chunk(id) });
  if (chunk.isLoading) return <Spinner />;
  if (chunk.error) return <ErrorNote error={chunk.error} />;
  const c = chunk.data!;
  return (
    <div className="flex flex-col gap-3">
      <p className="text-muted font-mono text-[11px]">
        {c.document_title} · chunk #{c.ordinal} · {c.token_count} tokens
      </p>
      <p className="font-serif text-xl leading-snug">{c.heading_path.at(-1) ?? c.document_title}</p>
      <p className="text-muted max-h-72 overflow-y-auto text-sm leading-relaxed whitespace-pre-wrap">
        {c.content}
      </p>
      <div className="flex justify-between gap-2">
        {c.previous_id ? (
          <Button variant="ghost" className="px-0" onClick={() => onSelect(c.previous_id!)}>
            ← previous chunk
          </Button>
        ) : (
          <span />
        )}
        {c.next_id && (
          <Button variant="ghost" className="px-0" onClick={() => onSelect(c.next_id!)}>
            next chunk →
          </Button>
        )}
      </div>
    </div>
  );
}

export function Explore() {
  const { current } = useCollection();
  return <CollectionSpace key={current?.id} />;
}
function CollectionSpace() {
  const { current } = useCollection();
  const animated = useAnimatedScene();
  const [text, setText] = useState("");
  const [mode, setMode] = useState<RetrievalMode>("hybrid_rerank");
  const [query, setQuery] = useState<ProjectedQuery | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [hidden, setHidden] = useState<Set<number>>(new Set());
  const [hoverLabel, setHoverLabel] = useState<string | null>(null);

  const projection = useQuery({
    queryKey: ["projection", current?.id, current?.chunk_count],
    queryFn: () => api.projection(current!.id),
    enabled: Boolean(current),
    staleTime: 0,
  });

  useEffect(() => {
    const onHover = (e: Event) => setHoverLabel((e as CustomEvent<string | null>).detail);
    window.addEventListener("strata:hover", onHover);
    return () => window.removeEventListener("strata:hover", onHover);
  }, []);

  if (!current) return <Empty title="No collection selected" />;
  const data = projection.data;

  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <Eyebrow>Explore · {current.name}</Eyebrow>
          <h1 className="mt-2 font-serif text-4xl md:text-5xl">
            Fly through <em className="text-amber">the vectors.</em>
          </h1>
          <p className="text-muted mt-2 max-w-2xl text-sm">
            Up to 5,000 chunks projected from {current.embedding_model}&rsquo;s 768 dimensions to 3
            with PCA and coloured by document.{" "}
            {animated
              ? "Drag to orbit, scroll to fly in."
              : "The static view shows the first two axes."}{" "}
            Ask something to see where it lands and what the retriever actually returned.
          </p>
        </div>
        {data && (
          <Badge title="Share of the embeddings' variance the 3 axes keep">
            PCA keeps{" "}
            {pct(
              data.explained_variance.reduce((a, b) => a + b, 0),
              1,
            )}{" "}
            of variance
          </Badge>
        )}
      </header>

      <form
        className="flex flex-wrap gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!text.trim()) return;
          setBusy(true);
          setError(null);
          try {
            setQuery(await api.projectQuery(current.id, text, mode));
          } catch (err) {
            setError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        <input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Where does this question land? e.g. freedom of speech"
          className="border-line bg-ink focus:border-amber min-w-60 flex-1 rounded-full border px-5 py-2.5 outline-none"
        />
        <select
          value={mode}
          onChange={(e) => setMode(e.target.value as RetrievalMode)}
          className="border-line bg-ink rounded-full border px-3 text-sm outline-none"
          aria-label="Retrieval mode"
        >
          <option value="hybrid_rerank">Hybrid + rerank</option>
          <option value="hybrid">Hybrid</option>
          <option value="vector_rerank">Vector + rerank</option>
          <option value="vector">Vector</option>
          <option value="bm25">Keyword</option>
        </select>
        <Button type="submit" variant="primary" disabled={busy || !text.trim()}>
          {busy ? <Spinner /> : "Project"}
        </Button>
        {query && (
          <Button type="button" variant="ghost" onClick={() => setQuery(null)}>
            Clear
          </Button>
        )}
      </form>
      <ErrorNote error={error ?? projection.error} />

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_320px]">
        <div className="border-line relative h-[68dvh] min-h-[420px] overflow-hidden rounded-3xl border">
          {data && data.points.length > 0 ? (
            animated ? (
              <VectorSpace
                projection={data}
                query={query}
                hiddenDocs={hidden}
                selected={selected}
                onSelect={setSelected}
                reducedMotion={false}
              />
            ) : (
              <svg
                role="group"
                aria-label="Static PCA projection"
                viewBox="-1.35 -1.35 2.7 2.7"
                className="size-full"
              >
                {data.points
                  .filter((p) => !hidden.has(p.doc))
                  .map((p) => {
                    const hit = query?.hits.some((h) => h.chunk_id === p.chunk_id);
                    return (
                      <g key={p.chunk_id}>
                        {hit && query?.point && (
                          <line
                            x1={query.point.x}
                            y1={-query.point.y}
                            x2={p.x}
                            y2={-p.y}
                            stroke="#e0a85a"
                            strokeWidth={0.004}
                          />
                        )}
                        <circle
                          cx={p.x}
                          cy={-p.y}
                          r={hit || selected === p.chunk_id ? 0.026 : 0.012}
                          fill={hit ? "#e0a85a" : docColor(p.doc)}
                          role="button"
                          aria-label={p.heading ?? "Chunk " + p.ordinal}
                          tabIndex={0}
                          onClick={() => setSelected(p.chunk_id)}
                          onKeyDown={(e) => {
                            if (e.key === "Enter" || e.key === " ") setSelected(p.chunk_id);
                          }}
                        >
                          <title>{p.heading}</title>
                        </circle>
                      </g>
                    );
                  })}
                {query?.point && (
                  <circle cx={query.point.x} cy={-query.point.y} r={0.035} fill="white" />
                )}
              </svg>
            )
          ) : projection.isLoading ? (
            <div className="flex size-full items-center justify-center">
              <Spinner />
            </div>
          ) : (
            <div className="flex size-full items-center justify-center p-8">
              <Empty title="Nothing to project">Add documents to this collection first.</Empty>
            </div>
          )}
          {hoverLabel && (
            <p className="bg-ink/80 border-line pointer-events-none absolute top-4 left-4 max-w-sm rounded-xl border px-3 py-2 text-xs backdrop-blur">
              {hoverLabel}
            </p>
          )}
          {data && (
            <p className="text-muted pointer-events-none absolute bottom-4 left-4 font-mono text-[11px]">
              {data.points.length} chunks · {data.documents.length} documents
            </p>
          )}
        </div>

        <aside className="flex flex-col gap-4">
          {query && (
            <Card className="p-5">
              <Eyebrow className="mb-3">Retrieved · {ms(query.timings_ms.total)}</Eyebrow>
              <ol className="flex flex-col gap-1.5">
                {query.hits.map((h) => (
                  <li key={h.chunk_id}>
                    <button
                      className={cx(
                        "flex w-full items-baseline gap-2 text-left text-xs",
                        selected === h.chunk_id ? "text-amber" : "hover:text-paper text-muted",
                      )}
                      onClick={() => setSelected(h.chunk_id)}
                    >
                      <span className="font-mono">{h.rank}.</span>
                      <span className="truncate">{h.heading ?? h.document_title}</span>
                    </button>
                  </li>
                ))}
              </ol>
            </Card>
          )}
          {selected && (
            <Card className="p-5">
              <Eyebrow className="mb-3">Chunk</Eyebrow>
              <ChunkPanel id={selected} onSelect={setSelected} />
            </Card>
          )}
          {data && (
            <Card className="p-5">
              <Eyebrow className="mb-3">Documents</Eyebrow>
              <ul className="flex max-h-80 flex-col gap-1 overflow-y-auto">
                {data.documents.map((d) => (
                  <li key={d.id}>
                    <button
                      onClick={() =>
                        setHidden((h) => {
                          const next = new Set(h);
                          if (next.has(d.index)) next.delete(d.index);
                          else next.add(d.index);
                          return next;
                        })
                      }
                      className={cx(
                        "flex w-full items-center gap-2 text-left text-xs transition-opacity",
                        hidden.has(d.index) && "opacity-30",
                      )}
                    >
                      <span
                        className="size-2 shrink-0 rounded-full"
                        style={{ background: docColor(d.index) }}
                      />
                      <span className="truncate">{d.title}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </Card>
          )}
        </aside>
      </div>
    </div>
  );
}
