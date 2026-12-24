"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import {
  Badge,
  Button,
  Card,
  CopyButton,
  ErrorNote,
  Eyebrow,
  PageTitle,
  Spinner,
} from "@/components/ui/primitives";
import { api, useApiUrl } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { ago, cx } from "@/lib/format";

const TOOLS = [
  ["list_collections", "Collections you can read, with document counts and chunking."],
  ["search_knowledge", "Ranked passages (hybrid search + rerank) with section, pages and score."],
  ["ask", "Strata's checked answer: status, groundedness and numbered sources."],
  ["ingest_url", "Fetch a page or PDF into one of your collections and wait for it to index."],
] as const;

type Client = "claude" | "cursor" | "stdio";

function snippet(client: Client, key: string, apiUrl: string): string {
  const url = `${apiUrl}/mcp/`;
  if (client === "cursor") {
    return JSON.stringify(
      { mcpServers: { strata: { url, headers: { Authorization: `Bearer ${key}` } } } },
      null,
      2,
    );
  }
  if (client === "claude") {
    return JSON.stringify(
      {
        mcpServers: {
          strata: {
            command: "npx",
            args: ["-y", "mcp-remote", url, "--header", "Authorization:${AUTH_HEADER}"],
            env: { AUTH_HEADER: `Bearer ${key}` },
          },
        },
      },
      null,
      2,
    );
  }
  return JSON.stringify(
    {
      mcpServers: {
        strata: {
          command: "uv",
          args: ["--directory", "/path/to/strata/apps/api", "run", "python", "-m", "strata.mcp"],
          env: {
            STRATA_API_KEY: key,
            DATABASE_URL: "postgresql+asyncpg://postgres:postgres@localhost:5432/strata",
          },
        },
      },
    },
    null,
    2,
  );
}

const CLIENTS: { id: Client; label: string; where: string }[] = [
  {
    id: "claude",
    label: "Claude Desktop",
    where: "Settings → Developer → Edit Config (claude_desktop_config.json)",
  },
  { id: "cursor", label: "Cursor", where: "~/.cursor/mcp.json, or .cursor/mcp.json in a project" },
  {
    id: "stdio",
    label: "Local (stdio)",
    where: "Any client, with the repo and database on the same machine",
  },
];

function Keys({ onCreated }: { onCreated: (key: string | null) => void }) {
  const qc = useQueryClient();
  const keys = useQuery({ queryKey: ["api-keys"], queryFn: api.apiKeys, retry: false });
  const [name, setName] = useState("Claude Desktop");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  return (
    <Card className="p-5">
      <Eyebrow className="mb-4">API keys</Eyebrow>
      <form
        className="flex flex-wrap gap-2"
        onSubmit={async (e) => {
          e.preventDefault();
          setBusy(true);
          setError(null);
          try {
            const created = await api.createApiKey(name);
            onCreated(created.key);
            void qc.invalidateQueries({ queryKey: ["api-keys"] });
          } catch (err) {
            setError(err);
          } finally {
            setBusy(false);
          }
        }}
      >
        <input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="border-line bg-ink focus:border-amber min-w-40 flex-1 rounded-full border px-4 py-2 text-sm outline-none"
          aria-label="Key name"
        />
        <Button type="submit" variant="primary" disabled={busy || !name}>
          {busy ? <Spinner /> : "Create key"}
        </Button>
      </form>
      <div className="mt-3">
        <ErrorNote error={error} />
      </div>
      <ul className="mt-4 flex flex-col gap-2">
        {keys.error ? (
          <li className="text-muted text-xs">Sign in to manage API keys.</li>
        ) : (
          keys.data?.map((k) => (
            <li
              key={k.id}
              className="border-line flex items-center justify-between gap-3 border-t pt-2 text-sm"
            >
              <div className="min-w-0">
                <p className="truncate">{k.name}</p>
                <p className="text-muted font-mono text-[11px]">
                  {k.prefix}… · created {ago(k.created_at)} ·{" "}
                  {k.last_used_at ? `used ${ago(k.last_used_at)}` : "never used"}
                </p>
              </div>
              <button
                className="text-muted text-xs hover:text-red-300"
                onClick={async () => {
                  try {
                    await api.revokeApiKey(k.id);
                    onCreated(null);
                  } catch (err) {
                    setError(err);
                  }
                  void qc.invalidateQueries({ queryKey: ["api-keys"] });
                }}
              >
                Revoke
              </button>
            </li>
          ))
        )}
      </ul>
    </Card>
  );
}

