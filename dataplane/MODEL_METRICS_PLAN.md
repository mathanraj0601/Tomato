# Model metrics implementation plan

1. Join completed attempts to completed requests by request ID. Attribute each
   success to the actual serving model, including successful fallbacks. Measure
   provider latency from attempts and end-to-end latency from requests.
2. Batch all missing models in one parameterized aggregation. Prefer the last
   hour per model. Expand to 24 hours only when the hour is empty. Ignore
   unknown costs, preserve zero costs and divide known spend by window minutes.
3. Read model metrics together from Redis. Cache measured aggregates for one
   hour. Fall back to PostgreSQL on cache errors and registry estimates
   when history is empty or unavailable. Keep RPM enforcement independent.
4. Use average attempt latency for speed and average known cost for cheapest.
   Apply the same policy to auto and fallback. Keep quality ranking unchanged.
5. Insert synthetic successes, failures, retries and old records in isolated
   PostgreSQL. Verify the averages, Redis expiry and cache hits, policy choices,
   and behavior without history. Run the gateway suite.
