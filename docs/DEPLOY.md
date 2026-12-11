# Deploying Strata

Free-tier setup, about 20 minutes:

| Piece | Host | Why |
| --- | --- | --- |
| Postgres + pgvector, Auth | **Supabase** (free) | Managed Postgres with the `vector` extension, plus email/GitHub login |
| API (FastAPI, worker, MCP) | **Hugging Face Space**, Docker (free CPU: 2 vCPU, 16 GB RAM) | Enough memory for the local embedder and reranker, so retrieval costs nothing |
| Web (Next.js) | **Vercel** (free) | Zero-config Next.js |
| LLM | **Gemini** API (free tier) | Or Groq; see `.env.example` |

Render's free tier also works for the API, but its 512 MB of RAM can't hold torch: build the slim image (`--build-arg EXTRAS=`) and use `EMBEDDING_PROVIDER=gemini` with `RERANKER=cohere` or `none`. That changes the embedding model, so the demo collection must be seeded with the same settings.

## 1. Database (Supabase)

1. Create a project. Under **Database → Extensions**, enable `vector`.
2. **Connect → Session pooler**: copy the URI and change the scheme to `postgresql+asyncpg://`:
   ```
   postgresql+asyncpg://postgres.<ref>:<password>@aws-0-<region>.pooler.supabase.com:5432/postgres
   ```
   Use the **session** pooler (port 5432), not the transaction pooler (6543): live ingestion progress uses `LISTEN/NOTIFY`, which needs a session-level connection. (If you must use 6543, Strata turns off asyncpg's statement cache so queries still work, but the upload progress bar will only update on page refresh.)
3. Create the schema from your machine:
   ```bash
   cd apps/api
   DATABASE_URL='postgresql+asyncpg://…:5432/postgres' uv run alembic upgrade head
   ```
   Migration `0002` turns on row-level security because Supabase has an `auth` schema.
4. **Auth (optional, for private collections):** enable the Email provider (and GitHub if you like). Set **Site URL** to your Vercel URL and add `https://<your-app>.vercel.app/app` to the redirect URLs.

## 2. Seed the public demo

The demo collection must be embedded with the same model the API will use. With the default local embedder:

```bash
cd apps/api
uv sync --extra local
DATABASE_URL='postgresql+asyncpg://…' EMBEDDING_PROVIDER=local uv run python -m strata.demo seed
# demo collection …: 27 documents, 541 chunks (27 newly ingested, 0 failed) in ~180s
```

It's idempotent: run it again after changing the corpus and only new files are ingested (`--recreate` rebuilds it).

## 3. API (Hugging Face Space)

1. Create a Space: **SDK: Docker**, **Blank**, hardware **CPU basic** (free).
2. In the Space's **Settings → Variables and secrets**, add:

   | Name | Value | Kind |
   | --- | --- | --- |
   | `DATABASE_URL` | the session-pooler URL from step 1 | secret |
   | `GEMINI_API_KEY` | from https://aistudio.google.com/apikey | secret |
   | `ENV` | `prod` (anonymous visitors become read-only) | variable |
   | `LLM_PROVIDER` | `gemini` | variable |
   | `EMBEDDING_PROVIDER` | `local` (must match the seed) | variable |
   | `RERANKER` | `local` | variable |
   | `CORS_ORIGINS` | `["https://<your-app>.vercel.app"]` | variable |
   | `SUPABASE_URL` | `https://<ref>.supabase.co` (for logins) | variable |
   | `TRUST_PROXY_HEADERS` | `true` (Spaces sit behind a proxy; per-IP rate limits need the real IP) | variable |

3. Push the API:
   ```bash
   scripts/deploy_hf_space.sh <hf-username>/strata-api
   ```
   The script copies `apps/api`, the demo corpus and the eval reports into the Space with the repository's Dockerfile, and pushes. The first build downloads torch, so it takes a few minutes; the models download on first start (~20 s).
4. Check it: `https://<hf-username>-strata-api.hf.space/readyz` should report the database, pgvector and the providers as OK.

Free Spaces sleep after 48 hours without traffic; the first request after that waits for a cold start (about a minute).

## 4. Web (Vercel)

1. **Add New → Project**, import the repository, set **Root Directory** to `apps/web`.
2. Environment variables:
   - `NEXT_PUBLIC_API_URL` = `https://<hf-username>-strata-api.hf.space`
   - `NEXT_PUBLIC_SUPABASE_URL` and `NEXT_PUBLIC_SUPABASE_ANON_KEY` (optional; without them the site runs in demo mode with no sign-in)
3. Deploy. The landing page is at `/`, the app at `/app`.

## 5. MCP

The Space serves the MCP endpoint at `https://<hf-username>-strata-api.hf.space/mcp/`. Create a key on the web app's **Connect** page (signed in) and use the config it shows. See [`MCP.md`](MCP.md).

## 6. CI

`.github/workflows/ci.yml` runs lint, types and tests for both apps, builds the Docker image, and runs the **eval gate**: it ingests the demo corpus with the local embedder and fails if hybrid retrieval drops below the thresholds. Add a `GEMINI_API_KEY` repository secret (**Settings → Secrets and variables → Actions**) to also grade real answers (faithfulness and correct abstention) on a stratified 20-question subset.

## Local, all in Docker

```bash
cp .env.example .env      # add GEMINI_API_KEY, or set LLM_PROVIDER=fake
docker compose up         # Postgres+pgvector, API on :8000, web on :3000
docker compose exec api python -m strata.demo seed
```
