"""Native Upstash vector search with per-request embedding reuse."""
import hashlib
import math
import time
from dataclasses import dataclass

from langchain_core.outputs import Generation

from app.blocked_topics.helper import TopicFilter
from app.redis import RedisClient, RedisUnavailable, execute_batch
from app.redis_constants import semantic_index_key, semantic_response_key


@dataclass(frozen=True)
class UpstashCache:
    client: RedisClient
    embedder: TopicFilter
    ttl: int
    distance: float

    def for_request(self, vector=None):
        return RequestCache(self, vector)


@dataclass
class RequestCache:
    cache: UpstashCache
    vector: list[float] | None = None

    def scope(self, context: str) -> str:
        version = self.cache.embedder.version
        return hashlib.sha256(f"{version}:{context}".encode()).hexdigest()

    async def alookup(self, prompt, llm_string):
        if self.vector is None:
            [self.vector] = await self.cache.embedder.embed([prompt])
        scope = self.scope(llm_string)
        # Rotate indexes so even continuously busy contexts shed expired vectors.
        window = int(time.time()) // self.cache.ttl
        indexes = [semantic_index_key(scope, w) for w in (window, window - 1)]
        commands = [
            ["VECTOR.QUERY", key, "TOPK", 1, "VALUES", len(self.vector), *self.vector]
            for key in indexes
        ]
        response = await self.cache.client.post("/pipeline", json=commands)
        response.raise_for_status()
        matches = []
        for key, reply in zip(indexes, response.json(), strict=True):
            if reply.get("error") == f"ERR Index {key} is not found":
                continue
            if "error" in reply:
                raise RedisUnavailable
            for entry_id, score in reply["result"]:
                # Upstash COSINE scores are (1 + cosine_similarity) / 2.
                score = float(score)
                if math.isfinite(score) and score >= 1 - self.cache.distance / 2:
                    matches.append((score, semantic_response_key(scope, entry_id)))
        if not matches:
            return None
        matches.sort(reverse=True)
        values = await execute_batch(self.cache.client, [["GET", key] for _, key in matches])
        for value in values:
            if value is not None:
                return [Generation(text=value)]
        return None

    async def aupdate(self, prompt, llm_string, return_val):
        if self.vector is None:
            raise ValueError("Cache writes require a lookup vector")
        scope = self.scope(llm_string)
        ttl = self.cache.ttl
        window = int(time.time()) // ttl
        index = semantic_index_key(scope, window)
        entry_id = hashlib.sha256(f"{scope}:{window}:{prompt}".encode()).hexdigest()[:32]
        key = semantic_response_key(scope, entry_id)
        await execute_batch(self.cache.client, [
            ["VECTOR.CREATE", index, "DIM", len(self.vector), "METRIC", "COSINE", "EXISTSOK"],
            ["EXPIREAT", index, (window + 2) * ttl],
            ["VECTOR.ADD", index, entry_id, "VALUES", len(self.vector), *self.vector],
            ["SET", key, return_val[0].text, "EX", ttl],
        ])
