"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { motion, AnimatePresence } from "motion/react";
import { useCallback, useRef, useState } from "react";

import { JellyList } from "@/components/effects/jelly-scroll";
import { ParticleDissolve } from "@/components/effects/particle-dissolve";
import {
  Badge,
  Button,
  Card,
  Empty,
  ErrorNote,
  Eyebrow,
  PageTitle,
  Spinner,
} from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { ago, cx } from "@/lib/format";
import type { Collection, DocumentRow, JobEvent } from "@/lib/types";

const STAGES: JobEvent["stage"][] = ["queued", "parsing", "chunking", "embedding", "indexed"];

type Upload = { key: string; name: string; event: JobEvent | null; error: string | null };

function StageBar({ event }: { event: JobEvent | null }) {
  const stage = event?.stage ?? "queued";
  const index = stage === "duplicate" ? STAGES.length - 1 : STAGES.indexOf(stage);
  return (
    <div className="flex gap-1">
      {STAGES.map((s, i) => (
        <div key={s} className="flex flex-1 flex-col gap-1">
          <div
            className={cx(
              "h-1 rounded-full transition-colors duration-500",
              stage === "failed"
                ? "bg-red-500/60"
                : i < index || stage === "indexed" || stage === "duplicate"
                  ? "bg-amber"
                  : i === index
                    ? "bg-amber/50 animate-pulse"
                    : "bg-line",
            )}
          />
          <span className="text-muted font-mono text-[9px] uppercase">{s}</span>
        </div>
      ))}
    </div>
  );
}

function Uploader({ collection, onDone }: { collection: Collection; onDone: () => void }) {
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [dragging, setDragging] = useState(false);
  const [url, setUrl] = useState("");
  const [error, setError] = useState<unknown>(null);
  const input = useRef<HTMLInputElement>(null);

  const track = useCallback(
    async (name: string, start: () => Promise<{ job_id: string }>) => {
      const key = `${name}-${Date.now()}-${Math.random()}`;
      setUploads((u) => [{ key, name, event: null, error: null }, ...u]);
      const update = (patch: Partial<Upload>) =>
        setUploads((u) => u.map((x) => (x.key === key ? { ...x, ...patch } : x)));
      try {
        const { job_id } = await start();
        await api.watchJob(job_id, (event) => update({ event }));
      } catch (err) {
        update({ error: err instanceof Error ? err.message : "Upload failed" });
      } finally {
        onDone();
      }
    },
    [onDone],
  );

  const addFiles = (files: FileList | null) => {
    if (!files) return;
    for (const file of Array.from(files))
      void track(file.name, () => api.upload(collection.id, file));
  };

  if (collection.is_public) {
    return (
      <Card className="p-6 text-sm">
        <Eyebrow>Read-only</Eyebrow>
        <p className="text-muted mt-2">
          This collection is read-only. Select a private collection to upload documents.
        </p>
      </Card>
    );
  }

  return (
    <div className="flex flex-col gap-4">
      <div
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={(e) => {
          e.preventDefault();
          setDragging(false);
          addFiles(e.dataTransfer.files);
        }}
        onClick={() => input.current?.click()}
        className={cx(
          "flex cursor-pointer flex-col items-center gap-2 rounded-2xl border border-dashed px-6 py-10 text-center transition-colors",
          dragging ? "border-amber bg-amber/5" : "border-line hover:border-muted",
        )}
      >
        <p className="font-serif text-2xl">Drop documents here</p>
        <p className="text-muted text-sm">PDF, DOCX, Markdown or text · up to 20 MB</p>
        <input
          ref={input}
          type="file"
          multiple
          accept=".pdf,.docx,.md,.markdown,.txt"
          className="hidden"
          onChange={(e) => addFiles(e.target.files)}
        />
      </div>
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          setError(null);
          if (!url) return;
          const target = url;
          setUrl("");
          void track(target, () => api.ingestUrl(collection.id, target)).catch(setError);
        }}
      >
        <input
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          type="url"
          placeholder="…or paste a URL to fetch and index"
          className="border-line bg-ink focus:border-amber flex-1 rounded-full border px-4 py-2 text-sm outline-none"
        />
        <Button type="submit" disabled={!url}>
          Fetch
        </Button>
      </form>
      <ErrorNote error={error} />
      <AnimatePresence initial={false}>
        {uploads.map((u) => {
          const finished = u.event?.stage === "indexed" || u.event?.stage === "duplicate";
          return (
            <motion.div
              key={u.key}
              layout
              initial={{ opacity: 0, y: -8 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0 }}
            >
              <Card className="relative overflow-hidden p-4">
                {/* The card dissolves into particles as its text becomes chunks. */}
                <ParticleDissolve active={finished} />
                <div className="relative flex items-center justify-between gap-3">
                  <p className="truncate text-sm">{u.name}</p>
                  {u.error || u.event?.stage === "failed" ? (
                    <Badge tone="bad">failed</Badge>
                  ) : u.event?.stage === "duplicate" ? (
                    <Badge tone="warn">already indexed</Badge>
                  ) : finished ? (
                    <Badge tone="good">{String(u.event?.result.chunks ?? "")} chunks</Badge>
                  ) : (
                    <Spinner />
                  )}
                </div>
                <div className="relative mt-3">
                  <StageBar event={u.event} />
                </div>
                {(u.error || u.event?.error) && (
                  <p className="relative mt-2 text-xs text-red-300">{u.error ?? u.event?.error}</p>
                )}
              </Card>
            </motion.div>
          );
        })}
      </AnimatePresence>
    </div>
  );
}

