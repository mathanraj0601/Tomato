from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.database import build_engine
from app.routes.teams import router


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.engine = build_engine()
    try:
        yield
    finally:
        await app.state.engine.dispose()


app = FastAPI(title="Tomato", lifespan=lifespan)
app.include_router(router)
