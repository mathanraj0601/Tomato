import hashlib
import os
from unittest.mock import AsyncMock
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.auth import resolve_team
from app.database import build_engine
from app.main import app
from app.models import Attempt, Base, ChatRequest, Team
from app.routing.request_context import RequestContext
from app.schemas import TeamContext

chat_body = {"model": "test", "messages": [{"role": "user", "content": "Hello"}]}
pytestmark = pytest.mark.asyncio
payload = {"name": " Engineering ", "rpm": 100, "hourly_budget_inr": 100, "hourly_token_limit": 100000}


@pytest_asyncio.fixture
async def client(monkeypatch, cache, tmp_path):
    from types import SimpleNamespace

    policy = SimpleNamespace(version="v1", threshold=0.8, embed=AsyncMock(return_value=[[1., 0.]]))
    monkeypatch.setattr(app.state, "topic_filter", policy, raising=False)
    if url := os.getenv("TEST_POSTGRES_URL"):
        monkeypatch.setenv("POSTGRES_DATABASE_CONNECTION_STRING", url)
        engine = build_engine()
    else:
        engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path.as_posix()}/teams.db")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    from openai.types.chat import ChatCompletion
    from app.routing.registry import MODEL_REGISTRY

    monkeypatch.setenv("TOMATO_ADMIN_USERNAME", "admin")
    monkeypatch.setenv("TOMATO_ADMIN_PASSWORD", "test")
    provider = AsyncMock()
    provider.get_num_tokens_from_messages = lambda messages, **kwargs: 10
    provider.get_num_tokens = lambda text: 5
    provider.async_client.create.return_value = ChatCompletion(
        id="test", object="chat.completion", created=1, model="test", choices=[]
    )
    monkeypatch.setitem(MODEL_REGISTRY, "test", {
        "max_input_tokens": 10000, "client": provider, "supports_streaming": True, "supports_tool_calling": True,
        "input_price_per_million": 1, "output_price_per_million": 1,
        "cached_input_price_per_million": 0, "cost_per_request": 0,
    })
    app.state.engine = engine
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            http.headers["Authorization"] = "Basic YWRtaW46dGVzdA=="
            yield http
    finally:
        await engine.dispose()


async def test_chat_accepts_team_key(client):
    created = await client.post("/v1/teams", json=payload)
    key = created.json()["api_key"]
    response = await client.post(
        "/v1/chat/completions", json=chat_body, headers={"Authorization": f"Bearer {key}"}
    )
    assert response.status_code == 200
    assert response.json()["model"] == "test"
    assert response.headers["X-Request-ID"]


async def test_repeated_requests_each_reach_provider(client):
    from app.routing.registry import MODEL_REGISTRY

    team = (await client.post("/v1/teams", json=payload)).json()
    headers = {"Authorization": "Bearer " + team["api_key"]}
    provider = MODEL_REGISTRY["test"]["client"].async_client.create

    for _ in range(2):
        response = await client.post("/v1/chat/completions", json=chat_body, headers=headers)
        assert response.status_code == 200

    assert provider.await_count == 2
    app.state.topic_filter.embed.assert_not_awaited()


@pytest.mark.parametrize("auth", [None, "Basic abc", "Bearer", "Bearer unknown"])
async def test_chat_rejects_invalid_key(client, auth):
    headers = {"Authorization": auth} if auth else {}
    response = await client.post("/v1/chat/completions", json=chat_body, headers=headers)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json() == {"detail": "Missing or invalid API key"}


async def test_issue_and_lookup(client, caplog):
    issued = []
    for rpm in (50, 100):
        response = await client.post("/v1/teams", json={**payload, "rpm": rpm})
        assert response.status_code == 201
        assert response.headers["cache-control"] == "no-store"
        data = response.json()
        assert set(data) == {"name", "id", "rpm", "hourly_budget_inr", "routing_policy", "api_key", "blocked_topics", "hourly_token_limit"}
        assert data["name"] == "Engineering"
        assert float(data["hourly_budget_inr"]) == 100
        assert data["api_key"].startswith("sk-tomato-")
        issued.append((data, rpm))

    async with AsyncSession(app.state.engine) as session:
        for data, rpm in issued:
            key = data["api_key"]
            team_id = UUID(data["id"])
            digest = await session.scalar(select(Team.api_key_hash).where(Team.id == team_id))
            assert digest == hashlib.sha256(key.encode()).hexdigest()
            assert key not in caplog.text and digest not in caplog.text
            assert await resolve_team(session, key) == TeamContext(
                team_id=team_id, rpm=rpm, routing_policy=data["routing_policy"]
            )
        assert await resolve_team(session, "") is None
        assert await resolve_team(session, "unknown") is None


