"""Sequential per-request holds. All provider I/O occurs outside these transactions."""

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from math import ceil
from uuid import UUID

from asyncpg import PostgresError
from sqlalchemy import func, literal, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Attempt, ChatRequest, Team, TeamHourlyBudget
from app.routing.context_window import TokenLimitError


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
    has_budget_limit: bool
    cost: Decimal
    rate: Decimal
    owner: UUID | None


def exchange_rate() -> Decimal:
    try:
        rate = Decimal(os.getenv("USD_TO_INR_RATE", "90"))
        if not rate.is_finite() or not 0 < rate < 10**8:
            raise BudgetUnavailable
        if rate != rate.quantize(Decimal("1e-8")):
            raise BudgetUnavailable
        return rate
    except InvalidOperation as exc:
        raise BudgetUnavailable from exc


def usd_to_inr(usd: Decimal | int | float, *, rate: Decimal | None = None) -> Decimal:
    """Convert USD using the configured rate or the rate locked at reservation."""
    if rate is None:
        rate = exchange_rate()

    amount = Decimal(str(usd))
    if not amount.is_finite() or amount < 0 or not rate.is_finite() or rate <= 0:
        raise BudgetUnavailable

    inr = amount * rate
    if inr >= 10**10:
        raise BudgetUnavailable
    return inr.quantize(Decimal("1e-10"), rounding=ROUND_CEILING)


