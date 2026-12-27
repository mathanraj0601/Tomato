"""Use a disposable PostgreSQL database with the budget migration applied."""
import asyncio
from decimal import Decimal
import os
from datetime import datetime, timedelta, timezone
from time import perf_counter
from uuid import uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import build_engine
from app.hourly_budget import BudgetExceeded, BudgetUnavailable, HourlyBudget, usd_to_inr
from app.models import Attempt, ChatRequest, Team, TeamHourlyBudget as Bucket


def test_usd_to_inr(monkeypatch):
    monkeypatch.setenv("USD_TO_INR_RATE", "90")
    assert usd_to_inr(0.1) == Decimal("9")
    assert usd_to_inr(1, rate=Decimal("88.5")) == Decimal("88.5")
    assert usd_to_inr(Decimal("1e-12")) == Decimal("1e-10")


@pytest.mark.parametrize("usd", [-1, float("nan"), float("inf"), 10**10])
def test_invalid_usd_amounts(usd):
    with pytest.raises(BudgetUnavailable):
        usd_to_inr(usd, rate=Decimal("90"))


@pytest.mark.asyncio
@pytest.mark.skipif(not os.getenv("TEST_POSTGRES_URL"), reason="Requires disposable PostgreSQL")
async def test_concurrent_reservations(monkeypatch):
    monkeypatch.setenv("POSTGRES_DATABASE_CONNECTION_STRING", os.environ["TEST_POSTGRES_URL"])
    monkeypatch.setenv("USD_TO_INR_RATE", "90")
    engine = build_engine()
    team_id = uuid4()
    ids = [uuid4() for _ in range(100)]
    now = datetime.now(timezone.utc)
    try:
        async with AsyncSession(engine) as db, db.begin():
            db.add(Team(id=team_id, name="Concurrency", api_key_hash=uuid4().hex,
                        rpm=100, hourly_token_limit=2000, hourly_budget_inr=9))
            await db.flush()
            db.add_all([ChatRequest(id=i, team_id=team_id, requested_model="speed",
                                    stream=False, status="started", started_at=now) for i in ids])

        async def admit(i):
            async with AsyncSession(engine) as db:
                budget = HourlyBudget(db, i)
                try:
                    return await budget.reserve(100, estimated_usd=Decimal("0.01"))
                except BudgetExceeded:
                    return None

        started = perf_counter()
        holds = [h for h in await asyncio.gather(*(admit(i) for i in ids)) if h]
        print("100 concurrent admissions, ms", round((perf_counter()-started)*1000), "allowed", len(holds))
        assert len(holds) == 10
        async with AsyncSession(engine) as db:
            bucket = (await db.scalars(select(Bucket).where(Bucket.team_id == team_id))).one()
            assert bucket.reserved_inr == 9 and bucket.consumed_inr == 0
            assert bucket.reserved_tokens == 1000 and bucket.consumed_tokens == 0

        async def settle(hold):
            async with AsyncSession(engine, expire_on_commit=False) as db:
                service = HourlyBudget(db, hold.request_id)
                service.hold = hold
                row = Attempt(id=uuid4(), request_id=hold.request_id, model_name="test",
                              attempt_number=1, is_fallback=False, status="completed",
                              started_at=now, ended_at=now, attempt_latency_ms=1,
                              request_latency_ms=1, total_cost_usd=Decimal("0.006"), input_tokens=40, output_tokens=20)
                assert await service.settle(hold, row, 60, terminal=True)
                assert not await service.settle(hold, row, 60, terminal=True)

        await asyncio.gather(*(settle(h) for h in holds))
        async with AsyncSession(engine) as db:
            bucket = (await db.scalars(select(Bucket).where(Bucket.team_id == team_id))).one()
            assert bucket.reserved_inr == 0 and bucket.consumed_inr == Decimal("5.4")
            assert bucket.reserved_tokens == 0 and bucket.consumed_tokens == 600
        # The hourly snapshot survives a limit change and a duplicate callback.
        new_id = next(i for i in ids if i not in {h.request_id for h in holds})
        async with AsyncSession(engine, expire_on_commit=False) as db:
            service = HourlyBudget(db, new_id)
            hold = await service.reserve(400, estimated_usd=Decimal("0.04"))
            assert hold.window == holds[0].window
            async with db.begin():
                await db.execute(update(Team).where(Team.id == team_id).values(hourly_token_limit=0))
            row = Attempt(id=uuid4(), request_id=new_id, model_name="test", attempt_number=1,
                          is_fallback=False, status="failed", started_at=now, ended_at=now,
                          attempt_latency_ms=1, request_latency_ms=1)
            assert await service.settle(hold, row, 0)
            second = await service.reserve(400, estimated_usd=Decimal("0.04"))
            assert not await service.settle(hold, row, 0)
            assert service.hold == second
            async with db.begin():
                assert (await db.get(ChatRequest, new_id)).reserved_tokens == 400
            from unittest.mock import AsyncMock
            next_hour = hold.window + timedelta(hours=1)
            monkeypatch.setattr("app.hourly_budget.database_now", AsyncMock(return_value=next_hour))
            row2 = Attempt(id=uuid4(), request_id=new_id, model_name="fallback", attempt_number=2,
                           is_fallback=True, status="completed", started_at=now, ended_at=next_hour,
                           attempt_latency_ms=10, request_latency_ms=15, input_tokens=60, output_tokens=60)
            assert await service.settle(second, row2, 120, terminal=True)
            other = next(i for i in ids if i != new_id and i not in {h.request_id for h in holds})
            with pytest.raises(BudgetExceeded):
                await HourlyBudget(db, other).reserve(1)
            previous = await db.get(Bucket, (team_id, hold.window))
            current = await db.get(Bucket, (team_id, next_hour))
            assert previous.consumed_tokens == 720 and previous.reserved_tokens == 0
            assert current.token_limit == 0 and current.consumed_tokens == 0
    finally:
        await engine.dispose()
