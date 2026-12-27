# Tomato on Vercel

Deploy the GitHub repository twice using [Vercel's monorepo workflow](https://vercel.com/docs/monorepos). Keep the refund demo on the client machine. The current code is on `develop`. Choose the production branch deliberately in each project. Use an isolated staging database, Redis and provider credentials for previews.

## 1. Prepare the FastAPI project

* The dataplane pins Python 3.12. Run the tests from the dataplane directory with `uv run --locked python -m pytest`.
* The root entry point exports the FastAPI app. Check GET /health after deployment.
* Use PostgreSQL with pgvector. The current Supabase session pooler on port 5432 supports the driver's prepared statements. Review TLS verification and per-instance connection limits. Switching to the shared transaction pooler requires reviewing asyncpg prepared statements. See [Supabase connections](https://supabase.com/docs/guides/database/connecting-to-postgres).
* From a trusted shell with the intended database URL set, run `uv run alembic current`, `uv run alembic upgrade head` and `uv run alembic current` in `dataplane`. Confirm revision 0007 for this release. Migration 0004 requires the vector extension. Run migrations once per target database, outside function startup and preview builds.

## 2. Configure the backend

Import the repo as `tomato-dataplane`, root `dataplane`, framework FastAPI. Keep framework build defaults. Select a region close to the database. Set these [environment variables](https://vercel.com/docs/environment-variables) on the backend before deployment. Redeploy after changes.

| Purpose | Variables and values |
| --- | --- |
| Database | `POSTGRES_DATABASE_CONNECTION_STRING` with the real PostgreSQL DSN |
| RPM and retry cooldown | `UPSTASH_REDIS_REST_URL`, `UPSTASH_REDIS_REST_TOKEN` with read and write access |
| Portal login | `TOMATO_ADMIN_USERNAME`, `TOMATO_ADMIN_PASSWORD` with dedicated production credentials |
| Grok | `GROK_ENDPOINT`, `GROK_API_KEY`, `GROK_MODEL=grok-4.7`, `GROK_RPM=10` |
| Luna | `LUNA_ENDPOINT`, `LUNA_API_KEY`, `LUNA_MODEL=gpt-6-luna`, `LUNA_RPM=11` |
| Routing and billing | `AUTO_ROUTING_POLICY=quality`, `USD_TO_INR_RATE=90` (current fallback, confirm the accounting rate) |
| Topic policy | `TOPIC_EMBEDDING_BASE_URL`, `TOPIC_EMBEDDING_API_KEY`, `TOPIC_EMBEDDING_MODEL=text-embedding-3-small`, `TOPIC_SIMILARITY_THRESHOLD=0.9` (local baseline only) |
| Production switches | `TOMATO_EVAL_ENABLED=false`, `SEMANTIC_CACHE_ENABLED=false` |

Use the exact deployment names from the target Azure resource. Set TOMATO_EVAL_ENABLED=true for admin-only evaluation and redeploy the API. Turn it off after testing. The local topic threshold missed full-sentence politics and crime examples. Calibrate with both blocked and allowed examples before relying on it. Preserve the embedding model/version used for existing database vectors or backfill the topic assignments.

Optional defaults are `GROK_PROVIDER=xAI`, `LUNA_PROVIDER=openai`, `GROK_BUDGET_OUTPUT_CAP=1024`, `LUNA_BUDGET_OUTPUT_CAP=1024` and `TOPIC_TIMEOUT_SECONDS=5`. Leave `TOPIC_EMBEDDING_VERSION` and `TOPIC_EMBEDDING_DIMENSIONS` absent unless explicitly configured. Omit unused settings instead of entering empty strings.

To enable native Upstash vector caching, set SEMANTIC_CACHE_ENABLED=true and leave SEMANTIC_CACHE_REDIS_URL unset. A dedicated Redis Search URL selects the alternative LangChain backend. The cache defaults are `SEMANTIC_CACHE_TTL_SECONDS=300` and `SEMANTIC_CACHE_DISTANCE_THRESHOLD=0.1`.

## 3. Deploy the control plane without an environment file

### 3.1 Prepare routing

Check [dataplane health](https://tomato-beta-nine.vercel.app/health) first. Expect HTTP 200. Confirm this hostname is the intended production API before forwarding credentials. The portal calls relative paths in `controlplane/api.ts`. Keep the existing Vite proxy for local development. The production routes are defined in `controlplane/vercel.json`. To preview the built portal against the live API, run `npm run build` followed by `npm exec -- vite preview --mode deployed --host 127.0.0.1` from `controlplane`. Creating or revoking a key in this preview changes production data. Regular `npm run dev` still uses the local API.

The portal already fetches relative URLs. This [external rewrite](https://vercel.com/docs/rewrites) replaces the local Vite proxy in production. Keep authenticated routes uncached. Protect the portal and restrict direct access to admin routes on the backend, including rate limiting login attempts. Verify that any deployment protection permits intended API clients. Use separate staging routing or disable portal previews that would otherwise target production.

### 3.2 Build and import

1. From `controlplane`, run `npm ci` and `npm run build`. Confirm `dist/index.html` exists. Commit the routing file and push it to the release branch.
2. In Vercel, create a second project by importing `mathanraj0601/Tomato`. Leave the existing dataplane project unchanged.
3. Name it `tomato-controlplane`. Select root directory `controlplane`, framework Vite, default install command, build command `npm run build` and output directory `dist`. Confirm the production branch is `develop` for this release.
4. Leave environment variables empty. Enter admin credentials only through the sign-in screen. [Vite exposes VITE_ variables to browsers](https://vercel.com/docs/frameworks/frontend/vite).
5. Deploy and record the portal production URL. The rewrite targets production on every deployment that includes it. Never enter production credentials in an untrusted preview.

### 3.3 Verify and roll back

1. Open the portal URL. Before signing in, request `/v1/models` and `/v1/teams` on the portal domain. Expect HTTP 401 from FastAPI. HTML or 404 indicates a routing issue.
2. Sign in and refresh. In browser Network tools, confirm both requests return 200 JSON, stay on the portal origin and are not served from a shared cache. Check that Models shows both providers. Verify team limits and remaining capacity against current assignments.
3. Check that both hourly fields are mandatory. On staging, create and revoke a disposable key and verify sign-out. Avoid changes to live teams during the production smoke test.
4. If requests fail, compare the same path directly on the dataplane. Check the rewrite destination, deployment protection and authorization forwarding. If needed, restore the last working portal deployment. On the first release, restrict portal access until corrected. Leave the API and database unchanged.

## 4. Verify before rollout

1. Check the build logs against [function size, duration and payload limits](https://vercel.com/docs/functions/limitations). Check cold starts and the longest expected streaming response including retries.
2. Confirm unauthenticated `GET /v1/teams` returns 401 and `GET /api/eval/providers` returns 404 when disabled or 401 when enabled. Sign in through the portal and check both models are configured and total RPM is 21. Available RPM depends on active teams.
3. Use a staging key with both hourly budgets set. Verify a normal chat, streaming completion, rate limit, blocked topic, and budget settlement. Check that the request ID is present and caching reports BYPASS while disabled. When enabled, verify a MISS followed by a HIT using an identical eligible prompt.
4. The refund demo uses `GATEWAY_API_KEY` and `LUNA_MODEL` and currently hardcodes localhost. Point its base URL at the deployed API ending in `/v1`. Keep client keys off the Vercel projects.