@pytest.mark.parametrize("invalid", [
    {"name": "  "}, {"rpm": 0}, {"rpm": -1}, {"rpm": True},
    {"hourly_budget_inr": -1}, {"hourly_budget_inr": 1.555}, {"routing_policy": "auto"}, {"hourly_budget_inr": 10**10},
])
async def test_invalid_input(client, invalid):
    response = await client.post("/v1/teams", json={**payload, **invalid})
    assert response.status_code == 422


async def test_unavailable(client, monkeypatch):
    async def offline(*args, **kwargs):
        raise OSError("private connection details")

    monkeypatch.setattr(AsyncSession, "commit", offline)
    response = await client.post("/v1/teams", json=payload)
    assert response.status_code == 503
    assert response.json() == {"detail": "Team creation unavailable"}
    monkeypatch.setattr(AsyncSession, "execute", offline)
    response = await client.post(
        "/v1/chat/completions", json=chat_body, headers={"Authorization": "Bearer test"}
    )
    assert response.status_code == 503
    assert response.json() == {"detail": "Authentication unavailable"}
    async with AsyncSession(app.state.engine) as session:
        with pytest.raises(OSError):
            await resolve_team(session, "unknown")


async def test_database_constraints(client):
    from sqlalchemy.exc import IntegrityError
    from app.auth import generate_api_key, hash_api_key

    values = {**payload, "api_key_hash": hash_api_key(generate_api_key())}
    async with AsyncSession(app.state.engine) as session:
        session.add(Team(**values))
        await session.commit()
        for change in ({}, {"rpm": 0}, {"hourly_budget_inr": -1}, {"name": " "}):
            row = values.copy()
            if change:
                row["api_key_hash"] = hash_api_key(generate_api_key())
            session.add(Team(**{**row, **change}))
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()


async def test_rpm(client, cache, monkeypatch):
    import asyncio
    from app.routes import chat

    monkeypatch.setattr(chat, "current_minute", lambda: 123)
    created = await client.post("/v1/teams", json={**payload, "rpm": 2})
    team = created.json()
    headers = {"Authorization": "Bearer " + team["api_key"]}

    async def send():
        return await client.post("/v1/chat/completions", json=chat_body, headers=headers)

    assert (await send()).status_code == 200
    responses = await asyncio.gather(*(send() for _ in range(5)))
    assert sorted(r.status_code for r in responses) == [200, 429, 429, 429, 429]
    assert all("retry-after" in r.headers for r in responses if r.status_code == 429)
    assert cache[f"tomato:team:{team['id']}:rpm:123"] == 6
    assert team["api_key"] not in str(cache)
    async with AsyncSession(app.state.engine) as session:
        row = await session.get(Team, UUID(team["id"]))
        row.rpm = 7
        await session.commit()
    assert (await send()).status_code == 200
    assert (await send()).status_code == 429
    monkeypatch.setattr(chat, "current_minute", lambda: 124)
    assert (await send()).status_code == 200


async def test_redis_unavailable(client, monkeypatch):
    key = (await client.post("/v1/teams", json=payload)).json()["api_key"]
    monkeypatch.setattr(app.state, "redis", None)
    response = await client.post("/v1/chat/completions", json=chat_body, headers={"Authorization": f"Bearer {key}"})
    assert response.status_code == 503

async def test_chat_team_identity_and_tools(client):
    from app.routing.registry import MODEL_REGISTRY

    team = (await client.post("/v1/teams", json=payload)).json()
    headers = {"Authorization": "Bearer " + team["api_key"], "X-Team-ID": "spoofed"}
    body = {**chat_body, "tools": [{"type": "function", "function": {"name": "multiply"}}]}
    response = await client.post("/v1/chat/completions", headers=headers, json=body)
    assert response.status_code == 200
    async with AsyncSession(app.state.engine) as db:
        request = await db.get(ChatRequest, UUID(response.headers["X-Request-ID"]))
        assert request.status == "completed" and request.team_id == UUID(team["id"])
        attempt = (await db.scalars(select(Attempt).where(Attempt.request_id == request.id))).one()
        assert attempt.status == "completed" and attempt.attempt_number == 1
    provider = MODEL_REGISTRY["test"]["client"].async_client.create
    provider.assert_awaited_once_with(**body, max_completion_tokens=1024)
    invalid = await client.post("/v1/chat/completions", headers=headers,
                                json={**body, "extra_headers": {"Authorization": "override"}})
    assert invalid.status_code == 400
    assert provider.await_count == 1

    async with AsyncSession(app.state.engine) as db:
        request = await db.get(ChatRequest, UUID(invalid.headers["X-Request-ID"]))
        assert request.status == "failed" and request.status_code == 400
        assert await db.scalar(select(Attempt).where(Attempt.request_id == request.id)) is None


