"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { Page } from "@/components/app/app-shell";
import {
  Button,
  CopyButton,
  ErrorNote,
  Input,
  PageTitle,
  Panel,
  Spinner,
} from "@/components/ui/primitives";
import { api, useApiUrl } from "@/lib/api";
import { useCollection } from "@/lib/collection";
import { ago } from "@/lib/format";

const TOOLS = [
  ["list_collections", "The collections you can read, and how many documents each has."],
  ["search_knowledge", "The best passages for a query, with section, pages and score."],
  ["ask", "A checked answer with numbered sources, or word that there isn't one."],
  ["ingest_url", "Add a web page or PDF to one of your collections."],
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
    where: "Settings, Developer, Edit Config. The file is claude_desktop_config.json.",
  },
  { id: "cursor", label: "Cursor", where: "~/.cursor/mcp.json, or .cursor/mcp.json in a project." },
  {
    id: "stdio",
    label: "On this machine",
    where: "Any client, over stdio, with the repository and database on the same machine.",
  },
];

function Keys({ onCreated }: { onCreated: (key: string | null) => void }) {
  const qc = useQueryClient();
  const keys = useQuery({ queryKey: ["api-keys"], queryFn: api.apiKeys, retry: false });
  const [name, setName] = useState("Claude Desktop");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  return (
    <Panel>
      <h2 className="mb-3 text-xl">API keys</h2>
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
        <Input
          value={name}
          onChange={(e) => setName(e.target.value)}
          className="min-w-40 flex-1"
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
          <li className="text-soft">Sign in to manage API keys.</li>
        ) : (
          keys.data?.map((k) => (
            <li
              key={k.id}
              className="border-line flex items-center justify-between gap-3 border-t pt-2"
            >
              <div className="min-w-0">
                <p className="truncate font-semibold">{k.name}</p>
                <p className="text-soft text-sm">
                  <span className="font-mono">{k.prefix}…</span> created {ago(k.created_at)},{" "}
                  {k.last_used_at ? `used ${ago(k.last_used_at)}` : "never used"}
                </p>
              </div>
              <button
                className="text-fail text-sm underline underline-offset-4"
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
    </Panel>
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
    <Page>
      <PageTitle title="Connect an AI agent">
        Add Strata to Claude Desktop, Cursor or any MCP client. The model can then search your
        collections and get the same checked answers as this app.
      </PageTitle>

      <div className="grid grid-cols-1 items-start gap-10 lg:grid-cols-[minmax(0,1fr)_340px]">
        <div className="flex min-w-0 flex-col gap-12">
          {key && (
            <section className="bg-evidence rounded-lg p-5">
              <h2 className="mb-2 text-xl">Your new key. Copy it now.</h2>
              <div className="flex items-center gap-3">
                <code className="min-w-0 flex-1 overflow-x-auto font-mono">{key}</code>
                <CopyButton text={key} />
              </div>
              <p className="mt-2 text-[15px]">
                It won&rsquo;t be shown again. It&rsquo;s already in the settings below.
              </p>
            </section>
          )}
          <section>
            <div role="group" aria-label="Client" className="mb-3 flex flex-wrap gap-2">
              {CLIENTS.map((c) => (
                <Button
                  key={c.id}
                  aria-pressed={client === c.id}
                  variant={client === c.id ? "primary" : "default"}
                  onClick={() => setClient(c.id)}
                >
                  {c.label}
                </Button>
              ))}
            </div>
            <p className="text-soft mb-3 text-[15px]">
              Paste into: {CLIENTS.find((c) => c.id === client)?.where}
            </p>
            <div className="bg-ink relative rounded-lg text-white">
              <pre className="overflow-x-auto p-5 pr-24 font-mono text-sm leading-relaxed">
                {config}
              </pre>
              <div className="text-ink absolute top-3 right-3">
                <CopyButton text={config} />
              </div>
            </div>
            <p className="text-soft mt-3 max-w-[70ch] text-[15px]">
              It works without a key too. The agent can then search and ask the public collection
              {current?.is_public ? `, ${current.name},` : ""} but not change anything.
            </p>
          </section>
          <section>
            <h2 className="mb-2 text-2xl">What the model can do</h2>
            <dl className="border-line border-t">
              {TOOLS.map(([name, description]) => (
                <div
                  key={name}
                  className="border-line grid gap-x-6 border-b py-3 sm:grid-cols-[12rem_1fr]"
                >
                  <dt className="font-mono font-semibold">{name}</dt>
                  <dd>{description}</dd>
                </div>
              ))}
            </dl>
            <p className="text-soft mt-3 text-[15px]">
              It can also read{" "}
              <code className="font-mono text-sm break-all">
                strata://collections/{"{collection}"}
              </code>
              , an overview of a collection.
            </p>
          </section>
        </div>
        <div className="flex flex-col gap-6">
          {access.data?.can_write && <Keys onCreated={setKey} />}
          <Panel className="flex flex-col gap-3">
            <h2 className="text-xl">Try it</h2>
            <p>Restart Claude Desktop, then ask:</p>
            <blockquote className="bg-ground rounded-md p-4">
              Use Strata to find what the Constitution says about the minimum age to become
              President, and cite the article.
            </blockquote>
          </Panel>
        </div>
      </div>
    </Page>
  );
}
