"""Keep team policy labels and revocation history."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"


def upgrade():
    op.add_column("teams", sa.Column("blocked_topics", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("teams", sa.Column("key_last4", sa.String(4)))
    op.add_column("teams", sa.Column("revoked_at", sa.DateTime(timezone=True)))
    op.add_column("teams", sa.Column("revoked_by", sa.String(255)))


def downgrade():
    for column in ("revoked_by", "revoked_at", "key_last4", "blocked_topics"):
        op.drop_column("teams", column)