async def test_attempt_history(client, monkeypatch):
    import httpx
    from openai import APIConnectionError
    from app.routing.registry import MODEL_REGISTRY

    team = (await client.post("/v1/teams", json=payload)).json()
    headers = {"Authorization": "Bearer " + team["api_key"]}
    provider = MODEL_REGISTRY["test"]["client"].async_client.create
    monkeypatch.setattr("app.routing.model_chain.MAX_RETRIES", 1)
    monkeypatch.setattr("app.routing.model_chain.RETRY_INITIAL_SECONDS", 0)
    monkeypatch.setattr("app.routing.model_chain.RETRY_JITTER_SECONDS", 0)

    async def fail(**kwargs):
        async with AsyncSession(app.state.engine) as db:
            request = (await db.scalars(select(ChatRequest).where(
                ChatRequest.team_id == UUID(team["id"])))).one()
            assert request.status == "started" and request.ended_at is None
            prior = (await db.scalars(select(Attempt).where(Attempt.request_id == request.id))).all()
            assert len(prior) == provider.await_count - 1
            assert all(row.status == "failed" for row in prior)
        raise APIConnectionError(request=httpx.Request("POST", "https://example.test"))

    provider.side_effect = fail
    response = await client.post("/v1/chat/completions", headers=headers,
                                 json={**chat_body, "fallback": False})
    assert response.status_code == 502
    async with AsyncSession(app.state.engine) as db:
        request = await db.get(ChatRequest, UUID(response.headers["X-Request-ID"]))
        assert request.status == "failed" and request.status_code == 502
        attempts = (await db.scalars(select(Attempt).where(
            Attempt.request_id == request.id).order_by(Attempt.attempt_number))).all()
        assert [a.attempt_number for a in attempts] == [1, 2]
        assert all(a.status == "failed" and a.error_type == "APIConnectionError" for a in attempts)


async def test_history_rollback(client):
    import time
    from uuid import uuid4
    from sqlalchemy.exc import IntegrityError
    from app.routing.transactions import RequestTransactions, start_request, finish_request

    team = (await client.post("/v1/teams", json=payload)).json()
    history = RequestTransactions(uuid4().hex, team["id"], "test", False, time.perf_counter())
    async with AsyncSession(app.state.engine) as db:
        await start_request(db, history)
        history.start_attempt("test", RequestContext())
        history.attempts.append(history.attempts[0])
        with pytest.raises(IntegrityError):
            await finish_request(db, history, "failed")
        request = await db.get(ChatRequest, UUID(history.request_id))
        assert request.status == "started"
        assert await db.scalar(select(Attempt).where(Attempt.request_id == request.id)) is None


async def test_admin_lifecycle(client, monkeypatch):
    from app.routing.registry import MODEL_REGISTRY

    for name in list(MODEL_REGISTRY):
        if name != "test":
            monkeypatch.delitem(MODEL_REGISTRY, name)
    monkeypatch.setitem(MODEL_REGISTRY["test"], "rpm", 25)
    initial = (await client.get("/v1/models")).json()
    data = {**payload, "name": "QA", "rpm": 30, "hourly_budget_inr": 1, "blocked_topics": [" Politics "]}
    created = (await client.post("/v1/teams", json=data)).json()
    assert float(created["hourly_budget_inr"]) == 1
    assert created["blocked_topics"] == ["Politics"]
    models = (await client.get("/v1/models")).json()
    assert models["assigned_rpm"] == initial["assigned_rpm"] + 30
    assert models["available_rpm"] == 0
    listing = await client.get("/v1/teams")
    assert created["api_key"] not in listing.text and "api_key_hash" not in listing.text
    path = f"/v1/teams/{created['id']}/revoke"
    assert (await client.post(path, json={"confirm_name": "qa"})).status_code == 422
    first = await client.post(path, json={"confirm_name": "QA"})
    assert first.json()["status"] == "revoked"
    assert (await client.post(path, json={"confirm_name": "QA"})).json() == first.json()
    assert (await client.get("/v1/models")).json() == initial
    async with AsyncSession(app.state.engine) as session:
        assert await resolve_team(session, created["api_key"]) is None
    client.headers.pop("Authorization")
    assert (await client.get("/v1/teams")).status_code == 401
    assert (await client.post("/v1/teams", json=data)).status_code == 401


