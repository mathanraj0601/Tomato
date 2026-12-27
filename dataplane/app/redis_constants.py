from uuid import UUID

TEAM_RPM_TTL_SECONDS = 120


def team_rpm_key(team_id: UUID, minute: int) -> str:
    return f"tomato:team:{team_id}:rpm:{minute}"
