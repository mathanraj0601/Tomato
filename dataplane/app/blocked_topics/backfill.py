"""Run with python -m app.blocked_topics.backfill after migration 0004."""
import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.blocked_topics.helper import build_topic_filter
from app.blocked_topics.repository import assign_topics, prepare_topics
from app.database import build_engine
from app.models import Team


async def backfill(session, policy):
    cursor = None
    failures = 0
    while True:
        query = select(Team.id, Team.blocked_topics).order_by(Team.id).limit(100)
        if cursor is not None:
            query = query.where(Team.id > cursor)
        async with session.begin():
            batch = (await session.execute(query)).all()
        if not batch:
            return failures
        for team_id, labels in batch:
            cursor = team_id
            if not labels:
                continue
            try:
                prepared = await prepare_topics(session, labels, policy)
                async with session.begin():
                    current = await session.scalar(
                        select(Team.blocked_topics).where(Team.id == team_id).with_for_update()
                    )
                    if current != labels:
                        raise ValueError("Policy changed during backfill")
                    await assign_topics(session, team_id, labels, policy, prepared)
            except Exception as exc:
                failures += 1
                print(f"Failed team {team_id} ({type(exc).__name__})")


async def main():
    engine = build_engine()
    try:
        policy = build_topic_filter()
        if policy is None:
            raise SystemExit("Configure topic embeddings before backfill")
        async with policy.client, AsyncSession(engine) as session:
            failures = await backfill(session, policy)
            if failures:
                raise SystemExit(f"Backfill failed for {failures} teams")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