@pytest.mark.parametrize("stream", [True, False])
async def test_topic_policy(client, monkeypatch, stream):
    from app.routing.registry import MODEL_REGISTRY

    score = AsyncMock(return_value=0.8)
    monkeypatch.setattr("app.blocked_topics.helper.nearest_score", score)
    team = (await client.post("/v1/teams", json={
        **payload, "blocked_topics": ["Politics"], "rpm": 1,
    })).json()
    headers = {"Authorization": "Bearer " + team["api_key"]}
    path = "/v1/chat/completions"
    body = {**chat_body, "stream": stream, "messages": [
        {"role": "user", "content": "Contact me at alice@example.com"}
    ]}
    response = await client.post(path, headers=headers, json=body)
    assert response.status_code == 403
    assert response.json()["error"]["message"] == "This request is blocked by your team's topic policy."
    assert app.state.topic_filter.embed.await_args.args[0] == ["Contact me at <EMAIL_ADDRESS>"]
    assert score.call_args.kwargs["team_id"] == team["id"]
    assert score.call_args.kwargs["labels"] == ["Politics"]
    MODEL_REGISTRY["test"]["client"].async_client.create.assert_not_awaited()
    async with AsyncSession(app.state.engine) as db:
        request = await db.get(ChatRequest, UUID(response.headers["X-Request-ID"]))
        assert (request.status, request.status_code) == ("failed", 403)
        assert await db.scalar(select(Attempt).where(Attempt.request_id == request.id)) is None
    assert (await client.post(path, headers=headers, json=body)).status_code == 429
    assert (await client.post(path, headers={"Authorization": "Bearer unknown"}, json=body)).status_code == 401
    other = (await client.post("/v1/teams", json={**payload, "name": "Other"})).json()
    response = await client.post(path, json=chat_body,
                                 headers={"Authorization": "Bearer " + other["api_key"]})
    assert response.status_code == 200
    score.assert_awaited_once()


async def test_topic_unavailable_and_allowed(client, monkeypatch):

    team = (await client.post("/v1/teams", json={**payload, "blocked_topics": ["Politics"]})).json()

    async def send(body=chat_body):
        return await client.post("/v1/chat/completions", json=body,
                                 headers={"Authorization": "Bearer " + team["api_key"]})

    policy = app.state.topic_filter
    app.state.topic_filter = None
    assert (await send()).status_code == 503
    assert (await send({**chat_body, "messages": []})).status_code == 400
    score = AsyncMock(side_effect=[TimeoutError(), 0.79])
    app.state.topic_filter = policy
    monkeypatch.setattr("app.blocked_topics.helper.nearest_score", score)
    assert (await send()).status_code == 503
    assert (await send()).status_code == 200


async def test_persistent_topics(client, monkeypatch):
    from app.blocked_topics.backfill import backfill
    from app.models import BlockedTopic, TeamBlockedTopic

    policy = app.state.topic_filter
    for label in ("Politics", "POLITICS"):
        result = await client.post("/v1/teams", json={**payload, "blocked_topics": [label]})
        assert result.status_code == 201
        assert result.json()["blocked_topics"] == [label]
    policy.embed.assert_awaited_once_with(["politics"])
    async with AsyncSession(app.state.engine) as session:
        assert await backfill(session, policy) == 0
        assert await backfill(session, policy) == 0
        assert len((await session.scalars(select(BlockedTopic))).all()) == 1
        links = (await session.scalars(select(TeamBlockedTopic))).all()
        assert len(links) == 2
        assert links[0].topic_id == links[1].topic_id
        assert links[0].team_id != links[1].team_id
    policy.embed.assert_awaited_once()
    nearest = AsyncMock(side_effect=[0.8, 0.79, ValueError()])
    monkeypatch.setattr("app.blocked_topics.helper.nearest_score", nearest)
    for expected in (403, 200, 503):
        response = await client.post("/v1/chat/completions", json=chat_body,
                                     headers={"Authorization": "Bearer " + result.json()["api_key"]})
        assert response.status_code == expected
        policy.embed.assert_awaited_with(["Hello"])
        args = nearest.call_args.kwargs
        assert args["team_id"] == result.json()["id"]
        assert args["version"] == "v1"
        assert args["labels"] == ["POLITICS"]
        assert args["vector"] == [1., 0.]


async def test_embedding_failure_prevents_creation(client):
    app.state.topic_filter.embed.side_effect = TimeoutError()
    result = await client.post("/v1/teams", json={**payload, "blocked_topics": ["Politics"]})
    assert result.status_code == 503
    assert (await client.get("/v1/teams")).json() == []


async def test_hourly_admission_and_settlement(client, monkeypatch):
    from unittest.mock import Mock
    from app.models import TeamHourlyBudget
    from app.routing.registry import MODEL_REGISTRY
    from openai.types.chat import ChatCompletion

    entry = MODEL_REGISTRY["test"]
    entry.update(max_input_tokens=100, max_output_tokens=100, budget_output_cap=20)
    entry["client"].get_num_tokens_from_messages = Mock(return_value=10)
    provider = entry["client"].async_client.create
    provider.return_value = ChatCompletion(
        id="test", object="chat.completion", created=1, model="test", choices=[],
        usage={"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15,
               "prompt_tokens_details": {"cached_tokens": 4}},
    )
    for limit in (0, 30):
        team = (await client.post("/v1/teams", json={**payload, "hourly_token_limit": limit})).json()
        headers = {"Authorization": "Bearer " + team["api_key"]}
        if limit:
            ok = await client.post("/v1/chat/completions", json=chat_body, headers=headers)
            assert ok.status_code == 200
            assert provider.await_args.kwargs["max_completion_tokens"] == 20
        denied = await client.post("/v1/chat/completions", json=chat_body, headers=headers)
        assert denied.status_code == 429 and int(denied.headers["Retry-After"]) > 0
        assert denied.json()["error"]["code"] == "hourly_token_budget_exceeded"
        async with AsyncSession(app.state.engine) as db:
            bucket = (await db.scalars(select(TeamHourlyBudget).where(
                TeamHourlyBudget.team_id == UUID(team["id"])))).one()
            assert bucket.reserved_tokens == 0 and bucket.consumed_tokens == (15 if limit else 0)
            req = await db.get(ChatRequest, UUID(denied.headers["X-Request-ID"]))
            assert req.status == "failed" and req.budget_window_start is None
            assert await db.scalar(select(Attempt).where(Attempt.request_id == req.id)) is None
    provider.assert_awaited_once()


