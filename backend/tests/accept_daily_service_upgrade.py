"""Finite read-only capture/restore/upgrade audit; never operate a service or database.

Use the private LAICAI_DATABASE_URL for the exact daily source, plus
LAICAI_DAILY_UPGRADE_AUDIT=1. An operator stops writers, creates/restores the
separate backup database, and migrates explicitly outside this utility.
"""

import argparse
import hashlib
import json
import os
import re
import sys
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import daily_upgrade_preservation as preservation
from accept_account_matrix import fingerprint
from sqlalchemy import create_engine, text

from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

CONTRACT = "daily-service-upgrade-acceptance/v1"
DATABASE = "laicai_preview"
RESTORE_DATABASE = "laicai_test_daily_cutover_restore20261012"
ROOT = Path(__file__).resolve().parents[2]
CAPTURE = ROOT / "artifacts" / "daily-cutover-capture-20261012.json"
RESTORE_CHECK = ROOT / "artifacts" / "daily-cutover-restore-check-20261012.json"
VERIFIED = ROOT / "artifacts" / "daily-cutover-verified-20261012.json"
CAPTURE_FIELDS = {
    "contract",
    "captured_at",
    "database",
    "baseline",
    "baseline_sha256",
    "fingerprint",
    "fingerprint_sha256",
}


