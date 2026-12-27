"""Team-scoped semantic cache for public, text-only chat requests."""
import asyncio
import hashlib
import json
import logging
import os
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass
from time import perf_counter
from typing import TYPE_CHECKING

from langchain_core.outputs import Generation
from openai.types.chat import ChatCompletion

from app.config import topic_filter_settings
from app.upstash_cache import UpstashCache, RequestCache
from app.routing.routing_policy import cached_model_eligible

if TYPE_CHECKING:
    from langchain_redis import RedisSemanticCache

logger = logging.getLogger(__name__)
PERSONAL = re.compile(
    r"\b(my|mine|our|ours|myself|about me|for me|remember me|i am|i live|i work)\b|"
    r"\bi['\u2019]m\b|<PERSON>|<EMAIL_ADDRESS>|<PHONE_NUMBER>", re.I
)
TOOL_FIELDS = {"tools", "tool_choice", "functions", "function_call", "parallel_tool_calls"}
IDENTITY_FIELDS = {"user", "metadata", "safety_identifier", "prompt_cache_key", "store"}


def cache_distance_threshold() -> float:
    distance = float(os.getenv("SEMANTIC_CACHE_DISTANCE_THRESHOLD", "0.1"))
    if not 0 <= distance <= 2:
        raise ValueError("Invalid semantic cache distance threshold")
    return distance


def _connect(url, settings):
    from langchain_openai import OpenAIEmbeddings
    from langchain_redis import RedisSemanticCache
    from redis import Redis

    if not url or settings is None:
        raise ValueError("Redis Search and embedding settings are required")
    base_url, api_key, model, _, timeout = settings
    client = Redis.from_url(url, socket_connect_timeout=2, socket_timeout=2)
    try:
        client.execute_command("FT._LIST")
        embeddings = OpenAIEmbeddings(
            model=model,
            base_url=base_url,
            api_key=api_key,
            request_timeout=timeout,
            max_retries=0,
            check_embedding_ctx_length=False,
        )
        ttl = int(os.getenv("SEMANTIC_CACHE_TTL_SECONDS", "300"))
        distance = cache_distance_threshold()
        if ttl <= 0:
            raise ValueError("Invalid semantic cache configuration")
        cache = RedisSemanticCache(
            embeddings=embeddings,
            redis_client=client,
            distance_threshold=distance,
            ttl=ttl,
            name="tomato_semantic_cache",
        )
        # Bound response age even when the same prompt is requested repeatedly.
        cache.cache.refresh_ttl_on_hit = False
        return cache
    except Exception:
        client.close()
        raise


@asynccontextmanager
async def cache_lifespan(client=None, embedder=None):
    cache = None
    if os.getenv("SEMANTIC_CACHE_ENABLED", "").lower() == "true":
        try:
            url = os.getenv("SEMANTIC_CACHE_REDIS_URL")
            if url:
                cache = await asyncio.to_thread(_connect, url, topic_filter_settings())
            elif client is not None and embedder is not None:
                ttl = int(os.getenv("SEMANTIC_CACHE_TTL_SECONDS", "300"))
                distance = cache_distance_threshold()
                if ttl <= 0:
                    raise ValueError("Invalid semantic cache configuration")
                cache = UpstashCache(client, embedder, ttl, distance)
        except Exception as exc:
            logger.warning("Semantic cache unavailable (%s)", type(exc).__name__)
    try:
        yield cache
    finally:
        if cache is not None and not isinstance(cache, UpstashCache):
            try:
                await cache.cache.adisconnect()
            finally:
                await asyncio.to_thread(cache.redis.close)


def bypass_reason(body, history, pii_detected):
    if pii_detected:
        return "pii"
    if body.get("stream"):
        return "stream"
    if history.fail_provider:
        return "chaos"
    if TOOL_FIELDS.intersection(body):
        return "tools"
    if IDENTITY_FIELDS.intersection(body):
        return "personalized"
    messages = body["messages"]
    if not messages or messages[-1].get("role") != "user":
        return "missing_prompt"
    for message in messages:
        if message.get("role") not in {"user", "system", "assistant", "developer"}:
            return "unsupported_role"
        if message.keys() - {"role", "content"}:
            return "message_metadata"
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            return "unsupported_content"
        if PERSONAL.search(content):
            return "personalized"
    return None


def context_hash(team_id, body):
    context = {key: value for key, value in body.items() if key != "model"}
    context["messages"] = body["messages"][:-1]
    encoded = json.dumps(
        {"team_id": team_id, "body": context},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(encoded.encode()).hexdigest()


@dataclass
class CacheEntry:
    backend: "RedisSemanticCache | RequestCache"
    prompt: str
    llm_string: str

    async def store(self, model, payload, request_id):
        try:
            value = Generation(text=json.dumps({"model": model, "response": payload}))
            await self.backend.aupdate(
                prompt=self.prompt,
                llm_string=self.llm_string,
                return_val=[value],
            )
        except Exception as exc:
            logger.warning("Cache write failed request_id=%s error=%s", request_id, type(exc).__name__)


async def lookup(backend, original, history, pii_detected, vector=None):
    started = perf_counter()
    reason = bypass_reason(original, history, pii_detected)
    model = None
    try:
        if reason or backend is None:
            reason = reason or "disabled_or_unavailable"
            return None, None

        if isinstance(backend, UpstashCache):
            backend = backend.for_request(vector)
        entry = CacheEntry(
            backend=backend,
            prompt=original["messages"][-1]["content"],
            llm_string=context_hash(history.team_id, original),
        )
        results = await backend.alookup(prompt=entry.prompt, llm_string=entry.llm_string)
        history.cache_status = "MISS"
        if not results:
            return entry, None

        try:
            data = json.loads(results[0].text)
            payload = data["response"]
            ChatCompletion.model_validate(payload)
            json.dumps(payload, allow_nan=False)
            if not isinstance(data["model"], str):
                raise ValueError("Invalid cache model")
        except (ValueError, KeyError, TypeError, AttributeError):
            reason = "invalid_entry"
            return entry, None

        if not cached_model_eligible(data["model"], original["model"]):
            reason = "ineligible_model"
            return entry, None
        model = data["model"]
        history.cache_status = "HIT"
        return None, payload
    except Exception as exc:
        history.cache_status = "BYPASS"
        reason = type(exc).__name__
        return None, None
    finally:
        logger.info(
            "Semantic cache decision",
            extra=dict(
                request_id=history.request_id,
                cache_status=history.cache_status,
                lookup_ms=round((perf_counter() - started) * 1000, 2),
                cached_model=model,
                bypass_reason=reason,
            ),
        )
