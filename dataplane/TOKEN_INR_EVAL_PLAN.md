# Tomato gateway implementation plan

## 1. Budget contract

Enforce two limits per team in one UTC hourly window. Map the evaluation field `budget_inr` directly to `hourly_budget_inr`.

| Team field | Unit and window | Creation rules |
|---|---|---|
| hourly_token_limit | Tokens per UTC hour | Optional, zero pauses calls |
| hourly_budget_inr | INR per UTC hour | Optional, nonnegative, up to two decimal places, zero pauses paid calls |
| routing_policy | quality, speed or cheapest | Default to validated AUTO_ROUTING_POLICY or quality |

Missing optional limits mean unlimited. Use UTC boundaries from the PostgreSQL clock. Snapshot each limit on first reservation in its window. Direct database changes apply to the next uninitialized window. The admin table stays read-only for budgets.

## 2. PostgreSQL and migration

- Add Alembic revision 0006 after 0005. Back up teams.monthly_budget, make it nullable during rollout and remove its use from the ORM, authentication context, API schemas, portal and tests. Once all old writers are retired, drop the legacy constraint and column in a follow-up migration. Never convert old values to INR. Test rollback using the backup.
- Add teams.hourly_budget_inr NUMERIC(12,2) and routing_policy. Extend team_hourly_budgets with nullable budget_inr, consumed_inr and reserved_inr. Use NUMERIC(20,10) for amounts consumed or held. Initialize counters to zero, constrain them to be nonnegative and preserve active token counters. Populate active-hour monetary limits before enabling them.
- Retain requests.reserved_tokens and budget_window_start. Add reserved_inr, a reservation deadline and an ownership reference to the existing attempt UUID. Reuse the attempt ID generated before invocation, with no separate reservation ID or reservation table. Keep this reference nullable while idle. Do not require an attempt foreign key before the attempt is inserted.
- Preserve attempts.total_cost_usd. Record total_cost_inr, FX rate, pricing snapshot, accounting source and charged quantities separately from reported usage. Index pending deadlines for recovery. Keep attempt IDs unique.

## 3. Pricing and admission

Extend app/routing/context_window.py, registry.py and request_helper.py. Use Decimal from string prices and a configured positive USD_TO_INR_RATE. Snapshot the rate and model prices before invocation. Reject unavailable pricing or unsupported estimation before paid calls with a monetary cap. Include messages, tool schemas, tool results and model overhead. Enforce the output cap sent to the provider and include all requested choices.

    held_tokens = estimated_input + output_cap_per_choice * choices
    held_inr = (estimated_input * input_usd_per_million
                + output_cap_per_choice * choices * output_usd_per_million)
                * fx / 1_000_000

Round holds upward to ten decimal places. Assume uncached input. At settlement apply cached pricing only to reported cached input. For example, 4,000 input and 2,000 output at $0.10 and $0.50 per million with 90 INR/USD reserve 6,000 tokens and ?0.1260000000.

In app/hourly_budget.py extend the existing reservation transaction.

1. Lock the started request, reject a second active hold and read one database timestamp.
2. Initialize one team_hourly_budgets row from teams using INSERT ... SELECT ... ON CONFLICT (team_id, window_start) DO NOTHING. Concurrent first requests share the same row.
3. Increment reserved_tokens and reserved_inr in one conditional UPDATE. Combine both checks with AND, using this predicate for each counter.

       limit IS NULL OR limit - consumed - reserved >= required

4. Use UPDATE ... RETURNING. If no row qualifies, identify the exhausted limit under lock and roll back the transaction. Return HTTP 429 with hourly_token_budget_exceeded or hourly_inr_budget_exceeded and Retry-After to the next UTC hour. Never retry a local budget denial. Return 503 for database failure.
5. Persist the hold, attempt owner, pricing and deadline on the request and commit before provider I/O. Lock the request before the hourly row. Do not store an available balance or use Redis for budget counters.

## 4. Settlement, streaming and recovery

Extend routing/model_chain.py, transactions.py and completion.py for primary, retries and fallback. Keep sequential attempts. Every provider call gets a fresh estimate and hold. Settle before selecting another model.

| Outcome | Accounting |
|---|---|
| Completed or failed with known usage | Release both holds and charge actual tokens and INR to the original hour |
| Confirmed zero usage, including injected failures | Release holds and record zero |
| Timeout, lost usage, interrupted stream or crash with unknown usage | Conservatively charge the hold once and mark it estimated |
| Semantic cache hit | No chat provider hold or charge |

In one transaction verify the request still owns the attempt, release original holds, increment consumption, insert the attempt, clear hold fields and finish terminal requests. Duplicate or delayed cleanup must leave a newer attempt untouched. Use the original hourly window even after rollover. If actual usage exceeds estimates, record full usage, alert and block further over-budget calls. Estimates alone cannot guarantee a hard upper bound. Track embedding expenses separately until their pricing scope is agreed.

For streams reserve before sending headers, request final usage internally and preserve the client's stream_options. Forward OpenAI SSE chunks including incremental tool_calls and finish reasons, then [DONE] on successful completion. Retry only before output starts. Handle cancellation in a protected finalizer. On post-output failure end the stream with an error and settle once. Renew deadlines for live streams. Recover expired holds with bounded FOR UPDATE SKIP LOCKED batches and the same ownership check. Never retry a provider because persistence failed.

