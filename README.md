<h1 align="center">Tomato</h1>

<p align="center">
  <img src="controlplane/public/favicon.svg" alt="Tomato logo" width="120" height="120">
</p>

<p align="center">
  <a href="https://controlplane-iota.vercel.app/">Live portal</a> &middot;
  <a href="https://tomato-beta-nine.vercel.app/health">API health</a> &middot;
  <a href="ARCHITECTURE.md">Architecture</a>
</p>

## What we built

We built an OpenAI-compatible gateway with streaming, tool calls and automatic fallback. A refund agent uses it to check eligibility against mock orders.

FastAPI, PostgreSQL and Redis power policy-based routing, rate limits, token and INR budgets, PII redaction, topic filtering and semantic caching. A React portal manages team access and policies.

## Demo access

Please use the [Google Drive link](https://drive.google.com/file/d/1tcXj9H0unoMkk0Y-mh9Ch33RIzUmEwJ8/view?usp=sharing) to access the demo login credentials. Sign in with your Google account and request access if prompted.

## Try it

1. Sign in to the [live portal](https://controlplane-iota.vercel.app/) with the evaluator credentials.
2. Open **Dashboard** and switch between 1 hour, 4 hours, 24 hours and 31 days. **Models** lists available deployments.
3. For chat, use a test team key with a small budget. Set the OpenAI client base URL to `https://tomato-beta-nine.vercel.app/v1`. Keys are shown once. Provider calls can incur charges.
4. To test caching, open **Eval Endpoint** and set **Fail provider** to **None (Normal request)**. Send the same public, single-turn prompt twice with the same team and model before expiry. With caching enabled, look for `MISS` then `HIT`. Chaos requests return `BYPASS`.

## Portal tour

These screenshots use sample teams and activity. The dashboard shows how many requests the cache served over the selected period.

![Dashboard showing 984 cache hits across 2,400 requests in 24 hours](docs/screenshots/dashboard.png)

<details>
<summary>Sign in with an administrator account</summary>

<img src="docs/screenshots/sign-in.png" alt="Administrator sign-in form" width="600">

</details>

<details>
<summary>API Keys &middot; Manage access and check hourly budgets</summary>

![API base URL and team limits for requests, INR and tokens](docs/screenshots/api-keys.png)

</details>

<details>
<summary>Models &middot; Compare capabilities, pricing and capacity</summary>

![Model catalog with provider names, tool and streaming support, and token prices](docs/screenshots/models.png)

</details>

<details>
<summary>Eval Endpoint &middot; Test normal requests and provider failures</summary>

![Provider list, evaluation team form and chat test with failure injection switched off](docs/screenshots/eval-endpoint.png)

</details>

## Run locally

The default local username is `admin`. Set `TOMATO_ADMIN_PASSWORD` before signing in. There is no built-in password.

Use Python 3.11+, uv, Node.js 22 with npm, PostgreSQL with pgvector, Upstash Redis and a configured model deployment. Run these PowerShell commands from the repository root.

```powershell
Set-Location dataplane
Copy-Item .env.example .env
uv sync
```

Edit the local copy of [dataplane/.env.example](dataplane/.env.example). Set the database URI, Upstash REST URL and token, admin password, and endpoint, model and key for each provider. Use both deployments to test fallback. Configure embeddings for topic checks and semantic caching. Enable evaluation only when needed. Check the target database before applying migrations.

```powershell
uv run alembic upgrade head
uv run python main.py
```

In a second terminal from the repository root, start the portal. Vite proxies requests to port 8000. No frontend secrets are needed.

```powershell
Set-Location controlplane
npm ci
npm run dev
```

Open the URL printed by Vite. For the [refund demo](client-demo/README.md), copy [client-demo/.env.example](client-demo/.env.example) to `client-demo/.env`, set the team key and use `http://127.0.0.1:8000/v1` for local calls. Keep both environment files private.

## Feature status

| Area | Status |
| --- | --- |
| Gateway | Chat, streaming, tools, routing, retries and fallback implemented. Quality routing needs configured scores to distinguish models. |
| Controls | RPM, hourly INR and token budgets, PII redaction and topic blocking implemented |
| Cache | Optional Redis semantic cache and hit-rate dashboard implemented |
| Evaluation | Admin-only provider listing, team creation and simulated failures implemented |
| Agent | Mock refund eligibility implemented. No financial transactions |
| Open work | Prompt versioning, automated model comparisons, schema repair and circuit breaker recovery probes |

## Implemented interfaces

| Access | Method and path |
| --- | --- |
| Public | `GET /health` |
| Team bearer key | `POST /v1/chat/completions` |
| Admin Basic auth | `GET /v1/models`, `GET /v1/dashboard` |
| Admin Basic auth | `GET /v1/teams`, `POST /v1/teams`, `POST /v1/teams/{team_id}/revoke` |
| Admin Basic auth with evaluation enabled | `GET /api/eval/providers`, `POST /api/eval/team` |

For simulated failures, send admin Basic auth, `X-Tomato-Team-Key` and `X-Tomato-Chaos: fail-provider=<name>` to the chat endpoint. Provider names are case-sensitive. Creating an evaluation team writes a real record.

| Local tool | Result |
| --- | --- |
| `check_refund_eligibility(order_id, user_id)` | [ORD101 was eligible for a refund. No refund was issued.](client-demo/refund-eligibility.md) |
| `multiply(a, b)` | [25 × 48 = 1200](client-demo/multiply.md) |

## AI usage log

| AI usage during development | Application usage at runtime |
| --- | --- |
| AI tools used to build Tomato | LLM requests processed by the gateway |
| Code generation and debugging | Token consumption and costs |
| AI-assisted testing and documentation | Cache hits, misses and bypasses |
| Documented in this README | Recorded in PostgreSQL (`requests` and `attempts`). The dashboard summarizes cache activity. |

### Development tools

| Task | Assistance from OpenAI Codex |
| --- | --- |
| Gateway | Drafted and revised routing, budget, cache and evaluation code and tests |
| Portal | Implemented dashboard and responsive layouts, reproduced overlap and ran browser checks |
| Release | Reviewed configuration, ran builds and deployment checks, and drafted documentation |

### Application usage

| Component | How the application uses AI | What the gateway records |
| --- | --- | --- |
| Chat and routing | Grok and Luna generate responses, stream text and request tool calls. The client runs the tools locally. | Request ID, requested model, status and latency. Each model attempt records the selected model, fallback flag, token usage and cost in USD and INR. |
| Topic filtering | Embeddings help match prompts to blocked topics in PostgreSQL. | The topic index stores configured topics, embedding versions and vectors. |
| Semantic cache | Embeddings help find similar prompts within a team's cache. | Redis stores eligible entries until expiry. PostgreSQL records `HIT`, `MISS` or `BYPASS` for tracked requests. |
