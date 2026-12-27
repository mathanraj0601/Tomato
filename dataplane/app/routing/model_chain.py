from asyncio import CancelledError
from dataclasses import dataclass
from time import perf_counter
from typing import Any
from uuid import UUID

from anyio import CancelScope
from langchain_core.runnables import RunnableLambda
from openai import APIConnectionError, APIStatusError, APITimeoutError

from app.hourly_budget import BudgetUnavailable
from app.routing import router_log as log
from app.routing.context_window import TokenLimitError
from app.routing.model_retry import ModelRetryPending, check_model_retry, save_model_retry
from app.routing.registry import MODEL_REGISTRY
from app.routing.request_context import RequestContext
from app.routing.request_helper import _calculate_costs, request_summary, retry_after
from app.routing.routing_policy import resolve_eligible_model
from app.routing.transactions import RequestTransactions, persist_attempt

MAX_RETRIES = 2
RETRY_INITIAL_SECONDS = 1
RETRY_EXPONENTIAL_BASE = 2
RETRY_JITTER_SECONDS = 1


def is_transient(exc):
    if isinstance(exc, APIConnectionError):
        return True
    if isinstance(exc, APIStatusError):
        return exc.status_code in (408, 429) or exc.status_code >= 500
    return False


def with_model_retries(runnable):
    def should_retry(exc):
        if not is_transient(exc):
            return False
        if isinstance(exc, APIStatusError):
            return retry_after(exc.response.headers.get("Retry-After")) is None
        return True

    return runnable.with_retry(
        retry_if_exception_type=should_retry,
        stop_after_attempt=1 + MAX_RETRIES,
        wait_exponential_jitter=True,
        exponential_jitter_params={
            "initial": RETRY_INITIAL_SECONDS,
            "exp_base": RETRY_EXPONENTIAL_BASE,
            "jitter": RETRY_JITTER_SECONDS,
        },
    )


class RoutingError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class InjectedFailure(RoutingError):
    def __init__(self):
        super().__init__(502, "Simulated provider failure.")


async def invoke_fallback(failure, primary_model, body, transactions, request_context):
    request_id = transactions.request_id
    request_context.begin_fallback(primary_model)
    try:
        model = await resolve_eligible_model(
            request_context=request_context,
            body=body,
            requested_llm_model=body["model"],
        )
    except ModelRetryPending as exc:
        if isinstance(failure, ModelRetryPending):
            raise ModelRetryPending(min(failure.seconds, exc.seconds)) from exc
        raise
    except TokenLimitError:
        raise
    except ValueError as exc:
        log.fallback_unavailable(request_id, primary_model, exc)
        raise failure from exc

    log.fallback_selected(request_id, primary_model, failure, model)
    client = MODEL_REGISTRY[model]["client"]

    # tracing
    attempt = ModelAttempt(
        client=client,
        model=model,
        transactions=transactions,
        request_context=request_context,
    )
    return await attempt.invoke({**body, "model": model})


def _output_token_limit(entry, input_tokens, requested_limit):
    limit = requested_limit
    if limit is None:
        budget_cap = entry.get("budget_output_cap", 1024)
        model_cap = entry.get("max_output_tokens") or 1024
        limit = min(budget_cap, model_cap)

        context_window = entry.get("context_window_tokens")
        if context_window and input_tokens is not None:
            limit = min(limit, context_window - input_tokens)

    if type(limit) is not int or limit <= 0:
        raise TokenLimitError("Invalid output token limit.")
    return limit


def _has_only_text_parts(messages) -> bool:
    for message in messages:
        content = message.get("content")
        if not isinstance(content, list):
            continue
        for part in content:
            if isinstance(part, dict) and part.get("type") != "text":
                return False
    return True


def _failed_attempt_tokens(summary, error):
    if summary:
        return summary.get("actual_tokens")

    # A timeout can leave provider usage unknown even when no response arrived.
    if isinstance(error, (APITimeoutError, TimeoutError)):
        return None
    if getattr(error, "status_code", None) == 408:
        return None
    return 0


