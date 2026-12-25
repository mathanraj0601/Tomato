import hashlib
import os
from decimal import Decimal
from uuid import UUID

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from app.auth import authenticate_team
from app.database import build_engine
from app.main import app
from app.models import Base, Team
from app.schemas import TeamContext

pytestmark = pytest.mark.asyncio
payload = {"name": " Engineering ", "rpm": 100, "monthly_budget": 100.25}


@pytest_asyncio.fixture
async def client(monkeypatch):
    if url := os.getenv("TEST_POSTGRES_URL"):
        monkeypatch.setenv("POSTGRES_DATABASE_CONNECTION_STRING", url)
        engine = build_engine()
    else:
        engine = create_async_engine("sqlite+aiosqlite://")
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
    app.state.engine = engine
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
            yield http
    finally:
        await engine.dispose()


async def test_issue_and_lookup(client, caplog):
    issued = []
    for rpm in (50, 100):
        response = await client.post("/v1/teams", json={**payload, "rpm": rpm})
        assert response.status_code == 201
        assert response.headers["cache-control"] == "no-store"
        data = response.json()
        assert set(data) == {"name", "id", "rpm", "monthly_budget", "api_key"}
        assert data["name"] == "Engineering"
        assert data["monthly_budget"] == 100.25
        assert data["api_key"].startswith("sk-tomato-")
        issued.append((data, rpm))

    async with AsyncSession(app.state.engine) as session:
        for data, rpm in issued:
            key = data["api_key"]
            team_id = UUID(data["id"])
            digest = await session.scalar(select(Team.api_key_hash).where(Team.id == team_id))
            assert digest == hashlib.sha256(key.encode()).hexdigest()
            assert key not in caplog.text and digest not in caplog.text
            assert await authenticate_team(key, session) == TeamContext(
                team_id=team_id, rpm=rpm, monthly_budget=Decimal("100.25")
            )
        assert await authenticate_team("", session) is None
        assert await authenticate_team("unknown", session) is None


@pytest.mark.parametrize("invalid", [
    {"name": "  "}, {"rpm": 0}, {"rpm": -1}, {"rpm": True},
    {"monthly_budget": -1}, {"monthly_budget": 0.001}, {"monthly_budget": 10**10},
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
    async with AsyncSession(app.state.engine) as session:
        with pytest.raises(OSError):
            await authenticate_team("unknown", session)


async def test_database_constraints(client):
    from sqlalchemy.exc import IntegrityError
    from app.auth import generate_api_key, hash_api_key

    values = {**payload, "api_key_hash": hash_api_key(generate_api_key())}
    async with AsyncSession(app.state.engine) as session:
        session.add(Team(**values))
        await session.commit()
        for change in ({}, {"rpm": 0}, {"monthly_budget": -1}, {"name": " "}):
            row = values.copy()
            if change:
                row["api_key_hash"] = hash_api_key(generate_api_key())
            session.add(Team(**{**row, **change}))
            with pytest.raises(IntegrityError):
                await session.commit()
            await session.rollback()
