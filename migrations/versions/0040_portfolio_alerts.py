"""Allow portfolio alerts in the notification history."""

from alembic import op
from sqlalchemy import text

revision = "0040_portfolio_alerts"
down_revision = "0039_fosun_read_only"
branch_labels = None
depends_on = None

SOURCES = "'guardian','committee','automation','backup','health'"


def _sources(extra):
    op.execute("ALTER TABLE notification_events DROP CONSTRAINT ck_notification_events_source")
    op.execute(
        "ALTER TABLE notification_events ADD CONSTRAINT ck_notification_events_source "
        f"CHECK(source IN ({SOURCES}{extra}))"
    )


def upgrade():
    _sources(",'portfolio'")


def downgrade():
    if (
        op.get_bind()
        .execute(text("SELECT EXISTS(SELECT 1 FROM notification_events WHERE source='portfolio')"))
        .scalar()
    ):
        raise RuntimeError("Portfolio alert history present; preserve/backup before downgrade")
    _sources("")
