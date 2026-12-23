"""Claude's reviews of recommendations and plans, with exactly what was sent."""

from alembic import op
from sqlalchemy import text

revision = "0042_claude_reviews"
down_revision = "0041_growth_screens"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE claude_reviews (
      id uuid PRIMARY KEY,
      household_id uuid NOT NULL REFERENCES household_profiles(id) ON DELETE RESTRICT,
      kind text NOT NULL CHECK (kind IN ('RECOMMENDATIONS','INSTRUMENT','REBALANCE')),
      subject text NOT NULL,
      status text NOT NULL DEFAULT 'RUNNING' CHECK (status IN ('RUNNING','DONE','FAILED')),
      created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
      finished_at timestamptz,
      sent jsonb,
      result jsonb,
      error text,
      model text,
      cost_usd numeric(12,6),
      CHECK (status <> 'DONE' OR (sent IS NOT NULL AND result IS NOT NULL AND model IS NOT NULL)));
    CREATE INDEX ix_claude_reviews ON claude_reviews(household_id,kind,subject,created_at);
    CREATE FUNCTION fn_claude_review_final() RETURNS trigger AS $$
      BEGIN
        IF TG_OP='UPDATE' AND OLD.status='RUNNING' AND NEW.id=OLD.id
          AND NEW.household_id=OLD.household_id AND NEW.kind=OLD.kind
          AND NEW.subject=OLD.subject AND NEW.created_at=OLD.created_at
          AND (OLD.sent IS NULL OR NEW.sent=OLD.sent) THEN RETURN NEW; END IF;
        RAISE EXCEPTION 'CLAUDE_REVIEW_IMMUTABLE';
      END;
    $$ LANGUAGE plpgsql;
    CREATE TRIGGER tr_claude_review_final BEFORE UPDATE OR DELETE ON claude_reviews
      FOR EACH ROW EXECUTE FUNCTION fn_claude_review_final();
    """)


def downgrade():
    if op.get_bind().execute(text("SELECT EXISTS(SELECT 1 FROM claude_reviews)")).scalar():
        raise RuntimeError("Claude review history present; preserve/backup before downgrade")
    op.execute("DROP TABLE claude_reviews; DROP FUNCTION fn_claude_review_final();")
