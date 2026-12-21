# Deploy Strata

Use a separate database for production. The test suite truncates tables in its configured database. Run tests only against a disposable instance.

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

Create a [Docker web service](https://render.com/docs/docker) from the repository. Keep the build context at the repository root and set Dockerfile Path to `apps/api/Dockerfile`. Use the image command, which migrates before Uvicorn starts. Configure `/readyz` as the health check. Allow enough RAM for both local models and storage for their downloads. Use one instance while quotas live in process.

| Setting | Value |
| --- | --- |
| `ENV` | `prod` |
| `DATABASE_URL` | Secret from step 1 |
| `LLM_PROVIDER` | `gemini` |
| `GEMINI_API_KEY` | API secret |
| `EMBEDDING_PROVIDER` and `RERANKER` | `local` for both |
| `CORS_ORIGINS` | `["https://<web-host>"]` |
| `SUPABASE_URL` | Project URL when sign-in is enabled |
| `TRUST_PROXY_HEADERS` | Leave false unless a trusted edge sets the final client address and blocks direct access |

Optional Langfuse export uses `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` and the regional `LANGFUSE_BASE_URL`. Only numerical attributes, operational span names and timings leave the trace store. Set a database retention policy for local prompts, answers and traces before inviting users.

## 4. Deploy the browser app

Import the [monorepo into Vercel](https://vercel.com/docs/monorepos) with root `apps/web` and the Next.js preset. Set `NEXT_PUBLIC_API_URL` to the HTTPS API origin without a trailing slash. For sign-in, set `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` to public project values. Rebuild after any change to public variables. Add the final web origin to API CORS and Auth redirects.

## 5. Verify the release

- Open `/readyz`. Readiness checks provider configuration. A real chat request tests credentials and quota.
- In a private window, open `/app/chat` and ask about Article 21. Inspect its citation and trace. A second private session should have an empty trace history.
- Confirm `GET /capabilities` returns `can_write=false` for guests and anonymous collection creation returns 401. The seeded collection remains read-only after sign-in.
- Create a private collection, upload Markdown, then verify that another account cannot read it. Create a key in Connect, follow [MCP verification](MCP.md), revoke it, and check that reuse returns 401.
- Keep private evaluation datasets out of the deployment. Only the reserved `constitution` dataset is exposed by production eval routes. Build the image again after adding a reviewed public benchmark JSON report. Eval run details come from the connected database.
- For rollback, redeploy the previous known-good commit. Check migration compatibility first and restore a backup for incompatible schema changes.
