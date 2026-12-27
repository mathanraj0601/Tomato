import os
import secrets
from datetime import datetime, timezone, timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import generate_api_key, hash_api_key
from app.database import get_session
from app.blocked_topics.repository import prepare_topics, assign_topics
from app.models import ChatRequest, Team, TeamHourlyBudget
from app.semantic_cache import cache_distance_threshold
from app.hourly_budget import database_now
from app.routing.registry import MODEL_REGISTRY
from app.schemas import TeamCreate, TeamCreated


def admin(response: Response, credentials: HTTPBasicCredentials = Depends(HTTPBasic())) -> str:
    username = os.getenv("TOMATO_ADMIN_USERNAME", "admin")
    password = os.getenv("TOMATO_ADMIN_PASSWORD")
    if not password:
        raise HTTPException(503, "Admin access is not configured")
    matches = secrets.compare_digest(credentials.password.encode(), password.encode())
    if not matches or credentials.username != username:
        raise HTTPException(401, "Incorrect username or password")
    response.headers["Cache-Control"] = "no-store"
    return username


router = APIRouter(dependencies=[Depends(admin)])


@router.post("/v1/teams", status_code=201)
async def create_team(body: TeamCreate, request: Request,
                      session: AsyncSession = Depends(get_session)) -> TeamCreated:
    return await issue_team(body, request, session)


async def issue_team(body: TeamCreate, request: Request, session: AsyncSession) -> TeamCreated:
    key = generate_api_key()
    team = Team(**body.model_dump(), api_key_hash=hash_api_key(key), key_last4=key[-4:])
    try:
        if body.blocked_topics:
            policy = getattr(request.app.state, "topic_filter", None)
            prepared = await prepare_topics(session, body.blocked_topics, policy)
        session.add(team)
        if body.blocked_topics:
            await session.flush()
            await assign_topics(session, team.id, body.blocked_topics, policy, prepared)
        await session.commit()
    except Exception as exc:
        await session.rollback()
        raise HTTPException(503, "Team creation unavailable") from exc
    return TeamCreated(**body.model_dump(), id=team.id, api_key=key)


def summary(team: Team):
    return {
        "id": team.id, "name": team.name, "rpm": team.rpm,
        "routing_policy": team.routing_policy, "hourly_budget_inr": team.hourly_budget_inr,
        "hourly_token_limit": team.hourly_token_limit,
        "masked_key": "sk-tomato-****" + (team.key_last4 or ""),
        "blocked_topics": team.blocked_topics, "created_at": team.created_at,
        "revoked_at": team.revoked_at, "status": "revoked" if team.revoked_at else "active",
    }


@router.get("/v1/teams")
async def list_teams(session: AsyncSession = Depends(get_session)):
    window = (await database_now(session)).replace(minute=0, second=0, microsecond=0)
    rows = await session.execute(
        select(Team, TeamHourlyBudget).outerjoin(
            TeamHourlyBudget, (TeamHourlyBudget.team_id == Team.id)
            & (TeamHourlyBudget.window_start == window)
        ).order_by(Team.created_at.desc(), Team.id)
    )
    return [budget_summary(team, bucket, window) for team, bucket in rows]


def budget_summary(team, bucket, window):
    limit = bucket.token_limit if bucket else team.hourly_token_limit
    used = bucket.consumed_tokens if bucket else 0
    held = bucket.reserved_tokens if bucket else 0
    cap = bucket.budget_inr if bucket else team.hourly_budget_inr
    spent = bucket.consumed_inr if bucket else 0
    pending = bucket.reserved_inr if bucket else 0
    return {**summary(team), "hourly_budget": {
        "window_start": window,
        "resets_at": window + timedelta(hours=1),
        "budget_inr": cap, "consumed_inr": spent, "reserved_inr": pending,
        "available_inr": None if cap is None else max(0, cap - spent - pending),
        "token_limit": limit,
        "consumed_tokens": used,
        "reserved_tokens": held,
        "available_tokens": None if limit is None else max(0, limit - used - held),
    }}


class Revoke(BaseModel):
    confirm_name: str


@router.post("/v1/teams/{team_id}/revoke")
async def revoke(team_id: UUID, body: Revoke, actor: str = Depends(admin),
                 session: AsyncSession = Depends(get_session)):
    team = await session.get(Team, team_id, with_for_update=True)
    if team is None:
        raise HTTPException(404, "Team not found")
    if body.confirm_name != team.name:
        raise HTTPException(422, "Team name must match exactly")
    if team.revoked_at is None:
        team.revoked_at = datetime.now(timezone.utc)
        team.revoked_by = actor
        await session.flush()
        await session.refresh(team)
        await session.commit()
    return summary(team)


@router.get("/v1/dashboard")
async def cache_dashboard(session: AsyncSession = Depends(get_session)):
    now = await database_now(session)
    windows = {
        "last_1_hour": timedelta(hours=1),
        "last_4_hours": timedelta(hours=4),
        "last_24_hours": timedelta(hours=24),
        "last_31_days": timedelta(days=31),
    }
    cache_hit = ChatRequest.cache_status == "HIT"
    columns = []
    for name, duration in windows.items():
        in_window = ChatRequest.started_at >= now - duration
        columns.extend([
            func.count().filter(in_window).label(f"{name}_requests"),
            func.count().filter(in_window, cache_hit).label(f"{name}_hits"),
        ])

    query = select(*columns).where(
        ChatRequest.started_at.between(now - max(windows.values()), now)
    )
    totals = (await session.execute(query)).mappings().one()
    try:
        threshold = cache_distance_threshold()
    except ValueError:
        threshold = None

    dashboard = {"as_of": now, "distance_threshold": threshold}
    for name in windows:
        dashboard[name] = {
            "requests": totals[f"{name}_requests"],
            "hits": totals[f"{name}_hits"],
        }
    return dashboard


@router.get("/v1/models")
async def models(session: AsyncSession = Depends(get_session)):
    assigned = await session.scalar(
        select(func.sum(Team.rpm)).where(Team.revoked_at.is_(None))
    ) or 0
    fields = ("supports_tool_calling", "supports_streaming", "input_price_per_million",
              "output_price_per_million", "cached_input_price_per_million")
    items = []
    total = 0
    for name, entry in MODEL_REGISTRY.items():
        enabled = entry.get("client") is not None
        items.append({"id": name, "provider": entry.get("provider", "Azure Foundry"),
                      "enabled": enabled, **{field: entry.get(field) for field in fields}})
        if enabled and total is not None:
            total = total + entry["rpm"] if entry.get("rpm") else None
    return {"models": items, "total_rpm": total, "assigned_rpm": assigned,
            "available_rpm": max(0, total - assigned) if total is not None else None}
