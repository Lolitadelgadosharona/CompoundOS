"""Backups with the real PostgreSQL tools, and email alerts. Synthetic data only."""

import shutil
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import text

from apps.api.services import backup_service, portfolio_alerts
from apps.api.services import notification_service as ns


def test_database_address_works_with_postgres_tools_and_hides_the_password():
    address, env = backup_service.libpq("postgresql+psycopg://u:s3cret@db:5432/name")
    assert address == "postgresql://u@db:5432/name"
    assert env["PGPASSWORD"] == "s3cret"


@pytest.fixture
def fake_age(tmp_path, monkeypatch):
    """Stands in for age, which may not be installed here: copies the dump."""
    folder = tmp_path / "bin"
    folder.mkdir()
    tool = folder / "age"
    tool.write_text('#!/bin/sh\nwhile [ "$1" != "-o" ]; do shift; done\ncp "$3" "$2"\n')
    tool.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder), prepend=":")


@pytest.mark.postgres
def test_backup_is_complete_and_recorded_where_it_is(db_session, fake_age, tmp_path):
    if not shutil.which("pg_dump"):
        pytest.skip("PostgreSQL client tools are not installed")
    url = db_session.get_bind().url.render_as_string(hide_password=False)
    record = backup_service.run_backup(db_session, str(tmp_path), "age1test", url)
    assert record.status == "completed", record.error_detail
    # Retention deletes by this path, so it has to be the real one.
    assert Path(record.file_path).stat().st_size == record.file_size_bytes > 0
    listing = subprocess.run(
        ["pg_restore", "--list", record.file_path], capture_output=True, text=True, check=True
    )
    assert "household_profiles" in listing.stdout
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.postgres
def test_backup_restores_into_a_temporary_database(db_session, fake_age, tmp_path):
    from apps.api.services.restore_verification import restore_and_verify

    if not shutil.which("pg_dump"):
        pytest.skip("PostgreSQL client tools are not installed")
    url = db_session.get_bind().url
    record = backup_service.run_backup(
        db_session, str(tmp_path), "age1test", url.render_as_string(hide_password=False)
    )
    server = (url.host, url.username, url.password or "", url.port or 5432)
    assert restore_and_verify(record.file_path, "unused", *server) is None
    left = "SELECT count(*) FROM pg_database WHERE datname LIKE 'compoundos_restore_test_%'"
    assert db_session.execute(text(left)).scalar() == 0


@pytest.mark.postgres
def test_failed_backup_leaves_no_file(db_session, fake_age, tmp_path):
    record = backup_service.run_backup(
        db_session, str(tmp_path), "age1test", "postgresql+psycopg://x:pw-secret@127.0.0.1:1/none"
    )
    assert record.status == "failed" and "pw-secret" not in record.error_detail
    assert not list(tmp_path.glob("*.age*"))


class Server:
    log: list = []

    def __init__(self, host, port, timeout, context=None):
        self.log.append(("connect", host, port, context is not None))

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def starttls(self, context):
        self.log.append(("starttls", context.check_hostname))

    def login(self, user, password):
        self.log.append(("login", user))

    def send_message(self, message):
        self.log.append(("send", message))


@pytest.fixture
def mail(monkeypatch):
    monkeypatch.setattr(Server, "log", [])
    monkeypatch.setattr(ns.smtplib, "SMTP", Server)
    monkeypatch.setattr(ns.smtplib, "SMTP_SSL", Server)
    monkeypatch.setenv("COMPOUNDOS_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("COMPOUNDOS_SMTP_USER", "sender@example.test")
    monkeypatch.setenv("COMPOUNDOS_ALERT_EMAIL", "owner@example.test")
    return Server.log


def test_email_is_encrypted_before_signing_in(mail):
    portfolio_alerts.send_test()
    assert [e[0] for e in mail] == ["connect", "starttls", "login", "send"]
    assert mail[1] == ("starttls", True)
    message = mail[3][1]
    assert message["To"] == "owner@example.test" and message["From"] == "sender@example.test"


def test_port_465_is_encrypted_from_the_start(mail, monkeypatch):
    monkeypatch.setenv("COMPOUNDOS_SMTP_PORT", "465")
    ns.send_email("Title", "Body")
    assert mail[0] == ("connect", "smtp.example.test", 465, True)


def test_a_server_without_email_settings_has_no_channel(monkeypatch):
    monkeypatch.setattr(ns.sys, "platform", "linux")
    monkeypatch.delenv("COMPOUNDOS_SMTP_HOST", raising=False)
    assert ns.delivery_channel() is None and ns.channel_adapter() is None
    with pytest.raises(ValueError, match="email settings"):
        portfolio_alerts.send_test()