@dataclass
class ModelAttempt:
    client: Any
    model: str
    transactions: RequestTransactions
    request_context: RequestContext
    retries: int = 0
    last_failure: float | None = None
    reason: int | str | None = None

    @property
    def request_id(self):
        return self.transactions.request_id

    async def reserve_payload(self, payload):
        entry = MODEL_REGISTRY[self.model]
        input_tokens = self.request_context.input_tokens.get(self.model)
        requested_limit = payload.get("max_completion_tokens") or payload.get("max_tokens")
        output_limit = _output_token_limit(entry, input_tokens, requested_limit)
        output_tokens = output_limit * payload.get("n", 1) # number of alternate response
        total_tokens = (input_tokens or 0) + output_tokens
        if total_tokens > 2**63 - 1:
            raise TokenLimitError("Requested token count is too large.")

        estimated_usage = {
            "input": input_tokens or 0,
            "output": output_tokens,
        }
        try:
            estimated_usd = _calculate_costs(estimated_usage, entry)["total_cost_usd"]
        except (KeyError, ArithmeticError) as exc:
            raise BudgetUnavailable from exc

        text_only = _has_only_text_parts(payload["messages"])
        attempt_id = self.transactions.attempts[-1].attempt_id
        hold = await self.transactions.budget.reserve(
            tokens=total_tokens,
            supported=input_tokens is not None and text_only,
            estimated_usd=estimated_usd,
            owner=UUID(hex=attempt_id),
        )
        if hold.has_budget_limit and not requested_limit:
            return {**payload, "max_completion_tokens": output_limit}
        return payload

    def _check_injected_failure(self):
        target = self.transactions.fail_provider
        if not target:
            return

        provider = MODEL_REGISTRY[self.model].get("provider", self.model)
        if provider != target:
            return

        for name, entry in MODEL_REGISTRY.items():
            if entry.get("provider", name) == target:
                self.request_context.exclude(name)
        raise InjectedFailure()

    async def _record_failure(self, error, started, label):
        details = getattr(error, "body", None)
        summary = None
        if isinstance(details, dict) and details.get("usage"):
            summary = request_summary(self.request_id, self.model, details["usage"], started)

        actual_tokens = _failed_attempt_tokens(summary, error)
        self.transactions.finish_attempt(started, "failed", error=error, summary=summary)
        with CancelScope(shield=True):
            await persist_attempt(self.transactions, actual_tokens)

        self.last_failure = perf_counter()
        self.reason = getattr(error, "status_code", type(error).__name__)
        log.attempt_failed(self.request_id, label, self.reason, started)

    async def invoke(self, payload):
        redis_client = self.request_context.redis_client
        if self.last_failure is not None:
            # Same-model retries bypass candidate selection.
            await check_model_retry(redis_client, self.model)
            self.retries += 1
            log.retry(self, MAX_RETRIES)

        self.transactions.start_attempt(self.model, self.request_context)
        if self.transactions.budget:
            payload = await self.reserve_payload(payload)

        label = log.attempt_started(self, MAX_RETRIES)
        started = perf_counter()
        try:
            self._check_injected_failure()
            result = await self.client.async_client.create(**payload)
        except CancelledError as exc:
            self.transactions.finish_attempt(started, "interrupted", error=exc)
            with CancelScope(shield=True):
                await persist_attempt(self.transactions, None, terminal=True)
            raise
        except Exception as exc:
            try:
                if isinstance(exc, APIStatusError) and is_transient(exc):
                    delay = retry_after(exc.response.headers.get("Retry-After"))
                    if delay is not None:
                        await save_model_retry(redis_client, self.model, delay)
            finally:
                await self._record_failure(exc, started, label)
            raise

        log.attempt_succeeded(self.request_id, label, started, payload.get("stream"))
        return self.model, started, result


async def resolve_primary_model(body, request_id, request_context):
    requested_llm_model = body["model"]
    if requested_llm_model in MODEL_REGISTRY and MODEL_REGISTRY[requested_llm_model]["client"] is None:
        request_context.exclude(requested_llm_model)
        raise RoutingError(503, "Set the model endpoint and API key in .env.")

    try:
        model = await resolve_eligible_model(
            request_context=request_context,
            body=body,
            requested_llm_model=requested_llm_model,
        )
    except TokenLimitError:
        raise
    except ValueError as exc:
        raise RoutingError(503, str(exc)) from exc
    client = MODEL_REGISTRY[model]["client"]
    log.resolved(request_id, requested_llm_model, model, len(body["messages"]), bool(body.get("stream")))
    return model, client


async def invoke_primary(body, transactions, *, request_context: RequestContext):
    try:
        model, client = await resolve_primary_model(body, transactions.request_id, request_context)
    except ModelRetryPending as exc:
        requested = body["model"]
        if not request_context.fallback_enabled or requested not in MODEL_REGISTRY:
            raise
        return await invoke_fallback(exc, requested, body, transactions, request_context)

    attempt = ModelAttempt(
        client=client,
        model=model,
        transactions=transactions,
        request_context=request_context,
    )
    primary = with_model_retries(RunnableLambda(attempt.invoke, name=model))
    try:
        return await primary.ainvoke({**body, "model": model})
    except (ModelRetryPending, InjectedFailure, APIConnectionError, APIStatusError) as exc:
        # Dispatch once so failures from the alternate reach the caller unchanged.
        if not request_context.fallback_enabled:
            raise
        if isinstance(exc, (ModelRetryPending, InjectedFailure)) or is_transient(exc):
            return await invoke_fallback(exc, model, body, transactions, request_context)
        raise