@pytest.mark.parametrize("with_usage", [True, False])
async def test_hourly_stream(client, with_usage):
    from unittest.mock import Mock
    from openai.types.chat import ChatCompletionChunk
    from app.models import TeamHourlyBudget
    from app.routing.registry import MODEL_REGISTRY

    team = (await client.post("/v1/teams", json={**payload, "hourly_token_limit": 100})).json()
    entry = MODEL_REGISTRY["test"]
    entry.update(max_input_tokens=100, max_output_tokens=100)
    entry["client"].get_num_tokens_from_messages = Mock(return_value=10)
    stream = AsyncMock()
    stream.__aiter__.return_value = [ChatCompletionChunk(
        id="stream", model="test", object="chat.completion.chunk", created=1, choices=[],
        usage={"prompt_tokens": 10, "completion_tokens": 8, "total_tokens": 18},
    )] if with_usage else []
    entry["client"].async_client.create.return_value = stream
    response = await client.post("/v1/chat/completions",
        json={**chat_body, "stream": True, "max_tokens": 40},
        headers={"Authorization": "Bearer " + team["api_key"]})
    assert response.status_code == 200 and "[DONE]" in response.text
    async with AsyncSession(app.state.engine) as db:
        req = await db.get(ChatRequest, UUID(response.headers["X-Request-ID"]))
        bucket = (await db.scalars(select(TeamHourlyBudget).where(
            TeamHourlyBudget.team_id == req.team_id))).one()
        assert req.reserved_tokens == bucket.reserved_tokens == 0
        assert bucket.consumed_tokens == (18 if with_usage else 50)


async def test_hourly_fallback(client, monkeypatch):
    import httpx
    from unittest.mock import Mock
    from openai import APIConnectionError
    from openai.types.chat import ChatCompletion
    from app.models import TeamHourlyBudget
    from app.routing.registry import MODEL_REGISTRY

    team = (await client.post("/v1/teams", json={**payload, "hourly_token_limit": 60})).json()
    first = MODEL_REGISTRY["test"]
    first.update(max_input_tokens=100, max_output_tokens=100, quality_score=2, default_latency_ms=10)
    first["client"].get_num_tokens_from_messages = Mock(return_value=20)
    first["client"].async_client.create.side_effect = APIConnectionError(
        request=httpx.Request("POST", "https://example.test"))
    second = AsyncMock()
    second.get_num_tokens_from_messages = Mock(return_value=10)
    second.async_client.create.return_value = ChatCompletion(
        id="test", object="chat.completion", created=1, model="second", choices=[],
        usage={"prompt_tokens": 10, "completion_tokens": 7, "total_tokens": 17})
    monkeypatch.setitem(MODEL_REGISTRY, "second", {**first, "client": second})
    from app.routing.models import config
    monkeypatch.setitem(config, "AUTO_ROUTING_POLICY", "quality")
    monkeypatch.setattr("app.routing.model_chain.MAX_RETRIES", 0)
    response = await client.post("/v1/chat/completions", json={**chat_body, "max_tokens": 40},
        headers={"Authorization": "Bearer " + team["api_key"]})
    assert response.status_code == 200
    async with AsyncSession(app.state.engine) as db:
        req = await db.get(ChatRequest, UUID(response.headers["X-Request-ID"]))
        bucket = (await db.scalars(select(TeamHourlyBudget).where(
            TeamHourlyBudget.team_id == req.team_id))).one()
        assert bucket.consumed_tokens == 17 and bucket.reserved_tokens == 0
        rows = (await db.scalars(select(Attempt).where(Attempt.request_id == req.id)
                                 .order_by(Attempt.attempt_number))).all()
        assert [a.status for a in rows] == ["failed", "completed"]
        assert rows[-1].is_fallback


