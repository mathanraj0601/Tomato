# Tomato dataplane

Use Python 3.11+ and uv. Set POSTGRES_DATABASE_CONNECTION_STRING in the
.env file beside pyproject.toml (see .env.example) or in the process environment.
Use a PostgreSQL URI with URL-encoded credentials. The database must exist.

Run from this directory after checking the target database.

```powershell
uv sync
uv run alembic upgrade head
uv run python main.py
```

The development server binds to 127.0.0.1:8000. Configure TOMATO_ADMIN_PASSWORD
and optionally TOMATO_ADMIN_USERNAME in .env before starting the admin API.
See [control plane setup](../controlplane/README.md). Use HTTPS outside localhost.

## Create a team

```powershell
$credential = Get-Credential -UserName admin -Message "Tomato administrator"
$basic = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes(("{0}:{1}" -f $credential.UserName, $credential.GetNetworkCredential().Password)))
$team = Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/teams -Headers @{Authorization="Basic $basic"} -ContentType application/json -Body '{"name":"Engineering","rpm":100,"hourly_budget_inr":100,"routing_policy":"cheapest","hourly_token_limit":10000}'
```

Save `$team.api_key` securely. The response is the only opportunity to
retrieve it. PostgreSQL stores the SHA-256 digest and last four characters. Both hourly limits are required. Update existing limits directly in PostgreSQL.

## Hourly token and INR budgets

Use the control plane's Create API key dialog or include `"hourly_token_limit": 10000`
in the team creation body. Both hourly_token_limit and hourly_budget_inr are required. Zero blocks
all model calls. The first attempt of each UTC hour snapshots the team's limit.
Changing a team limit after that point affects the next hour.

The gateway reserves estimated input plus the output cap per choice before
each provider call. Limited teams without an explicit max_tokens or
max_completion_tokens receive a default cap of 1024 tokens, configurable
with GROK_BUDGET_OUTPUT_CAP and LUNA_BUDGET_OUTPUT_CAP. For smaller limits,
send a lower cap. Budgeted calls require a supported text token estimate.
A local 429 with code hourly_token_budget_exceeded or hourly_inr_budget_exceeded never triggers fallback.
Retry-After points to the next hour. An earlier settlement can free capacity.

PostgreSQL reserves tokens and INR in one conditional update per attempt.
Set USD_TO_INR_RATE to a fixed accounting rate (default 90, no live FX lookup).
The hold assumes uncached input. Settlement uses reported cached input and
actual output at the original rate. Confirmed zero usage releases both holds.
Provider timeouts and missing completion usage charge the estimate. Estimation
errors can cause actual usage to exceed the reservation. A process crash can
leave an open hold. Review the provider history before manual reconciliation.
Never release a hold based on its age alone. Inspect with these queries.

```sql
SELECT team_id, window_start, token_limit, consumed_tokens, reserved_tokens,
       budget_inr, consumed_inr, reserved_inr, budget_inr - consumed_inr - reserved_inr AS available_inr,
       token_limit - consumed_tokens - reserved_tokens AS available_tokens
FROM team_hourly_budgets ORDER BY window_start DESC;

SELECT id, team_id, status, started_at, budget_window_start, reserved_tokens
FROM requests WHERE reserved_tokens > 0 ORDER BY started_at;
```

## Chat completions

Configure UPSTASH_REDIS_REST_URL and UPSTASH_REDIS_REST_TOKEN with write access.
Set GROK_MODEL, GROK_ENDPOINT and GROK_API_KEY and/or the corresponding LUNA
variables for your Azure AI deployments. Restart the server after changes.

```powershell
$headers = @{Authorization = "Bearer $($team.api_key)"}
$body = '{"model":"auto","messages":[{"role":"user","content":"Hello"}]}'
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/v1/chat/completions -Headers $headers -ContentType application/json -Body $body
```

Use an exact deployment name or a policy. Cheapest ranks by average known
cost per successful request. Speed ranks by average successful attempt latency. Quality uses
registry scores, with registry order breaking ties (both scores initially
unset). Auto and unknown model names use the stored team policy. AUTO_ROUTING_POLICY defaults to quality for new teams.
Use lowercase policy names in requests. The gateway checks context size,
streaming and tool support before sending the request. Transient errors
can trigger two retries and one alternate model. Set fallback to false
to disable the alternate. Streaming uses server-sent events with [DONE].
Clients execute tools and submit their results in a subsequent request.

