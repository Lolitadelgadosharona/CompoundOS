"""Append-only history of growth screens and the rules each one used."""

from alembic import op
from sqlalchemy import text

revision = "0041_growth_screens"
down_revision = "0040_portfolio_alerts"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE growth_screens (
      id uuid PRIMARY KEY,
      household_id uuid NOT NULL REFERENCES household_profiles(id) ON DELETE RESTRICT,
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      criteria jsonb NOT NULL,
      result jsonb NOT NULL);
    CREATE INDEX ix_growth_screens ON growth_screens(household_id,created_at);
    CREATE FUNCTION fn_growth_screen_immutable() RETURNS trigger AS $$
      BEGIN RAISE EXCEPTION 'GROWTH_SCREEN_IMMUTABLE'; END;
    $$ LANGUAGE plpgsql;
    CREATE TRIGGER tr_growth_screen_immutable BEFORE UPDATE OR DELETE ON growth_screens
      FOR EACH ROW EXECUTE FUNCTION fn_growth_screen_immutable();
    """)


def downgrade():
    if op.get_bind().execute(text("SELECT EXISTS(SELECT 1 FROM growth_screens)")).scalar():
        raise RuntimeError("Growth screen history present; preserve/backup before downgrade")
    op.execute("DROP TABLE growth_screens; DROP FUNCTION fn_growth_screen_immutable();")
