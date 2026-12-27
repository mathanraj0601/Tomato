# Tomato AI Platform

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

The [gateway](dataplane/app/routes/chat.py) authenticates the bearer key and checks Redis before starting a PostgreSQL request record. It [redacts text and checks topics](dataplane/app/routing/completion.py) before cache lookup. A cache hit consumes an RPM slot and skips the chat model call. The embedding lookup can still incur a cost. On a miss or bypass, the gateway selects a compatible deployment, reserves budget per attempt and settles against reported usage. If a provider times out without reporting usage, the gateway counts the reserved tokens and estimated INR cost against the team's hourly limits. It marks the attempt as estimated. If the provider confirms zero usage, the gateway releases the reservation.

The gateway waits for PostgreSQL to record the request before calling a model and to save a failed attempt before trying another model. These writes can add latency. For streaming responses, the gateway finalizes the request when the stream ends or is interrupted.

The [refund agent](client-demo/refund_agent.py) sends model calls to the gateway and executes the eligibility tool locally. Try asking whether USR001 can refund ORD101. The tool checks ownership, prior refunds and a 30-day window. ORD102 for USR002 is too old and ORD103 for USR003 was already refunded. The agent reports eligibility without moving money.

## Data model

| PostgreSQL table | Purpose and relationships |
| --- | --- |
| `teams` | Team ID, key hash, RPM, routing policy, budgets and revocation state |
| `team_hourly_budgets` | One row per team and UTC hour with reserved and consumed INR and tokens |
| `requests` | One tracked call per request ID, linked to a team and optionally a budget window. Stores status, timing and cache result |
| `attempts` | Zero or more attempts per request, ordered by attempt number. Stores model, fallback, usage, cost and errors |
| `blocked_topics`, `team_blocked_topics` | Versioned topic embeddings in pgvector and a join table assigning topics to teams |

Redis holds short-lived RPM counters, retry delays and optional cache entries. The dashboard calculates hits divided by all tracked requests in each rolling window, including bypasses. Retries do not increase the request count.

See the [endpoint and tool reference](README.md#implemented-interfaces).
