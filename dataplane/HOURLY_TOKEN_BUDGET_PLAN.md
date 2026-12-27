# Hourly token budgets for Tomato

Implementation notes. See README.md for active defaults and operational queries.

## 1. Contract and decisions

Enforce one fixed UTC hour per team across all chat deployments and gateway
instances. Use PostgreSQL for reservation and settlement. No Redis reads or
historical aggregates are needed for the budget check. Existing team RPM,
provider cooldowns and model metrics keep their current Redis behavior.

Each client request can have several sequential provider attempts. Only one
attempt can own a request reservation at any instant. Parallel hedging would
require a different design.

These proposals need agreement before implementation.

| Decision | Proposed behavior |
| --- | --- |
| Team configuration | Add nullable `teams.hourly_token_limit` in tokens. NULL disables enforcement for existing teams, zero blocks all attempts. Keep `monthly_budget` in USD separate. |
| Limit changes | Snapshot the limit when creating the first bucket. Apply changes at the next UTC hour. If no bucket exists, first use takes the current setting. Record NULL as an unlimited snapshot so enabling a limit mid-hour is consistent. |
| Missing output limit | Add a configurable per-deployment output cap for budgeted requests and send that same cap to the provider. Default to 1024 tokens per choice. Never silently reserve zero output or assume the provider uses our estimate. |
| Provider invocation failure | Release the entire reservation without checking usage, including timeouts before a response. This can undercount actual provider usage when work occurred remotely. |
| Incomplete response | For interrupted streams with partial output or successful responses missing usage, settle known totals or retain the hold for review when unknown. |
| Abandoned reservations | Use a configurable stale threshold and bounded recovery job. Never refund on age alone. Prefer provider evidence or manual reconciliation. |
| Scope | Account for chat provider attempts, including retries and fallback. Exclude topic-filter embeddings, local PII processing, tokenization and rejected calls. |

## 2. Schema and migration

Update `app/models.py`. Generate `migrations/versions/0005_hourly_token_budgets.py`
after verifying that 0004 is still the Alembic head. Review upgrade and
downgrade SQL before deployment.

| Table | Columns and constraints |
| --- | --- |
| `teams` | `hourly_token_limit BIGINT NULL CHECK (hourly_token_limit >= 0)` |
| `team_hourly_budgets` | `team_id UUID REFERENCES teams(id)`, `window_start TIMESTAMPTZ`, nullable `token_limit BIGINT`, `consumed_tokens BIGINT NOT NULL DEFAULT 0`, `reserved_tokens BIGINT NOT NULL DEFAULT 0`. Primary key on team_id and window_start. |
| `requests` | `reserved_tokens BIGINT NOT NULL DEFAULT 0`, `budget_window_start TIMESTAMPTZ NULL` |
| `attempts` | Retain existing columns and unique request/attempt number constraint. |

- Require nonnegative counters and limits. Require the request fields to be
  both clear (0, NULL) or both active (positive, timestamp).
- Add a composite foreign key from `requests(team_id, budget_window_start)`
  to the hourly bucket. Attempt IDs remain on attempt records only.
- Add a partial index for active reservations by budget window. Enable
  row-level security consistent with the existing Supabase history tables.
- Avoid a database constraint that rejects actual consumption above the
  estimate. Record every reported token and deny later admissions if overdrawn.
- Expose validated limits through `app/schemas.py`, `app/routes/teams.py` and
  the existing team administration flow. Do not accept limits from chat bodies.

## 3. Integrate at the provider boundary

| File | Change |
| --- | --- |
| `app/routes/chat.py` | Keep authentication, RPM and the initial committed request row. Inject a budget service using the gateway engine/session factory. Replace unconditional final history writes with a guarded finalizer. |
| `app/routing/context_window.py` | Share token counting and output validation. Produce an estimate for the selected deployment using the exact sanitized payload, including tools and response schemas. |
| `app/routing/model_chain.py` | In `ModelAttempt.invoke()`, check the circuit, allocate attempt ID, estimate, reserve, commit, then call the provider. Use this path for primary, retry and fallback. |
| `app/hourly_budget.py` (new) | Own bucket initialization, guarded reservation, settlement and typed budget errors. Each operation uses a short independent transaction. |
| `app/routing/transactions.py` | Extract attempt-to-row conversion. Persist each attempt at settlement. Keep in-memory attempts for routing and reporting. Remove duplicate batch insertion in `finish_request()`. |
| `app/routing/request_helper.py` and `report.py` | Normalize provider usage independently of price calculation. Supply actual token totals and attempt details to settlement. |
| `app/routing/completion.py` | Map quota rejection to 429 and storage failures to 503. Settle non-streaming success before returning. Settle streaming once on final usage or termination. |
| `app/budget_recovery.py` (new) | Provide a bounded, repeatable reconciliation command, read-only for now. |

