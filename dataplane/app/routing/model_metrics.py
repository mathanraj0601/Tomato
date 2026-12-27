"""Request-local routing metrics backed by Redis and completed PostgreSQL history."""

import logging
from datetime import datetime, timedelta, timezone

from asyncpg import PostgresError
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import case, func, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Attempt, ChatRequest
from app.redis import RedisClient, RedisUnavailable, execute_batch

logger = logging.getLogger(__name__)
CACHE_TTL_SECONDS = 3600


class ModelMetrics(BaseModel):
    model_config = ConfigDict(frozen=True, allow_inf_nan=False)
    average_attempt_latency_ms: float
    average_request_latency_ms: float
    average_cost_per_request_usd: float | None
    cost_per_minute_usd: float | None
    window_hours: int
    sample_count: int


def cache_key(name: str) -> str:
    return f"router:model_metrics:{name}"


async def transaction_averages(session: AsyncSession, names: list[str], now: datetime):
    # If any recent samples exist, discard the older group for that model.
    # Otherwise the older group contains every success in the 24-hour window.
    hours = case((Attempt.ended_at >= now - timedelta(hours=1), 1), else_=24)
    query = (
        select(
            Attempt.model_name,
            hours.label("window_hours"),
            func.count().label("sample_count"),
            func.avg(Attempt.attempt_latency_ms).label("average_attempt_latency_ms"),
            func.avg(ChatRequest.request_latency_ms).label("average_request_latency_ms"),
            func.avg(Attempt.total_cost_usd).label("average_cost_per_request_usd"),
            func.sum(Attempt.total_cost_usd).label("spend"),
        )
        .join(ChatRequest, ChatRequest.id == Attempt.request_id)
        .where(
            Attempt.model_name.in_(names),
            Attempt.status == "completed",
            ChatRequest.status == "completed",
            ChatRequest.request_latency_ms.is_not(None),
            Attempt.ended_at >= now - timedelta(hours=24),
            Attempt.ended_at < now,
        )
        .group_by(Attempt.model_name, hours)
        .order_by(hours)
    )
    metrics = {}
    for row in (await session.execute(query)).mappings():
        name = row["model_name"]
        if name not in metrics:
            spend = row["spend"]
            metrics[name] = ModelMetrics(
                **row, cost_per_minute_usd=(
                    spend / (row["window_hours"] * 60) if spend is not None else None
                )
            )
    return metrics


class MetricsLoader:
    def __init__(self, session: AsyncSession, client: RedisClient | None):
        self.session = session
        self.client = client
        self.snapshot: dict[str, ModelMetrics | None] = {}

    async def load(self, candidates):
        names = [name for name in candidates if name not in self.snapshot]
        if not names:
            return self.snapshot
        try:
            values = await execute_batch(self.client, [["GET", cache_key(n)] for n in names])
        except RedisUnavailable:
            logger.warning("Metrics cache unavailable, reading history")
            values = [None] * len(names)
        missing = []
        for name, value in zip(names, values, strict=True):
            if isinstance(value, str):
                try:
                    self.snapshot[name] = ModelMetrics.model_validate_json(value)
                    continue
                except ValidationError:
                    pass
            missing.append(name)
            self.snapshot[name] = None
        if not missing:
            return self.snapshot
        try:
            async with self.session.begin():
                fresh = await transaction_averages(self.session, missing, datetime.now(timezone.utc))
        except (SQLAlchemyError, PostgresError, OSError):
            logger.warning("Model history unavailable, using registry estimates")
            return self.snapshot
        self.snapshot.update(fresh)
        if fresh:
            try:
                await execute_batch(self.client, [
                    ["SET", cache_key(name), metrics.model_dump_json(), "EX", CACHE_TTL_SECONDS]
                    for name, metrics in fresh.items()
                ])
            except RedisUnavailable:
                logger.warning("Could not cache model metrics")
        return self.snapshot
