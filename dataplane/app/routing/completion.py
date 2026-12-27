from time import perf_counter

from fastapi.responses import JSONResponse, StreamingResponse
from openai import APIConnectionError, APIStatusError

from app.hourly_budget import BudgetExceeded, BudgetUnavailable
from app.pii_redaction import InvalidPayload, redact_request
from app.semantic_cache import lookup
from app.blocked_topics.helper import InvalidTopicInput, TopicCheck, check_blocked_topics
from app.routing.request_helper import retry_after
from app.routing.context_window import TokenLimitError, TokenizerUnavailable
from app.routing.request_context import RequestContext
from app.routing.model_chain import RoutingError, invoke_primary
from app.routing.model_retry import ModelRetryPending
from app.routing.report import report
from app.routing.transactions import RequestTransactions

from app.routing import router_log as log


async def complete(body: dict, transactions: RequestTransactions, *,
                   topics=(), topic_filter=None, vector_session=None,
                   redis_client=None, semantic_cache=None) -> JSONResponse | StreamingResponse:

    started = transactions.started
    request_id = transactions.request_id
    headers = {"X-Request-ID": request_id, "X-Cache-Status": "BYPASS"}

    def error(status, message):
        log.request_error(request_id, started, status, message)
        if status == 429:
            kind = "rate_limit_error"
        elif status < 500:
            kind = "invalid_request_error"
        else:
            kind = "server_error"
        return JSONResponse({"error": {"message": message, "type": kind}}, status, headers)

    if {"extra_headers", "extra_body", "extra_query", "timeout"} & body.keys():
        return error(400, "Provider transport options are not allowed.")
    if not isinstance(body.get("stream", False), bool):
        return error(400, "stream must be a boolean.")

    model_is_string = isinstance(body.get("model"), str)
    messages = body.get("messages")
    messages_are_valid = isinstance(messages, list) and all(
        isinstance(message, dict) for message in messages
    )

    if not model_is_string or not messages_are_valid:
        return error(400, "Provide a model name and a messages array.")

    if body.get("max_tokens") is not None and body.get("max_completion_tokens") is not None:
        return error(400, "Specify only one output token limit.")
    if type(body.get("n", 1)) is not int or body.get("n", 1) < 1:
        return error(400, "n must be a positive integer.")

    original = body
    body = body.copy()

    fallback_enabled = body.pop("fallback", True)
    if not isinstance(fallback_enabled, bool):
        return error(400, "fallback must be a boolean.")

    if body.get("stream"):
        options = body.get("stream_options", {})
        if not isinstance(options, dict):
            return error(400, "Expected a stream_options object.")
        forward_usage = options.get("include_usage", False)
        if not isinstance(forward_usage, bool):
            return error(400, "include_usage must be a boolean.")
        body["stream_options"] = {**options, "include_usage": True}

    try:
        body, pii_detected = await redact_request(body)
    except InvalidPayload:
        return error(400, "Invalid user message content.")
    except Exception:
        return error(503, "Request redaction unavailable.")

    topic_check = TopicCheck()
    if topics:
        try:
            blocked = await check_blocked_topics(
                body["messages"], transactions.team_id, topics, topic_filter,
                vector_session=vector_session, result=topic_check,
            )
        except InvalidTopicInput:
            return error(400, "Provide a nonempty user message within the embedding input limit.")
        except Exception:
            return error(503, "Topic filtering unavailable.")
        if blocked:
            return error(403, "This request is blocked by your team's topic policy.")

    cache_entry, cached_response = await lookup(
        backend=semantic_cache,
        original=original,
        history=transactions,
        pii_detected=pii_detected,
        vector=topic_check.vector,
    )
    headers["X-Cache-Status"] = transactions.cache_status
    if cached_response is not None:
        return JSONResponse(cached_response, headers=headers)

    request_context = RequestContext(
        redis_client=redis_client,
        routing_policy=transactions.routing_policy,
        fallback_enabled=fallback_enabled,
    )
    try:
        model, attempt_started, result = await invoke_primary(
            body, transactions, request_context=request_context
        )
    except BudgetExceeded as exc:
        headers["Retry-After"] = str(exc.retry_after)
        return JSONResponse({"error": {
            "message": f"Insufficient hourly {exc.unit} budget.",
            "type": "rate_limit_error", "code": f"hourly_{exc.unit}_budget_exceeded",
        }}, 429, headers)
    except BudgetUnavailable:
        return error(503, "Hourly budget unavailable.")
    except ModelRetryPending as exc:
        headers["Retry-After"] = str(exc.seconds)
        return error(429, str(exc))
    except RoutingError as exc:
        return error(exc.status, str(exc))
    except TokenLimitError as exc:
        return error(400, str(exc))
    except TokenizerUnavailable as exc:
        return error(503, str(exc))
    except APIStatusError as exc:
        delay = retry_after(exc.response.headers.get("Retry-After"))
        if delay:
            headers["Retry-After"] = str(delay)
        log.provider_error(request_id, started, exc.status_code)
        return JSONResponse({"error": exc.body}, exc.status_code, headers)
    except APIConnectionError:
        return error(502, "Could not connect to the model provider.")
    except TypeError:
        return error(400, "Invalid chat completion parameters.")

    if not body.get("stream"):
        payload = result.model_dump(mode="json", exclude_unset=True)
        response = JSONResponse(payload, headers=headers)
        try:
            await report(transactions, model, result.usage, "completed", attempt_started=attempt_started)
        except BudgetUnavailable:
            return error(503, "Could not settle token usage.")
        if cache_entry is not None:
            await cache_entry.store(model, payload, request_id)
        return response

    async def events():
        chunks = 0
        usage = None
        outcome = "interrupted"
        failure = None
        try:
            async with result:
                async for chunk in result:
                    chunks += 1
                    if chunks == 1:
                        log.first_chunk(request_id, started)
                    if chunk.usage is not None:
                        usage = chunk.usage
                        if not forward_usage and not chunk.choices:
                            continue
                    payload = chunk.model_dump_json(
                        exclude_unset=True, exclude=None if forward_usage else {"usage"}
                    )
                    yield f"data: {payload}\n\n"
            outcome = "completed"
        except Exception as exc:
            failure = exc
            outcome = f"failed ({type(exc).__name__})"
            raise
        finally:
            await report(transactions, model, usage, outcome, attempt_started=attempt_started, error=failure)
            log.stream_finished(request_id, started, outcome, chunks)
        yield "data: [DONE]\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers=headers)
