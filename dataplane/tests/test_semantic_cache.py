import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.redis import RedisUnavailable
from app.semantic_cache import SemanticCache, closest, context_key, eligible, reusable


def request(prompt="How can I get a refund?", history="Laptop"):
    return {"model": "auto", "temperature": 0.7, "stream": False, "messages": [
        {"role": "system", "content": "Refund assistant"},
        {"role": "user", "content": history},
        {"role": "assistant", "content": "How can I help?"},
        {"role": "user", "content": prompt},
    ]}


def answer(text):
    return {"object": "chat.completion", "choices": [
        {"finish_reason": "stop", "message": {"role": "assistant", "content": text}}
    ]}


def test_context_isolation():
    def key(body, team="team", model="model", version="v1"):
        return context_key(body, team, model, version)

    original = key(request())
    assert original == key(request("How do refunds work?"))
    assert original == key(dict(reversed(list(request().items()))))
    assert original != key(request(history="Phone"))
    assert original != key(request(), team="other")
    assert original != key(request(), model="other")
    assert original != key(request(), version="other")
    assert original != key({**request(), "temperature": 0.3})
    assert original != key({**request(), "fallback": False})


@pytest.mark.parametrize("params", [
    {"tools": []}, {"stream": True}, {"n": 2}, {"web_search_options": {}},
    {"messages": [{"role": "assistant", "content": "hi"}]},
    {"messages": [{"role": "user", "content": []}]},
    {"messages": [{"role": "tool", "content": "hi"}, {"role": "user", "content": "hi"}]},
])
def test_bypass(params):
    assert eligible(request())
    assert not eligible({**request(), **params})


def test_best_match_and_expiry(monkeypatch):
    monkeypatch.setattr("app.semantic_cache.time.time", lambda: 1000)
    def row(name, vector, created=990):
        return json.dumps(dict(created=created, vector=vector, response=answer(name)))

    entries = ["bad", row("old", [1, 0], 900), row("wrong dimension", [1]),
               row("near", [4, 3]), row("best", [5, 0])]
    assert closest(entries, [1, 0], 0.8, 60) == answer("best")
    assert closest(entries[:-1], [1, 0], 0.8, 60) == answer("near")
    assert closest(entries[:-1], [1, 0], 0.81, 60) is None
    result = answer("partial")
    result["choices"][0]["finish_reason"] = "length"
    assert not reusable(result)


@pytest.mark.asyncio
async def test_optional_cache_errors(monkeypatch):
    embedder = SimpleNamespace(version="v", embed=AsyncMock(side_effect=TimeoutError()))
    cache = SemanticCache(object(), embedder, request(), "team", 0.97, 60)
    assert await cache.get("model") is None
    cache.vector = [1, 0]
    redis = AsyncMock(side_effect=[RedisUnavailable(), [[]], RedisUnavailable()])
    monkeypatch.setattr("app.semantic_cache.execute_batch", redis)
    assert await cache.get("model") is None
    assert await cache.get("model") is None
    await cache.store(answer("hi"), "model")
    assert redis.await_count == 3
