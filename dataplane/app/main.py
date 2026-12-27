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
        async with cache_lifespan(app.state.redis, app.state.topic_filter) as cache:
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

    @app.get("/health")
    async def health():
        return {"status": "healthy"}

    app.include_router(teams_router)
    app.include_router(chat_router)
    eval_setting = os.getenv("TOMATO_EVAL_ENABLED", config.get("TOMATO_EVAL_ENABLED") or "")
    # Evaluation routes allow unauthenticated key creation.
    on_vercel = os.getenv("VERCEL") == "1" or os.getenv("VERCEL_ENV") in {"preview", "production"}
    app.state.eval_enabled = not on_vercel and eval_setting.strip().lower() == "true"
    if app.state.eval_enabled:
        app.include_router(eval_router)
    return app


app = create_app()