## 5. Chat routing and team policy

### Persist the policy on each team

- Store `teams.routing_policy` as a non-null VARCHAR(16) with a PostgreSQL CHECK allowing `quality`, `speed` and `cheapest`. The value `auto` is a request instruction, never a stored policy.
- In revision 0006, backfill existing teams with the validated deployment default before enforcing NOT NULL. Use `quality` if AUTO_ROUTING_POLICY is absent. Reject invalid configuration. Changing the environment default later affects new teams only.
- Add a Routing policy dropdown to Create API Key. Accept optional `routing_policy` on POST /v1/teams and return the saved value on creation and GET /v1/teams. Reject unsupported values with 422. Display it read-only in the teams table. Later changes use PostgreSQL.
- Resolve an omitted policy once at creation and persist it for both admin and evaluation teams. Keep the evaluation request and response contract unchanged.
- Fetch the stored policy in the same team lookup used for Bearer authentication. Keep that value for the entire request, including retries and fallback. A direct database change takes effect on the next authenticated request.

For example, if Team A stores `cheapest` and Team B stores `speed`, the same `{"model":"auto"}` selection ranks eligible models by cost for A and latency for B. An unknown model name follows the same rule.

### Request processing

Keep POST /v1/chat/completions with Authorization: Bearer <api_key>. Preserve invalid-key 401, team RPM, blocked topics and user-message PII redaction before cache lookup. Preserve tools, tool_choice, assistant tool calls and tool messages through provider translation. Keep cache isolation by team and policy and bypass incompatible tool or streaming requests.

- Load routing_policy through app/auth.py and TeamContext. Pass it through routes/chat.py and RequestContext without changing global configuration.
- Replace the unknown-model 404 in resolve_primary_model. Preserve requested_model for history. Resolve auto and every unrecognized model name using the team's policy. Do not forward unknown names upstream. Keep explicit known models subject to health, context, streaming and tool capability checks. Use the same policy for fallback ranking in routing_policy.py.
- Verify provider-level fallback before streaming starts. Honor real 429 Retry-After circuit behavior. Return a compatible error when no candidate remains.

## 6. Exact evaluation hooks

Add TOMATO_EVAL_ENABLED=false to .env.example and app/config.py. Enable explicitly on the evaluation deployment. Register app/routes/eval.py in app/main.py only when enabled. When disabled both paths return 404 and the chaos header has no effect. Keep admin Basic authentication unchanged. Evaluation endpoints must work without admin credentials.

- POST /api/eval/team accepts no body, {} or any subset of {"rpm":10,"budget_inr":100,"blocked_topics":["politics"]}. Return HTTP 200 with only {"api_key":"<new key>"}. Reuse the team creation service, key hashing and topic setup. Generate a unique name. Proposed defaults are 60 RPM, no topics, no hourly token cap and unlimited INR when omitted. Preserve explicit zero INR. Validate inputs and never log keys. Isolate evaluation data and credentials and limit the deployment lifetime.
- GET /api/eval/providers returns {"providers":["<name>", ...]}. Add a stable provider identifier to each configured registry entry. Return unique enabled provider names in deterministic order from the same mapping used by chaos. Verify at least two independently routable providers for failover. Multiple model aliases on one provider share the failure.
- X-Tomato-Chaos: fail-provider=<name> applies only to this authenticated chat request. Parse against advertised names. For recognized targets bypass semantic cache, inject a synthetic provider failure before outbound I/O, record zero usage and exclude every model on that provider from this request's fallback. Do not modify global health, Redis circuits or shared latency metrics. Unknown targets have no effect. Confirm a concurrent unflagged request succeeds.

## 7. Portal, tests and release

- [ ] Update schemas, admin POST and GET /v1/teams, controlplane/api.ts, KeyFields, KeyDialog and TeamList. Collect hourly token and INR limits at creation. Show separate read-only limits, remaining amounts and reset times. Format INR with en-IN and tokens as integers.
- [ ] Verify migrations on legacy data. Exercise independent PostgreSQL sessions racing at the exact last token and last INR fraction, partial rollback, duplicate settlement, abandoned holds, UTC rollover and no locks during provider calls.
- [ ] Test actual cached pricing, multiple choices, unknown usage, failed primary then differently priced fallback, cache hits, tool calls and interrupted streams.
- [ ] Test team policy persistence after restart, default backfill, invalid policy rejection and concurrent auto requests from two teams with different policies. Force fallback and verify the same team policy ranks the alternatives.
- [ ] Run contract tests with hooks off and on, empty and partial evaluation bodies, revoked keys, six concurrent calls at RPM five, blocked topics, auto and random unknown models under different team policies, and every advertised chaos name. Use the OpenAI client for normal, streamed and streamed tool calls. Verify provider attempt history and balances.
- [ ] Run the existing Python tests, portal build and smoke tests. Compare p50 and p95 gateway overhead under concurrent traffic before and after budget enforcement.
- [ ] Verify the official brief unlock timestamp and GitHub repository created_at in UTC. The submission repository must be public and created after unlock. Check the existing origin first. If ineligible, create a new eligible repository after unlock subject to the brief's reuse rules. Review tracked files and history for secrets and private data before publishing. Verify anonymous clone access and record the public URL, deployment URL and test results. Keep credentials out of the repository.

This is a design document. No migration, deployment or publication is performed by this plan.
