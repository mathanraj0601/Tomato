from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from openai import APIStatusError
from openai.types.chat import ChatCompletion

from app.routing.request_helper import retry_after
from app.routing.completion import complete
from app.routing.registry import MODEL_REGISTRY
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


async def send(fallback=True, model="first", redis_client=None):
    history = RequestTransactions("id", "team", model, False, perf_counter())
    response = await complete({"messages": [], "model": model, "fallback": fallback},
                              history, redis_client=redis_client)
    return response, history.attempts


def test_headers():
    assert retry_after("30") == 30
    assert all(retry_after(x) is None for x in (None, "", "zero", "0", "-1"))
    now = datetime.now(timezone.utc)
    assert 58 <= retry_after(format_datetime(now + timedelta(seconds=60))) <= 60
    assert retry_after(format_datetime(now - timedelta(seconds=10))) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("code", [429, 503])
async def test_retry_after_skips_retries_and_returns_final_failure(models, code):
    models[0].side_effect = failure(code, "30")
    models[1].side_effect = failure(429, "10")
    response, rows = await send()
    assert response.status_code == 429 and response.headers["Retry-After"] == "10"
    assert [r.is_fallback for r in rows] == [False, True]
    response, rows = await send(fallback=False)
    assert response.status_code == code and len(rows) == 1
    assert response.headers["Retry-After"] == "30"
    assert models[0].await_count == 2


@pytest.mark.asyncio
async def test_shared_retry_delay_and_expiry(models):
    redis = object()
    models[0].side_effect = failure(429, "30")
    key = "tomato:model:first:retry-after"
    replies = [
        [-2], ["OK", 0], [-2],  # Primary fails, alternate succeeds.
        [24500], [-2],          # Next request skips primary.
        [1200],                 # Fallback disabled.
        [-2],                   # Key expired.
    ]
    with patch("app.routing.model_retry.execute_batch", side_effect=replies) as batch:
        response, rows = await send(redis_client=redis)
        assert response.status_code == 200
        assert [row.model_name for row in rows] == ["first", "second"]
        assert batch.await_args_list[1].args == (redis, [
            ["SET", key, "1", "EX", 30, "NX"],
            ["EXPIRE", key, 30, "GT"],
        ])
        response, rows = await send(redis_client=redis)
        assert response.status_code == 200
        assert len(rows) == 1 and rows[0].is_fallback
        assert batch.await_args_list[3].args == (redis, [["PTTL", key]])
        models[0].assert_awaited_once()

        response, rows = await send(redis_client=redis, fallback=False)
        assert response.status_code == 429 and response.headers["Retry-After"] == "2"
        assert not rows

        models[0].side_effect = None
        response, rows = await send(redis_client=redis)
        assert response.status_code == 200
        assert rows[0].model_name == "first"
        assert models[0].await_count == 2


@pytest.mark.asyncio
async def test_key_appears_before_retry(models):
    models[0].side_effect = failure(503, "invalid")
    with patch("app.routing.model_retry.execute_batch", side_effect=[[-2], [9000], [-2]]):
        response, rows = await send(redis_client=object())
    assert response.status_code == 200
    assert [row.model_name for row in rows] == ["first", "second"]
    models[0].assert_awaited_once()


@pytest.mark.asyncio
async def test_redis_timeout_preserves_provider_failure(models):
    models[0].side_effect = failure(503, "30")
    with patch("app.routing.model_retry.execute_batch", side_effect=TimeoutError):
        response, rows = await send(redis_client=object(), fallback=False)
    assert response.status_code == 503
    assert len(rows) == 1 and rows[0].status == "failed"
    models[0].assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", ["auto", "quality", "speed", "cheapest"])
async def test_batch_excludes_waiting_models_before_tokenization(models, policy):
    redis = object()
    with (
        patch("app.routing.model_retry.execute_batch", return_value=[9000, -2]) as batch,
        patch("app.routing.routing_policy.validate_context_window", return_value=5) as validate,
    ):
        response, rows = await send(model=policy, redis_client=redis)
    batch.assert_awaited_once_with(redis, [
        ["PTTL", "tomato:model:first:retry-after"],
        ["PTTL", "tomato:model:second:retry-after"],
    ])
    assert response.status_code == 200
    assert len(rows) == 1 and not rows[0].is_fallback
    validate.assert_awaited_once()
    assert validate.await_args.args[0] == "second"
    models[0].assert_not_awaited()
    models[1].assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("model, replies", [
    ("auto", [[8100, 2200]]),
    ("first", [[2200], [8100]]),
])
async def test_all_waiting_returns_shortest_delay(models, model, replies):
    with (
        patch("app.routing.model_retry.execute_batch", side_effect=replies),
        patch("app.routing.routing_policy.validate_context_window") as validate,
        patch("app.routing.model_chain.ModelAttempt.invoke") as invoke,
    ):
        response, rows = await send(model=model, redis_client=object())
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "3"
    assert not rows
    validate.assert_not_awaited()
    invoke.assert_not_called()


@pytest.mark.asyncio
async def test_fallback_rechecks_compatible_models(models):
    models[0].side_effect = failure(503, "10")
    replies = [[-2, -2], ["OK", 0], [3500]]
    with patch("app.routing.model_retry.execute_batch", side_effect=replies) as batch:
        response, rows = await send(model="quality", redis_client=object())
    assert batch.await_args.args[1] == [["PTTL", "tomato:model:second:retry-after"]]
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "4"
    assert len(rows) == 1
    models[1].assert_not_awaited()
