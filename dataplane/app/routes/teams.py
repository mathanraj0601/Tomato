from asyncpg import PostgresError
from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import generate_api_key, hash_api_key
from app.database import get_session
from app.models import Team
from app.schemas import TeamCreate, TeamCreated

router = APIRouter()


@router.post("/v1/teams", status_code=201)
async def create_team(
    body: TeamCreate, response: Response, session: AsyncSession = Depends(get_session)
) -> TeamCreated:
    key = generate_api_key()
    team = Team(**body.model_dump(), api_key_hash=hash_api_key(key))
    session.add(team)
    try:
        await session.commit()
    except (SQLAlchemyError, PostgresError, OSError) as exc:
        await session.rollback()
        raise HTTPException(503, "Team creation unavailable") from exc

    response.headers["Cache-Control"] = "no-store"
    return TeamCreated(**body.model_dump(), id=team.id, api_key=key)
