"""Sprint 007 Slice A — Backup service.

PostgreSQL custom dump → read back → age encryption → SHA256 → atomic write.
Fail closed if encryption not configured. Cloud-sync paths blocked.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

from apps.api.config import get_database_url
from apps.api.models import BackupRecord

# ═══════════════════════════════════════════════════════════════════════════
# Constants
# ═══════════════════════════════════════════════════════════════════════════

CLOUD_SYNC_PATHS = {
    "iCloud", "Mobile Documents", "Dropbox", "OneDrive",
    "Google Drive", "Box Sync",
}

MIN_FREE_SPACE_FACTOR = 2  # need 2× DB size free

# ═══════════════════════════════════════════════════════════════════════════


def libpq(db_url: str) -> tuple[str, dict[str, str]]:
    """The address PostgreSQL's own tools accept. The password stays out of the process list."""
    url = make_url(db_url)
    env = {**os.environ, **({"PGPASSWORD": url.password} if url.password else {})}
    address = URL.create(
        "postgresql", url.username, host=url.host, port=url.port, database=url.database
    )
    return address.render_as_string(), env


def get_db_size_bytes(db_url: str) -> int:
    """Estimate database size for disk-space pre-flight."""
    address, env = libpq(db_url)
    result = subprocess.run(
        ["psql", "-d", address, "-tAc",
         "SELECT pg_database_size(current_database())"],
        capture_output=True, text=True, timeout=10, env=env,
    )
    return int(result.stdout.strip() or 0)


def get_db_size_bytes_via_pg_dump() -> int:
    """Estimate by checking current database size via psql."""
    return get_db_size_bytes(get_database_url())


def is_cloud_sync_path(path: str) -> bool:
    """Detect known cloud-sync directories by path component matching."""
    resolved = os.path.realpath(path)
    components = set(c.lower() for c in Path(resolved).parts)
    markers_lower = {m.lower() for m in CLOUD_SYNC_PATHS}
    return bool(components & markers_lower)


def check_destination(dest_dir: str, db_size: int) -> str | None:
    """Pre-flight checks. Returns error string or None."""
    if is_cloud_sync_path(dest_dir):
        return "Cloud-sync destination forbidden"
    if not os.path.isdir(dest_dir):
        return f"Destination directory does not exist: {dest_dir}"
    if not os.access(dest_dir, os.W_OK):
        return f"Destination directory not writable: {dest_dir}"
    stat = os.statvfs(dest_dir)
    free = stat.f_frsize * stat.f_bavail
    if free < db_size * MIN_FREE_SPACE_FACTOR:
        return f"Disk space low: {free} free, {db_size * MIN_FREE_SPACE_FACTOR} needed"
    # Check for mount (empty root may indicate unmounted external disk)
    if free == 0:
        return "Destination has zero available blocks — possible unmounted disk"
    return None


def run_backup(
    session: Session,
    dest_dir: str,
    age_recipient: str,
    db_url: str,
) -> BackupRecord:
    """Full backup pipeline. Returns completed BackupRecord."""
    db_size = 0
    try:
        db_size = get_db_size_bytes(db_url)
    except Exception:
        import logging
        logging.getLogger(__name__).warning("Could not determine DB size", exc_info=True)
        db_size = 0

    err = check_destination(dest_dir, db_size)
    if err:
        record = _create_record(dest_dir, "failed", error_detail=err)
        session.add(record)
        bid = str(record.id)
        session.commit()
        _maybe_notify_backup(record_id=bid, status="failed")
        return record

    record = _create_record(dest_dir, "requested")
    session.add(record)
    session.commit()
    dest = Path(dest_dir)

    try:
        # Phase 1: Dump, read the dump back, encrypt
        record.status = "running"
        session.commit()
        encrypted_path = _do_dump_and_encrypt(db_url, dest, age_recipient, record)
        record.file_size_bytes = os.path.getsize(str(encrypted_path))
        record.encryption = "age"
        record.age_recipient = age_recipient
        session.commit()

        # Phase 2: Hash (covers ciphertext for integrity verification)
        record.sha256 = _sha256_of(encrypted_path)
        session.commit()

        # Success
        record.status = "completed"
        record.completed_at = datetime.now(timezone.utc)
        record.error_detail = None
        bid = str(record.id)
        session.commit()
        _maybe_notify_backup(record_id=bid, status="completed")
        return record

    except Exception as e:
        record.status = "failed"
        record.completed_at = datetime.now(timezone.utc)
        record.error_detail = _sanitize_error(str(e))
        bid = str(record.id)
        session.commit()
        _maybe_notify_backup(record_id=bid, status="failed")
        return record


