"""Track semantic cache decisions on requests."""
from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"


def upgrade():
    op.add_column("requests", sa.Column("cached", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("requests", sa.Column("cache_status", sa.String(10)))


def downgrade():
    op.drop_column("requests", "cache_status")
    op.drop_column("requests", "cached")
