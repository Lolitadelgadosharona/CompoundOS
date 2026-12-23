"""Append-only wealth goals, daily net worth snapshots and external cash flows."""

from alembic import op
from sqlalchemy import text

revision = "0038_wealth_goals"
down_revision = "0037_ibkr_read_only"
branch_labels = None
depends_on = None

TABLES = ("external_cash_flows", "net_worth_snapshots", "wealth_goals")


def _job_allowlist(extra: str) -> str:
    return f"""
    CREATE OR REPLACE FUNCTION public.fn_job_definition_allowlist()
    RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        IF NEW.job_type NOT IN (
            'guardian.evaluate_all', 'guardian.evaluate_one', 'backup.daily'{extra}
        ) THEN
            RAISE EXCEPTION USING
                ERRCODE = '55000',
                MESSAGE = 'orchestration_job_type_not_allowed',
                DETAIL = 'Job type ' || NEW.job_type || ' is not in the approved allowlist.';
        END IF;
        RETURN NEW;
    END;
    $$
    """


def upgrade():
    op.execute("""
    CREATE TABLE wealth_goals (
      id uuid PRIMARY KEY,
      household_id uuid NOT NULL REFERENCES household_profiles(id) ON DELETE RESTRICT,
      target_amount numeric(24,2) NOT NULL CHECK(target_amount>0),
      currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
      target_date date NOT NULL,
      monthly_contribution numeric(24,2) NOT NULL CHECK(monthly_contribution>=0),
      planning_return_pct numeric(6,2) NOT NULL
        CHECK(planning_return_pct>=0 AND planning_return_pct<=30),
      max_drawdown_pct numeric(6,2) NOT NULL
        CHECK(max_drawdown_pct>0 AND max_drawdown_pct<=100),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp());
    CREATE INDEX ix_wealth_goals_household ON wealth_goals(household_id,created_at);

    CREATE TABLE net_worth_snapshots (
      id uuid PRIMARY KEY,
      household_id uuid NOT NULL REFERENCES household_profiles(id) ON DELETE RESTRICT,
      as_of timestamptz NOT NULL,
      origin text NOT NULL CHECK(origin IN ('OWNER','SCHEDULED')),
      status text NOT NULL
        CHECK(status IN ('COMPLETE','DEGRADED','COST_ESTIMATE','INCOMPLETE')),
      data_mode text NOT NULL,
      base_currency text NOT NULL,
      total_value numeric,
      cash_value numeric,
      reasons jsonb NOT NULL,
      evidence jsonb NOT NULL,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      CHECK((status='INCOMPLETE')=(total_value IS NULL)));
    CREATE INDEX ix_net_worth_household ON net_worth_snapshots(household_id,as_of);

    CREATE TABLE external_cash_flows (
      id uuid PRIMARY KEY,
      household_id uuid NOT NULL REFERENCES household_profiles(id) ON DELETE RESTRICT,
      direction text NOT NULL CHECK(direction IN ('DEPOSIT','WITHDRAWAL','VOID')),
      amount numeric(24,2) NOT NULL CHECK(amount>0),
      currency text NOT NULL CHECK(currency ~ '^[A-Z]{3}$'),
      occurred_at timestamptz NOT NULL,
      note text NOT NULL DEFAULT '',
      voids_id uuid UNIQUE REFERENCES external_cash_flows(id) ON DELETE RESTRICT,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      CHECK((direction='VOID')=(voids_id IS NOT NULL)));
    CREATE INDEX ix_cash_flows_household ON external_cash_flows(household_id,occurred_at);

    CREATE FUNCTION fn_wealth_history_immutable() RETURNS trigger AS $$
      BEGIN RAISE EXCEPTION 'WEALTH_HISTORY_IMMUTABLE'; END;
    $$ LANGUAGE plpgsql;
    """)
    for table in TABLES:
        op.execute(
            f"CREATE TRIGGER tr_{table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION fn_wealth_history_immutable()"
        )
    op.execute(_job_allowlist(", 'wealth.daily_snapshot'"))


def downgrade():
    bind = op.get_bind()
    for table in TABLES:
        if bind.execute(text(f"SELECT EXISTS(SELECT 1 FROM {table})")).scalar():
            raise RuntimeError("Wealth history present; preserve/backup before downgrade")
    if bind.execute(
        text("SELECT EXISTS(SELECT 1 FROM job_definitions WHERE job_type='wealth.daily_snapshot')")
    ).scalar():
        raise RuntimeError("Daily snapshot schedule present; remove it before downgrade")
    for table in TABLES:
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION fn_wealth_history_immutable()")
    op.execute(_job_allowlist(""))
