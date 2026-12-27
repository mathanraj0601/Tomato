# Tomato AI Platform

## What we built in three lines

We built an OpenAI-compatible gateway with streaming, tool calls and automatic fallback. A refund agent uses it to check eligibility against mock orders.\
FastAPI, PostgreSQL and Redis power policy-based routing, rate limits, token and INR budgets, PII redaction, topic filtering and semantic caching. A React portal manages team access and policies.\
Next, we'll add prompt versioning, cross-model evaluations and a dashboard for latency, errors and spend.

## Architecture at a glance

```mermaid
flowchart TD
  A["Refund agent + mock orders"] --> G
  U["React admin portal"] -->|Teams, keys, budgets, policies| F["FastAPI admin routes"]
  F --> P[("PostgreSQL<br/>Teams, budgets, request and attempt history")]
  G["FastAPI gateway<br/>OpenAI chat, SSE, tool calls"] --> C["Team key and RPM checks<br/>PII redaction and topic filtering"]
  C --> K{"Semantic cache"}
  K -->|Hit| R["Client response"]
  K -->|Miss or bypass| B["Cost, speed or quality routing<br/>Token and INR budget checks"]
  B -->|Retries and fallback| M["Grok / Luna"]
  M --> R
  G --- P
  G --- D[("Redis<br/>RPM, cooldowns, optional semantic cache")]
```

## How the pieces work together

An administrator creates a team in the [control plane](controlplane/api.ts), sets its routing policy, blocked topics, RPM and hourly budgets, and copies the key shown once. The portal shares the FastAPI backend with the gateway. It lists model capabilities and prices, shows token usage and lets admins revoke access. Editing existing budgets still requires a database update.

The [gateway](dataplane/app/routes/chat.py) authenticates the bearer key and checks Redis before starting a PostgreSQL request record. It [redacts text and checks topics](dataplane/app/routing/completion.py) before cache lookup. A hit consumes an RPM slot and avoids provider spend. On a miss or bypass, the gateway selects a compatible deployment, reserves budget per attempt and settles against reported usage. Unknown usage can incur an estimated charge. Request and attempt writes are still on the request path.

The [refund agent](client-demo/refund_agent.py) sends model calls to the gateway and executes the eligibility tool locally. Try asking whether USR001 can refund ORD101. The tool checks ownership, prior refunds and a 30-day window. ORD102 for USR002 is too old and ORD103 for USR003 was already refunded. The agent reports eligibility without moving money.

## Checklist against the brief

| Requirement | Implemented | Remaining work or verification |
| --- | --- | --- |
| M1 Gateway | Bearer keys, `POST /v1/chat/completions`, SSE and tools on Grok and Luna adapters | Verify both real providers live |
| M2 Resilience | Cost, speed and quality routing, team defaults for unknown models, [retries with exponential jitter and fallback](dataplane/app/routing/model_chain.py) on transient failures | Quality scores are unset. Redis honors Retry-After, but a failure-count circuit breaker with recovery probes is missing |
| M3 Limits | Hourly token and INR reservations, usage settlement and 429 responses | [RPM](dataplane/app/rate_limit.py) is keyed by team. Independent quotas for multiple keys per team remain open |
| M4 Cache | Optional [Redis semantic cache](dataplane/app/semantic_cache.py), team isolation, adjustable threshold and TTL, per-request status. Streams, tools and detected PII bypass it | Publish aggregate hit rate and verify live similarity and expiry |
| M5 Guardrails | [Phone, email, Aadhaar and PAN redaction](dataplane/app/pii_redaction.py), team topic blocking and prompt-free request history | Add JSON Schema validation with one repair retry and check all log destinations for leaks |
| M6 Registry and evals | Test hooks for provisioning teams and listing providers | Build versioned templates, promotion, datasets and background comparisons of two versions across two models on accuracy, latency and cost |
| M7 Observability | Request IDs, attempt history, model usage, costs, timing and cache status | Queue trace events and show p50/p95, error rate and team spend |
| M8 Agent | Gateway-backed LangChain CLI with mock order lookup | Demonstrate a live tool call and its trace in the UI |
| G1 Admin UI | Team and key creation, revocation, budgets, routing and topics | Enable edits to existing settings |

## Release checks and future scope

**Deployment blocker for automated evaluation.** The [entrypoint](dataplane/app/main.py) disables evaluation mode on Vercel. Verify the evaluator deployment supports `POST /api/eval/team`, `GET /api/eval/providers` and `X-Tomato-Chaos: fail-provider=<name>`. Keep unauthenticated key creation isolated from production. Confirm public repository eligibility and live availability separately.

**Local checks on 27 December 2026.** Backend suite passed 272 tests with 3 skipped and 15 warnings. The skipped integrations require PostgreSQL or Redis Search. The React production build passed. Live provider calls, browser workflows and sustained availability were not verified.

**Performance and extensions.** Benchmark 50 concurrent streams and publish gateway-only p95 against the 50 ms target. Measure database contention from synchronous history and budget writes as traffic grows. Shadow comparisons, MCP spend queries, online A/B metrics and Hindi PII detection remain future work.
