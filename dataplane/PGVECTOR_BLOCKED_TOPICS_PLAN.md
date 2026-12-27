# Shared blocked-topic embeddings with PostgreSQL

This proposal extends [the original filtering plan](BLOCKED_TOPICS_PLAN.md).
Store one embedding per normalized topic and embedding model version. Each team
owns its choice of topics. For example, 10,000 teams blocking Politics share
one vector and have 10,000 independent mappings.

## 1. Prepare storage

Confirm pgvector is available in the target PostgreSQL environment and choose
an embedding deployment, immutable version identifier and output dimension D.
Add the Python pgvector dependency and an Alembic migration after 0003_team_access.
Have the database administrator enable the vector extension if the migration role
cannot. Keep teams.blocked_topics during rollout.

| Table | Columns and constraints |
| --- | --- |
| blocked_topics | id UUID primary key, normalized_topic text, model_version text, embedding vector(D), created_at. Require all fields and unique (normalized_topic, model_version). |
| team_blocked_topics | team_id references teams with cascade on delete, topic_id references blocked_topics with restricted deletion, display_topic and position preserve the team's original label and ordering. Primary key (team_id, topic_id). |

Use the composite primary key for team lookups. Index topic_id for reverse
lookups and cleanup. Retain the 50-topic validation limit. Start with exact
search. Defer vector indexes and Redis until measurements justify them.

Normalize with trim and casefold to match current duplicate validation. Embed
that canonical text consistently. Keep different spellings and synonyms separate
unless they normalize identically. Never expose another team's labels or mappings.

## 2. Create teams and reuse topics

1. In app/routes/teams.py validate the existing TeamCreate payload. Skip all
   embedding work for an empty list.
2. Look up canonical keys for the active version in one query. End the read
   transaction before calling the embedding provider.
3. Batch only missing labels. Verify response indexes, dimension, finite values
   and nonzero norms. If the provider fails, return 503 without creating a team.
4. In one transaction insert missing topics with ON CONFLICT DO NOTHING,
   reselect all IDs, create the team and insert mappings. During rollout also
   write the existing JSON list. Commit before returning the API key.
   Concurrent first writes may duplicate inference but must store only one vector.
5. Reuse this operation for backfill and future edits. Removing a topic removes
   only that team's mapping. Revoking a key preserves the team's policy.
   Clean up unreferenced topics separately after the rollback window.

## 3. Check chat requests

Keep authentication, RPM, request tracking and PII redaction in their existing
order. After cutover, app/auth.py and TeamContext should supply the count of
assigned topics for the active version and detect incomplete version migrations.
Only a genuinely empty policy may skip filtering.

In app/blocked_topics/helper.py replace the process cache with a repository
query. Embed the latest redacted user text once using the matching deployment.
Bind a typed vector and the authenticated team ID. Use a short transaction
after inference and release it before calling the chat provider.

```sql
SELECT m.topic_id, 1 - (b.embedding <=> :prompt_vector) AS similarity,
       count(*) OVER () AS matched_count
FROM team_blocked_topics AS m
JOIN blocked_topics AS b ON b.id = m.topic_id
WHERE m.team_id = :team_id AND b.model_version = :model_version
ORDER BY b.embedding <=> :prompt_vector, m.topic_id
LIMIT 1;
```

Compare matched_count with the expected assignment count. Treat missing rows
for a configured policy, inconsistent versions, invalid scores, timeouts and
database errors as 503. Preserve 400 for unusable input and 403 for similarity
at or above the calibrated threshold. Otherwise proceed to routing. Check once
across streaming and fallback. Keep the matched ID and score internal. Never
persist prompt vectors or log prompts, labels or vectors.

## 4. Migrate without a filtering gap

1. Deploy additive tables and dual writes first. Keep current JSON filtering
   active while all writers upgrade.
2. Run a resumable batch job over existing teams outside Alembic. Reuse the
   creation logic, skip completed mappings and report failures by team ID.
   Recheck each team's normalized set against JSON, including empty teams.
3. Compare both decisions on representative redacted test prompts. Investigate
   threshold disagreements and verify the team index with EXPLAIN ANALYZE at
   realistic volumes. Measure p95 latency, provider calls and pool usage.
4. Switch reads behind a feature flag only after complete parity. Load ordered
   display labels in bulk for team list and detail responses. Preserve the
   control plane's blocked_topics string list. Roll back by switching reads
   to JSON while dual writes remain enabled.
5. After a stable observation period, remove the legacy cache, JSON writes
   and column in a separate release. For model changes, populate and validate
   a new version before switching all readers. A different dimension needs a
   separate compatible vector column or table. Recalibrate the threshold.

## 5. Acceptance tests

- Run real PostgreSQL with pgvector for migrations, cosine queries and concurrent
  inserts. Keep SQLite route tests using a fake repository for vector operations.
- Verify two teams sharing a case variant reuse one vector, preserve their
  labels and cannot match each other's private topics. Unlinking one leaves
  the other intact. Repeated backfills produce no duplicates.
- Cover empty policies, all cached in PostgreSQL, mixed new and existing labels,
  50 topics, failure rollback, missing mappings and mismatched model versions.
- Check exact threshold equality, closest match, allowed requests, invalid input,
  provider and database failures, streaming and fallback. Blocked requests must
  consume RPM, record their status and produce zero chat attempts.