The gateway authenticates the bearer token and charges one RPM slot per
incoming authenticated request, including invalid model requests. Retries
and fallback share that slot. See [RPM behavior](RPM_PLAN.md). Responses
include 200 on success, 401 for bad keys, 429 for exhausted RPM and 503
for unavailable dependencies. Team identity comes from authentication.
After authentication and RPM admission, the gateway commits a started row
in requests. The X-Request-ID response header identifies that row. Each attempt is inserted
when settled. Success updates request status in the same transaction. A request
that fails before invoking a provider has no attempts. No prompt or key is
recorded. The tables use row-level security with owner access. The service
should run as the migration owner or a role with appropriate policies.
A process crash or final database failure can leave a started row.

Model ranking uses the registry for both primary and fallback selection.
Speed uses `default_latency_ms`, quality uses `quality_score`, and cheapest
uses the base request cost plus the price of 1,000 uncached input tokens and
1,000 output tokens. Request history remains available for accounting.

## Provider retries

A transient provider error with a valid positive Retry-After skips immediate
retries on that model. If fallback is enabled, the gateway can try an eligible
alternate once. A final provider error retains its valid Retry-After delay.
Routing checks Redis retry delays in a batch before ranking compatible models
and counting tokens. A named primary checks only its own key. Fallback checks
the remaining candidates again. Same-model retries recheck the individual key.
A transient provider error with a valid Retry-After sets the expiry of
`tomato:model:<model_name>:retry-after`. If all eligible models are waiting,
the gateway returns HTTP 429 with the shortest remaining delay. Redis lookup
errors allow normal selection. Team RPM enforcement remains independent.

For interactive examples, see the [client demo](../client-demo/README.md).

## Tests

Run `uv run python -m pytest -q` for in-memory SQLite tests. For PostgreSQL,
set TEST_POSTGRES_URL to a disposable database URI, set
POSTGRES_DATABASE_CONNECTION_STRING to that same URI in the test shell,
run `uv run alembic upgrade head`, then run the tests. Tests insert rows
and leave them in the disposable database.

## Chat text redaction

The gateway uses local Microsoft Presidio recognizers once before routing,
token counting and provider calls. Phone numbers, email addresses, Indian
Aadhaar numbers and PAN identifiers are replaced with typed placeholders.
Only text in user messages is scanned, including previous turns and multipart
text. System, developer, assistant and tool messages, tool definitions,
arguments, metadata and media pass through unchanged, even if they contain
PII. Malformed user content returns 400. Detection errors return 503 without
a provider call.

Detection uses the four recognizers directly. Mistyped Aadhaar numbers may
pass through, and order numbers, SKUs or ordinary words may be masked.
Do not rely on this filter to protect names, addresses, split identifiers,
non-string JSON values, protocol identifiers, object keys, media, media URLs
or generated responses. No mappings are saved. See tests/fixtures/README.md
for synthetic benchmark provenance.

## Team topic filtering

Install dependencies with uv sync. PostgreSQL needs the vector extension
available. Migration 0004 runs CREATE EXTENSION IF NOT EXISTS vector. If the
migration role lacks permission, have the database administrator enable it first.

Configure the TOPIC_EMBEDDING_BASE_URL, API key, model, timeout and similarity
threshold in .env using .env.example. Use an OpenAI-compatible deployment with
bearer authentication. Set TOPIC_EMBEDDING_VERSION to a unique, immutable
deployment identifier (defaults to the model name). Set TOPIC_EMBEDDING_DIMENSIONS
to validate the provider's output size. The vector column allows different
sizes across model versions. Change the version whenever the model or size changes.
Calibrate the cosine threshold in [-1, 1] against labeled prompts for each version.

### Rollout from existing JSON policies

PostgreSQL with pgvector is the only supported topic comparison backend.
Before serving traffic from an existing installation, pause topic updates and
run these commands from the dataplane directory with embedding settings configured.

1. Run `uv run alembic upgrade head`.
2. Run `uv run python -m app.blocked_topics.backfill`. This sends missing normalized
   topic labels to the configured embedding service. Resolve failures and rerun
   until successful. Repeat the backfill when changing embedding versions.