async def test_hourly_rollback(client):
    from uuid import uuid4
    from datetime import datetime, timezone
    from app.hourly_budget import BudgetUnavailable, HourlyBudget
    from app.models import TeamHourlyBudget

    team = (await client.post("/v1/teams", json={**payload, "hourly_token_limit": 500})).json()
    request_id = uuid4()
    now = datetime.now(timezone.utc)
    async with AsyncSession(app.state.engine, expire_on_commit=False) as db:
        async with db.begin():
            db.add(ChatRequest(id=request_id, team_id=UUID(team["id"]), requested_model="test",
                               stream=False, started_at=now, status="started"))
        budget = HourlyBudget(db, request_id)
        from decimal import Decimal
        hold = await budget.reserve(300, estimated_usd=Decimal("0.01"))
        invalid = Attempt(id=uuid4(), request_id=request_id, attempt_number=1, model_name="test",
                          is_fallback=False, status="invalid", started_at=now, ended_at=now,
                          request_latency_ms=10, attempt_latency_ms=8)
        with pytest.raises(BudgetUnavailable):
            await budget.settle(hold, invalid, 180)
        bucket = await db.get(TeamHourlyBudget, (hold.team_id, hold.window))
        req = await db.get(ChatRequest, request_id)
        assert bucket.consumed_tokens == 0 and bucket.reserved_tokens == req.reserved_tokens == 300
        assert req.status == "started"
        assert await db.scalar(select(Attempt).where(Attempt.request_id == request_id)) is None


async def test_budget_admin(client):
    from datetime import datetime, timezone
    from app.models import TeamHourlyBudget

    for field in ("hourly_token_limit", "hourly_budget_inr"):
        missing = payload.copy()
        del missing[field]
        for body in (missing, {**payload, field: None}, {**payload, field: ""}):
            assert (await client.post("/v1/teams", json=body)).status_code == 422
    for body in ({**payload, "routing_policy": "unknown"}, {**payload, "monthly_budget": 0}):
        assert (await client.post("/v1/teams", json=body)).status_code == 422
    team = (await client.post("/v1/teams", json={**payload, "hourly_token_limit": 1000})).json()
    url = f"/v1/teams/{team['id']}/hourly-budget"
    assert (await client.put(url, json={"hourly_token_limit": 10})).status_code in (404, 405)
    async with AsyncSession(app.state.engine) as db, db.begin():
        db.add(TeamHourlyBudget(team_id=UUID(team["id"]), token_limit=1000,
            window_start=datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0),
            consumed_tokens=300, reserved_tokens=100))
    row = next(t for t in (await client.get("/v1/teams")).json() if t["id"] == team["id"])
    assert float(row["hourly_budget_inr"]) == 100
    assert row["hourly_token_limit"] == 1000
    assert row["hourly_budget"]["available_tokens"] == 600


@pytest_asyncio.fixture
async def evaluation(client, monkeypatch):
    from app.main import create_app
    from app.routing.models import config
    from app.routing.registry import MODEL_REGISTRY
    from unittest.mock import Mock
    monkeypatch.setenv("TOMATO_EVAL_ENABLED", "true")
    monkeypatch.setenv("USD_TO_INR_RATE", "90")
    monkeypatch.setenv("AUTO_ROUTING_POLICY", "quality")
    target = create_app()
    target.state.topic_filter = app.state.topic_filter
    target.state.engine = app.state.engine
    target.state.redis = app.state.redis
    first = MODEL_REGISTRY["test"]
    first.update(provider="alpha", max_input_tokens=1000, max_output_tokens=1000,
                 quality_score=5, default_latency_ms=1)
    first["client"].get_num_tokens_from_messages = Mock(return_value=10)
    async with AsyncClient(transport=ASGITransport(app=target), base_url="http://eval") as http:
        http.headers["Authorization"] = "Basic YWRtaW46dGVzdA=="
        yield http, first


async def test_eval_contract(evaluation, monkeypatch):
    from app.routing.models import config
    from app.main import create_app
    http, first = evaluation
    monkeypatch.setenv("TOMATO_EVAL_ENABLED", "false")
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://off") as off:
        assert (await off.get("/api/eval/providers")).status_code == 404
        assert (await off.post("/api/eval/team")).status_code == 404
    assert (await http.get("/api/eval/providers")).json() == {"providers": ["alpha"]}
    assert (await http.post("/api/eval/team")).status_code == 422
    created = await http.post("/api/eval/team", json={"budget_inr": 10, "hourly_token_limit": 5000})
    assert created.status_code == 200, created.text
    assert set(created.json()) == {"api_key"}
    assert (await http.post("/api/eval/team", json={"budget_inr": -1, "hourly_token_limit":5000})).status_code == 422
    result = await http.post("/api/eval/team", json={"rpm": 5, "hourly_token_limit": 5000, "budget_inr": 0, "blocked_topics": ["Sports"]})
    assert set(result.json()) == {"api_key"}
    async with AsyncSession(app.state.engine) as db:
        team = await resolve_team(db, result.json()["api_key"])
        assert team.rpm == 5 and team.blocked_topics == ["Sports"]
        row = await db.get(Team, team.team_id)
        assert row.hourly_token_limit == 5000 and row.hourly_budget_inr == 0