Do not reserve for candidates rejected by health, capability, content or
context checks. Return the input estimate and effective output cap from
context validation. Reuse them for the same deployment and unchanged payload
on retry. Use the fallback deployment's own validated estimate. Reserve
input plus maximum output separately before every call. Preserve
explicit `max_completion_tokens` or `max_tokens` after validation. Reject
conflicting limits. A deployment's context-window default is not necessarily
a bound on actual generation. If the gateway cannot safely estimate a modality
or enforce an output cap, reject budgeted calls before dispatch.

## 4. Reservation transaction

Proposed interface in `app/hourly_budget.py`

```python
async def reserve(request_id: UUID, tokens: int) -> Reservation: ...
async def settle(reservation: Reservation, attempt: Transaction,
                 actual_tokens: int, *, final_status: str | None) -> None: ...
async def mark_unresolved(reservation: Reservation, attempt: Transaction) -> None: ...
```

Use the same lock order everywhere, request row first and hourly bucket
second. Never sleep, tokenize, contact Redis or call a provider in the transaction.

1. Lock the request by ID with `SELECT ... FOR UPDATE`. Read its team ID from
   PostgreSQL. Require status started, zero reserved tokens, no active window
   and a positive estimate. On an ambiguous commit, stop and reconcile
   before proceeding. Never replay an uncertain provider call.
2. Compute the UTC hour once using the database clock after acquiring the
   request lock. Bind that timestamp throughout the transaction.
3. Initialize and reserve using the following parameterized SQL shape.

```sql
INSERT INTO team_hourly_budgets (team_id, window_start, token_limit)
SELECT id, :window_start, hourly_token_limit
FROM teams
WHERE id = :team_id
ON CONFLICT (team_id, window_start) DO NOTHING;

UPDATE team_hourly_budgets
SET reserved_tokens = reserved_tokens + :needed
WHERE team_id = :team_id AND window_start = :window_start
  AND (token_limit IS NULL
       OR :needed <= token_limit - consumed_tokens - reserved_tokens)
RETURNING reserved_tokens, token_limit;
```

4. If no row is returned, verify the bucket exists and is limited. Commit
   the initial bucket snapshot without a reservation and return a denial.
   Missing data or DB failures are service errors. No provider attempt is
   recorded for a denied reservation.
5. On success, update both request reservation fields in the same
   transaction. Require exactly one affected request. Roll back both writes
   on mismatch. Commit before dispatch. Release the connection.

Use a separate non-transient `HourlyBudgetExceeded` exception. Return HTTP 429
with `error.code = hourly_token_budget_exceeded` and Retry-After in seconds
to the next UTC hour. Never open the provider circuit or invoke fallback for
this local denial. Finalize the request as failed and retain prior attempts.

## 5. Settlement and history

With a 1,000-token limit, 100 consumed and 0 reserved, reserving 300 leaves
600 available. Failure restores 900 available. Alternatively, success using
180 tokens leaves 280 consumed, 0 reserved and 720 available. Never deduct
the actual usage twice. A settlement database error is not a provider failure.


Lock the request and check for an existing attempt by its normal history ID.
An identical finalized attempt is a no-op. Reject conflicts. Otherwise verify
the team, original window and reserved amount against the locked request.
These fields cannot distinguish two identical holds in the same hour.
Only the sequential request handler may settle a live reservation. Await
each settlement commit before retry or fallback. Stop on uncertain commits.

```sql
UPDATE team_hourly_budgets
SET reserved_tokens = reserved_tokens - :reserved,
    consumed_tokens = consumed_tokens + :actual
WHERE team_id = :team_id AND window_start = :original_window
  AND reserved_tokens >= :reserved
RETURNING consumed_tokens, reserved_tokens;
```

Require one returned row. Within that same transaction insert the attempt,
clear both request reservation fields and, if terminal, persist the
request status, HTTP status, end time and latency. Roll back everything on
an error. Never use the current clock to choose a settlement bucket.

