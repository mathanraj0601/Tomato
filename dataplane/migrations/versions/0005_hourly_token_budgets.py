"""Per-team UTC hour counters and one active reservation per request."""
from alembic import op
import sqlalchemy as sa

revision = "0005"
down_revision = "0004"


def upgrade():
    op.add_column("teams", sa.Column("hourly_token_limit", sa.BigInteger()))
    op.create_check_constraint("team_token_limit", "teams", "hourly_token_limit >= 0")
    op.create_table(
        "team_hourly_budgets",
        sa.Column("team_id", sa.Uuid(), sa.ForeignKey("teams.id"), primary_key=True),
        sa.Column("window_start", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("token_limit", sa.BigInteger()),
        sa.Column("consumed_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("reserved_tokens", sa.BigInteger(), nullable=False, server_default="0"),
        sa.CheckConstraint("token_limit >= 0 AND consumed_tokens >= 0 AND reserved_tokens >= 0",
                           name="hourly_nonnegative"),
    )
    op.execute("ALTER TABLE team_hourly_budgets ENABLE ROW LEVEL SECURITY")
    op.add_column("requests", sa.Column("reserved_tokens", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("requests", sa.Column("budget_window_start", sa.DateTime(timezone=True)))
    op.create_foreign_key("request_hourly_budget", "requests", "team_hourly_budgets",
                          ["team_id", "budget_window_start"], ["team_id", "window_start"])
    op.create_check_constraint("request_hold", "requests",
                               "(reserved_tokens = 0 AND budget_window_start IS NULL) OR "
                               "(reserved_tokens > 0 AND budget_window_start IS NOT NULL)")
    op.create_index("ix_active_holds", "requests", ["budget_window_start"],
                    postgresql_where=sa.text("reserved_tokens > 0"))


def downgrade():
    op.drop_index("ix_active_holds", table_name="requests")
    op.drop_constraint("request_hold", "requests")
    op.drop_constraint("request_hourly_budget", "requests")
    op.drop_column("requests", "budget_window_start")
    op.drop_column("requests", "reserved_tokens")
    op.drop_table("team_hourly_budgets")
    op.drop_constraint("team_token_limit", "teams")
    op.drop_column("teams", "hourly_token_limit")
