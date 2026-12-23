"""Read-only broker sync history and the Fosun position source."""

from alembic import op
from sqlalchemy import text

revision = "0039_fosun_read_only"
down_revision = "0038_wealth_goals"
branch_labels = None
depends_on = None

SOURCES = "'interactive_brokers','hsbc','schwab','csv','manual','compoundos_derived'"


def _position_sources(extra):
    op.execute("ALTER TABLE positions DROP CONSTRAINT ck_positions_source")
    op.execute(
        "ALTER TABLE positions ADD CONSTRAINT ck_positions_source "
        f"CHECK(source IN ({SOURCES}{extra}))"
    )


def upgrade():
    _position_sources(",'fosun'")
    op.execute("""
    CREATE TABLE broker_sync_runs (
      id uuid PRIMARY KEY,
      household_id uuid NOT NULL REFERENCES household_profiles(id) ON DELETE RESTRICT,
      provider text NOT NULL CHECK(provider IN ('fosun')),
      started_at timestamptz NOT NULL,
      completed_at timestamptz NOT NULL CHECK(completed_at>=started_at),
      status text NOT NULL CHECK(status IN ('CURRENT','UNRESOLVED','SYNC_FAILED')),
      accounts integer NOT NULL CHECK(accounts>=0),
      positions integer NOT NULL CHECK(positions>=0),
      unsupported jsonb NOT NULL DEFAULT '[]',
      error_code text,
      CHECK((status='SYNC_FAILED')=(error_code IS NOT NULL)));
    CREATE INDEX ix_broker_sync_runs ON broker_sync_runs(household_id,provider,completed_at);
    CREATE FUNCTION fn_broker_sync_run_immutable() RETURNS trigger AS $$
      BEGIN RAISE EXCEPTION 'BROKER_SYNC_RUN_IMMUTABLE'; END;
    $$ LANGUAGE plpgsql;
    CREATE TRIGGER tr_broker_sync_run_immutable BEFORE UPDATE OR DELETE ON broker_sync_runs
      FOR EACH ROW EXECUTE FUNCTION fn_broker_sync_run_immutable();
    """)


def downgrade():
    bind = op.get_bind()
    if bind.execute(
        text(
            "SELECT EXISTS(SELECT 1 FROM broker_sync_runs) "
            "OR EXISTS(SELECT 1 FROM positions WHERE source='fosun')"
        )
    ).scalar():
        raise RuntimeError("Fosun history present; preserve/backup before downgrade")
    op.execute("DROP TABLE broker_sync_runs; DROP FUNCTION fn_broker_sync_run_immutable();")
    _position_sources("")
