"""Keep the latest price check of each holding, so a sharp fall can raise an alert."""

from alembic import op

revision = "0046_holding_falls"
down_revision = "0045_market_scan"
branch_labels = None
depends_on = None


def upgrade():
    op.execute("""
    CREATE TABLE holding_price_checks (
      household_id UUID PRIMARY KEY REFERENCES household_profiles(id) ON DELETE RESTRICT,
      checked_at TIMESTAMPTZ NOT NULL,
      falls JSONB NOT NULL
    );
    """)


def downgrade():
    # Rebuilt from market prices at the next check, so nothing is lost.
    op.execute("DROP TABLE holding_price_checks")
