from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from app.blocked_topics.helper import TopicFilter, check_blocked_topics

pytestmark = pytest.mark.asyncio


def response(*vectors):
    return SimpleNamespace(data=[
        SimpleNamespace(index=i, embedding=v) for i, v in reversed(list(enumerate(vectors)))
    ])


async def test_pgvector_lookup_reuses_message_embedding(monkeypatch):
    client = AsyncMock()
    create = client.embeddings.create
    create.return_value = response([3, 4])
    nearest = AsyncMock(side_effect=[0.8, 0.79])
    monkeypatch.setattr("app.blocked_topics.helper.nearest_score", nearest)
    session = object()
    cache = SimpleNamespace(vector=None)
    policy = TopicFilter(client, "v1", 0.8, 1)
    messages = [
        {"role": "user", "content": "earlier"},
        {"role": "user", "content": [
            {"type": "text", "text": "one"}, {"type": "image_url"},
            {"type": "text", "text": "two"},
        ]},
        {"role": "assistant", "content": "ignored"},
    ]
    assert not await check_blocked_topics(messages, "a", [], policy, vector_session=None)
    with pytest.raises(RuntimeError, match="PostgreSQL"):
        await check_blocked_topics(messages, "a", ["x"], policy, vector_session=None)
    create.assert_not_awaited()
    assert await check_blocked_topics(
        messages, "a", ["x", "y"], policy, vector_session=session, cache=cache
    )
    assert cache.vector == [0.6, 0.8]
    nearest.assert_awaited_once_with(
        session=session, team_id="a", version="v1", labels=["x", "y"], vector=cache.vector
    )
    assert not await check_blocked_topics(messages, "b", ["x"], policy, vector_session=session)
    assert [call.kwargs["input"] for call in create.await_args_list] == [["one\ntwo"]] * 2


@pytest.mark.parametrize("vectors", [
    [], [[1]], [[1], [1, 2]], [[0], [1]], [[1], [float("nan")]], [[float("inf")], [1]],
])
async def test_invalid_embeddings(vectors):
    client = AsyncMock()
    client.embeddings.create.return_value = response(*vectors)
    policy = TopicFilter(client, "v1", 0.8, 1)
    with pytest.raises(ValueError):
        await policy.embed(["hello", "topic"])


async def test_pgvector_team_scope(monkeypatch):
    import os
    from uuid import uuid4
    from sqlalchemy.ext.asyncio import AsyncSession
    from app.blocked_topics.repository import assign_topics, nearest_score
    from app.database import build_engine
    from app.models import Team

    if not (url := os.getenv("TEST_POSTGRES_URL")):
        pytest.skip("Requires a migrated PostgreSQL test database")
    monkeypatch.setenv("POSTGRES_DATABASE_CONNECTION_STRING", url)
    engine = build_engine()
    version = uuid4().hex
    policy = SimpleNamespace(version=version)
    try:
        async with engine.connect() as connection:
            # All commits stay inside a test transaction rolled back on disconnect.
            await connection.begin()
            async with AsyncSession(connection, join_transaction_mode="create_savepoint") as session:
                first, second = uuid4(), uuid4()
                async with session.begin():
                    for team_id in (first, second):
                        session.add(Team(id=team_id, name="Test", rpm=1, api_key_hash=uuid4().hex,
                                         hourly_budget_inr=None))
                    await session.flush()
                    rows = [
                        dict(normalized_topic="a", model_version=version, embedding=[1., 0.]),
                        dict(normalized_topic="b", model_version=version, embedding=[0., 1.]),
                    ]
                    await assign_topics(session, first, ["A", "B"], policy, rows)
                    await assign_topics(session, second, ["B"], policy, rows[1:])
                vector = [1., 0.]
                assert await nearest_score(session, str(first), version, ["A", "B"], vector) == 1
                assert await nearest_score(session, str(second), version, ["B"], vector) == 0
                with pytest.raises(ValueError):
                    await nearest_score(session, str(second), version, ["A", "B"], vector)
                with pytest.raises(ValueError):
                    await nearest_score(session, str(first), "other", ["A"], vector)
    finally:
        await engine.dispose()
