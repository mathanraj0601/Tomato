# Fixed-window team RPM

POST /v1/chat/completions uses the UTC epoch minute at request arrival.
Keep gateway clocks synchronized. Bursts across the boundary are allowed.

1. Hash the bearer key once and query PostgreSQL for team ID, RPM and
   monthly budget on each request. Reject unknown credentials with 401.
2. Pass the team context to the limiter. Changes to RPM apply on the next
   request without resetting the current count. Redis stores only counters.
3. Send INCR and EXPIRE 120 NX for `tomato:team:<uuid>:rpm:<minute>`
   in one Upstash REST /multi-exec transaction. Redis starts at 1.
   The first expiry is retained. A new minute uses a new key immediately.
4. Route the completion for count <= RPM. Higher counts return 429 with Retry-After.
   Rejected requests count too. Database or Redis outages return 503.
   Provider retries consume no additional RPM. Budget enforcement is deferred.

The counter transaction is atomic across instances sharing Redis. Authentication
and counting are separate operations. Do not retry ambiguous increments.
Redis eviction or data loss may reset limits. Keep credentials and key digests
out of logs. All temporary keys expire after 120 seconds.
