"""Sequential per-request holds. All provider I/O occurs outside these transactions."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from math import ceil
import os
from uuid import UUID

from asyncpg import PostgresError
from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Attempt, ChatRequest, Team, TeamHourlyBudget as Bucket


class BudgetExceeded(Exception):
    def __init__(self, retry_after, unit="token"):
        self.unit = unit
        self.retry_after = retry_after


class BudgetUnavailable(Exception):
    pass


@dataclass(frozen=True)
class Hold:
    request_id: UUID
    team_id: UUID
    window: datetime
    tokens: int
    limited: bool
    cost: Decimal
    rate: Decimal
    owner: UUID | None


def exchange_rate():
    try:
        rate = Decimal(os.getenv("USD_TO_INR_RATE", "90"))
        if not rate.is_finite() or not 0 < rate < 10**8 or rate != rate.quantize(Decimal("1e-8")):
            raise BudgetUnavailable
        return rate
    except InvalidOperation as exc:
        raise BudgetUnavailable from exc


def rupees(usd, rate):
    if not usd.is_finite() or usd < 0 or usd * rate >= 10**10:
        raise BudgetUnavailable
    return (usd * rate).quantize(Decimal("1e-10"), rounding=ROUND_CEILING)


async def locked_request(session, request_id):
    # Always lock request before bucket. Refresh any cached ORM instance.
    return (await session.scalars(
        select(ChatRequest).where(ChatRequest.id == request_id)
        .execution_options(populate_existing=True).with_for_update()
    )).one()


async def database_now(session):
    if session.get_bind().dialect.name == "postgresql":
        return (await session.scalar(func.clock_timestamp())).astimezone(timezone.utc)
    return datetime.now(timezone.utc)


class HourlyBudget:
    def __init__(self, session: AsyncSession, request_id: UUID):
        self.session = session
        self.request_id = request_id
        self.hold: Hold | None = None
        self.finalized = False

    async def reserve(self, tokens: int, *, supported=True, estimated_usd=None, owner=None):
        if tokens < 1 or self.hold or self.finalized:
            raise BudgetUnavailable
        db = self.session
        rate = exchange_rate()
        cost = rupees(estimated_usd, rate) if estimated_usd is not None else Decimal(0)
        try:
            async with db.begin():
                req = await locked_request(db, self.request_id)
                if req.status != "started" or req.reserved_tokens:
                    raise BudgetUnavailable
                now = await database_now(db)
                window = now.replace(minute=0, second=0, microsecond=0)
                team_id = req.team_id
                await db.execute(
                    insert(Bucket).from_select(
                        ["team_id", "window_start", "token_limit", "budget_inr"],
                        select(Team.id, literal(window), Team.hourly_token_limit, Team.hourly_budget_inr)
                        .where(Team.id == team_id),
                    ).on_conflict_do_nothing(index_elements=["team_id", "window_start"])
                )
                available = Bucket.token_limit - Bucket.consumed_tokens - Bucket.reserved_tokens
                funds = Bucket.budget_inr - Bucket.consumed_inr - Bucket.reserved_inr
                result = await db.execute(
                    update(Bucket).where(
                        Bucket.team_id == team_id, Bucket.window_start == window,
                        Bucket.token_limit.is_(None) | (available >= tokens),
                        Bucket.budget_inr.is_(None) | (funds >= cost),
                    ).values(reserved_tokens=Bucket.reserved_tokens + tokens,
                             reserved_inr=Bucket.reserved_inr + cost)
                    .returning(Bucket.token_limit, Bucket.budget_inr).execution_options(synchronize_session=False)
                )
                row = result.one_or_none()
                if row is None:
                    token_denied = await db.scalar(select(available < tokens).where(
                        Bucket.team_id == team_id, Bucket.window_start == window))
                    unit = "token" if token_denied else "inr"
                else:
                    limited = row.token_limit is not None or row.budget_inr is not None
                    if row.budget_inr is not None and estimated_usd is None:
                        raise BudgetUnavailable
                    req.reserved_inr = cost
                    req.reserved_attempt_id = owner
                    if limited and not supported:
                        from app.routing.context_window import TokenLimitError
                        raise TokenLimitError("Cannot estimate tokens for this request.")
                    req.reserved_tokens = tokens
                    req.budget_window_start = window
            # Commit the new hourly snapshot even when the first call is denied.
            if row is None:
                raise BudgetExceeded(ceil((window + timedelta(hours=1) - now).total_seconds()), unit)
            self.hold = Hold(self.request_id, team_id, window, tokens, limited, cost, rate, owner)
            return self.hold
        except (SQLAlchemyError, PostgresError, OSError) as exc:
            raise BudgetUnavailable from exc

    async def settle(self, hold: Hold, attempt: Attempt, actual: int | None, *, terminal=False):
        """Charge the estimate for unknown usage. Zero releases a confirmed failure."""
        db = self.session
        if actual is not None and (type(actual) is not int or actual < 0):
            raise BudgetUnavailable
        try:
            async with db.begin():
                req = await locked_request(db, self.request_id)
                existing = await db.get(Attempt, attempt.id)
                if existing is not None:
                    if (existing.request_id != req.id or existing.status != attempt.status
                            or existing.attempt_number != attempt.attempt_number
                            or existing.model_name != attempt.model_name):
                        raise BudgetUnavailable
                    return False
                window = req.budget_window_start
                if window is not None and window.tzinfo is None:
                    window = window.replace(tzinfo=timezone.utc)
                if (hold != self.hold or req.id != hold.request_id or req.team_id != hold.team_id
                        or attempt.request_id != req.id or req.status != "started"
                        or req.reserved_attempt_id != hold.owner or req.reserved_inr != hold.cost
                        or (hold.owner is not None and attempt.id != hold.owner)
                        or req.reserved_tokens != hold.tokens or window != hold.window):
                    raise BudgetUnavailable
                charged = hold.tokens if actual is None else actual
                attempt.usd_to_inr = hold.rate
                attempt.usage_estimated = actual is None or (actual > 0 and attempt.total_cost_usd is None)
                if attempt.total_cost_usd is not None:
                    attempt.total_cost_inr = rupees(attempt.total_cost_usd, hold.rate)
                else:
                    attempt.total_cost_inr = Decimal(0) if actual == 0 else hold.cost
                result = await db.execute(
                    update(Bucket).where(
                        Bucket.team_id == req.team_id,
                        Bucket.window_start == req.budget_window_start,
                        Bucket.reserved_tokens >= req.reserved_tokens,
                        Bucket.reserved_inr >= req.reserved_inr,
                    ).values(
                        reserved_tokens=Bucket.reserved_tokens - req.reserved_tokens,
                        consumed_tokens=Bucket.consumed_tokens + charged,
                        reserved_inr=Bucket.reserved_inr - req.reserved_inr,
                        consumed_inr=Bucket.consumed_inr + attempt.total_cost_inr,
                    ).returning(Bucket.team_id).execution_options(synchronize_session=False)
                )
                if result.one_or_none() is None:
                    raise BudgetUnavailable
                req.reserved_tokens = 0
                req.reserved_inr = 0
                req.reserved_attempt_id = None
                req.budget_window_start = None
                db.add(attempt)
                if terminal:
                    req.status = attempt.status
                    req.status_code = 200 if attempt.status == "completed" or req.stream else attempt.status_code
                    req.ended_at = attempt.ended_at
                    req.request_latency_ms = attempt.request_latency_ms
            self.finalized = terminal
            self.hold = None
            return True
        except (SQLAlchemyError, PostgresError, OSError) as exc:
            raise BudgetUnavailable from exc
