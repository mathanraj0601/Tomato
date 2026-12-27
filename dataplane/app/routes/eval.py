from uuid import uuid4

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_session
from app.routes.teams import admin, issue_team
from app.routing.registry import provider_names
from app.schemas import EvalTeam, TeamCreate

router = APIRouter(prefix="/api/eval", dependencies=[Depends(admin)])


@router.post("/team")
async def create_eval_team(request: Request, response: Response, settings: EvalTeam,
                           session: AsyncSession = Depends(get_session)):
    team = await issue_team(TeamCreate(
        name=f"eval-{uuid4().hex}", rpm=settings.rpm, hourly_budget_inr=settings.budget_inr,
        hourly_token_limit=settings.hourly_token_limit,
        blocked_topics=settings.blocked_topics,
    ), request, session)
    response.headers["Cache-Control"] = "no-store"
    return {"api_key": team.api_key}


@router.get("/providers")
async def providers():
    return {"providers": provider_names()}
