"""An early database lacks runs.idempotency_key, so no scheduled job could start."""

import importlib

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

COLUMN = text(
    "SELECT is_nullable,column_default FROM information_schema.columns "
    "WHERE table_schema=current_schema() AND table_name='runs' AND column_name='idempotency_key'"
)
UNIQUE = text("SELECT count(*) FROM pg_constraint WHERE conname='uq_runs_idempotency_key'")


@pytest.mark.postgres
def test_missing_column_is_added_and_a_second_run_changes_nothing(db_session):
    repair = importlib.import_module("migrations.versions.0044_runs_idempotency_repair")
    connection = db_session.connection()
    connection.execute(text("ALTER TABLE runs DROP COLUMN idempotency_key"))
    with Operations.context(MigrationContext.configure(connection)):
        for _ in range(2):
            repair.upgrade()
            assert tuple(connection.execute(COLUMN).one()) == ("NO", None)
            assert connection.execute(UNIQUE).scalar() == 1
    db_session.rollback()