| Outcome | Accounting and routing |
| --- | --- |
| Success with usage | Charge actual tokens, clear the reservation and complete the request atomically. |
| Primary, retry or fallback invocation raises | Subtract the full reservation, leave consumed tokens unchanged and persist the failure atomically. Commit before any new attempt. Do not infer zero provider usage in history. |
| Stream interrupted after output | Charge known provider usage if available. Otherwise keep the hold for review. Never replay partial output. |
| Successful response missing usage | Keep the hold for review. Do not retry the provider call. |
| No provider attempt | Finalize the request without any attempt insertion or budget adjustment. |

Prefer a valid provider total. Otherwise sum prompt and completion totals,
or the existing normalized uncached input + cached input + output. Never
double-count cached tokens. Reject invalid counts and flag inconsistent
usage for reconciliation. If actual exceeds reserved, charge the full
amount and emit an overrun metric. Estimated input cannot guarantee a
strict hard cap without a trustworthy upper bound.

## 6. Streams, crashes and recovery

- Keep requesting usage internally even if the caller hides usage chunks.
  Settle before emitting the final SSE DONE marker. The shielded cleanup
  path must handle cancellation, provider errors and disconnects without
  settling twice. After headers are sent, HTTP status cannot be changed.
- Use the original hour for an attempt crossing the boundary. A later retry
  uses its own admission hour. A new bucket is independent of old holds.
- Keep `track_request()` cleanup conditional on request state. Never clear an
  unresolved reservation merely because the HTTP request ended.
- Recovery scans indexed holds in bounded batches for review. Never let a
  background worker release a live hold. Confirm the request is terminal or
  its worker has stopped and reconcile provider usage before adjusting the
  original bucket. The two fields alone cannot identify a particular attempt
  or its exact start time. Defer automatic refunds and parallel attempts.

## 7. Verification and rollout

Use a disposable PostgreSQL database and mocked providers. SQLite cannot
demonstrate PostgreSQL concurrency semantics.

| Scenario | Expected result |
| --- | --- |
| 100 concurrent requests, 1,000 token limit, 100 reserved each, barrier before settlement | One bucket, exactly 10 admitted and 90 denied. No calls for denied requests. |
| Reserve 300 then settle 180 | Consumed 180, reserved zero, available 820 out of 1,000. |
| Duplicate settlement and delayed prior retry | No extra deduction and no change to a later reservation. |
| Invocation failure, timeout, retry, fallback | Prior hold released before each new reservation. Distinct attempt rows in order. |
| Cross-hour completion and concurrent first use | Correct original bucket settled and one new bucket created. |
| Stream interruption, missing usage, process crash | No blind refund or retry. Verify recovery and repeated recovery. |
| Failure after counter update or attempt insert | Entire transaction rolls back. Original reservation stays intact. |
| Missing, zero, changed and unlimited team limits | Verify the chosen configuration policy and isolation between teams. |
| Provider total includes cached tokens or exceeds reservation | Charge once, record overruns and deny further over-limit admissions. |

Benchmark the current gateway and the changed gateway using identical
mocked latency and payloads. Compare warm and cold buckets at 1, 10 and
100 concurrent requests, for a single team and multiple teams. Record
p50/p95/p99 admission, settlement, time to first token, total latency,
pool wait and database lock wait. Verify query plans use the composite key
and that no transaction remains open during provider I/O.

Deploy additive schema changes first. Drain old workers before enforcing
limits so they cannot bypass reservations. Enable for a test team at a UTC
hour boundary. Monitor rejected requests, pending holds, overruns and
settlement failures. Preserve history and reconcile outstanding holds before
rolling back application code.

## Implementation checklist

- [x] 1. Add team limit configuration and hourly budget model.
- [x] 2. Add request reservation fields and constraints.
- [x] 3. Generate and verify Alembic upgrade and downgrade.
- [x] 4. Initialize one UTC bucket per team and hour.
- [x] 5. Implement estimation, provider output bounds and atomic admission.
- [x] 6. Settle successful attempts and preserve usage details.
- [x] 7. Release failed invocations and test interrupted streams separately.
- [x] 8. Integrate retries, fallback, streaming and guarded finalization.
- [ ] 9. Implement and test abandoned reservation recovery.
- [x] 10. Verify concurrency, rollback, duplicate settlement and rollover.
- [ ] 11. Benchmark latency and document rollout results.
