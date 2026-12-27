"""Hourly INR and team policy, preserving old counts for rollback."""
from alembic import op
from app.config import default_policy

revision = "0006"
down_revision = "0005"


def upgrade():
    policy = default_policy()  # Validated against a fixed allowlist.
    op.execute(f"""ALTER TABLE teams
        ADD COLUMN routing_policy varchar(16) NOT NULL DEFAULT '{policy}',
        ADD CONSTRAINT team_policy CHECK (routing_policy IN ('quality','speed','cheapest')),
        ADD COLUMN hourly_budget_inr numeric(12,2),
        ADD CONSTRAINT team_inr_limit CHECK (hourly_budget_inr >= 0),
        DROP CONSTRAINT teams_nonnegative_budget,
        ALTER COLUMN monthly_budget DROP NOT NULL""")
    op.execute("ALTER TABLE teams ALTER COLUMN routing_policy SET DEFAULT 'quality'")
    op.execute("ALTER TABLE teams RENAME COLUMN monthly_budget TO legacy_monthly_budget")
    op.execute("""ALTER TABLE team_hourly_budgets
        ADD COLUMN budget_inr numeric(12,2),
        ADD COLUMN reserved_inr numeric(20,10) NOT NULL DEFAULT 0,
        ADD COLUMN consumed_inr numeric(20,10) NOT NULL DEFAULT 0,
        ADD CONSTRAINT hourly_inr CHECK (budget_inr >= 0 AND reserved_inr >= 0 AND consumed_inr >= 0)""")
    op.execute("""ALTER TABLE requests
        ADD COLUMN reserved_inr numeric(20,10) NOT NULL DEFAULT 0,
        ADD COLUMN reserved_attempt_id uuid""")
    op.execute("""ALTER TABLE attempts
        ADD COLUMN total_cost_inr numeric(20,10),
        ADD COLUMN usd_to_inr numeric(16,8),
        ADD COLUMN usage_estimated boolean NOT NULL DEFAULT false""")


def downgrade():
    op.execute("ALTER TABLE teams RENAME COLUMN legacy_monthly_budget TO monthly_budget")
    op.execute("UPDATE teams SET monthly_budget = 0 WHERE monthly_budget IS NULL")
    op.execute("""ALTER TABLE teams ALTER COLUMN monthly_budget SET NOT NULL,
        ADD CONSTRAINT teams_nonnegative_budget CHECK (monthly_budget >= 0),
        DROP COLUMN routing_policy, DROP COLUMN hourly_budget_inr""")
    op.execute("ALTER TABLE requests DROP COLUMN reserved_inr, DROP COLUMN reserved_attempt_id")
    op.execute("ALTER TABLE attempts DROP COLUMN total_cost_inr, DROP COLUMN usd_to_inr, DROP COLUMN usage_estimated")
    op.execute("ALTER TABLE team_hourly_budgets DROP COLUMN budget_inr, DROP COLUMN reserved_inr, DROP COLUMN consumed_inr")
