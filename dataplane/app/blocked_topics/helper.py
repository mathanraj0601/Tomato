import asyncio
import math
import os
from dataclasses import dataclass

from openai import AsyncOpenAI, BadRequestError

from app.config import topic_filter_settings
from app.blocked_topics.repository import nearest_score


class InvalidTopicInput(ValueError):
    pass


def latest_text(messages):
    for message in reversed(messages):
        if message.get("role") == "user":
            content = message["content"]
            if isinstance(content, list):
                content = "\n".join(p["text"] for p in content if p["type"] == "text")
            if content.strip():
                return content
            break
    raise InvalidTopicInput


def normalize(vector):
    norm = math.hypot(*vector)
    if not norm or not math.isfinite(norm):
        raise ValueError("Invalid embedding")
    return tuple(value / norm for value in vector)


@dataclass
class TopicFilter:
    client: AsyncOpenAI
    model: str
    threshold: float
    timeout: float
    dimensions: int | None = None
    deployment_version: str | None = None

    @property
    def version(self):
        return self.deployment_version or self.model

    async def embed(self, inputs):
        try:
            async with asyncio.timeout(self.timeout):
                result = await self.client.embeddings.create(
                    model=self.model, input=inputs, encoding_format="float"
                )
        except BadRequestError as exc:
            if exc.code == "context_length_exceeded":
                raise InvalidTopicInput from exc
            raise
        rows = sorted(result.data, key=lambda row: row.index)
        if [row.index for row in rows] != list(range(len(inputs))):
            raise ValueError("Incomplete embedding response")
        vectors = [list(normalize(row.embedding)) for row in rows]
        expected = self.dimensions or len(vectors[0])
        if any(len(v) != expected for v in vectors):
            raise ValueError("Embedding dimension mismatch")
        return vectors


def build_topic_filter():
    settings = topic_filter_settings()
    if settings is None:
        return None
    url, key, model, threshold, timeout = settings
    dimensions = int(os.getenv("TOPIC_EMBEDDING_DIMENSIONS") or 0)
    if dimensions < 0:
        raise ValueError("Invalid embedding dimensions")
    client = AsyncOpenAI(base_url=url, api_key=key, timeout=timeout, max_retries=0)
    return TopicFilter(client, model, threshold, timeout, dimensions or None,
                       os.getenv("TOPIC_EMBEDDING_VERSION"))


@dataclass
class TopicCheck:
    vector: list[float] | None = None


async def check_blocked_topics(messages, team_id, topics, topic_filter, *, vector_session, result=None):
    if not topics:
        return False
    text = latest_text(messages)
    if topic_filter is None:
        raise RuntimeError("Topic embeddings are not configured")
    if vector_session is None:
        raise RuntimeError("Topic filtering requires a PostgreSQL session")

    [vector] = await topic_filter.embed([text])
    if result is not None:
        result.vector = vector

    score = await nearest_score(
        session=vector_session,
        team_id=team_id,
        version=topic_filter.version,
        labels=topics,
        vector=vector,
    )
    return score >= topic_filter.threshold
