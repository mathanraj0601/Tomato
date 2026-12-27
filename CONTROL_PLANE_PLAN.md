# Control plane implementation status

Current scope supersedes the initial proposal. See controlplane/README.md for setup.

1. React and TypeScript live in controlplane. The existing FastAPI service owns the four admin routes, using HTTP Basic authentication. No duplicate writer or model table is needed.
2. Migration 0003 adds blocked_topics (JSON string list), key_last4, revoked_at and revoked_by. Existing keys remain active. New keys store a routing policy and optional hourly token and INR limits. These settings are read-only after creation in the portal and API.
3. GET /v1/teams lists masked keys. Search and status filtering are local. POST /v1/teams creates one key with a shared team RPM. POST /v1/teams/{id}/revoke requires confirm_name, preserves history and invalidates subsequent authentication.
4. GET /v1/models reads configured deployments, capability flags and pricing from MODEL_REGISTRY. Available RPM equals the sum of initialized deployment RPM minus the database sum of active team RPM, floored at zero. Unconfigured quotas produce an unknown estimate. Allocation never blocks issuance. Redis continues enforcing each team limit.
5. The portal refreshes on sign-in, before creation, after writes and on manual refresh. Other open tabs need a refresh to see changes.

## Next step for semantic topic enforcement

- Extend resolve_team and TeamContext with blocked_topics. Keep the team context available to the chat handler. The current authentication dependency returns only a team ID.
- After authentication and the existing Redis rate check succeeds, call an async match_blocked_topic(messages, topics) helper before routing or starting a stream. An over-limit request must return 429 without embedding work. Skip empty topic lists.
- Extract user text including multipart text segments. Embed the prompt chunks and topic descriptions with the same approved embedding model. Cache only topic vectors keyed by model version, team and normalized topic. Compare normalized vectors using cosine similarity. Calibrate thresholds against labeled examples including paraphrases, negations, unrelated questions and multilingual inputs.
- Return a matched topic or no match. On a match return HTTP 403 with code topic_not_allowed and a short message that this topic is not allowed. Do not log raw prompts. Treat classifier outages separately. Proposed behavior is 503 for teams with configured topics.
- Test both streaming modes, ordering, empty policies, false positives, timeouts and no provider calls on rejection. Keep the portal disclosure until these checks pass.
