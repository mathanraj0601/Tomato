import time

from app.redis import RedisClient, increment_with_expiry
from app.redis_constants import TEAM_RPM_TTL_SECONDS, team_rpm_key
from app.schemas import TeamContext


async def check_rate_limit(client: RedisClient | None, team: TeamContext, minute: int) -> bool:
    key = team_rpm_key(team.team_id, minute)
    count = await increment_with_expiry(client, key, TEAM_RPM_TTL_SECONDS)
    return count <= team.rpm


def current_minute() -> int:
    return int(time.time() // 60)
