"""Request-scoped semantic response cache backed by bounded Upstash lists."""
import asyncio
import hashlib
import json
import math
import os
import time
from dataclasses import dataclass

from app.blocked_topics.helper import TopicFilter, normalize
from app.redis import RedisClient, RedisUnavailable, execute_batch

MAX_ENTRIES = 12
MAX_BYTES = 65_536
REDIS_TIMEOUT_SECONDS = 1
MESSAGE_FIELDS = {"role", "content", "name"}
MESSAGE_ROLES = ("system", "developer", "user", "assistant")
NON_TEXT_FIELDS = ("tool_calls", "function_call", "refusal", "audio")
PARAMETERS = {
    "messages", "model", "temperature", "top_p", "stream", "fallback", "n",
    "max_tokens", "max_completion_tokens", "stop", "frequency_penalty",
    "presence_penalty", "seed", "user", "logit_bias",
}


def _has_text(message: dict) -> bool:
    content = message.get("content")
    return isinstance(content, str) and bool(content.strip())


def eligible(body: dict) -> bool:
    if body.get("stream") or body.get("n", 1) != 1:
        return False
    if body.keys() - PARAMETERS:
        return False

    messages = body.get("messages")
    if not messages or messages[-1].get("role") != "user":
        return False

    for message in messages:
        if message.keys() - MESSAGE_FIELDS:
            return False
        if message.get("role") not in MESSAGE_ROLES:
            return False
        if not _has_text(message):
            return False

    return True


def context_key(body: dict, team_id: str, model: str, version: str) -> str:
    # The embedding captures the last prompt. The key captures its context.
    messages = body["messages"]
    last_metadata = messages[-1].copy()
    last_metadata.pop("content", None)

    # Keep caller parameters nested so they cannot overwrite trusted identifiers.
    context = {
        "team": team_id,
        "resolved_model": model,
        "embedding_version": version,
        "body": {**body, "messages": messages[:-1]},
        "last_metadata": last_metadata,
    }
    encoded = json.dumps(context, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return "tomato:semantic:v1:" + hashlib.sha256(encoded.encode()).hexdigest()


def reusable(response: object) -> bool:
    if not isinstance(response, dict) or response.get("object") != "chat.completion":
        return False

    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1:
        return False

    choice = choices[0]
    if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
        return False

    message = choice.get("message")
    if not isinstance(message, dict) or message.get("role") != "assistant":
        return False
    if not _has_text(message):
        return False

    return not any(message.get(field) for field in NON_TEXT_FIELDS)


def closest(entries, vector, threshold, ttl):
    best_response = None
    best_score = -math.inf
    now = time.time()
    for raw in entries:
        try:
            item = json.loads(raw)
            age_seconds = now - item["created"]
            if not 0 <= age_seconds < ttl:
                continue
            if not reusable(item["response"]):
                continue

            candidate = normalize(item["vector"])
            score = math.fsum(x * y for x, y in zip(vector, candidate, strict=True))
            if score >= threshold and score > best_score:
                best_score = score
                best_response = item["response"]
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            continue
    return best_response


@dataclass
class SemanticCache:
    redis: RedisClient
    embedder: TopicFilter
    body: dict
    team_id: str
    threshold: float
    ttl: int
    vector: list | None = None
    key: str | None = None
    resolved_model: str | None = None
    hit: dict | None = None

    async def get(self, model: str) -> dict | None:
        self.hit = None
        self.key = None

        try:
            key = context_key(
                body=self.body,
                team_id=self.team_id,
                model=model,
                version=self.embedder.version,
            )
            if self.vector is None:
                prompt = self.body["messages"][-1]["content"]
                [self.vector] = await self.embedder.embed([prompt])
            vector = normalize(self.vector)

            command = ["LRANGE", key, 0, MAX_ENTRIES - 1]
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                [entries] = await execute_batch(self.redis, [command])
            if not isinstance(entries, list):
                return None

            self.key = key
            self.resolved_model = model
            self.hit = closest(
                entries=entries,
                vector=vector,
                threshold=self.threshold,
                ttl=self.ttl,
            )
        except Exception:
            # Optional cache failures must never reject a valid chat request.
            self.key = None
        return self.hit

    async def store(self, response: dict, model: str) -> None:
        if not self.key or model != self.resolved_model:
            return
        if not reusable(response):
            return
        try:
            data = {
                "created": time.time(),
                "vector": self.vector,
                "response": response,
            }
            entry = json.dumps(data, separators=(",", ":"), allow_nan=False)
            if len(entry) > MAX_BYTES:
                return

            commands = [
                ["LPUSH", self.key, entry],
                ["LTRIM", self.key, 0, MAX_ENTRIES - 1],
                ["EXPIRE", self.key, self.ttl],
            ]
            async with asyncio.timeout(REDIS_TIMEOUT_SECONDS):
                await execute_batch(self.redis, commands)
        except (TimeoutError, RedisUnavailable, ValueError, TypeError, OverflowError):
            return


def make_cache(
    redis: RedisClient | None,
    embedder: TopicFilter | None,
    body: dict,
    team_id: str,
) -> SemanticCache | None:
    if redis is None or embedder is None:
        return None
    if not eligible(body):
        return None

    try:
        ttl = int(os.getenv("SEMANTIC_CACHE_TTL_SECONDS", "0"))
        threshold = float(os.getenv("SEMANTIC_CACHE_THRESHOLD", "0.97"))
    except ValueError:
        return None

    if ttl <= 0 or not 0 < threshold <= 1:
        return None

    return SemanticCache(
        redis=redis,
        embedder=embedder,
        body=body,
        team_id=team_id,
        threshold=threshold,
        ttl=ttl,
    )
