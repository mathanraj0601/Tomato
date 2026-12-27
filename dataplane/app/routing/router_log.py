import logging
from time import perf_counter

logger = logging.getLogger("uvicorn.error.router")


def log_request(request_id, level, message, *args):
    """Keep the request ID last and separate consecutive events."""
    logger.log(level, message + " | request_id=%s\n", *args, request_id)


def _elapsed_ms(started):
    return (perf_counter() - started) * 1000


def model_initialized(name, enabled):
    if enabled:
        logger.info("Model %s initialized with Azure AI Foundry\n", name)
    else:
        logger.warning("Model %s disabled: missing endpoint or API key\n", name)


def resolved(request_id, requested_llm_model, model, message_count, stream):
    log_request(request_id, logging.INFO,
                "Resolver | requested=%r primary_model=%s messages=%d stream=%s",
                requested_llm_model, model, message_count, stream)


def fallback_selected(request_id, primary, failure, model):
    log_request(request_id, logging.WARNING, "Resolver | primary=%s failed=%s fallback=%s",
                primary, type(failure).__name__, model)


def fallback_unavailable(request_id, primary, reason):
    log_request(request_id, logging.WARNING, "Resolver | No fallback for %s: %s", primary, reason)


def retry(attempt, max_retries):
    log_request(attempt.request_id, logging.WARNING,
                "Retry | model=%s retry=%d/%d delay_s=%.2f reason=%s",
                attempt.model, attempt.retries, max_retries,
                perf_counter() - attempt.last_failure, attempt.reason)


def attempt_started(attempt, max_retries):
    role = "Fallback" if attempt.request_context.is_fallback else "Primary"
    limit = 1 if attempt.request_context.is_fallback else 1 + max_retries
    label = f"{role} | model={attempt.model} | Attempt {attempt.retries + 1}/{limit}"
    log_request(attempt.request_id, logging.INFO, "%s started", label)
    return label


def attempt_failed(request_id, label, reason, started):
    log_request(request_id, logging.WARNING, "%s failed | reason=%s elapsed_ms=%.1f",
                label, reason, _elapsed_ms(started))


def attempt_succeeded(request_id, label, started, stream):
    outcome = "opened stream" if stream else "succeeded"
    log_request(request_id, logging.INFO, "%s %s | elapsed_ms=%.1f",
                label, outcome, _elapsed_ms(started))


def request_error(request_id, started, status, message):
    log_request(request_id, logging.WARNING, "status=%d %s | elapsed_ms=%.1f",
                status, message, _elapsed_ms(started))


def provider_error(request_id, started, status):
    log_request(request_id, logging.WARNING, "Provider failed status=%d | elapsed_ms=%.1f",
                status, _elapsed_ms(started))


def first_chunk(request_id, started):
    log_request(request_id, logging.INFO, "First stream chunk received | elapsed_ms=%.1f",
                _elapsed_ms(started))


def stream_finished(request_id, started, outcome, chunks):
    level = logging.INFO if outcome == "completed" else logging.WARNING
    log_request(request_id, level, "Stream %s chunks=%d | elapsed_ms=%.1f",
                outcome, chunks, _elapsed_ms(started))


def request_finished(summary, outcome):
    level = logging.INFO if summary["total_cost_usd"] is not None else logging.WARNING
    details = " ".join(f"{key}={value}" for key, value in summary.items() if key != "request_id")
    log_request(summary["request_id"], level, "Request %s | %s", outcome, details)
