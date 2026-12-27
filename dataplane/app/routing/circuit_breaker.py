import logging
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from math import ceil

from app.redis import RedisClient, RedisUnavailable, execute_batch

logger = logging.getLogger(__name__)


class CircuitOpen(Exception):
    def __init__(self, seconds: int):
        self.seconds = seconds
        super().__init__("Eligible models are temporarily rate limited.")


def retry_after(value: str | None) -> int | None:
    if not value:
        return None
    value = value.strip()
    try:
        if value.isascii() and value.isdecimal():
            seconds = int(value)
        else:
            when = parsedate_to_datetime(value)
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
            seconds = ceil((when - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None
    return seconds if 0 < seconds <= 2**31 - 1 else None


def health_key(model: str) -> str:
    return f"router:unhealthy-model:{model}"


class CircuitBreaker:
    def __init__(self, client: RedisClient | None):
        self.client = client

    async def blocked(self, models) -> dict[str, int]:
        names = list(models)
        if not names or self.client is None:
            return {}
        try:
            values = await execute_batch(self.client, [["PTTL", health_key(n)] for n in names])
        except RedisUnavailable:
            logger.warning("Model health lookup failed")
            return {}
        blocked = {}
        for name, ttl in zip(names, values, strict=True):
            if type(ttl) is not int or ttl < -2:
                logger.warning("Invalid model health response")
            elif ttl == -1:
                logger.error("Model cooldown has no expiry: %s", name)
                blocked[name] = 60
            elif ttl >= 0:
                blocked[name] = max(1, ceil(ttl / 1000))
        return blocked

    async def open(self, model: str, seconds: int):
        key = health_key(model)
        try:
            # Set a missing key or extend a shorter cooldown without a read race.
            await execute_batch(self.client, [
                ["SET", key, "1", "EX", seconds, "NX"],
                ["EXPIRE", key, seconds, "GT"],
            ])
        except RedisUnavailable:
            logger.warning("Could not publish model cooldown for %s", model)
