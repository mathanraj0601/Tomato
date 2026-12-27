"""Shared topic storage. Network inference always runs outside SQL transactions."""
import math
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.models import BlockedTopic, TeamBlockedTopic


def canonical(labels):
    return [label.strip().casefold() for label in labels]


def lookup(keys, version):
    return select(BlockedTopic.normalized_topic, BlockedTopic.id).where(
        BlockedTopic.normalized_topic.in_(keys), BlockedTopic.model_version == version
    )


async def prepare_topics(session, labels, policy):
    if not labels:
        return []
    if policy is None:
        raise RuntimeError("Topic embeddings are not configured")
    keys = canonical(labels)
    async with session.begin():
        existing = dict((await session.execute(lookup(keys, policy.version))).all())
    missing = sorted(set(keys) - existing.keys())
    if not missing:
        return []
    vectors = await policy.embed(missing)
    return [
        dict(normalized_topic=key, model_version=policy.version, embedding=vector)
        for key, vector in zip(missing, vectors, strict=True)
    ]


async def assign_topics(session, team_id, labels, policy, prepared):
    """Run inside the caller's team creation or backfill transaction."""
    if not labels:
        return
    if prepared:
        await session.execute(insert(BlockedTopic).values(prepared).on_conflict_do_nothing(
            index_elements=["normalized_topic", "model_version"]
        ))
    keys = canonical(labels)
    ids = dict((await session.execute(lookup(keys, policy.version))).all())
    mappings = [
        dict(team_id=team_id, topic_id=ids[key], display_topic=labels[i], position=i)
        for i, key in enumerate(keys)
    ]
    await session.execute(insert(TeamBlockedTopic).values(mappings).on_conflict_do_nothing(
        index_elements=["team_id", "topic_id"]
    ))


def nearest_query(team_id, version, labels, vector):
    distance = BlockedTopic.embedding.cosine_distance(vector)
    return (
        select((1.0 - distance).label("similarity"),
               func.count().over().label("matched_count"))
        .join(TeamBlockedTopic, TeamBlockedTopic.topic_id == BlockedTopic.id)
        .where(
            TeamBlockedTopic.team_id == team_id,
            BlockedTopic.model_version == version,
            BlockedTopic.normalized_topic.in_(canonical(labels)),
        )
        .order_by(distance, BlockedTopic.id)
        .limit(1)
    )


async def nearest_score(session, team_id, version, labels, vector):
    statement = nearest_query(UUID(team_id), version, labels, vector)
    async with session.begin():
        row = (await session.execute(statement)).one_or_none()
    if row is None or row.matched_count != len(labels) or not math.isfinite(row.similarity):
        raise ValueError("Incomplete or invalid team topic policy")
    return row.similarity
