from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from openai import APIStatusError
from openai.types.chat import ChatCompletion

from app.routing.circuit_breaker import CircuitBreaker, retry_after
from app.routing.completion import complete
from app.routing.registry import MODEL_REGISTRY
from app.routing.request_context import RequestContext
from app.routing.routing_policy import resolve_eligible_model
from app.routing.transactions import RequestTransactions
from time import perf_counter


@pytest.fixture
def models(monkeypatch):
    monkeypatch.setattr("app.routing.model_chain.RETRY_INITIAL_SECONDS", 0)
    monkeypatch.setattr("app.routing.model_chain.RETRY_JITTER_SECONDS", 0)
    with patch.dict(MODEL_REGISTRY, clear=True):
        for name in ("first", "second"):
            client = AsyncMock()
            client.async_client.create.return_value = ChatCompletion(
                model=name, id="id", created=1, choices=[], object="chat.completion"
            )
            MODEL_REGISTRY[name] = dict(
                client=client, supports_streaming=True, supports_tool_calling=True,
                quality_score=1, input_price_per_million=1, output_price_per_million=1,
                cached_input_price_per_million=0, cost_per_request=0,
            )
        yield [entry["client"].async_client.create for entry in MODEL_REGISTRY.values()]


def failure(code, delay):
    response = httpx.Response(code, headers={"Retry-After": delay},
                              request=httpx.Request("POST", "https://example.test"))
    return APIStatusError("failed", response=response, body={"message": "failed"})


async def send(breaker, fallback=True, model="first"):
    history = RequestTransactions("id", "team", model, False, perf_counter())
    response = await complete({"messages": [], "model": model, "fallback": fallback},
                              history, breaker=breaker)
    return response, history.attempts


def test_headers():
    assert retry_after("30") == 30
    assert all(retry_after(x) is None for x in (None, "", "zero", "0", "-1"))
    now = datetime.now(timezone.utc)
    assert 58 <= retry_after(format_datetime(now + timedelta(seconds=60))) <= 60
    assert retry_after(format_datetime(now - timedelta(seconds=10))) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [429, 503])
async def test_cooldown_skips_retries_and_returns_final_failure(models, code):
    breaker = AsyncMock(spec=CircuitBreaker)
    breaker.blocked.return_value = {}
    models[0].side_effect = failure(code, "30")
    models[1].side_effect = failure(429, "10")
    response, rows = await send(breaker)
    assert response.status_code == 429 and response.headers["Retry-After"] == "10"
    assert [r.is_fallback for r in rows] == [False, True]
    assert [c.args for c in breaker.open.await_args_list] == [("first", 30), ("second", 10)]
    response, rows = await send(breaker, fallback=False)
    assert response.status_code == code and len(rows) == 1
    assert response.headers["Retry-After"] == "30"


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["speed", "cheapest", "auto", "quality"])
async def test_health_is_temporary(models, policy):
    breaker = AsyncMock(spec=CircuitBreaker)
    context = RequestContext(breaker=breaker)
    breaker.blocked.return_value = {"first": 30}
    assert await resolve_eligible_model(context, {"model": policy}) == "second"
    assert not context.ineligible_models
    breaker.blocked.return_value = {}
    assert await resolve_eligible_model(context, {"model": "first"}) == "first"
    breaker.blocked.return_value = {"first": 30, "second": 10}
    response, rows = await send(breaker, model=policy)
    assert response.status_code == 429 and response.headers["Retry-After"] == "10"
    assert not rows
    breaker.open.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize("checks", [
    [{"first": 30}, {}, {}],
    [{}, {"first": 30}, {}, {}],
])
async def test_blocked_named_primary(models, checks):
    breaker = AsyncMock(spec=CircuitBreaker)
    breaker.blocked.side_effect = checks
    context = RequestContext(breaker=breaker)
    with patch("app.routing.model_chain.RequestContext", return_value=context):
        response, rows = await send(breaker)
    assert not context.ineligible_models
    assert response.status_code == 200
    assert len(rows) == 1 and rows[0].is_fallback
    models[0].assert_not_called()
    breaker.open.assert_not_called()


@pytest.mark.asyncio
async def test_other_instance_blocks_retry_and_fallback(models):
    breaker = AsyncMock(spec=CircuitBreaker)
    breaker.blocked.side_effect = [{}, {}, {"first": 10}, {}, {"second": 20}]
    models[0].side_effect = failure(503, "invalid")
    response, rows = await send(breaker)
    assert response.status_code == 429
    assert len(rows) == 1 and rows[0].status_code == 503
    models[1].assert_not_called()
    breaker.open.assert_not_called()
