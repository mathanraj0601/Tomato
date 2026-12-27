from uuid import UUID

TEAM_RPM_TTL_SECONDS = 120


def model_retry_key(model_name: str) -> str:
    return f"tomato:model:{model_name}:retry-after"


def team_rpm_key(team_id: UUID, minute: int) -> str:
    return f"tomato:team:{team_id}:rpm:{minute}"


def semantic_index_key(scope: str, window: int) -> str:
    return f"tomato:semantic:index:{scope}:{window}"


def semantic_response_key(scope: str, entry_id: str) -> str:
    return f"tomato:semantic:response:{scope}:{entry_id}"
