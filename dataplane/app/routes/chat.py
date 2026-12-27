import asyncio
import time
from uuid import UUID, uuid4

from app.hourly_budget import HourlyBudget

from anyio import CancelScope
from app.routing.transactions import RequestTransactions, start_request, finish_request

from asyncpg import PostgresError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from app.schemas import TeamContext
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.routing.circuit_breaker import CircuitBreaker
from app.routing.completion import complete
from app.routing.model_metrics import MetricsLoader
from app.routing.registry import provider_names
from app.auth import resolve_team
from app.database import get_session
from app.rate_limit import check_rate_limit, current_minute
from app.redis import RedisClient, RedisUnavailable, get_redis

router = APIRouter()
bearer = HTTPBearer(auto_error=False)


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401,
        detail="Missing or invalid API key",
        headers={"WWW-Authenticate": "Bearer"},
    )


def _require_api_key(credentials: HTTPAuthorizationCredentials | None) -> str:
    if not credentials:
        raise _unauthorized()
    return credentials.credentials


def _enforce_rpm_limit(allowed: bool, minute: int) -> None:
    if not allowed:
        retry = max(1, (minute + 1) * 60 - int(time.time()))
        raise HTTPException(
            status_code=429,
            detail="RPM: You have reached the request per minute limit.",
            headers={"Retry-After": str(retry)},
        )


async def require_team(
    client: RedisClient | None = Depends(get_redis),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    session: AsyncSession = Depends(get_session),
) -> TeamContext:
    api_key = _require_api_key(credentials)
    minute = current_minute()
    try:
        # Release the database connection before Redis and long provider streams.
        async with session.begin():
            team = await resolve_team(session, api_key)
        if team is None:
            raise _unauthorized()
        allowed = await check_rate_limit(client, team, minute)
    except (SQLAlchemyError, PostgresError, OSError, RedisUnavailable, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Authentication unavailable",
        ) from exc

    _enforce_rpm_limit(allowed, minute)
    return team


async def track_request(
    body: dict | None = None,
    team: TeamContext = Depends(require_team),
    session: AsyncSession = Depends(get_session),
):
    payload = body or {}
    model = payload.get("model")
    history = RequestTransactions(
        request_id=uuid4().hex,
        team_id=str(team.team_id),
        requested_model=model if isinstance(model, str) else "",
        stream=payload.get("stream") is True,
        started=time.perf_counter(),
    )
    if session is not None:
        history.budget = HourlyBudget(
            session=session,
            request_id=UUID(hex=history.request_id),
        )
    try:
        await start_request(session, history)
    except (SQLAlchemyError, PostgresError, OSError) as exc:
        raise HTTPException(
            status_code=503,
            detail="Request tracking unavailable",
        ) from exc

    # Request-scoped dependencies exit after the streaming body is consumed.
    status = "interrupted"
    try:
        yield history
        if history.status_code != 200:
            status = "failed"
        elif history.cache_hit or (history.attempts and history.attempts[-1].status == "completed"):
            status = "completed"
    except (asyncio.CancelledError, GeneratorExit):
        raise
    except Exception:
        status = "failed"
        raise
    finally:
        with CancelScope(shield=True):
            await finish_request(session, history, status)


@router.post("/v1/chat/completions")
async def chat_completions(
    request: Request,
    body: dict | None = None,
    history: RequestTransactions = Depends(track_request),
    team: TeamContext = Depends(require_team),
    session: AsyncSession = Depends(get_session),
    client: RedisClient | None = Depends(get_redis),
) -> Response:
    metrics = None
    if session is not None:
        metrics = MetricsLoader(
            session=session,
            client=client,
        )

    history.routing_policy = getattr(team, "routing_policy", None)
    if getattr(request.app.state, "eval_enabled", False):
        action, separator, provider = request.headers.get("X-Tomato-Chaos", "").partition("=")
        if action == "fail-provider" and separator and provider in provider_names():
            history.fail_provider = provider
    response = await complete(
        body=body or {},
        transactions=history,
        metrics=metrics,
        breaker=CircuitBreaker(client=client),
        redis=client,
        topics=team.blocked_topics,
        topic_filter=getattr(request.app.state, "topic_filter", None),
        vector_session=session,
    )
    history.status_code = response.status_code
    return response
