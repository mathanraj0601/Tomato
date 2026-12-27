from types import SimpleNamespace
from fastapi import FastAPI

from app.routes.chat import require_team, router

app = FastAPI()
app.include_router(router)
app.dependency_overrides[require_team] = lambda: SimpleNamespace(team_id="team-a", blocked_topics=[])

from app.database import get_session
app.dependency_overrides[get_session] = lambda: None

from app.redis import get_redis
app.dependency_overrides[get_redis] = lambda: None
