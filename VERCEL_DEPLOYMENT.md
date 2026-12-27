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

Use the exact deployment names from the target Azure resource. Keep the evaluation routes disabled because they allow unauthenticated key creation. The local topic threshold missed full-sentence politics and crime examples. Calibrate with both blocked and allowed examples before relying on it. Preserve the embedding model/version used for existing database vectors or backfill the topic assignments.

Optional defaults are `GROK_PROVIDER=xAI`, `LUNA_PROVIDER=openai`, `GROK_BUDGET_OUTPUT_CAP=1024`, `LUNA_BUDGET_OUTPUT_CAP=1024` and `TOPIC_TIMEOUT_SECONDS=5`. Leave `TOPIC_EMBEDDING_VERSION` and `TOPIC_EMBEDDING_DIMENSIONS` absent unless explicitly configured. Omit unused settings instead of entering empty strings.

Only enable caching with a separate Redis Search-compatible `SEMANTIC_CACHE_REDIS_URL`. The current Upstash REST service cannot provide FT commands. The cache defaults are `SEMANTIC_CACHE_TTL_SECONDS=300` and `SEMANTIC_CACHE_DISTANCE_THRESHOLD=0.1`.

## 3. Connect the portal

Deploy the API first. Use its stable HTTPS domain in a new `controlplane/vercel.json`. Replace the example hostname before committing.

```json
{
  "rewrites": [
    { "source": "/v1/:path*", "destination": "https://api.example.com/v1/:path*" }
  ]
}
```

The portal already fetches relative URLs. This [external rewrite](https://vercel.com/docs/rewrites) replaces the local Vite proxy in production. Keep authenticated routes uncached. Protect the portal and restrict direct access to admin routes on the backend, including rate limiting login attempts. Verify that any deployment protection permits intended API clients. Use separate staging routing or disable portal previews that would otherwise target production.

Import the same repository as `tomato-controlplane`, root `controlplane`, framework Vite, build `npm run build`, output `dist`. No frontend environment secrets are needed. [Vite exposes VITE_ variables to browsers](https://vercel.com/docs/frameworks/frontend/vite).

## 4. Verify before rollout

1. Check the build logs against [function size, duration and payload limits](https://vercel.com/docs/functions/limitations). Check cold starts and the longest expected streaming response including retries.
2. Confirm unauthenticated `GET /v1/teams` returns 401 and `GET /api/eval/providers` returns 404. Sign in through the portal and check both models are configured and total RPM is 21. Available RPM depends on active teams.
3. Use a staging key with both hourly budgets set. Verify a normal chat, streaming completion, rate limit, blocked topic, and budget settlement. Check that the request ID is present and caching reports BYPASS while disabled.
4. The refund demo uses `GATEWAY_API_KEY` and `LUNA_MODEL` and currently hardcodes localhost. Point its base URL at the deployed API ending in `/v1`. Keep client keys off the Vercel projects.
