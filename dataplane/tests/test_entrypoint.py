import pytest
from httpx import ASGITransport, AsyncClient

from app.main import app, create_app
from main import app as entrypoint


@pytest.mark.asyncio
async def test_entrypoint_health():
    assert entrypoint is app
    async with AsyncClient(transport=ASGITransport(app=entrypoint), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


@pytest.mark.asyncio
@pytest.mark.parametrize("environment", ["preview", "production"])
async def test_hosted_eval_routes_disabled(monkeypatch, environment):
    monkeypatch.setenv("VERCEL_ENV", environment)
    monkeypatch.setenv("TOMATO_EVAL_ENABLED", "true")
    async with AsyncClient(transport=ASGITransport(app=create_app()), base_url="http://test") as client:
        assert (await client.get("/api/eval/providers")).status_code == 404
        assert (await client.post("/api/eval/team")).status_code == 404
