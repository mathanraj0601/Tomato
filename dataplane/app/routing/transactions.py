"""Track attempts and persist each one with its budget settlement."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from time import perf_counter
from uuid import UUID, uuid4

from sqlalchemy import insert, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.hourly_budget import HourlyBudget
from app.models import Attempt, ChatRequest
from app.routing.request_context import RequestContext


@dataclass
class Transaction:
    request_id: str
    team_id: str
    requested_model: str
    model_name: str
    attempt_number: int
    is_fallback: bool
    stream: bool
    attempt_id: str = field(default_factory=lambda: uuid4().hex)
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    ended_at: datetime | None = None
    status: str = "started"
    error_type: str | None = None
    status_code: int | None = None
    attempt_latency_ms: float | None = None
    request_latency_ms: float | None = None
    input_tokens: int | None = None  # Uncached input only.
    cached_input_tokens: int | None = None
    output_tokens: int | None = None
    total_cost_usd: Decimal | None = None


@dataclass
class RequestTransactions:
    request_id: str
    team_id: str
    requested_model: str
    stream: bool
    started: float
    status_code: int | None = None
    budget: HourlyBudget | None = None
    attempts: list[Transaction] = field(default_factory=list)
    routing_policy: str | None = None
    fail_provider: str | None = None
    cache_status: str = "BYPASS"

    @property
    def cached(self) -> bool:
        return self.cache_status == "HIT"

    def start_attempt(self, model, request_context: RequestContext):
        row = Transaction(
            request_id=self.request_id,
            team_id=self.team_id,
            requested_model=self.requested_model,
            model_name=model,
            attempt_number=len(self.attempts) + 1,
            is_fallback=request_context.is_fallback,
            stream=self.stream,
        )
        self.attempts.append(row)

    def finish_attempt(self, started, status, *, summary=None, error=None):
        row = self.attempts[-1]
        now = perf_counter()
        row.ended_at = datetime.now(timezone.utc)
        row.status = status
        row.attempt_latency_ms = round((now - started) * 1000, 2)
        row.request_latency_ms = round((now - self.started) * 1000, 2)
        if error is not None:
            row.error_type = type(error).__name__
            row.status_code = getattr(error, "status_code", None)
        elif status == "completed":
            row.status_code = 200
        if summary is not None:
            row.input_tokens = summary.get("input_tokens")
            row.cached_input_tokens = summary.get("cached_input_tokens")
            row.output_tokens = summary.get("output_tokens")
            row.total_cost_usd = summary["total_cost_usd"]


async def start_request(session: AsyncSession, history: RequestTransactions):
    async with session.begin():
        session.add(ChatRequest(
            id=UUID(history.request_id),
            team_id=UUID(history.team_id),
            requested_model=history.requested_model,
            stream=history.stream,
            started_at=datetime.now(timezone.utc),
            status="started",
        ))


async def finish_request(session: AsyncSession, history: RequestTransactions, status: str):
    request_id = UUID(history.request_id)
    ended = datetime.now(timezone.utc)
    latency = round((perf_counter() - history.started) * 1000, 2)
    if history.budget and history.budget.finalized:
        return
    rows = [] if history.budget else [
        attempt_values(attempt, status) for attempt in history.attempts
    ]

    async with session.begin():
        await session.execute(
            update(ChatRequest).where(ChatRequest.id == request_id, ChatRequest.status == "started").values(
                status=status, status_code=history.status_code,
                cached=history.cached, cache_status=history.cache_status,
                ended_at=ended, request_latency_ms=latency,
            )
        )
        if rows:
            await session.execute(insert(Attempt), rows)

def attempt_values(attempt, status):
    request_id = UUID(attempt.request_id)
    ended = datetime.now(timezone.utc)
    latency = attempt.request_latency_ms
    return dict(
        id=UUID(attempt.attempt_id), request_id=request_id,
        attempt_number=attempt.attempt_number, model_name=attempt.model_name,
        is_fallback=attempt.is_fallback, started_at=attempt.started_at,
        ended_at=attempt.ended_at or ended,
        status=status if attempt.status == "started" else attempt.status,
        status_code=attempt.status_code, error_type=attempt.error_type,
        attempt_latency_ms=attempt.attempt_latency_ms if attempt.ended_at else
            (ended - attempt.started_at).total_seconds() * 1000,
        request_latency_ms=attempt.request_latency_ms if attempt.ended_at else latency,
        input_tokens=attempt.input_tokens, cached_input_tokens=attempt.cached_input_tokens,
        output_tokens=attempt.output_tokens, total_cost_usd=attempt.total_cost_usd,
    )


async def persist_attempt(history, actual, *, terminal=False):
    budget = history.budget
    if budget and budget.hold:
        row = history.attempts[-1]
        await budget.settle(budget.hold, Attempt(**attempt_values(row, row.status)),
                            actual, terminal=terminal, cache_status=history.cache_status)