class AuditRejected(ValueError):
    """Only static codes are safe to report; never use an external error message."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def reject(code):
    raise AuditRejected("DAILY_CUTOVER_" + code)


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode()
    ).hexdigest()


def check_target(engine, target):
    if os.environ.get("LAICAI_DAILY_UPGRADE_AUDIT") != "1":
        reject("EXPLICIT_AUDIT_REQUIRED")
    url = engine.url
    if target not in (DATABASE, RESTORE_DATABASE) or (
        url.drivername != "postgresql+psycopg"
        or (url.host, url.port, url.username, url.database)
        != ("127.0.0.1", 15432, "laicai", target)
        or url.query
    ):
        reject("EXACT_TARGET_REQUIRED")


def connected_identity(connection, target):
    identity = connection.execute(
        text("SELECT current_database(),current_user,host(inet_server_addr()),inet_server_port()")
    ).one()
    if tuple(identity) != (target, "laicai", "127.0.0.1", 15432):
        reject("CONNECTED_IDENTITY_MISMATCH")


def read_fingerprint(engine, target, revision):
    """Use the existing complete fingerprint, on one identity-checked connection."""
    check_target(engine, target)
    with engine.connect() as connection:
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        connected_identity(connection, target)
        # The reusable helper owns SET TRANSACTION as its first statement. Keep
        # this physical connection, but end the identity-only preflight first.
        connection.rollback()
        borrowed = SimpleNamespace(connect=lambda: nullcontext(connection))
        result = fingerprint(borrowed)
        connected_identity(connection, target)
        if connection.scalar(text("SHOW transaction_read_only")) != "on" or (
            connection.scalar(text("SHOW transaction_isolation")) != "repeatable read"
        ):
            reject("READ_ONLY_SNAPSHOT_REQUIRED")
        if [
            row[0]
            for row in connection.execute(text("SELECT version_num FROM public.alembic_version"))
        ] != [revision]:
            reject("SCHEMA_REVISION_MISMATCH")
        return result


def store_new(path, value):
    if not path.parent.is_dir() or path.parent.is_symlink():
        reject("ARTIFACT_DIRECTORY_REQUIRED")
    encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False)
    with path.open("x", encoding="utf-8", newline="\n") as target:
        target.write(encoded + "\n")


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            reject("CAPTURE_INVALID")
        value[key] = item
    return value


def read_capture():
    if CAPTURE.is_symlink() or CAPTURE.stat().st_size > 16 * 1024 * 1024:
        reject("CAPTURE_INVALID")
    with CAPTURE.open(encoding="utf-8") as source:
        saved = json.load(source, object_pairs_hook=_unique_object)
    if type(saved) is not dict or set(saved) != CAPTURE_FIELDS:
        reject("CAPTURE_INVALID")
    baseline, full = saved["baseline"], saved["fingerprint"]
    if (
        saved["contract"] != CONTRACT
        or saved["database"] != DATABASE
        or type(baseline) is not dict
        or set(baseline) != {"contract", "database", "schema_revision", "catalog", "rows"}
        or baseline["contract"] != preservation.CONTRACT
        or baseline["database"] != DATABASE
        or baseline["schema_revision"] != preservation.FROM_REVISION
        or type(baseline["catalog"]) is not dict
        or set(baseline["catalog"]) != set(preservation.CATALOG_SQL)
        or type(baseline["rows"]) is not dict
        or type(full) is not dict
        or "schema" not in full
        or "alembic_version" not in full
        or saved["baseline_sha256"] != digest(baseline)
        or saved["fingerprint_sha256"] != digest(full)
    ):
        reject("CAPTURE_INVALID")
    captured_at = datetime.fromisoformat(saved["captured_at"])
    if captured_at.utcoffset() is None:
        reject("CAPTURE_INVALID")
    return saved


def capture(engine):
    check_target(engine, DATABASE)
    baseline = preservation.capture(engine)
    full = read_fingerprint(engine, DATABASE, preservation.FROM_REVISION)
    if preservation.capture(engine) != baseline:
        reject("SOURCE_CHANGED_DURING_CAPTURE")
    result = {
        "contract": CONTRACT,
        "captured_at": datetime.now(UTC).isoformat(),
        "database": DATABASE,
        "baseline": baseline,
        "baseline_sha256": digest(baseline),
        "fingerprint": full,
        "fingerprint_sha256": digest(full),
    }
    store_new(CAPTURE, result)
    return {"captured": True, "fingerprint_sha256": result["fingerprint_sha256"]}


def restore_check(engine, restored_engine):
    check_target(engine, DATABASE)
    check_target(restored_engine, RESTORE_DATABASE)
    saved = read_capture()
    if preservation.capture(engine) != saved["baseline"]:
        reject("STOPPED_SOURCE_CHANGED")
    original = read_fingerprint(engine, DATABASE, preservation.FROM_REVISION)
    if original != saved["fingerprint"]:
        reject("STOPPED_SOURCE_CHANGED")
    restored = read_fingerprint(restored_engine, RESTORE_DATABASE, preservation.FROM_REVISION)
    if restored != saved["fingerprint"]:
        reject("RESTORE_FINGERPRINT_MISMATCH")
    if read_fingerprint(engine, DATABASE, preservation.FROM_REVISION) != original:
        reject("SOURCE_CHANGED_DURING_RESTORE_CHECK")
    result = {
        "contract": CONTRACT,
        "verified": True,
        "checked_at": datetime.now(UTC).isoformat(),
        "database": DATABASE,
        "restore_database": RESTORE_DATABASE,
        "schema_revision": preservation.FROM_REVISION,
        "source_unchanged": True,
        "complete_fingerprint_equal": True,
        "table_count": len(original) - 1,
        "fingerprint_sha256": saved["fingerprint_sha256"],
        "baseline_sha256": saved["baseline_sha256"],
    }
    store_new(RESTORE_CHECK, result)
    return result


def verify(engine):
    check_target(engine, DATABASE)
    saved = read_capture()
    before = read_fingerprint(engine, DATABASE, preservation.TO_REVISION)
    verified = preservation.verify(engine, saved["baseline"])
    after = read_fingerprint(engine, DATABASE, preservation.TO_REVISION)
    if after != before:
        reject("SOURCE_CHANGED_DURING_VERIFY")
    result = {
        "contract": CONTRACT,
        "verified": verified["verified"],
        "checked_at": datetime.now(UTC).isoformat(),
        "database": DATABASE,
        **{
            name: verified[name]
            for name in (
                "from_revision",
                "to_revision",
                "preserved_tables",
                "added_tables",
                "trigger_count",
                "catalog_sha256",
            )
        },
        "baseline_sha256": saved["baseline_sha256"],
        "before_upgrade_fingerprint_sha256": saved["fingerprint_sha256"],
        "after_upgrade_fingerprint_sha256": digest(after),
        "stable_during_verification": True,
    }
    store_new(VERIFIED, result)
    return result


class Parser(argparse.ArgumentParser):
    def error(self, _message):
        reject("INVALID_ARGUMENTS")


def main(argv=None):
    engine = restored = None
    try:
        parser = Parser(description=__doc__)
        parser.add_argument("action", choices=("capture", "restore-check", "verify"))
        action = parser.parse_args(argv).action
        if os.environ.get("LAICAI_DAILY_UPGRADE_AUDIT") != "1":
            reject("EXPLICIT_AUDIT_REQUIRED")
        output = {"capture": CAPTURE, "restore-check": RESTORE_CHECK, "verify": VERIFIED}[action]
        if output.exists() or output.is_symlink():
            reject("ARTIFACT_ALREADY_EXISTS")
        settings = Settings()
        engine = create_database_engine(settings)
        check_target(engine, DATABASE)
        if action == "restore-check":
            restored = create_engine(
                engine.url.set(database=RESTORE_DATABASE),
                hide_parameters=True,
                connect_args={
                    "connect_timeout": settings.db_connect_timeout,
                    "options": "-c statement_timeout=3000",
                },
            )
            result = restore_check(engine, restored)
        else:
            result = capture(engine) if action == "capture" else verify(engine)
        print(
            json.dumps(
                {"action": action, "database": DATABASE, "artifact": output.name, **result},
                ensure_ascii=True,
            )
        )
        return 0
    except Exception as error:
        code = "DAILY_CUTOVER_AUDIT_FAILED"
        if isinstance(error, AuditRejected) and re.fullmatch(
            r"DAILY_CUTOVER_[A-Z_]{1,80}", error.code
        ):
            code = error.code
        elif isinstance(error, preservation.PreservationRejected):
            code = "DAILY_CUTOVER_PRESERVATION_REJECTED"
        print(json.dumps({"verified": False, "code": code}), file=sys.stderr)
        return 1
    finally:
        for resource in (restored, engine):
            if resource is not None:
                try:
                    resource.dispose()
                except Exception:
                    pass  # Do not leak driver or connection diagnostics during cleanup.


if __name__ == "__main__":
    sys.exit(main())
