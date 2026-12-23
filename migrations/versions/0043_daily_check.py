"""Let Claude's reviews include one check of the whole portfolio a day."""

from alembic import op
from sqlalchemy import text

revision = "0043_daily_check"
down_revision = "0042_claude_reviews"
branch_labels = None
depends_on = None

KINDS = "'RECOMMENDATIONS','INSTRUMENT','REBALANCE'"


def _allow(kinds):
    op.execute(f"""
    ALTER TABLE claude_reviews DROP CONSTRAINT claude_reviews_kind_check;
    ALTER TABLE claude_reviews ADD CONSTRAINT claude_reviews_kind_check
      CHECK (kind IN ({kinds}));
    """)


def upgrade():
    _allow(KINDS + ",'DAILY'")


def downgrade():
    if op.get_bind().execute(
        text("SELECT EXISTS(SELECT 1 FROM claude_reviews WHERE kind='DAILY')")
    ).scalar():
        raise RuntimeError("Daily check history present; preserve/backup before downgrade")
    _allow(KINDS)