async def locked_request(session: AsyncSession, request_id: UUID) -> ChatRequest:
    # Lock the request before its hourly bucket, even if the ORM already loaded it.
    statement = (
        select(ChatRequest)
        .where(ChatRequest.id == request_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    return (await session.scalars(statement)).one()


async def database_now(session: AsyncSession) -> datetime:
    if session.get_bind().dialect.name == "postgresql":
        timestamp = await session.scalar(func.clock_timestamp())
        return timestamp.astimezone(timezone.utc)
    return datetime.now(timezone.utc)


async def _ensure_hourly_bucket(session: AsyncSession, team_id: UUID, window: datetime):
    """Use the team's limits at the first request of the hour."""
    team_limits = select(
        Team.id,
        literal(window),
        Team.hourly_token_limit,
        Team.hourly_budget_inr,
    ).where(Team.id == team_id)

    statement = (
        insert(TeamHourlyBudget)
        .from_select(["team_id", "window_start", "token_limit", "budget_inr"], team_limits)
        .on_conflict_do_nothing(index_elements=["team_id", "window_start"])
    )
    await session.execute(statement)


async def _reserve_in_bucket(session, team_id, window, tokens, cost_inr):
    """Check both limits and reserve both amounts in one atomic update."""
    available_tokens = (
        TeamHourlyBudget.token_limit
        - TeamHourlyBudget.consumed_tokens
        - TeamHourlyBudget.reserved_tokens
    )
    available_inr = (
        TeamHourlyBudget.budget_inr
        - TeamHourlyBudget.consumed_inr
        - TeamHourlyBudget.reserved_inr
    )

    statement = (
        update(TeamHourlyBudget)
        .where(
            TeamHourlyBudget.team_id == team_id,
            TeamHourlyBudget.window_start == window,
            TeamHourlyBudget.token_limit.is_(None) | (available_tokens >= tokens),
            TeamHourlyBudget.budget_inr.is_(None) | (available_inr >= cost_inr),
        )
        .values(
            reserved_tokens=TeamHourlyBudget.reserved_tokens + tokens,
            reserved_inr=TeamHourlyBudget.reserved_inr + cost_inr,
        )
        .returning(TeamHourlyBudget.token_limit, TeamHourlyBudget.budget_inr)
        .execution_options(synchronize_session=False)
    )
    result = await session.execute(statement)
    return result.one_or_none()


async def _budget_denial(session, team_id, window, now, tokens) -> BudgetExceeded:
    available_tokens = (
        TeamHourlyBudget.token_limit
        - TeamHourlyBudget.consumed_tokens
        - TeamHourlyBudget.reserved_tokens
    )
    token_denied = await session.scalar(
        select(available_tokens < tokens).where(
            TeamHourlyBudget.team_id == team_id,
            TeamHourlyBudget.window_start == window,
        )
    )
    next_hour = window + timedelta(hours=1)
    return BudgetExceeded(
        retry_after=ceil((next_hour - now).total_seconds()),
        unit="token" if token_denied else "inr",
    )


def _validate_duplicate(existing: Attempt, attempt: Attempt, request_id: UUID):
    if (
        existing.request_id != request_id
        or existing.status != attempt.status
        or existing.attempt_number != attempt.attempt_number
        or existing.model_name != attempt.model_name
    ):
        raise BudgetUnavailable


def _apply_usage(attempt: Attempt, hold: Hold, actual_tokens: int | None) -> int:
    """Use the reserved estimate for unknown usage and release confirmed zero usage."""
    attempt.usd_to_inr = hold.rate
    attempt.usage_estimated = actual_tokens is None or (
        actual_tokens > 0 and attempt.total_cost_usd is None
    )

    if attempt.total_cost_usd is not None:
        attempt.total_cost_inr = usd_to_inr(attempt.total_cost_usd, rate=hold.rate)
    elif actual_tokens == 0:
        attempt.total_cost_inr = Decimal(0)
    else:
        attempt.total_cost_inr = hold.cost

    return hold.tokens if actual_tokens is None else actual_tokens


async def _settle_bucket(session, request, charged_tokens, charged_inr):
    statement = (
        update(TeamHourlyBudget)
        .where(
            TeamHourlyBudget.team_id == request.team_id,
            TeamHourlyBudget.window_start == request.budget_window_start,
            TeamHourlyBudget.reserved_tokens >= request.reserved_tokens,
            TeamHourlyBudget.reserved_inr >= request.reserved_inr,
        )
        .values(
            reserved_tokens=TeamHourlyBudget.reserved_tokens - request.reserved_tokens,
            consumed_tokens=TeamHourlyBudget.consumed_tokens + charged_tokens,
            reserved_inr=TeamHourlyBudget.reserved_inr - request.reserved_inr,
            consumed_inr=TeamHourlyBudget.consumed_inr + charged_inr,
        )
        .returning(TeamHourlyBudget.team_id)
        .execution_options(synchronize_session=False)
    )
    result = await session.execute(statement)
    if result.one_or_none() is None:
        raise BudgetUnavailable

    request.reserved_tokens = 0
    request.reserved_inr = 0
    request.reserved_attempt_id = None
    request.budget_window_start = None


def _finalize_request(request: ChatRequest, attempt: Attempt):
    request.status = attempt.status
    request.status_code = attempt.status_code
    if attempt.status == "completed" or request.stream:
        request.status_code = 200
    request.ended_at = attempt.ended_at
    request.request_latency_ms = attempt.request_latency_ms


class HourlyBudget:
    def __init__(self, session: AsyncSession, request_id: UUID):
        self.session = session
        self.request_id = request_id
        self.hold: Hold | None = None
        self.finalized = False

    async def reserve(
        self,
        tokens: int,
        *,
        supported: bool = True,
        estimated_usd: Decimal | None = None,
        owner: UUID | None = None,
    ) -> Hold:

        # duplicated prevent on retries and after completion
        if tokens < 1 or self.hold is not None or self.finalized:
            raise BudgetUnavailable
    
        rate = exchange_rate()
        cost_inr = Decimal(0)
        if estimated_usd is not None:
            cost_inr = usd_to_inr(estimated_usd, rate=rate)

        has_budget_limit = False
        denial = None
        try:
            async with self.session.begin():
                request = await locked_request(self.session, self.request_id)
                if request.status != "started" or request.reserved_tokens:
                    raise BudgetUnavailable

                team_id = request.team_id
                now = await database_now(self.session)
                window = now.replace(minute=0, second=0, microsecond=0)
                await _ensure_hourly_bucket(self.session, team_id, window)
                limits = await _reserve_in_bucket(
                    session=self.session,
                    team_id=team_id,
                    window=window,
                    tokens=tokens,
                    cost_inr=cost_inr,
                )

                if limits is None:
                    denial = await _budget_denial(self.session, team_id, window, now, tokens)
                else:
                    has_budget_limit = (
                        limits.token_limit is not None
                        or limits.budget_inr is not None
                    )
                    if limits.budget_inr is not None and estimated_usd is None:
                        raise BudgetUnavailable
                    if has_budget_limit and not supported:
                        raise TokenLimitError("Cannot estimate tokens for this request.")

                    request.reserved_tokens = tokens
                    request.reserved_inr = cost_inr
                    request.reserved_attempt_id = owner
                    request.budget_window_start = window
        except (SQLAlchemyError, PostgresError, OSError) as exc:
            raise BudgetUnavailable from exc

        # Commit the hourly limits even when the first request is denied.
        if denial is not None:
            raise denial

        self.hold = Hold(
            request_id=self.request_id,
            team_id=team_id,
            window=window,
            tokens=tokens,
            has_budget_limit=has_budget_limit,
            cost=cost_inr,
            rate=rate,
            owner=owner,
        )
        return self.hold

    def _validate_hold(self, request: ChatRequest, hold: Hold, attempt: Attempt):
        if hold != self.hold or request.status != "started":
            raise BudgetUnavailable
        if request.id != hold.request_id or request.team_id != hold.team_id:
            raise BudgetUnavailable
        if attempt.request_id != request.id or request.reserved_attempt_id != hold.owner:
            raise BudgetUnavailable
        if hold.owner is not None and attempt.id != hold.owner:
            raise BudgetUnavailable

        window = request.budget_window_start
        if window is not None and window.tzinfo is None:
            window = window.replace(tzinfo=timezone.utc)

        if (
            window != hold.window
            or request.reserved_tokens != hold.tokens
            or request.reserved_inr != hold.cost
        ):
            raise BudgetUnavailable

    async def settle(
        self,
        hold: Hold,
        attempt: Attempt,
        actual: int | None,
        *,
        terminal: bool = False,
        cache_status: str = "BYPASS",
    ) -> bool:
        """Settle one attempt. Repeated settlement of the same attempt returns False."""
        if actual is not None and (type(actual) is not int or actual < 0):
            raise BudgetUnavailable

        try:
            async with self.session.begin():
                request = await locked_request(self.session, self.request_id)
                existing = await self.session.get(Attempt, attempt.id)
                if existing is not None:
                    _validate_duplicate(existing, attempt, request.id)
                    return False

                self._validate_hold(request, hold, attempt)
                charged_tokens = _apply_usage(attempt, hold, actual)
                await _settle_bucket(
                    session=self.session,
                    request=request,
                    charged_tokens=charged_tokens,
                    charged_inr=attempt.total_cost_inr,
                )
                self.session.add(attempt)
                if terminal:
                    request.cache_status = cache_status
                    _finalize_request(request, attempt)
        except (SQLAlchemyError, PostgresError, OSError) as exc:
            raise BudgetUnavailable from exc

        self.finalized = terminal
        self.hold = None
        return True
