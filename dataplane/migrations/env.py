import asyncio

from alembic import context

from app.database import build_engine
from app.models import Base


def migrate(connection=None):
    context.configure(
        connection=connection, dialect_name="postgresql", target_metadata=Base.metadata
    )
    with context.begin_transaction():
        context.run_migrations()


async def online():
    engine = build_engine()
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    migrate()
else:
    asyncio.run(online())