function NewCollection() {
  const { select, refresh } = useCollection();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [strategy, setStrategy] = useState<"recursive" | "fixed" | "semantic">("recursive");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  if (!open) {
    return (
      <Button variant="primary" onClick={() => setOpen(true)}>
        New collection
      </Button>
    );
  }
  return (
    <Card className="w-full p-5">
      <form
        className="flex flex-col gap-4"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(null);
          try {
            const created = await api.createCollection({ name, chunking: { strategy } });
            refresh();
            select(created.id);
            setOpen(false);
            setName("");
          } catch (err) {
            setError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        <input
          autoFocus
          required
          value={name}
          onChange={(e) => setName(e.target.value)}
          placeholder="Collection name, e.g. Company policies"
          className="border-line bg-ink focus:border-amber rounded-xl border px-4 py-2.5 text-sm outline-none"
        />
        <fieldset className="grid gap-2 sm:grid-cols-3">
          {(
            [
              [
                "recursive",
                "Recursive",
                "Splits on headings, then paragraphs. Best for structured docs.",
              ],
              ["fixed", "Fixed", "400-token windows with overlap. A predictable baseline."],
              ["semantic", "Semantic", "Breaks where meaning shifts. For unstructured prose."],
            ] as const
          ).map(([value, label, hint]) => (
            <label
              key={value}
              className={cx(
                "cursor-pointer rounded-xl border p-3 text-sm transition-colors",
                strategy === value ? "border-amber bg-amber/5" : "border-line hover:border-muted",
              )}
            >
              <input
                type="radio"
                name="strategy"
                value={value}
                checked={strategy === value}
                onChange={() => setStrategy(value)}
                className="sr-only"
              />
              <span className="block">{label}</span>
              <span className="text-muted block text-xs">{hint}</span>
            </label>
          ))}
        </fieldset>
        <ErrorNote error={error} />
        <div className="flex gap-2">
          <Button type="submit" variant="primary" disabled={busy || !name}>
            {busy ? <Spinner /> : "Create"}
          </Button>
          <Button type="button" variant="ghost" onClick={() => setOpen(false)}>
            Cancel
          </Button>
        </div>
      </form>
    </Card>
  );
}

function DocumentList({ collection }: { collection: Collection }) {
  const docs = useQuery({
    queryKey: ["documents", collection.id],
    queryFn: () => api.documents(collection.id),
  });
  const qc = useQueryClient();
  if (docs.isLoading) return <Spinner />;
  if (docs.error) return <ErrorNote error={docs.error} />;
  const rows: DocumentRow[] = docs.data ?? [];
  if (!rows.length) return <Empty title="No documents yet">Upload a file or paste a URL.</Empty>;
  return (
    <JellyList className="flex flex-col gap-2">
      {rows.map((d) => (
        <Card key={d.id} className="flex items-center justify-between gap-4 px-4 py-3">
          <div className="min-w-0">
            <p className="truncate text-sm">{d.title}</p>
            <p className="text-muted font-mono text-[11px]">
              {d.source_type} · {d.chunk_count} chunks · {ago(d.created_at)}
              {d.tags.length ? ` · ${d.tags.join(", ")}` : ""}
            </p>
          </div>
          <div className="flex shrink-0 items-center gap-2">
            <Badge tone={d.status === "indexed" ? "good" : d.status === "failed" ? "bad" : "warn"}>
              {d.status}
            </Badge>
            {!collection.is_public && (
              <button
                className="text-muted text-xs hover:text-red-300"
                onClick={async () => {
                  await api.deleteDocument(d.id);
                  void qc.invalidateQueries({ queryKey: ["documents", collection.id] });
                }}
              >
                Delete
              </button>
            )}
          </div>
        </Card>
      ))}
    </JellyList>
  );
}

export function Workspace() {
  const access = useQuery({ queryKey: ["capabilities"], queryFn: api.capabilities });
  const { current, collections, loading, error, refresh } = useCollection();
  const qc = useQueryClient();

  return (
    <>
      <PageTitle
        eyebrow="Workspace"
        title={
          <>
            Your documents, <em className="text-amber">broken down.</em>
          </>
        }
      >
        Each collection is chunked, embedded and indexed for both vector and keyword search.
      </PageTitle>
      <div className="mb-8 flex flex-wrap items-start gap-3">
        {access.data?.can_write ? (
          <NewCollection />
        ) : access.error ? (
          <ErrorNote error={access.error} />
        ) : access.data ? (
          <p className="text-muted text-sm">Read-only demo. Private workspaces require sign-in.</p>
        ) : (
          <Spinner />
        )}
      </div>
      <ErrorNote error={error} />
      {loading ? (
        <Spinner />
      ) : !current ? (
        <Empty title="No collections">Create one to get started.</Empty>
      ) : (
        <div className="grid grid-cols-1 gap-8 lg:grid-cols-[1.4fr_1fr]">
          <section className="flex flex-col gap-4">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h2 className="font-serif text-3xl">{current.name}</h2>
              <div className="flex flex-wrap gap-2">
                {current.is_public && <Badge tone="accent">public demo</Badge>}
                <Badge>{current.chunk_strategy} chunking</Badge>
                <Badge>{current.embedding_model}</Badge>
              </div>
            </div>
            {current.description && <p className="text-muted text-sm">{current.description}</p>}
            <p className="text-muted font-mono text-xs">
              {current.document_count} documents · {current.chunk_count} chunks ·{" "}
              {collections.length} {collections.length === 1 ? "collection" : "collections"}{" "}
              available
            </p>
            <DocumentList collection={current} />
          </section>
          <section className="flex flex-col gap-4">
            <Eyebrow>Add documents</Eyebrow>
            <Uploader
              collection={current}
              onDone={() => {
                refresh();
                void qc.invalidateQueries({ queryKey: ["documents", current.id] });
              }}
            />
            {!current.is_public && (
              <Button
                variant="danger"
                className="self-start"
                onClick={async () => {
                  if (!window.confirm(`Delete "${current.name}" and all its documents?`)) return;
                  await api.deleteCollection(current.id);
                  refresh();
                }}
              >
                Delete collection
              </Button>
            )}
          </section>
        </div>
      )}
    </>
  );
}