def _maybe_notify_backup(*, record_id: str, status: str) -> None:
    """Dispatch Backup notification after record is committed. Terminal statuses only."""
    import logging
    _log = logging.getLogger(__name__)
    if status not in ("completed", "failed"):
        return
    event_type = "backup_complete" if status == "completed" else "backup_failed"
    severity = "info" if status == "completed" else "warning"
    try:
        from uuid import UUID

        from apps.api.database import SessionLocal
        from apps.api.services.notification_service import (
            channel_adapter,
            dispatch_notification,
        )
        household_id = _resolve_household_id()
        if household_id is None:
            _log.warning("Backup notification skipped — no household found")
            return
        ns = SessionLocal()
        try:
            dispatch_notification(
                ns, source="backup", event_type=event_type,
                severity=severity, household_id=UUID(household_id),
                # One warning a day while failures last, not one for each retry.
                entity_id=record_id if status == "completed" else None,
                adapter=channel_adapter(),
            )
        except Exception:
            ns.rollback()
            _log.warning(
                "Backup notification dispatch failed for record %s",
                record_id, exc_info=True,
            )
        finally:
            ns.close()
    except Exception:
        _log.warning("Backup notification session unavailable", exc_info=True)


def _resolve_household_id() -> str | None:
    """Resolve the singleton household ID for backup notifications.
    Returns None if no household exists. Raises on database error."""
    from sqlalchemy import text

    from apps.api.database import SessionLocal
    s = SessionLocal()
    try:
        row = s.execute(text("SELECT id FROM household_profiles LIMIT 1")).fetchone()
        return str(row[0]) if row else None
    finally:
        s.close()


def verify_backup(path: str, identity: str) -> str | None:
    """Verify an existing backup with the Owner's private key file. Returns error or None."""
    return _do_verify(Path(path), identity)


# ═══════════════════════════════════════════════════════════════════════════
# Internal helpers
# ═══════════════════════════════════════════════════════════════════════════


def _create_record(
    dest_dir: str,
    status: str,
    error_detail: str | None = None,
) -> BackupRecord:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    return BackupRecord(
        id=uuid4(),
        backup_type="full",
        file_path=str(Path(dest_dir) / f"compoundos_backup_{stamp}.age"),
        status=status,
        error_detail=error_detail,
        started_at=datetime.now(timezone.utc),
    )


def _do_dump_and_encrypt(
    db_url: str, dest: Path, age_recipient: str, record: BackupRecord,
) -> Path:
    """Dump, prove the whole dump is readable, encrypt, then move it into place.

    The server holds only the public key, so the dump is checked before it is encrypted.
    The readable copy lives in a private temporary folder (in memory on the server).
    """
    age_path = Path(record.file_path)
    tmp_age = Path(str(age_path) + ".tmp")
    address, env = libpq(db_url)
    with TemporaryDirectory(prefix="compoundos-backup-") as folder:
        dump = str(Path(folder) / "dump")
        try:
            _run(["pg_dump", "--format=custom", "--file", dump, "--dbname", address], 600, env)
            _run(["pg_restore", "--file", os.devnull, dump], 600)
            _run(["age", "--encrypt", "-r", age_recipient, "-o", str(tmp_age), dump], 120)
            os.chmod(tmp_age, 0o600)
            os.rename(tmp_age, age_path)
            return age_path
        finally:
            tmp_age.unlink(missing_ok=True)


def _run(command: list[str], timeout: int, env: dict[str, str] | None = None) -> None:
    done = subprocess.run(command, capture_output=True, timeout=timeout, env=env)
    if done.returncode != 0:
        detail = _sanitize_error(done.stderr.decode(errors="replace"))
        raise RuntimeError(f"{command[0]} failed (rc={done.returncode}): {detail}")


def _sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(str(path), "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _do_verify(backup_path: Path, identity: str) -> str | None:
    """Decrypt + manifest check. Returns error or None."""
    tmp_dec = Path(str(backup_path) + ".verify.tmp")
    try:
        # Decrypt
        r = subprocess.run(
            ["age", "--decrypt", "-i", identity, "-o", str(tmp_dec), str(backup_path)],
            capture_output=True, text=True, timeout=30,
        )
        if r.returncode != 0:
            return f"age decrypt failed: {_sanitize_error(r.stderr)}"

        # Read manifest from custom format
        r2 = subprocess.run(
            ["pg_restore", "--list", str(tmp_dec)],
            capture_output=True, text=True, timeout=30,
        )
        if r2.returncode != 0:
            return f"pg_restore list failed: {_sanitize_error(r2.stderr)}"
        if not r2.stdout.strip():
            return "pg_restore returned empty manifest"
        return None
    finally:
        if tmp_dec.exists():
            tmp_dec.unlink()


def _sanitize_error(msg: str) -> str:
    """Strip potential secrets from error messages."""
    # Remove known credential patterns
    for marker in ("password=", "PASSWORD=", "api_key=", "sk-"):
        msg = _redact_param(msg, marker)
    return msg[:1000]


def _redact_param(msg: str, key: str) -> str:
    import re
    return re.sub(rf"{re.escape(key)}\S+", key + "***", msg)
