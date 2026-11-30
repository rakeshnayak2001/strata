# Strata as an MCP server

Strata exposes each knowledge base to any [Model Context Protocol](https://modelcontextprotocol.io) client (Claude Desktop, Cursor, the MCP Inspector, your own agents). The server is built with the official Python SDK (`mcp` 2.x, whose `MCPServer` class was called `FastMCP` in 1.x) and runs over two transports:

| Transport | Where | Auth |
| --- | --- | --- |
| **Streamable HTTP** | `https://<api-host>/mcp/` (mounted in the API) | `Authorization: Bearer sk_strata_…` API key; without one, the read-only demo user |
| **stdio** | `python -m strata.mcp`, spawned by the client | `STRATA_API_KEY` environment variable |

## Tools

| Tool | Arguments | Returns |
| --- | --- | --- |
| `list_collections` | none | Collections you can read: name, slug, document count, chunking |
| `search_knowledge` | `query`, `collection`, `top_k` = 8 | Ranked passages (hybrid search + rerank) with document, section, pages, source, score |
| `ask` | `question`, `collection`, `conversation_id`? | The agent's answer, `status` (answered / abstained / small_talk), `groundedness`, numbered `sources`, and a `conversation_id` for follow-ups |
| `ingest_url` | `url`, `collection`, `wait_seconds` = 45 | Job id and final status (`indexed` / `duplicate` / `failed`), chunk count |

`collection` accepts a collection's name, slug or id. Errors the model can act on, such as an unknown collection (the error lists the available ones), a read-only collection or a private URL, come back as tool errors with a readable message.

**Resource template:** `strata://collections/{collection}` is a Markdown overview of one collection and its indexed documents. (Listing collections is a tool rather than a static resource: in the SDK a static resource gets no request context, so it couldn't know whose collections to list.)

## 1. Get an API key

In the web app's **Connect** page, or with the API:

```bash
curl -X POST https://<api-host>/api-keys \
  -H "Authorization: Bearer <your Supabase session token>" \
  -H "Content-Type: application/json" -d '{"name": "Claude Desktop"}'
# → {"key": "sk_strata_…", ...}  shown once; only a hash is stored
```

Locally, with no Supabase configured, you can omit the `Authorization` header (requests act as the demo user).

## 2. Connect a client

### Claude Desktop (remote server)

Claude Desktop launches MCP servers as local commands. [`mcp-remote`](https://www.npmjs.com/package/mcp-remote) bridges to an HTTP server and adds the header. (The header value goes through an env var, with no space after the colon, because some clients split arguments on spaces.) Add this to `claude_desktop_config.json` (Settings → Developer → Edit Config):

```json
{
  "mcpServers": {
    "strata": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://<api-host>/mcp/",
               "--header", "Authorization:${AUTH_HEADER}"],
      "env": { "AUTH_HEADER": "Bearer sk_strata_…" }
    }
  }
}
```

### Claude Desktop (local, stdio)

If the repository and a database are on the same machine:

```json
{
  "mcpServers": {
    "strata": {
      "command": "uv",
      "args": ["--directory", "/path/to/strata/apps/api", "run", "python", "-m", "strata.mcp"],
      "env": {
        "STRATA_API_KEY": "sk_strata_…",
        "DATABASE_URL": "postgresql+asyncpg://postgres:postgres@localhost:5432/strata",
        "GEMINI_API_KEY": "…"
      }
    }
  }
}
```

The stdio process also runs an ingestion worker, so `ingest_url` works without the API server running.

### Cursor

`~/.cursor/mcp.json` (or `.cursor/mcp.json` in a project). Cursor speaks Streamable HTTP directly:

```json
{
  "mcpServers": {
    "strata": {
      "url": "https://<api-host>/mcp/",
      "headers": { "Authorization": "Bearer sk_strata_…" }
    }
  }
}
```

Note the trailing slash in `/mcp/`: the server is mounted there.

## 3. Verify with the MCP Inspector

The [MCP Inspector](https://github.com/modelcontextprotocol/inspector) is the protocol's official debugging client. Its CLI mode makes the checks scriptable. These are the commands used to verify phase 5, against a local API (`uvicorn strata.api.main:app --port 8014`) with one collection named "Inspector Demo":

```bash
KEY=sk_strata_…   # from POST /api-keys

# Streamable HTTP: list tools
npx @modelcontextprotocol/inspector --cli http://localhost:8014/mcp/ \
  --transport http --header "Authorization: Bearer $KEY" --method tools/list
# → list_collections, search_knowledge, ask, ingest_url

# Streamable HTTP: call the agent
npx @modelcontextprotocol/inspector --cli http://localhost:8014/mcp/ \
  --transport http --header "Authorization: Bearer $KEY" \
  --method tools/call --tool-name ask \
  --tool-arg "question=What does Article 21 protect?" --tool-arg "collection=Inspector Demo"
# → {"answer": "No person shall be deprived of his life or personal liberty ... [1]. ...",
#    "status": "answered", "grounded": true, "groundedness": 1.0, "sources": [...]}

# Resource templates
npx @modelcontextprotocol/inspector --cli http://localhost:8014/mcp/ \
  --transport http --header "Authorization: Bearer $KEY" --method resources/templates/list
# → strata://collections/{collection}

# stdio: the inspector spawns the server itself, the way Claude Desktop does
npx @modelcontextprotocol/inspector --cli \
  -e DATABASE_URL=postgresql+asyncpg://postgres:postgres@localhost:5432/strata \
  -e STRATA_API_KEY=$KEY \
  "$PWD/.venv/bin/python" -m strata.mcp \
  --method tools/call --tool-name search_knowledge \
  --tool-arg "query=equality before the law" --tool-arg "collection=inspector-demo" --tool-arg top_k=1
# → passages[0].section == "Fundamental Rights > Article 14"
```

For the interactive UI, run `npx @modelcontextprotocol/inspector`, choose *Streamable HTTP*, enter `http://localhost:8014/mcp/`, and add the `Authorization` header under *Authentication*.

The automated tests (`tests/test_mcp.py`) cover the same ground with the SDK's own client: in memory, over a real HTTP socket (valid, invalid and revoked keys, anonymous access), and over stdio with a real subprocess.

## Design notes

- **One implementation, three front doors.** `StrataTools` calls the same `Retriever` and `AgentService` the REST API and evals use; the MCP layer only handles identity and error translation.
- **Stateless HTTP.** The server runs with `stateless_http=True, json_response=True`: each request carries its own credentials and no session lives in memory, so any instance behind a load balancer can serve any request. The tools never need server-initiated messages, so nothing is lost.
- **Identity per request.** An ASGI middleware authenticates the header (an API key, or a Supabase JWT) and stores the `Principal` on the request scope. Tools read it from their `Context`. Over stdio there is no request, so the server acts as the owner of the key it was started with.
- **API keys** are `sk_strata_` plus 256 random bits. Only a SHA-256 is stored (a fast hash is fine for high-entropy random keys; no dictionary to attack), the plaintext is shown once, keys can be revoked, and `last_used_at` is tracked.
- **Read-only public demo.** Anonymous callers can search and ask the public demo collection, but `ingest_url` needs a key and only writes to the caller's own collections.
- **`ingest_url` waits.** Most pages index in seconds, so the tool polls the job for up to `wait_seconds` and returns the final status, rather than handing the model a job id it would have to poll. The URL is checked for SSRF before anything is queued.
