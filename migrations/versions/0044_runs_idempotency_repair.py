"""Add runs.idempotency_key where an early copy of 0008 created the table without it.

Without the column no scheduled job can start. Databases that have it are unchanged.

Revision ID: 0044_runs_idempotency_repair
Revises: 0043_daily_check
"""

from alembic import op

revision = "0044_runs_idempotency_repair"
down_revision = "0043_daily_check"
branch_labels = None
depends_on = None


def upgrade():
    op.execute(
        """
        DO $$ BEGIN
          IF NOT EXISTS (
            SELECT 1 FROM information_schema.columns WHERE table_schema = current_schema()
            AND table_name = 'runs' AND column_name = 'idempotency_key'
          ) THEN
            -- A default fills any old rows without an UPDATE, which the table forbids.
            ALTER TABLE runs ADD COLUMN idempotency_key text NOT NULL
              DEFAULT gen_random_uuid()::text;
            ALTER TABLE runs ALTER COLUMN idempotency_key DROP DEFAULT;
            ALTER TABLE runs ADD CONSTRAINT uq_runs_idempotency_key UNIQUE (idempotency_key);
          END IF;
        END $$
        """
    )


def downgrade():
    """Nothing to undo: revision 0043 expects the column too."""
