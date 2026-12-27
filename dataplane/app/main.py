import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.database import build_engine
from app.semantic_cache import cache_lifespan
from app.routing.models import config
from app.routes.eval import router as eval_router
from app.blocked_topics.helper import build_topic_filter
from app.redis import redis_client
from app.routing.registry import initialize_models, close_models
from app.routes.chat import router as chat_router
from app.routes.teams import router as teams_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = build_engine()
    app.state.redis = redis_client()
    app.state.topic_filter = None
    try:
        app.state.topic_filter = build_topic_filter()
        initialize_models()
        async with cache_lifespan() as cache:
            app.state.semantic_cache = cache
            yield
    finally:
        if app.state.topic_filter is not None:
            await app.state.topic_filter.client.close()
        await close_models()
        if app.state.redis is not None:
            await app.state.redis.aclose()
        await app.state.engine.dispose()


def create_app():
    app = FastAPI(title="Tomato", lifespan=lifespan)
    app.include_router(teams_router)
    app.include_router(chat_router)
    app.state.eval_enabled = os.getenv("TOMATO_EVAL_ENABLED", str(config.get("TOMATO_EVAL_ENABLED", ""))).strip().lower() == "true"
    if app.state.eval_enabled:
        app.include_router(eval_router)
    return app


app = create_app()