async def test_policy_and_inr(evaluation, client, monkeypatch):
    from app.routing.registry import MODEL_REGISTRY
    from openai.types.chat import ChatCompletion
    from decimal import Decimal
    http, first = evaluation
    monkeypatch.setitem(MODEL_REGISTRY, "slow", {**first, "client": AsyncMock(), "default_latency_ms": 100, "quality_score": 10})
    first["client"].async_client.create.return_value = ChatCompletion(
        id="ok", created=1, model="test", object="chat.completion", choices=[],
        usage={"prompt_tokens":10, "completion_tokens":10, "total_tokens":20,
               "prompt_tokens_details":{"cached_tokens":5}})
    team = (await client.post("/v1/teams", json={**payload, "routing_policy":"speed",
            "hourly_budget_inr":0.01, "hourly_token_limit":500})).json()
    assert "api_key" in team, team
    headers = {"Authorization":"Bearer " + team["api_key"]}
    for name in ["auto", "nonexistent"]:
        result = await http.post("/v1/chat/completions", headers=headers,
                                 json={**chat_body, "model":name, "max_tokens":10})
        assert result.json()["model"] == "test"
    denied = await http.post("/v1/chat/completions", headers=headers,
                             json={**chat_body, "max_tokens":100})
    assert denied.status_code == 429 and denied.json()["error"]["code"] == "hourly_inr_budget_exceeded"
    assert first["client"].async_client.create.await_count == 2
    listing = (await client.get("/v1/teams")).json()
    row = next(t for t in listing if t["id"] == team["id"])
    bucket = row["hourly_budget"]
    assert row["routing_policy"] == "speed"
    assert Decimal(str(bucket["consumed_inr"])) == Decimal("0.0027")
    assert bucket["consumed_tokens"] == 40 and bucket["reserved_tokens"] == bucket["reserved_inr"] == 0


async def test_request_local_chaos(evaluation, monkeypatch):
    from app.routing.registry import MODEL_REGISTRY
    from unittest.mock import Mock
    from openai.types.chat import ChatCompletion
    http, first = evaluation
    second = AsyncMock()
    second.get_num_tokens_from_messages = Mock(return_value=10)
    second.async_client.create.return_value = ChatCompletion(
        id="ok", created=1, model="second", object="chat.completion", choices=[],
        usage={"prompt_tokens":10, "completion_tokens":2, "total_tokens":12})
    monkeypatch.setitem(MODEL_REGISTRY, "alias", {**first, "quality_score": 10})
    monkeypatch.setitem(MODEL_REGISTRY, "second", {**first, "client":second, "provider":"beta"})
    assert (await http.get("/api/eval/providers")).json() == {"providers":["alpha","beta"]}
    key = (await http.post("/api/eval/team", json={"budget_inr":1, "hourly_token_limit":5000})).json()["api_key"]
    headers = {"Authorization":"Bearer " + key}
    body = {**chat_body, "max_tokens":20}
    chaos = {"X-Tomato-Chaos": "fail-provider=alpha"}
    denied = await http.post("/v1/chat/completions", json=body, headers={**headers, **chaos})
    assert denied.status_code == 401
    response = await http.post("/v1/chat/completions", json=body,
                               headers={**chaos, "X-Tomato-Team-Key": key})
    assert response.json()["model"] == "second"
    first["client"].async_client.create.assert_not_awaited()
    async with AsyncSession(app.state.engine) as db:
        rows = (await db.scalars(select(Attempt).where(
            Attempt.request_id == UUID(response.headers["X-Request-ID"])).order_by(Attempt.attempt_number))).all()
        assert [a.status for a in rows] == ["failed","completed"]
        assert rows[0].total_cost_inr == 0 and rows[1].is_fallback
    normal = await http.post("/v1/chat/completions", json=body, headers=headers)
    assert normal.json()["model"] == "test"
    first["client"].async_client.create.assert_awaited_once()


async def test_zero_inr_and_timeout(evaluation, monkeypatch):
    import httpx
    from decimal import Decimal
    from openai import APITimeoutError
    from app.models import TeamHourlyBudget

    http, first = evaluation
    monkeypatch.setattr("app.routing.model_chain.MAX_RETRIES", 0)
    create = first["client"].async_client.create
    create.side_effect = APITimeoutError(request=httpx.Request("POST", "https://example.test"))
    for cap in (0, 1):
        key = (await http.post("/api/eval/team", json={"budget_inr":cap, "hourly_token_limit":5000})).json()["api_key"]
        response = await http.post("/v1/chat/completions",
            json={**chat_body, "max_tokens": 10, "fallback": False},
            headers={"Authorization": "Bearer " + key})
        if cap == 0:
            assert response.status_code == 429
            create.assert_not_awaited()
            continue
        assert response.status_code == 502
        async with AsyncSession(app.state.engine) as db:
            req = await db.get(ChatRequest, UUID(response.headers["X-Request-ID"]))
            attempt = await db.scalar(select(Attempt).where(Attempt.request_id == req.id))
            bucket = await db.scalar(select(TeamHourlyBudget).where(TeamHourlyBudget.team_id == req.team_id))
            assert attempt.usage_estimated and attempt.total_cost_inr == Decimal("0.0018")
            assert bucket.consumed_inr == attempt.total_cost_inr and bucket.consumed_tokens == 20
            assert req.reserved_attempt_id is None and req.reserved_inr == bucket.reserved_inr == 0


