"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useRef, useState } from "react";

import { Page } from "@/components/app/app-shell";
import { Icon } from "@/components/ui/icons";
import {
  Button,
  Empty,
  ErrorNote,
  Input,
  PageTitle,
  Panel,
  Spinner,
  Status,
} from "@/components/ui/primitives";
import { api } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { ago, cx } from "@/lib/format";
import { layerStyle, splitTitle } from "@/lib/layers";
import type { Collection, JobEvent } from "@/lib/types";

const STAGES: Record<JobEvent["stage"], string> = {
  queued: "Waiting",
  parsing: "Reading",
  chunking: "Splitting into passages",
  embedding: "Indexing",
  indexed: "Done",
  duplicate: "Already here",
  failed: "Failed",
};
const ORDER = Object.keys(STAGES);

type Upload = { key: string; name: string; event: JobEvent | null; error: string | null };

function UploadRow({ upload }: { upload: Upload }) {
  const stage = upload.event?.stage ?? "queued";
  const error = upload.error ?? upload.event?.error;
  const failed = Boolean(error) || stage === "failed";
  const finished = stage === "indexed" || stage === "duplicate";
  const done = Math.min(4, ORDER.indexOf(stage)) / 4;
  return (
    <li className="flex flex-col gap-1.5">
      <div className="flex items-center justify-between gap-3 text-[15px]">
        <span className="truncate font-semibold">{upload.name}</span>
        {failed ? (
          <Status tone="bad">Failed</Status>
        ) : stage === "duplicate" ? (
          <Status tone="warn">Already here</Status>
        ) : finished ? (
          <Status tone="good">{String(upload.event?.result.chunks ?? "")} passages</Status>
        ) : (
          <span className="text-soft text-sm">{STAGES[stage]}</span>
        )}
      </div>
      {!failed && !finished && (
        <div className="bg-line h-1.5 overflow-hidden rounded-full">
          <div
            className="bg-ink h-full origin-left transition-transform duration-500"
            style={{ transform: `scaleX(${Math.max(0.06, done)})` }}
          />
        </div>
      )}
      {error && <p className="text-fail text-sm">{error}</p>}
    </li>
  );
}

function Uploader({ collection, onDone }: { collection: Collection; onDone: () => void }) {
  const [uploads, setUploads] = useState<Upload[]>([]);
  const [dragging, setDragging] = useState(false);
  const [url, setUrl] = useState("");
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

  return (
    <Panel className="flex flex-col gap-5">
      <h2 className="text-xl">Add documents</h2>
      <button
        type="button"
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
          "border-ink/50 flex flex-col items-center gap-1 rounded-md border-2 border-dashed px-5 py-8 text-center transition-colors",
          dragging ? "bg-evidence border-ink" : "bg-ground hover:border-ink",
        )}
      >
        <Icon name="upload" className="mb-1 size-6" />
        <span className="font-semibold">Drop files here, or choose them</span>
        <span className="text-soft text-sm">PDF, Word, Markdown or text, up to 20 MB</span>
      </button>
      <input
        ref={input}
        type="file"
        multiple
        accept=".pdf,.docx,.md,.markdown,.txt"
        className="hidden"
        onChange={(e) => addFiles(e.target.files)}
      />
      <form
        className="flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          if (!url) return;
          setUrl("");
          void track(url, () => api.ingestUrl(collection.id, url));
        }}
      >
        <Input
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          type="url"
          aria-label="Web address"
          placeholder="Or paste a web address"
          className="flex-1"
        />
        <Button type="submit" disabled={!url}>
          Fetch
        </Button>
      </form>
      {uploads.length > 0 && (
        <ul className="flex flex-col gap-4" aria-live="polite">
          {uploads.map((u) => (
            <UploadRow key={u.key} upload={u} />
          ))}
        </ul>
      )}
    </Panel>
  );
}

const STRATEGIES = [
  ["recursive", "By structure", "Splits on headings, then paragraphs. Best for laws and manuals."],
  ["fixed", "Fixed size", "400-token windows that overlap. A plain baseline."],
  ["semantic", "By meaning", "Splits where the subject changes. For prose without headings."],
] as const;

