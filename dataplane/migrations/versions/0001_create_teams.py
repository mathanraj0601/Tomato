"""Create teams."""

import sqlalchemy as sa
from alembic import op

revision = "0001"
down_revision = None


def upgrade():
    op.create_table(
        "teams",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("rpm", sa.Integer(), nullable=False),
        sa.Column("api_key_hash", sa.String(64), nullable=False, unique=True),
        sa.Column("monthly_budget", sa.Numeric(12, 2), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False,
                  server_default=sa.func.now()),
        sa.CheckConstraint("rpm > 0", name="teams_positive_rpm"),
        sa.CheckConstraint("monthly_budget >= 0", name="teams_nonnegative_budget"),
        sa.CheckConstraint("length(trim(name)) > 0", name="teams_nonblank_name"),
    )


def downgrade():
    op.drop_table("teams")
