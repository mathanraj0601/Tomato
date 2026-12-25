import hashlib
import secrets

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Team
from app.schemas import TeamContext


def generate_api_key() -> str:
    return "sk-tomato-" + secrets.token_urlsafe(32)


def hash_api_key(api_key: str) -> str:
    return hashlib.sha256(api_key.encode()).hexdigest()


async def authenticate_team(api_key: str, session: AsyncSession) -> TeamContext | None:
    if not api_key:
        return None
    result = await session.execute(
        select(Team.id.label("team_id"), Team.rpm, Team.monthly_budget)
        .where(Team.api_key_hash == hash_api_key(api_key))
    )
    row = result.mappings().one_or_none()
    return TeamContext.model_validate(row) if row else None
