import os

import httpx
from fastapi import Request

RedisClient = httpx.AsyncClient


class RedisUnavailable(Exception):
    pass


def redis_client() -> httpx.AsyncClient | None:
    url = os.getenv("UPSTASH_REDIS_REST_URL")
    token = os.getenv("UPSTASH_REDIS_REST_TOKEN")
    if not url or not token or not url.startswith("https://"):
        return None
    return httpx.AsyncClient(
        base_url=url, headers={"Authorization": f"Bearer {token}"}, timeout=5
    )


def get_redis(request: Request) -> RedisClient | None:
    return request.app.state.redis


async def execute_batch(client: RedisClient | None, commands: list[list]) -> list:
    if client is None:
        raise RedisUnavailable

    # Run both commands in one transaction. Never retry an ambiguous increment.
    try:
        response = await client.post("/multi-exec", json=commands)
        response.raise_for_status()
        data = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise RedisUnavailable from exc

    if not isinstance(data, list) or len(data) != len(commands):
        raise RedisUnavailable
    if any(not isinstance(item, dict) or "error" in item for item in data):
        raise RedisUnavailable
    return [item.get("result") for item in data]


async def increment_with_expiry(client: RedisClient | None, key: str, ttl: int) -> int:
    count, expiry = await execute_batch(client, [["INCR", key], ["EXPIRE", key, ttl, "NX"]])
    if type(count) is not int or count < 1 or expiry not in (0, 1):
        raise RedisUnavailable
    return count
