from time import perf_counter

from anyio import CancelScope
from app.routing.transactions import persist_attempt
from app.routing.registry import MODEL_REGISTRY
from app.routing.request_helper import request_summary

from app.routing import router_log as log


async def report(transactions, model, usage, outcome, *, attempt_started, error=None):
    summary = request_summary(transactions.request_id, model, usage, transactions.started)
    status = "failed" if error is not None else outcome
    transactions.finish_attempt(attempt_started, status, summary=summary, error=error)
    with CancelScope(shield=True):
        await persist_attempt(transactions, summary.get("actual_tokens"), terminal=True)
    if outcome == "completed":
        MODEL_REGISTRY[model]["last_latency_ms"] = (perf_counter() - attempt_started) * 1000

    log.request_finished(summary, outcome)
