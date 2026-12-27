# Microsoft Presidio redaction for chat completions

Draft for review. No runtime changes yet.

## 1. Reuse the local project

Use the four explicit recognizers, threshold handling, and AnonymizerEngine
from `D:\PII\pii_redaction.py`. Add presidio-analyzer and presidio-anonymizer
to the dataplane project and update its uv lockfile. Keep recognizers local
and initialize them once per worker. Leave the demo provider, sample logging,
virtual environment, and standalone scripts out of the gateway.

The separate `D:\PII\main.py` demo runs the general AnalyzerEngine.
Its broader detection, including names, needs a separate evaluation and
potential NLP model dependencies. The initial scope is the four tested types.

| Input category | Recognizer | Replacement |
| --- | --- | --- |
| Mobile and telephone numbers | PhoneRecognizer | `<PHONE_NUMBER>` |
| Email addresses | EmailRecognizer | `<EMAIL_ADDRESS>` |
| Indian Aadhaar numbers | InAadhaarRecognizer | `<IN_AADHAAR>` |
| Indian PAN identifiers | InPanRecognizer | `<IN_PAN>` |

Example intended transformation using synthetic data

```text
Before  Email alex@example.com or call +1 415-555-0123 about order ORD-4827.
After   Email <EMAIL_ADDRESS> or call <PHONE_NUMBER> about order ORD-4827.
```

Use typed replacements with no reverse mapping. The provider sees placeholders
and the gateway does not restore original values in generated text or tool calls.
This can affect tasks that require a literal recipient or phone number.

## 2. Establish detection quality before rollout

Reproduce the saved baseline using the source project's 160 synthetic refund
and status cases. Preserve the fixture attribution and license from its README.
The following are recorded results from `thresholds.csv` at cutoff 0.0,
not a fresh test run. Entity counts are before overlap resolution.

| Type | Correct spans | False matches | Missed spans |
| --- | ---: | ---: | ---: |
| Phone | 63 | 4 | 0 |
| Email | 63 | 0 | 0 |
| Aadhaar | 32 | 0 | 31 |
| PAN | 63 | 43 | 0 |

Only 118 of 160 outputs matched exactly. A successful detector run does not
guarantee every identifier is masked. Raising a threshold cannot recover
missing detections. Inspect missed Aadhaar formats and PAN-like business
references. Test additional rules for explicitly labelled mistyped IDs and
negative controls for orders, SKUs and tracking codes. Compare per-entity
cutoffs on held-out cases including Indian mobile numbers with +91, local
formats, punctuation, multiple identifiers and mixed-language messages.
Document remaining misses and false matches before enabling production use.

## 3. Redact the provider payload once

1. Keep authentication, team RPM and initial request history unchanged.
2. In `app/routing/completion.py`, after request validation and before
   `invoke_primary()`, pass a copy of the payload to a new
   `app/pii_redaction.py` helper. Run CPU work off the async event loop.
3. Apply the same policy to all turns, including system, developer, user,
   assistant, tool and legacy function messages. Handle plain content and
   each text part of multipart content. Redact tool results and string
   values in parsed function arguments, preserving JSON types and keys.
   Validate JSON before forwarding and reject malformed structured arguments.
4. Cover free-text tool descriptions and schema descriptions. Preserve model
   names, roles, tool names, call IDs, field names and routing parameters.
   Inventory other provider-bound fields and reject unsupported free-text
   paths rather than forwarding unchecked text. Do not fetch media URLs.
5. Use only the sanitized copy for context-window counting, LangChain input,
   the primary provider, retries, fallback and streaming. Do not repeat
   detection per attempt or per output chunk.

Text-only scope excludes image pixels, audio, files, URLs, generated responses
and identifiers split across independent fields. Flag these boundaries in
the README. Decide separately whether to block non-text inputs on this route.

## 4. Failure handling and observability

- Detector or anonymizer failure returns a generic HTTP 503 with X-Request-ID.
  Invalid supported input structures return 400. Never fall back to raw text.
- Keep the failed request row and zero provider attempts. No provider retries,
  model cooldown, or model cost should arise from a local redaction failure.
- Keep raw prompts, matched values, exception text containing input, and
  replacement maps out of logs, traces, Redis and PostgreSQL. Audit validation
  errors and tracing hooks as well as the provider boundary. Record only
  aggregate counts by type, duration and request ID if diagnostics are needed.
- No database migration, Redis keys or separate endpoint are planned.

## 5. Verify the integration

- Unit tests for each category, thresholds, overlap, duplicates, empty strings,
  unchanged clean text, malformed JSON, and redaction failure.
- Compare the exact payload seen by mocked tokenizers and providers for
  direct selection, policy selection, retries, fallback, streaming, tool
  calls and tool-result submissions. Assert one sanitization pass per request.
- Verify no synthetic identifiers appear in captured logs, errors or history.
  Confirm failed redaction makes zero provider calls. Verify rejected auth
  and RPM requests never run the detector.
- Run the existing gateway suite and benchmark small and large conversations
  under concurrency. Report latency, coverage and regressions before rollout.
  Use synthetic test data only.
