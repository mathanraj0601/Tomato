from uuid import UUID

TEAM_RPM_TTL_SECONDS = 120


def model_retry_key(model_name: str) -> str:
    return f"tomato:model:{model_name}:retry-after"


def team_rpm_key(team_id: UUID, minute: int) -> str:
    return f"tomato:team:{team_id}:rpm:{minute}"