function NewCollection() {
  const { select, refresh } = useCollection();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [strategy, setStrategy] = useState<"recursive" | "fixed" | "semantic">("recursive");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  if (!open) return <Button onClick={() => setOpen(true)}>New collection</Button>;
  return (
    <Panel className="mb-8 w-full">
      <form
        className="flex max-w-3xl flex-col gap-5"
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
        <Input
          autoFocus
          required
          value={name}
          onChange={(e) => setName(e.target.value)}
          aria-label="Collection name"
          placeholder="Collection name, for example Company policies"
        />
        <fieldset className="flex flex-col gap-2">
          <legend className="mb-2 font-semibold">How to split documents into passages</legend>
          {STRATEGIES.map(([value, label, hint]) => (
            <label key={value} className="flex cursor-pointer items-baseline gap-3">
              <input
                type="radio"
                name="strategy"
                value={value}
                checked={strategy === value}
                onChange={() => setStrategy(value)}
              />
              <span>
                <span className="font-semibold">{label}.</span>{" "}
                <span className="text-soft">{hint}</span>
              </span>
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
    </Panel>
  );
}

/** Each document with its layer drawn on its side, to the scale of its passages. */
function DocumentList({ collection }: { collection: Collection }) {
  const qc = useQueryClient();
  const docs = useQuery({
    queryKey: ["documents", collection.id],
    queryFn: () => api.documents(collection.id),
  });
  const [error, setError] = useState<unknown>(null);
  if (docs.isLoading) return <Spinner />;
  if (docs.error) return <ErrorNote error={docs.error} />;
  const rows = docs.data ?? [];
  if (!rows.length)
    return <Empty title="No documents yet">Drop in a file to add the first layer.</Empty>;
  const largest = Math.max(...rows.map((d) => d.chunk_count), 1);
  return (
    <>
      <ErrorNote error={error} />
      <ol className="border-line border-t">
        {rows.map((d, i) => {
          const [name, rest] = splitTitle(d.title);
          return (
            <li
              key={d.id}
              id={d.id}
              className={cx(
                "border-line target:bg-evidence/50 grid scroll-mt-28 grid-cols-[minmax(0,1fr)_auto] items-center gap-x-5 gap-y-1.5 border-b py-2.5",
                collection.is_public
                  ? "md:grid-cols-[minmax(0,1fr)_minmax(120px,34%)_3rem]"
                  : "md:grid-cols-[minmax(0,1fr)_minmax(120px,30%)_7rem]",
              )}
            >
              <p className="leading-snug">
                <span className="font-semibold">{name}</span>
                {rest && <span className="text-soft"> {rest}</span>}
              </p>
              <span className="max-md:order-last max-md:col-span-2">
                <span
                  aria-hidden
                  className="border-ink block h-5 min-w-1.5 rounded-sm border"
                  style={{ ...layerStyle(i), width: `${(d.chunk_count / largest) * 100}%` }}
                />
              </span>
              <span className="flex items-center justify-end gap-3 text-[15px] tabular-nums">
                {d.status === "indexed" ? (
                  <span title={`Added ${ago(d.created_at)}`}>{d.chunk_count}</span>
                ) : (
                  <Status tone={d.status === "failed" ? "bad" : "warn"}>{d.status}</Status>
                )}
                {!collection.is_public && (
                  <button
                    className="text-fail text-sm underline underline-offset-4"
                    onClick={async () => {
                      try {
                        await api.deleteDocument(d.id);
                      } catch (err) {
                        setError(err);
                      }
                      void qc.invalidateQueries({ queryKey: ["documents", collection.id] });
                    }}
                  >
                    Delete
                  </button>
                )}
              </span>
            </li>
          );
        })}
      </ol>
    </>
  );
}

export function Workspace() {
  const access = useQuery({ queryKey: ["capabilities"], queryFn: api.capabilities });
  const { current, loading, error, refresh } = useCollection();
  const qc = useQueryClient();
  const canWrite = access.data?.can_write ?? false;
  const splitting = STRATEGIES.find(([value]) => value === current?.chunk_strategy)?.[1];

  return (
    <Page>
      <div className="flex flex-wrap items-start justify-between gap-x-6">
        <PageTitle title={current?.name ?? "Documents"}>
          {current
            ? `${current.document_count} documents, ${current.chunk_count} passages, one layer each. A thicker layer holds more passages.`
            : "A collection is a set of documents you can ask about."}
        </PageTitle>
        {canWrite && <NewCollection />}
      </div>
      <ErrorNote error={error ?? access.error} />
      {loading ? (
        <Spinner />
      ) : !current ? (
        <Empty title="No collections yet">Create one, then add documents to it.</Empty>
      ) : (
        <div className="grid grid-cols-1 items-start gap-10 lg:grid-cols-[minmax(0,1fr)_340px]">
          <DocumentList collection={current} />
          <div className="flex flex-col gap-6 lg:sticky lg:top-24">
            {current.is_public ? (
              <Panel className="flex flex-col gap-2">
                <h2 className="text-xl">Read-only demo</h2>
                <p>
                  Anyone can ask about this collection. Nobody can change it.
                  {!canWrite && " Run Strata yourself to add your own documents."}
                </p>
                <a
                  href="https://github.com/rakeshnayak2001/strata#quick-start"
                  className="font-semibold underline underline-offset-4"
                >
                  Run it yourself
                </a>
              </Panel>
            ) : (
              <Uploader
                collection={current}
                onDone={() => {
                  refresh();
                  void qc.invalidateQueries({ queryKey: ["documents", current.id] });
                }}
              />
            )}
            <dl className="text-soft grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-[15px]">
              <dt>Split</dt>
              <dd className="text-ink">{splitting ?? current.chunk_strategy}</dd>
              <dt>Embeddings</dt>
              <dd className="text-ink break-words">{current.embedding_model}</dd>
            </dl>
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
          </div>
        </div>
      )}
    </Page>
  );
}
