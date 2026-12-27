from datetime import datetime, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
from math import ceil
from time import perf_counter

from app.routing.registry import MODEL_REGISTRY


def retry_after(value: str | None) -> int | None:
    if not value:
        return None
    value = value.strip()
    try:
        if value.isascii() and value.isdecimal():
            seconds = int(value)
        else:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            seconds = ceil((when - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None
    return seconds if 0 < seconds <= 2**31 - 1 else None


def request_summary(request_id: str, model: str, message_or_usage, started: float) -> dict:
    """Summarize an OpenAI response, LangChain message, or usage object.

    Pass the perf_counter() value recorded before invoking the model.
    Missing usage means unknown cost. Missing cache details assume no cache hits.
    """
    summary = {
        "request_id": request_id,
        "model": model,
        "latency_ms": round((perf_counter() - started) * 1000, 2),
        "total_cost_usd": None,
    }
    usage = _extract_usage(message_or_usage)
    counts = _token_counts(usage)
    total = usage.get("total_tokens")
    if type(total) is int and total >= 0:
        summary["actual_tokens"] = total if counts is None or total >= sum(counts.values()) else None
    elif total is None and counts is not None:
        summary["actual_tokens"] = sum(counts.values())
    if counts is not None:
        summary.update(_calculate_costs(counts, MODEL_REGISTRY[model]))
    return summary


def _extract_usage(data) -> dict:
    """Accept an OpenAI response, a LangChain message, or raw usage."""
    if hasattr(data, "model_dump"):
        data = data.model_dump()
    if not isinstance(data, dict):
        return {}

    metadata = data.get("response_metadata") or {}
    return (
        data.get("usage")
        or data.get("usage_metadata")
        or metadata.get("token_usage")
        or data
    )


def _cached_tokens(usage: dict) -> int:
    details = (
        usage.get("prompt_tokens_details")
        or usage.get("input_token_details")
        or usage.get("input_tokens_details")
        or {}
    )
    return details.get("cached_tokens", details.get("cache_read")) or 0


def _token_counts(usage: dict) -> dict[str, int] | None:
    """Return separate billable counts, or None when usage is incomplete."""
    inputs = usage.get("prompt_tokens", usage.get("input_tokens"))
    outputs = usage.get("completion_tokens", usage.get("output_tokens"))
    cached = _cached_tokens(usage)

    for count in (inputs, outputs, cached):
        if type(count) is not int or count < 0:
            return None
    if cached > inputs:
        return None

    # Prompt totals already include cache reads. Charge each token only once.
    return {"input": inputs - cached, "cached_input": cached, "output": outputs}


def _calculate_costs(counts: dict[str, int], prices: dict) -> dict:
    fee = Decimal(str(prices["cost_per_request"]))
    breakdown = {"request_fee_usd": fee}
    total = fee

    for kind, count in counts.items():
        rate = Decimal(str(prices[f"{kind}_price_per_million"]))
        cost = count * rate / 1_000_000
        breakdown[f"{kind}_tokens"] = count
        breakdown[f"{kind}_cost_usd"] = cost
        total += cost

    breakdown["total_cost_usd"] = total
    return breakdown
