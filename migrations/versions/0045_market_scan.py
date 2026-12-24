"""Let Claude's reviews include the daily scan of US-listed companies."""

from alembic import op
from sqlalchemy import text

revision = "0045_market_scan"
down_revision = "0044_runs_idempotency_repair"
branch_labels = None
depends_on = None

KINDS = "'RECOMMENDATIONS','INSTRUMENT','REBALANCE','DAILY'"


def _allow(kinds):
    op.execute(f"""
    ALTER TABLE claude_reviews DROP CONSTRAINT claude_reviews_kind_check;
    ALTER TABLE claude_reviews ADD CONSTRAINT claude_reviews_kind_check
      CHECK (kind IN ({kinds}));
    """)


def upgrade():
    _allow(KINDS + ",'SCAN'")


def downgrade():
    if op.get_bind().execute(
        text("SELECT EXISTS(SELECT 1 FROM claude_reviews WHERE kind='SCAN')")
    ).scalar():
        raise RuntimeError("Market scan history present; preserve/backup before downgrade")
    _allow(KINDS)
