# Semantic blocked-topic filtering

For POST /v1/chat/completions, compare the latest user message with the authenticated team's blocked topics. Reject a match before starting a chat model attempt or opening a stream.

## Implementation sequence

1. Load Team.blocked_topics in the existing resolve_team query in app/auth.py. Add it to TeamContext in app/schemas.py with an empty default. The existing JSON column supports up to 50 topics through TeamCreate. No migration is needed.
2. In app/routes/chat.py, return the team context from require_team after the existing RPM check. Use its ID for request tracking and pass its topics separately to complete through the same cached FastAPI dependency. Never accept policy settings from the request body.
3. Create app/blocked_topics/helper.py with an async check_blocked_topics function. Pass in the messages, topics, embedding client and threshold. Return a decision and optional best score. Keep HTTP responses in the routing layer.
4. Call the helper in app/routing/completion.py after request validation and before invoke_primary. Run once per request across streaming, non-streaming and fallback paths. Preserve request tracking and RPM accounting. Rejected requests should have zero chat provider attempts.

## Matching rules

- Skip embedding work for an empty topic list. Otherwise find the last user turn and combine its text parts in order. Ignore system, assistant and tool messages. For this first version, earlier turns and media are outside the check. Context-dependent follow-ups may be missed.
- For teams with a policy, return 400 if there is no usable user text or the input exceeds the embedding limit. Avoid silent truncation.
- Use one configured embedding deployment for both inputs. Batch the message and any uncached topics together. Cache only topic vectors in a bounded, per-process cache keyed by team ID, deployment version and topic text. Use only the current topic list on every request.
- Compute cosine similarity against each topic. Block if the highest score is greater than or equal to the configured threshold. Allow lower scores. A cosine score is not a probability.
- Return HTTP 403 using the existing JSON error envelope with the message "This request is blocked by your team's topic policy." Keep the topic, score and user text out of the response and logs.
- On timeout, provider failure or invalid vectors, return HTTP 503 for teams with a policy. Validate vector counts, dimensions, finite values and nonzero norms. Set a short timeout and bounded retries.

## Configuration and rollout

Choose an approved embedding deployment before sending user text to it. Configure the deployment, timeout and threshold in app/config.py and document them in .env.example. Validate the threshold in [-1, 1]. Start with one deployment-wide threshold.

Before enforcement, score labeled examples including direct matches, paraphrases, unrelated prompts and similar but allowed prompts. Include short topic labels and long messages. Compare false blocks and missed matches on held-out examples, then select the threshold. Repeat when changing the embedding model.

## Verification

- Unit-test with fake vectors for best-of-many selection, equality at the threshold, lower scores, invalid vectors, text extraction, cache reuse and topic changes.
- Exercise the chat route with two teams, empty policies, blocked and allowed messages, malformed input and embedding outages. Verify status codes, error bodies, request history, RPM accounting and zero chat calls on rejection.
- Cover both stream modes and fallback. Assert a single policy check per request and no embedding calls for unauthenticated, rate-limited or unconfigured teams. Run the full dataplane test suite.
