import os
from pathlib import Path

from dotenv import load_dotenv


def database_url() -> str:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", interpolate=False)
    value = os.getenv("POSTGRES_DATABASE_CONNECTION_STRING")
    if not value:
        raise RuntimeError("POSTGRES_DATABASE_CONNECTION_STRING is required")
    return value.replace("postgresql+asyncpg://", "postgresql://", 1)
