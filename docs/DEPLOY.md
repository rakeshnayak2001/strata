# Deploy Strata

Use a separate database for production. The test suite truncates tables in its configured database. Run tests only against a disposable instance.

There are two ways to host it. **Vercel for everything** needs one account and no model keys, and is the shortest path to a public demo. **Render or your own server** runs the free local models, and is what you need for uploads.

## Everything on Vercel

Two projects from the same repository, plus a Postgres database. The API runs as a Python function with small open models bundled inside it: a quantised bge embedder and MiniLM reranker, Whisper `base.en` and Piper. That is about 1.1 GB of files, within the limit for [large functions](https://vercel.com/docs/functions/limitations), and peaks near 1.4 GB of the 2 GB of memory.

There is no language model in this setup, so answers are sentences quoted from the retrieved passages, and the interface says so. For written answers, set `LLM_PROVIDER=gateway` in `vercel.env`. [AI Gateway](https://vercel.com/docs/ai-gateway) accepts the deployment's own OIDC token, so there is no key to store, but Vercel asks for a payment method before its free credit can be used. Any other provider works with its key set on the API project.

1. **API project.** Import the repository with root directory `apps/api`. Connect a Postgres database with pgvector to it, such as Neon from the Storage tab, which sets `DATABASE_URL`. The other settings are in [`apps/api/vercel.env`](../apps/api/vercel.env). Set `CORS_ORIGINS` there to your web address.

   On each deployment `vercel-build.sh` installs those settings and the models, migrates the database and seeds the demo. The last two do nothing when they are up to date. The deployment is read-only, since a function can't run the ingestion worker.
2. **Web project.** Import the repository again with root directory `apps/web`. Its default API address is in [`apps/web/vercel.json`](../apps/web/vercel.json); set `NEXT_PUBLIC_API_URL` on the project to use yours.
3. Follow [Verify the release](#5-verify-the-release), then ask something by voice.

A function runs for at most five minutes, so a voice connection closes after that. The browser opens a new one for the next question. Rate limits count per instance. If you use AI Gateway, its budget is the hard cap on spending.

## 1. Provision Postgres and Auth

Create a Supabase project and enable the vector extension. Use the [session pooler](https://supabase.com/docs/guides/database/connecting-to-postgres) on port 5432 for IPv4 hosts. The event listener needs a persistent session for LISTEN/NOTIFY. Set `DATABASE_URL` in a secret store, using the SQLAlchemy scheme `postgresql+asyncpg://` and a URL-encoded password. The API needs a database role with migration privileges and service access. Never expose it to the browser.

For private workspaces, enable Supabase Auth and configure the site URL and the exact `https://<web-host>/app` redirect. Set `SUPABASE_URL` on the API to verify asymmetric access tokens. Leave browser auth variables unset for a demo-only installation.

## 2. Seed once with the serving model

From `apps/api` in a trusted environment with the production database URL exported, use Python 3.11 and run

```sh
uv sync --frozen --extra local
uv run alembic upgrade head
EMBEDDING_PROVIDER=local uv run python -m strata.demo seed
```

Keep the embedding provider and model identical on the API. Repeat the seed to resume pending work or add new files. When changing existing corpus files or embedding models, back up the database and schedule a rebuild. The explicit `--recreate` option deletes the demo collection and its dependent data. The seeder refuses to promote an existing private collection to public.

## 3. Run the API on Render

Create a [Docker web service](https://render.com/docs/docker) from the repository. Keep the build context at the repository root and set Dockerfile Path to `apps/api/Dockerfile`. For voice with local models, build with `EXTRAS=--extra local --extra voice`. Use the image command, which migrates before Uvicorn starts. Configure `/readyz` as the health check. Allow enough RAM for both local models and storage for their downloads. Use one instance while quotas live in process.

| Setting | Value |
| --- | --- |
| `ENV` | `prod` |
| `DATABASE_URL` | Secret from step 1 |
| `LLM_PROVIDER` | `gemini` |
| `GEMINI_API_KEY` | API secret |
| `EMBEDDING_PROVIDER` and `RERANKER` | `local` for both |
| `CORS_ORIGINS` | `["https://<web-host>"]` |
| `STT_PROVIDER` and `TTS_PROVIDER` | `local` for both, or leave empty to turn voice off |
| `SUPABASE_URL` | Project URL when sign-in is enabled |
| `TRUST_PROXY_HEADERS` | Leave false unless a trusted edge sets the final client address and blocks direct access |

Optional Langfuse export uses `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and the regional `LANGFUSE_BASE_URL`. Only numerical attributes, operational span names and timings leave the trace store. Set a database retention policy for local prompts, answers and traces before inviting users.

## 4. Deploy the browser app

Import the [monorepo into Vercel](https://vercel.com/docs/monorepos) with root `apps/web` and the Next.js preset. Set `NEXT_PUBLIC_API_URL` to the HTTPS API origin without a trailing slash. For sign-in, set `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` to public project values. Rebuild after any change to public variables. Add the final web origin to API CORS and Auth redirects.

## 5. Verify the release

- Open `/readyz`. Readiness checks provider configuration. A real chat request tests credentials and quota.
- In a private window, open `/app/chat` and ask about Article 21. Inspect its citation and trace. A second private session should have an empty trace history.
- Confirm `GET /capabilities` returns `can_write=false` for guests and anonymous collection creation returns 401. The seeded collection remains read-only after sign-in.
- Hold the talk button and ask about Article 21. The browser must be on HTTPS, and a proxy in front of the API must allow WebSockets.
- Create a private collection, upload Markdown, then verify that another account cannot read it. Create a key in Connect, follow [MCP verification](MCP.md), revoke it, and check that reuse returns 401.
- Keep private evaluation datasets out of the deployment. Only the reserved `constitution` dataset is exposed by production eval routes. Build the image again after adding a reviewed public benchmark JSON report. Eval run details come from the connected database.
- For rollback, redeploy the previous known-good commit. Check migration compatibility first and restore a backup for incompatible schema changes.
