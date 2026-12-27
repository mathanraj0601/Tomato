"""Shared, versioned topic embeddings and team policy assignments."""
from alembic import op
import sqlalchemy as sa
from pgvector.sqlalchemy import Vector

revision = "0004"
down_revision = "0003"


def upgrade():
    op.execute("CREATE EXTENSION IF NOT EXISTS vector")
    op.create_table(
        "blocked_topics",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("normalized_topic", sa.Text, nullable=False),
        sa.Column("model_version", sa.Text, nullable=False),
        sa.Column("embedding", Vector(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("normalized_topic", "model_version"),
    )
    op.create_table(
        "team_blocked_topics",
        sa.Column("team_id", sa.Uuid, sa.ForeignKey("teams.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("topic_id", sa.Uuid, sa.ForeignKey("blocked_topics.id", ondelete="RESTRICT"), primary_key=True),
        sa.Column("display_topic", sa.Text, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
    )
    op.create_index("ix_team_blocked_topics_topic_id", "team_blocked_topics", ["topic_id"])


def downgrade():
    op.drop_table("team_blocked_topics")
    op.drop_table("blocked_topics")