async def test_tool_requests_preserve_caller_options(client):
    from app.routing.registry import MODEL_REGISTRY

    entry = MODEL_REGISTRY["test"]
    key = (await client.post("/v1/teams", json=payload)).json()["api_key"]
    tool = {"type":"function", "function":{"name":"ping"}}
    for options in [{}, {"tools": [tool]}, {"tools": [tool], "reasoning_effort": "low"}]:
        result = await client.post("/v1/chat/completions", json={**chat_body, **options},
                                   headers={"Authorization":"Bearer " + key})
        assert result.status_code == 200
        sent = entry["client"].async_client.create.await_args.kwargs
        if "reasoning_effort" in options:
            assert sent["reasoning_effort"] == options["reasoning_effort"]
        else:
            assert "reasoning_effort" not in sent


async def test_cache_hit_completes_without_provider_or_budget(client, monkeypatch):
    from app.routing.registry import MODEL_REGISTRY
    from app.hourly_budget import HourlyBudget

    backend = AsyncMock()
    backend.alookup.return_value = None
    monkeypatch.setattr(app.state, "semantic_cache", backend, raising=False)
    team = (await client.post("/v1/teams", json=payload)).json()
    headers = {"Authorization": "Bearer " + team["api_key"]}
    first = await client.post("/v1/chat/completions", json=chat_body, headers=headers)
    assert first.headers["X-Cache-Status"] == "MISS"
    backend.alookup.return_value = backend.aupdate.await_args.kwargs["return_val"]
    reserve = AsyncMock(side_effect=AssertionError("Cache hits must not reserve budget"))
    monkeypatch.setattr(HourlyBudget, "reserve", reserve)
    hit = await client.post("/v1/chat/completions", json=chat_body, headers=headers)
    assert hit.headers["X-Cache-Status"] == "HIT"
    assert hit.json() == first.json()
    assert hit.headers["X-Request-ID"] != first.headers["X-Request-ID"]
    MODEL_REGISTRY["test"]["client"].async_client.create.assert_awaited_once()
    reserve.assert_not_called()
    async with AsyncSession(app.state.engine) as session:
        miss = await session.get(ChatRequest, UUID(first.headers["X-Request-ID"]))
        cached = await session.get(ChatRequest, UUID(hit.headers["X-Request-ID"]))
        assert miss.cache_status == "MISS" and not miss.cached
        assert cached.status == "completed" and cached.cached and cached.cache_status == "HIT"
        assert await session.scalar(select(Attempt).where(Attempt.request_id == cached.id)) is None


async def test_cache_dashboard(client, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from uuid import uuid4

    now = datetime(2026, 1, 3, 10, tzinfo=timezone.utc)
    monkeypatch.setattr("app.routes.teams.database_now", AsyncMock(return_value=now))
    monkeypatch.setenv("SEMANTIC_CACHE_DISTANCE_THRESHOLD", "0.07")
    path = "/v1/dashboard"
    assert (await client.get(path, auth=("admin", "wrong"))).status_code == 401
    empty = (await client.get(path)).json()
    assert empty["last_24_hours"] == {"requests": 0, "hits": 0}
    async with AsyncSession(app.state.engine) as session:
        team = Team(id=uuid4(), name="Dashboard", rpm=1, api_key_hash=uuid4().hex)
        session.add(team)
        await session.flush()
        for minutes, status in [
            (0, "BYPASS"), (30, "HIT"), (31, "MISS"), (60, "HIT"),
            (61, "MISS"), (240, "HIT"), (241, "MISS"), (1440, "HIT"),
            (1441, "HIT"), (31 * 1440, "HIT"), (31 * 1440 + 1, "HIT"), (-1, "HIT"),
        ]:
            session.add(ChatRequest(
                id=uuid4(), team_id=team.id, requested_model="auto", stream=False,
                started_at=now - timedelta(minutes=minutes), cache_status=status,
                status="completed", cached=status == "HIT",
            ))
        await session.commit()

    response = await client.get(path)
    assert response.headers["cache-control"] == "no-store"
    data = response.json()
    assert data["distance_threshold"] == 0.07
    assert data["last_1_hour"] == {"requests": 4, "hits": 2}
    assert data["last_4_hours"] == {"requests": 6, "hits": 3}
    assert data["last_24_hours"] == {"requests": 8, "hits": 4}
    assert data["last_31_days"] == {"requests": 10, "hits": 6}
