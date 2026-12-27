import os
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.database import build_engine
from app.models import Attempt, Base, ChatRequest, Team
from app.redis import execute_batch, redis_client
from app.routing.model_metrics import MetricsLoader, cache_key
from app.routing.routing_policy import resolve_model, resolve_eligible_model
from app.routing.request_context import RequestContext

pytestmark = pytest.mark.asyncio


async def seed(session, names):
    now = datetime.now(timezone.utc)
    team = Team(name="Synthetic metrics", api_key_hash=uuid4().hex, rpm=5)
    session.add(team)
    await session.flush()
    for model, minutes, latency, cost, status in [
        (names[0], 5, 100, "0.006", "completed"),
        (names[0], 20, 300, "0.018", "completed"),
        (names[0], 90, 900, "1", "completed"),
        (names[0], 10, 999, "1", "failed"),
        (names[1], 120, 500, "0.001", "completed"),
        (names[2], 1500, 999, "1", "completed"),
        (names[3], 5, 700, None, "completed"),
        (names[4], 5, 800, "0", "completed"),
    ]:
        end = now - timedelta(minutes=minutes)
        start = end - timedelta(milliseconds=latency + 50)
        request = ChatRequest(id=uuid4(), team_id=team.id, requested_model="auto",
                              stream=False, started_at=start, ended_at=end, status=status,
                              request_latency_ms=latency + 50)
        session.add(request)
        await session.flush()
        for number in (1, 2):
            failed = number == 1
            session.add(Attempt(
                id=uuid4(), request_id=request.id, model_name=model,
                attempt_number=number, is_fallback=not failed, started_at=start,
                ended_at=end, status="failed" if failed else status,
                attempt_latency_ms=50 if failed else latency, request_latency_ms=latency + 50,
                total_cost_usd=Decimal(cost) if cost is not None else None,
            ))
    await session.commit()


async def test_model_metrics(monkeypatch):
    live = os.getenv("TEST_METRICS_UPSTASH") == "1"
    if url := os.getenv("TEST_POSTGRES_URL"):
        monkeypatch.setenv("POSTGRES_DATABASE_CONNECTION_STRING", url)
        engine = build_engine()
    else:
        engine = create_async_engine("sqlite+aiosqlite://")
    names = [f"synthetic-{uuid4().hex}" for _ in range(5)]
    data = {}

    def commands(request):
        import json
        results = []
        for command, key, *args in json.loads(request.content):
            if command == "SET":
                assert args[1:] == ["EX", 3600]
                data[key] = args[0]
                results.append({"result": "OK"})
            else:
                assert command == "GET"
                results.append({"result": data.get(key)})
        return httpx.Response(200, json=results)

    client = redis_client() if live else httpx.AsyncClient(
        base_url="https://test", transport=httpx.MockTransport(commands)
    )
    try:
        async with engine.connect() as conn, client:
            if engine.dialect.name == "sqlite":
                await conn.run_sync(Base.metadata.create_all)
                await conn.commit()
            async with conn.begin() as outer:
                async with AsyncSession(conn, join_transaction_mode="create_savepoint") as db:
                    await seed(db, names)
                    loader = MetricsLoader(db, client)
                    metrics = await loader.load(names)
                    recent, daily, stale, unknown, free = [metrics[n] for n in names]
                    assert recent.sample_count == 2 and recent.window_hours == 1
                    assert recent.average_attempt_latency_ms == 200
                    assert recent.average_request_latency_ms == 250
                    assert recent.average_cost_per_request_usd == pytest.approx(0.012)
                    assert recent.cost_per_minute_usd == pytest.approx(0.0004)
                    assert daily.window_hours == 24 and daily.average_attempt_latency_ms == 500
                    assert daily.cost_per_minute_usd == pytest.approx(0.001 / 1440)
                    assert stale is None
                    assert unknown.average_cost_per_request_usd is None
                    assert free.average_cost_per_request_usd == 0
                    if live:
                        ttl, = await execute_batch(client, [["TTL", cache_key(names[0])]])
                        assert 3540 < ttl <= 3600
                        print("Redis TTL", ttl, "Recent", recent, "Daily", daily)
                    with patch.object(db, "execute", side_effect=AssertionError("cache miss")):
                        cached = await MetricsLoader(db, client).load(names[:2])
                        assert cached[names[0]] == recent and cached[names[1]] == daily
                    registry = {n: dict(client=object(), default_latency_ms=1000-i,
                                        input_price_per_million=i, output_price_per_million=i)
                                for i, n in enumerate(names[:2])}
                    with patch.dict("app.routing.routing_policy.MODEL_REGISTRY", registry, clear=True):
                        for policy, expected in [("speed", names[0]), ("cheapest", names[1])]:
                            selected = await resolve_eligible_model(
                                RequestContext(metrics=loader), {"model": policy, "messages": []}
                            )
                            assert selected == expected
                await outer.rollback()
    finally:
        await engine.dispose()


async def test_cache_outage_and_defaults():
    db = AsyncMock(spec=AsyncSession)
    with patch("app.routing.model_metrics.transaction_averages", return_value={}) as query:
        assert await MetricsLoader(db, None).load(["unknown"]) == {"unknown": None}
        query.assert_awaited_once()
    items = {"a": {"client": object(), "default_latency_ms": 50},
             "b": {"client": object(), "default_latency_ms": 10}}
    assert resolve_model("speed", items.items()) == "b"


async def test_malformed_cache_falls_back_to_history():
    db = AsyncMock(spec=AsyncSession)
    with patch("app.routing.model_metrics.execute_batch", return_value=["invalid"]), patch(
        "app.routing.model_metrics.transaction_averages", return_value={}
    ) as query:
        loader = MetricsLoader(db, None)
        assert await loader.load(["unknown"]) == {"unknown": None}
        await loader.load(["unknown"])
        query.assert_awaited_once()


async def test_database_outage_keeps_registry_estimates():
    db = AsyncMock(spec=AsyncSession)
    with patch("app.routing.model_metrics.transaction_averages", side_effect=OSError):
        assert await MetricsLoader(db, None).load(["example"]) == {"example": None}


async def test_quality_skips_metrics():
    loader = AsyncMock()
    registry = {"example": {"client": object(), "quality_score": 1}}
    with patch.dict("app.routing.routing_policy.MODEL_REGISTRY", registry, clear=True):
        assert await resolve_eligible_model(
            RequestContext(metrics=loader), {"model": "quality", "messages": []}
        ) == "example"
    loader.load.assert_not_awaited()
