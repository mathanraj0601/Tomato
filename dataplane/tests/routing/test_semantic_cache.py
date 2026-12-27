import asyncio
import json
import os
from time import perf_counter
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import pytest
from langchain_core.outputs import Generation
from openai import APIStatusError
from openai.types.chat import ChatCompletion

from app.routing.completion import complete
from app.routing.registry import MODEL_REGISTRY
from app.routing.transactions import RequestTransactions
from app.semantic_cache import bypass_reason, context_hash


def body(prompt="Explain Python", model="auto", **options):
    return dict(model=model, messages=[dict(role="user", content=prompt)], **options)


@pytest.fixture
def backend(monkeypatch):
    cache = AsyncMock()
    cache.alookup.return_value = None
    with patch.dict(MODEL_REGISTRY, clear=True):
        for name in ("alpha", "beta"):
            provider = AsyncMock()
            provider.async_client.create.return_value = ChatCompletion(
                id="id", model=name, created=1, choices=[], object="chat.completion"
            )
            monkeypatch.setitem(MODEL_REGISTRY, name, dict(
                client=provider, quality_score=1, cost_per_request=0,
                input_price_per_million=1, output_price_per_million=1,
                cached_input_price_per_million=0,
            ))
        yield cache


async def send(cache, request, **kwargs):
    history = RequestTransactions("id", "team", request["model"], False, perf_counter())
    response = await complete(request, history, semantic_cache=cache, **kwargs)
    assert history.cache_status == response.headers["X-Cache-Status"]
    return response, history


def test_context_isolation():
    key = context_hash("a", body())
    assert key == context_hash("a", body("What is Python?", "beta"))
    assert key != context_hash("b", body())
    assert key != context_hash("a", body(fallback=True))
    assert key != context_hash("a", body(temperature=0))
    conversation = body()
    conversation["messages"].insert(0, dict(role="system", content="Be brief"))
    assert key != context_hash("a", conversation)


@pytest.mark.asyncio
@pytest.mark.parametrize("model,expected", [
    ("auto", "HIT"), ("unknown", "HIT"), ("alpha", "HIT"), ("beta", "MISS"),
])
async def test_closest_result(backend, model, expected):
    first, miss = await send(backend, body(model="alpha"))
    assert miss.cache_status == "MISS"
    stored = backend.aupdate.await_args.kwargs
    backend.alookup.return_value = stored["return_val"]
    response, history = await send(backend, body("What is Python?", model))
    assert backend.alookup.await_args.kwargs["llm_string"] == stored["llm_string"]
    assert history.cache_status == expected
    if history.cached:
        assert response.body == first.body
        assert not history.attempts
    else:
        assert history.attempts[0].model_name == "beta"


@pytest.mark.asyncio
@pytest.mark.parametrize("request_body", [
    body("Contact alice@example.org"), body("Show my balance"), body(user="abc"),
    body(metadata={"user_id": "42"}), body(tools=[]), body(functions=[]),
])
async def test_private_or_tool_requests(backend, request_body):
    _, history = await send(backend, request_body)
    assert history.cache_status == "BYPASS"
    backend.alookup.assert_not_called()
    backend.aupdate.assert_not_called()


def test_stream_chaos_and_history():
    history = RequestTransactions("id", "team", "auto", False, perf_counter())
    assert bypass_reason(body(stream=True), history, False) == "stream"
    assert bypass_reason(body(), history, True) == "pii"
    conversation = body()
    conversation["messages"].insert(0, dict(role="tool", content="data"))
    assert bypass_reason(conversation, history, False)
    history.fail_provider = "alpha"
    assert bypass_reason(body(), history, False) == "chaos"


@pytest.mark.asyncio
async def test_blocked_before_lookup(backend):
    with patch("app.routing.completion.check_blocked_topics", return_value=True):
        response, _ = await send(backend, body(), topics=["Python"])
    assert response.status_code == 403
    backend.alookup.assert_not_called()


@pytest.mark.asyncio
async def test_cache_errors(backend):
    backend.alookup.side_effect = TimeoutError
    response, history = await send(backend, body())
    assert response.status_code == 200 and history.cache_status == "BYPASS"
    backend.aupdate.assert_not_called()
    backend.alookup.side_effect = None
    backend.alookup.return_value = [Generation(text="invalid")]
    backend.aupdate.side_effect = TimeoutError
    response, history = await send(backend, body())
    assert response.status_code == 200 and history.cache_status == "MISS"


@pytest.mark.asyncio
async def test_failed_provider_and_fallback(backend):
    response = httpx.Response(429, request=httpx.Request("POST", "https://example.test"),
                              headers={"Retry-After": "30"})
    provider = MODEL_REGISTRY["alpha"]["client"].async_client.create
    provider.side_effect = APIStatusError("busy", response=response, body={})
    failed, _ = await send(backend, body(model="alpha", fallback=False))
    assert failed.status_code == 429
    backend.aupdate.assert_not_called()
    success, history = await send(backend, body(model="alpha"))
    assert success.status_code == 200 and len(history.attempts) == 2
    value = backend.aupdate.await_args.kwargs["return_val"][0]
    assert json.loads(value.text)["model"] == "beta"


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv("TEST_REDIS_SEARCH_URL"), reason="Requires Redis Search")
async def test_live_vector_distance_and_expiry():
    from langchain_core.embeddings import Embeddings
    from langchain_redis import RedisSemanticCache

    class Vectors(Embeddings):
        def embed_query(self, text):
            return {"near": [0.99, 0.1], "far": [0., 1.]}.get(text, [1., 0.])

        def embed_documents(self, texts):
            return [self.embed_query(text) for text in texts]

    cache = RedisSemanticCache(
        embeddings=Vectors(), name="test_" + uuid4().hex, ttl=2,
        distance_threshold=0.1, redis_url=os.environ["TEST_REDIS_SEARCH_URL"],
    )
    try:
        await cache.aupdate("original", "a", [Generation(text="ok")])
        assert (await cache.alookup("near", "a"))[0].text == "ok"
        assert not await cache.alookup("near", "b")
        assert not await cache.alookup("far", "a")
        await asyncio.sleep(2.2)
        assert not await cache.alookup("near", "a")
    finally:
        await cache.cache.adisconnect()
        cache.redis.ft(cache.name()).dropindex(delete_documents=True)
        cache.redis.close()


@pytest.mark.asyncio
async def test_hit_skips_provider_checks(backend, monkeypatch):
    from app.routing import routing_policy

    await send(backend, body(model="alpha"))
    backend.alookup.return_value = backend.aupdate.await_args.kwargs["return_val"]
    monkeypatch.setattr(routing_policy, "get_blocked_models", AsyncMock(return_value={"alpha": 30}))
    monkeypatch.setattr(routing_policy, "validate_context_window", AsyncMock())
    MODEL_REGISTRY["alpha"]["client"] = None

    response, history = await send(backend, body())
    assert response.status_code == 200
    assert history.cached and not history.attempts
    routing_policy.get_blocked_models.assert_not_called()
    routing_policy.validate_context_window.assert_not_called()


@pytest.mark.asyncio
async def test_detected_but_unmasked_pii_bypasses_cache(backend):
    from types import SimpleNamespace

    match = SimpleNamespace(entity_type="EMAIL_ADDRESS", score=-1)
    with patch("app.pii_redaction.detect_pii", return_value=[match]):
        response, history = await send(backend, body())
    assert response.status_code == 200
    assert history.cache_status == "BYPASS"
    backend.alookup.assert_not_called()
    backend.aupdate.assert_not_called()
