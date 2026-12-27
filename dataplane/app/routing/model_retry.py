"""Share provider Retry-After delays across requests for the same model."""

import asyncio
import logging
from math import ceil

from app.redis import RedisClient, RedisUnavailable, execute_batch
from app.redis_constants import model_retry_key

logger = logging.getLogger(__name__)
REDIS_TIMEOUT_SECONDS = 1


class ModelRetryPending(Exception):
    def __init__(self, seconds: int):
        self.seconds = seconds
        super().__init__("Model temporarily unavailable. Retry later.")


async def get_blocked_models(
    client: RedisClient | None,
    model_names: list[str],
) -> dict[str, int]:
    if client is None or not model_names:
        return {}

    commands = [["PTTL", model_retry_key(name)] for name in model_names]
    try:
        async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
            delays = await execute_batch(client, commands)
    except (RedisUnavailable, TimeoutError):
        logger.warning("Could not check model retry delays")
        return {}

    blocked = {}
    for name, ttl_ms in zip(model_names, delays, strict=True):
        if type(ttl_ms) is int and ttl_ms >= 0:
            blocked[name] = max(1, ceil(ttl_ms / 1000))
    return blocked


async def check_model_retry(client: RedisClient | None, model: str) -> None:
    blocked = await get_blocked_models(client, [model])
    if model in blocked:
        raise ModelRetryPending(blocked[model])


async def save_model_retry(client: RedisClient | None, model: str, seconds: int) -> None:
    if client is None:
        return

    key = model_retry_key(model)
    # Concurrent failures may extend an existing delay but must never shorten it.
    commands = [
        ["SET", key, "1", "EX", seconds, "NX"],
        ["EXPIRE", key, seconds, "GT"],
    ]
    try:
        async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
            await execute_batch(client, commands)
    except (RedisUnavailable, TimeoutError):
        logger.warning("Could not save retry delay for %s", model)