3. Restart the gateway and resume topic updates. Remove obsolete `TOPIC_STORAGE`
   settings from deployment configuration.

The team JSON list preserves API labels and supplies the expected policy during
rollout. Each distinct trimmed, casefolded label shares a vector per version.
The gateway embeds only the latest redacted user text on each filtered request.
PostgreSQL ranks that team's matching assignments by cosine distance. A score
at or above the threshold returns 403. Missing mappings, embedding outages and
query errors return 503. Missing user text returns 400. Requests consume RPM.
Media and earlier turns are outside the check. Empty policies skip inference.
No prompt vectors are persisted.

To exercise the database integration test, set TEST_POSTGRES_URL to a dedicated
test database migrated to 0004 and run uv run pytest tests/test_blocked_topics.py.

## Evaluation deployment

Drain old workers and back up the database before deploying revision 0006.
Run `uv run alembic upgrade head` from dataplane and restart the gateway.
The migration preserves old token counts in legacy_monthly_budget for rollback.
Existing teams start without an INR cap. Only new hourly rows pick up changed caps.

Set TOMATO_EVAL_ENABLED=true only in an isolated evaluation deployment, then
restart. Evaluation routes and chaos requests require admin Basic authentication. Leave it false
for normal operation. Disable it and revoke test keys after evaluation.
Provider IDs default to `xAI` for Grok and `openai` for Luna. IDs are case-sensitive.
Configure GROK_PROVIDER and LUNA_PROVIDER
to share an ID when both routes should fail together. Only enabled providers
appear in the list.

```powershell
$base = "http://127.0.0.1:8000"
$admin = @{Authorization="Basic $basic"}
$team = Invoke-RestMethod -Headers $admin -Method Post -Uri "$base/api/eval/team" -ContentType application/json -Body '{"rpm":10,"budget_inr":100,"hourly_token_limit":10000,"blocked_topics":[]}'
$providers = (Invoke-RestMethod -Headers $admin "$base/api/eval/providers").providers
$headers = @{Authorization="Basic $basic"; "X-Tomato-Team-Key"=$team.api_key; "X-Tomato-Chaos"="fail-provider=$($providers[0])"}
Invoke-RestMethod -Method Post -Uri "$base/v1/chat/completions" -Headers $headers -ContentType application/json -Body '{"model":"auto","messages":[{"role":"user","content":"Hello"}]}'
```

The evaluation endpoint requires budget_inr and hourly_token_limit. Defaults are 60 RPM,
no blocked topics and the configured default policy. For a deterministic failure
test, request a model belonging to the targeted provider. The header fails only attempts routed to that provider on this request.
Fallback needs another eligible provider. A simulated failure consumes no budget.

## Semantic response cache

Apply migration 0007 with `uv run alembic upgrade head` before starting this
version, even when caching is disabled. Keep Upstash REST for RPM and model
cooldowns. For native Upstash vector caching, leave SEMANTIC_CACHE_REDIS_URL
empty, configure the existing topic embeddings and set SEMANTIC_CACHE_ENABLED=true.
Restart the gateway. Native mode uses the existing REST credentials. The optional
LangChain backend requires a separate Redis Search URL with FT commands.

Upstash stores vectors under tomato:semantic:index:<scope>:<window> and JSON
under tomato:semantic:response:<scope>:<id>. Use SCAN with these prefixes to
inspect them. Responses expire after 300 seconds by default. Indexes rotate
once per TTL and expire at the end of the next window. A missing response
always counts as a miss. The default distance of 0.1 requires an Upstash
COSINE score of at least 0.95. Native mode reuses a single embedding for
topic checks, lookup and insertion and does not store raw prompts as keys.

A SHA-256 digest scopes
matching to the team, prior conversation and other request parameters.
Only the closest match is checked. An explicit model must match the stored
model. Hits do not extend the TTL or check provider availability and token limits. Streaming, tools, detected PII, personalized requests and injected
failures bypass caching. Personalization detection uses heuristics. Leave
caching disabled for workloads that require strict user isolation within a team.

`X-Cache-Status` reports `HIT`, `MISS` or `BYPASS`. A hit counts towards RPM
and creates a completed request with no provider attempts or budget reservation.
Set `TEST_REDIS_SEARCH_URL` to a disposable Redis Search endpoint to run the
live similarity and expiration test in `tests/routing/test_semantic_cache.py`.
