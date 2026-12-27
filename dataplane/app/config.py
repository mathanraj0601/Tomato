import os
from math import isfinite
from pathlib import Path
from urllib.parse import urlsplit

from dotenv import load_dotenv


def database_url() -> str:
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", interpolate=False)
    value = os.getenv("POSTGRES_DATABASE_CONNECTION_STRING")
    if not value:
        raise RuntimeError("POSTGRES_DATABASE_CONNECTION_STRING is required")
    return value.replace("postgresql+asyncpg://", "postgresql://", 1)


def topic_filter_settings() -> tuple[str, str, str, float, float] | None:
    base_url = os.getenv("TOPIC_EMBEDDING_BASE_URL")
    key = os.getenv("TOPIC_EMBEDDING_API_KEY")
    model = os.getenv("TOPIC_EMBEDDING_MODEL")
    threshold = os.getenv("TOPIC_SIMILARITY_THRESHOLD")
    if not base_url or not key or not model or not threshold:
        return None
    endpoint = urlsplit(base_url)
    if (endpoint.hostname or "").endswith(".ai.azure.com") and endpoint.path in ("", "/"):
        base_url = endpoint._replace(path="/openai/v1/").geturl()
    timeout = float(os.getenv("TOPIC_TIMEOUT_SECONDS", "5"))
    if not -1 <= float(threshold) <= 1 or not isfinite(timeout) or timeout <= 0:
        raise ValueError("Invalid topic similarity threshold or timeout")
    return base_url, key, model, float(threshold), timeout


def default_policy():
    policy = os.getenv("AUTO_ROUTING_POLICY", "quality").strip().lower()
    if policy not in {"quality", "speed", "cheapest"}:
        raise ValueError("Invalid AUTO_ROUTING_POLICY")
    return policy
