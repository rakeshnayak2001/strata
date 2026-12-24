"use client";

import { useQuery } from "@tanstack/react-query";
import dynamic from "next/dynamic";
import { useEffect, useState } from "react";

import { StaticSpace } from "@/components/explore/static-space";
import { Page } from "@/components/app/app-shell";
import { Icon } from "@/components/ui/icons";
import {
  Button,
  Empty,
  ErrorNote,
  Input,
  PageTitle,
  Select,
  Spinner,
} from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { cx, ms, pct } from "@/lib/format";
import { layerStyle } from "@/lib/layers";
import { useLayers, useMarks } from "@/lib/layers-context";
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

function Passage({ id, onSelect }: { id: string; onSelect: (id: string | null) => void }) {
  const chunk = useQuery({ queryKey: ["chunk", id], queryFn: () => api.chunk(id) });
  if (chunk.isLoading) return <Spinner />;
  if (chunk.error) return <ErrorNote error={chunk.error} />;
  const c = chunk.data!;
  return (
    <section aria-label="Passage" className="flex flex-col gap-3">
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-xl leading-snug">{c.heading_path.at(-1) ?? c.document_title}</h2>
        <button
          aria-label="Close passage"
          className="hover:bg-ground rounded p-1.5"
          onClick={() => onSelect(null)}
        >
          <Icon name="cross" />
        </button>
      </div>
      <p className="text-soft text-sm">{c.document_title}</p>
      <p className="max-h-[38dvh] overflow-y-auto text-[15px] leading-relaxed whitespace-pre-wrap">
        {c.content}
      </p>
      <div className="flex justify-between">
        <Button variant="ghost" disabled={!c.previous_id} onClick={() => onSelect(c.previous_id!)}>
          <Icon name="back" /> Previous
        </Button>
        <Button variant="ghost" disabled={!c.next_id} onClick={() => onSelect(c.next_id!)}>
          Next <Icon name="arrow" />
        </Button>
      </div>
    </section>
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

  const data = projection.data;
  const { indexOf } = useLayers();
  const documentOf = new Map(data?.points.map((p) => [p.chunk_id, data.documents[p.doc]?.id]));
  useMarks(
    (query?.hits ?? []).map((h) => ({
      documentId: documentOf.get(h.chunk_id) ?? "",
      label: "",
      reading: h.chunk_id === selected,
    })),
  );

  if (!current)
    return (
      <Page>
        <Empty title="No collection yet">
          Add documents first, then come back to see them here.
        </Empty>
      </Page>
    );

  return (
    <Page>
      <PageTitle title="Where the passages sit">
        Every passage is a point, close to others that mean something similar. Ask a question to see
        where it lands and which passages the search returns.{" "}
        {animated
          ? "Drag to turn, scroll to fly in, click a point to read it."
          : "Click a point to read it."}
      </PageTitle>

      <form
        className="mb-6 flex flex-wrap gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          if (!text.trim()) return;
          setBusy(true);
          setError(null);
          try {
            setQuery(await api.projectQuery(current.id, text, mode));
            setSelected(null);
          } catch (err) {
            setError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        <Input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Where does this question land? Try: freedom of speech"
          aria-label="Question to place"
          className="min-w-60 flex-1"
        />
        <Select
          aria-label="Search with"
          value={mode}
          onChange={(e) => setMode(e.target.value as RetrievalMode)}
        >
          <option value="hybrid_rerank">Hybrid + rerank</option>
          <option value="hybrid">Hybrid</option>
          <option value="vector_rerank">Vector + rerank</option>
          <option value="vector">Vector only</option>
          <option value="bm25">Keyword only</option>
        </Select>
        <Button type="submit" variant="primary" disabled={busy || !text.trim()}>
          {busy ? <Spinner /> : "Place it"}
        </Button>
        {query && (
          <Button type="button" variant="ghost" onClick={() => setQuery(null)}>
            Clear
          </Button>
        )}
      </form>
      <ErrorNote error={error ?? projection.error} />

      <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div>
          <div className="bg-tint border-ink/35 relative h-[62dvh] min-h-[420px] overflow-hidden rounded-lg border">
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
                <StaticSpace
                  projection={data}
                  query={query}
                  hiddenDocs={hidden}
                  selected={selected}
                  onSelect={setSelected}
                />
              )
            ) : projection.isLoading ? (
              <div className="flex size-full items-center justify-center">
                <Spinner />
              </div>
            ) : (
              <div className="p-8">
                <Empty title="Nothing to show yet">Add documents to this collection first.</Empty>
              </div>
            )}
            {hoverLabel && (
              <p className="bg-ink pointer-events-none absolute top-3 left-3 max-w-sm rounded-sm px-2 py-1 text-sm font-semibold text-white">
                {hoverLabel}
              </p>
            )}
          </div>
          {data && (
            <p className="text-soft mt-2 text-sm">
              {data.points.length} passages in {data.documents.length} documents. Flattening{" "}
              {current.embedding_model} to three dimensions keeps{" "}
              {pct(
                data.explained_variance.reduce((a, b) => a + b, 0),
                1,
              )}{" "}
              of the detail, so near points are a hint, not proof.
            </p>
          )}
        </div>

        <aside className="bg-tint flex flex-col gap-7 self-start rounded-lg p-5">
          {selected && <Passage id={selected} onSelect={setSelected} />}
          {query && (
            <section aria-label="Returned passages" className="flex flex-col gap-2">
              <h2 className="text-xl">Returned in {ms(query.timings_ms.total)}</h2>
              <ol className="-mx-2">
                {query.hits.map((h) => (
                  <li key={h.chunk_id}>
                    <button
                      className={cx(
                        "flex w-full items-baseline gap-2.5 rounded px-2 py-1.5 text-left text-[15px]",
                        selected === h.chunk_id ? "bg-ground font-semibold" : "hover:bg-ground",
                      )}
                      onClick={() => setSelected(h.chunk_id)}
                    >
                      <span className="text-soft tabular-nums">{h.rank}</span>
                      <span className="line-clamp-2">{h.heading ?? h.document_title}</span>
                    </button>
                  </li>
                ))}
              </ol>
            </section>
          )}
          {data && (
            <section className="flex flex-col gap-2">
              <h2 className="text-xl">Documents</h2>
              <ul className="-mx-2 flex max-h-96 flex-col overflow-y-auto">
                {data.documents.map((d) => (
                  <li key={d.id}>
                    <button
                      aria-pressed={!hidden.has(d.index)}
                      title={hidden.has(d.index) ? "Show" : "Hide"}
                      onClick={() =>
                        setHidden((h) => {
                          const next = new Set(h);
                          if (next.has(d.index)) next.delete(d.index);
                          else next.add(d.index);
                          return next;
                        })
                      }
                      className={cx(
                        "hover:bg-ground flex w-full items-center gap-2.5 rounded px-2 py-1 text-left text-[15px]",
                        hidden.has(d.index) && "text-soft line-through",
                      )}
                    >
                      <span
                        className="border-ink h-4 w-6 shrink-0 rounded-sm border"
                        style={hidden.has(d.index) ? undefined : layerStyle(indexOf(d.id))}
                      />
                      <span className="truncate">{d.title}</span>
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          )}
        </aside>
      </div>
    </Page>
  );
}
