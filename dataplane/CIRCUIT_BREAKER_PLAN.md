# Redis circuit breaker for provider Retry-After responses

## Confirmed execution order

1. At the start of primary and fallback resolution, batch-check deployment health before ranking candidates in `resolve_eligible_model()`.
2. In `ModelAttempt.invoke()`, recheck the selected model immediately before every primary, retry and fallback call, before `start_attempt()`. Another gateway instance may have opened the circuit since selection.
3. If blocked, raise `CircuitOpen` with the remaining delay. Skip retries, leave the TTL unchanged and record no provider attempt. Include this exception in the fallback wrapper and its eligibility check. If no alternate is available, surface the cooldown to the caller.
4. Only the provider exception handler writes the cooldown. For a valid Retry-After on a transient provider error (including 429 or 503), record the failure, set or extend that deployment's TTL, skip remaining retries and propagate the exception for fallback. Keep ordinary retry behavior without a valid delay.
5. Allow at most one fallback when enabled. If it is blocked or fails, propagate that final error to the caller. A fallback provider error with a valid delay updates the fallback deployment's own key. Never recursively fall back.

Draft for review. This change covers chat completions across gateway instances sharing Redis. Model RPM is deferred. Team RPM, metrics, and monthly budgets remain unchanged.

## Behavior

When a transient provider error carries a usable Retry-After header, temporarily exclude the actual deployment that returned it. A missing Redis key makes the deployment eligible again, subject to the usual routing checks. Expiry restores eligibility automatically. No background job or probe is needed.

Example with a 30-second delay and fallback enabled

| Time | Event | Result |
| --- | --- | --- |
| 12:00:00 | Grok returns 429 with Retry-After 30 | Record the failed attempt, block Grok and try an eligible alternative immediately |
| 12:00:05 | Another instance receives a speed request | Skip Grok before ranking |
| 12:00:10 | An already running Grok call returns 429 with Retry-After 40 | Extend the block to 12:00:50 |
| 12:00:50 | The key expires | Grok can be selected again |

## Step 1. Store a shared cooldown

- Add a helper in `app/routing/circuit_breaker.py` using `app/redis.py::execute_batch`. Use one key per deployment, e.g. `router:unhealthy-model:grok-4.7`. Store a simple marker. Never use a policy alias, team key or credential in its name.
- Parse Retry-After as seconds or an HTTP date. Round positive fractional time remaining up to seconds. For missing, malformed, zero or past values, retain the current bounded retry policy without creating a key.
- In one Upstash transaction run `SET key 1 EX seconds NX` followed by `EXPIRE key seconds GT`. The first creates a missing key. The second extends an existing expiry only if the new delay exceeds the remaining time. This prevents concurrent responses with shorter delays from reopening the circuit early. Verify GT support against Upstash using temporary keys.
- Leave successful in-flight calls alone. They must never clear a newer cooldown. A team RPM rejection must never affect model health.

## Step 2. Filter before selection

Keep Redis health out of `RequestContext.ineligible_models`. Let `_filter_capabilities()` finish updating that set for capability failures first. In `_candidate_order()`, filter its returned candidates into a fresh dictionary using the current Redis results. Never merge cooldown exclusions back into the set. Recompute health on every resolution so an expired cooldown can restore eligibility.

If the pre-invocation check raises `CircuitOpen`, skip the unconditional `context.exclude(primary_model)` in `invoke_fallback()`. Omit that primary only from this fallback selection. Keep the existing exclusion for a primary that actually failed a provider call, independently of Redis health.

Pass the breaker through the request context. In `routing_policy.py`, after filtering configured capabilities, batch one `PTTL` per candidate in a single Redis call. Exclude keys with nonnegative TTL before loading metrics, ranking or tokenizing. A missing key (-2) is eligible. Treat a key without expiry (-1) as blocked and log a configuration error.

Apply this to named models, auto, cheapest, speed, quality and fallback. Refresh the check on each selection and before a scheduled retry. A request already in flight can still encounter a 429. This design does not serialize provider calls.

| Scenario | Proposed behavior |
| --- | --- |
| Policy request with available candidates | Rank only eligible deployments |
| Named deployment blocked, fallback enabled | Select an alternative using the configured fallback policy and mark the actual attempt as fallback |
| Named deployment blocked, fallback disabled | Return 429 without calling a provider |
| All otherwise eligible deployments cooling down | Return 429 with Retry-After rounded up from the earliest applicable expiry, minimum 1 second |
| No configured model supports the request | Preserve existing configuration, capability and context errors |

For a cached rejection, use the gateway error envelope with a rate-limit message distinct from team RPM. Include X-Request-ID. A skipped deployment creates no attempt row.

## Step 3. Handle provider failures

In `model_chain.py`, inspect the provider exception in the shared attempt handler for primary, retry and fallback calls. Record the real failure once. Publish the cooldown immediately, including when fallback is disabled or the failed call is already a fallback.

Separate same-model retry eligibility from fallback eligibility. Today both use `is_transient`. Preserve retries for connection errors and transient responses without a usable delay. Never restart a stream after output has begun.

Propagate Retry-After through `completion.py` when the final response is a provider or circuit 429. Keep the request and its actual attempts together in the existing PostgreSQL history. No schema changes are needed.

If the breaker read or write fails after team RPM admission, log a warning and continue with request-local exclusions. Respect a known provider delay within that request even if the Redis write failed. Keep existing team RPM outage behavior.

## Step 4. Verify

- Snapshot `ineligible_models` before filtering. Verify that a Redis-only exclusion and a pre-invocation circuit rejection both leave it unchanged, and that the model returns on a fresh resolution after expiry.

- Simulate a circuit opening between selection and invocation for both primary and fallback. Verify zero provider calls for blocked models, no phantom attempt rows and no TTL extension on reads.
- Test 503 with and without Retry-After. Verify a failed fallback surfaces its own error and no third deployment is called.

- Test seconds, HTTP dates, malformed headers, and the distinction between team and provider 429s.
- Test two gateway instances sharing keys, competing expiry updates, expiry recovery and no extra database queries for blocked models.
- Test fallback enabled and disabled, every policy, all models blocked, a scheduled retry blocked by another instance, and a fallback returning 429.
- Verify response headers, request status, exact attempt counts, and continued handling of ordinary transient errors.
- Run the full test suite. Use simulated provider failures and short-lived isolated Upstash keys to verify expiry without throttling live deployments.