export function Connect() {
  const apiUrl = useApiUrl();
  const access = useQuery({ queryKey: ["capabilities"], queryFn: api.capabilities });
  const { current } = useCollection();
  const [key, setKey] = useState<string | null>(null);
  const [client, setClient] = useState<Client>("claude");
  const shownKey = key ?? "sk_strata_…";
  const config = snippet(client, shownKey, apiUrl);

  return (
    <>
      <PageTitle
        eyebrow="Connect"
        title={
          <>
            Your docs, as a tool <em className="text-amber">any agent can use.</em>
          </>
        }
      >
        Strata is an MCP server. Add it to Claude Desktop or Cursor and your collections become
        tools the model can call, with the same retrieval, critic and citations as this app.
      </PageTitle>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="flex flex-col gap-6">
          {key && (
            <Card className="border-amber/50 p-5">
              <Eyebrow className="text-amber mb-2">New key · shown once</Eyebrow>
              <div className="flex items-center gap-3">
                <code className="bg-ink flex-1 overflow-x-auto rounded-lg px-3 py-2 font-mono text-sm">
                  {key}
                </code>
                <CopyButton text={key} />
              </div>
              <p className="text-muted mt-2 text-xs">
                Only a hash is stored. It&rsquo;s already filled into the config below.
              </p>
            </Card>
          )}
          <Card className="p-5">
            <div className="mb-4 flex flex-wrap gap-2">
              {CLIENTS.map((c) => (
                <button
                  key={c.id}
                  onClick={() => setClient(c.id)}
                  className={cx(
                    "rounded-full border px-3 py-1.5 text-sm transition-colors",
                    client === c.id
                      ? "border-amber text-paper"
                      : "border-line text-muted hover:text-paper",
                  )}
                >
                  {c.label}
                </button>
              ))}
            </div>
            <p className="text-muted mb-3 text-xs">{CLIENTS.find((c) => c.id === client)?.where}</p>
            <div className="relative">
              <pre className="bg-ink border-line overflow-x-auto rounded-xl border p-4 font-mono text-xs leading-relaxed">
                {config}
              </pre>
              <div className="absolute top-3 right-3">
                <CopyButton text={config} />
              </div>
            </div>
            <p className="text-muted mt-3 text-xs">
              Without a key, the server answers as the read-only demo user: you can search and ask
              the public collection{current?.is_public ? ` (${current.name})` : ""}.
            </p>
          </Card>
          <Card className="p-5">
            <Eyebrow className="mb-4">Tools the model gets</Eyebrow>
            <ul className="flex flex-col gap-3">
              {TOOLS.map(([name, description]) => (
                <li key={name} className="flex flex-col gap-0.5 sm:flex-row sm:gap-4">
                  <code className="text-amber w-40 shrink-0 font-mono text-sm">{name}</code>
                  <span className="text-muted text-sm">{description}</span>
                </li>
              ))}
            </ul>
            <p className="text-muted mt-4 text-xs">
              Plus a resource template,{" "}
              <code className="font-mono">strata://collections/{"{collection}"}</code>, with a
              Markdown overview of a collection.
            </p>
          </Card>
        </div>
        <div className="flex flex-col gap-6">
          {access.data?.can_write ? (
            <Keys onCreated={setKey} />
          ) : (
            <p>Sign in to create and manage API keys.</p>
          )}
          <Card className="p-5">
            <Eyebrow className="mb-3">Try it</Eyebrow>
            <p className="text-muted text-sm">In Claude Desktop, after restarting it:</p>
            <p className="mt-2 text-sm italic">
              &ldquo;Use Strata to find what the Constitution says about the minimum age to become
              President, and cite the article.&rdquo;
            </p>
            <div className="mt-4 flex flex-wrap gap-2">
              <Badge>Streamable HTTP</Badge>
              <Badge>stdio</Badge>
              <Badge>Bearer API keys</Badge>
            </div>
          </Card>
        </div>
      </div>
    </>
  );
}
