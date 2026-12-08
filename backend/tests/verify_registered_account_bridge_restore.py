"""One exact TEST pg_dump/pg_restore exercise; retain all artifacts and databases.

No Worker, provider installation, migration, history rewrite or cleanup is used.
``restore`` refuses any existing target or artifact. ``audit`` only reads them.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from uuid import uuid4

import psycopg
from accept_registered_account_bridge import (
    BASELINE,
    DATABASE,
    FLAGS,
    MANIFEST,
    ROOT,
    _inventory,
    _read_json,
    checked_engine,
    fingerprint,
    guarded_reads,
    retained,
    store_new,
    validate_inventory,
)
from accept_registered_account_bridge import (
    audit as source_audit,
)
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session

from laicai.execution import (
    account_exports,
    accounts,
    comparison_exports,
    comparison_service,
    replay,
)
from laicai.execution.models import SimulationAccount
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health

RESTORED = "laicai_test_registered_bridge_restore20261011"
CONTRACT = "registered-account-bridge-restore/v1"
FLAG = "LAICAI_REGISTERED_BRIDGE_RESTORE_ACCEPTANCE"
HOST, PORT, ROLE = "127.0.0.1", 15432, "laicai"
BIN = ROOT / ".tools" / "postgresql-17.11" / "pgsql" / "bin"
DUMP = ROOT / "artifacts" / "registered-account-bridge-20261011.dump"
RESULT = ROOT / "artifacts" / "registered-account-bridge-restore-20261011.json"
AUDIT = ROOT / "artifacts" / "registered-account-bridge-restore-audit-20261011.json"
OWNER_PREFIX = "laicai:registered-account-bridge-restore/20261011:"


def sha256_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def settings(database, password):
    if database not in (DATABASE, RESTORED):
        raise RuntimeError("BRIDGE_RESTORE_EXACT_DATABASE_REQUIRED")
    url = URL.create(
        "postgresql+psycopg",
        username=ROLE,
        password=password,
        host=HOST,
        port=PORT,
        database=database,
    )
    return Settings(database_url=SecretStr(url.render_as_string(hide_password=False)))


def connection(settings_value, *, autocommit=False):
    return psycopg.connect(
        settings_value.psycopg_conninfo(), connect_timeout=3, autocommit=autocommit
    )


def target_metadata(source_settings):
    with connection(source_settings, autocommit=True) as original:
        if original.execute(
            "SELECT current_database(),host(inet_server_addr()),inet_server_port(),current_user"
        ).fetchone() != (DATABASE, HOST, PORT, ROLE):
            raise RuntimeError("BRIDGE_RESTORE_SOURCE_IDENTITY_MISMATCH")
        return original.execute(
            "SELECT pg_get_userbyid(datdba),shobj_description(oid,'pg_database') "
            "FROM pg_database WHERE datname=%s",
            (RESTORED,),
        ).fetchone()


def tools(password):
    # Ignore inherited libpq endpoint/service options, including credential URLs.
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PG")}
    environment["PGPASSWORD"] = password
    environment["PGCONNECT_TIMEOUT"] = "3"
    for name in ("pg_dump", "pg_restore"):
        path = BIN / (name + ".exe")
        if not path.is_file():
            raise RuntimeError("BRIDGE_RESTORE_POSTGRES_TOOLS_REQUIRED")
        result = subprocess.run(
            [str(path), "--version"],
            env=environment,
            capture_output=True,
            timeout=10,
            check=False,
        )
        if result.returncode or b"17.11" not in result.stdout:
            raise RuntimeError("BRIDGE_RESTORE_POSTGRES_VERSION_MISMATCH")
    return environment


def preflight(source, source_settings, password):
    if any(path.exists() for path in (DUMP, RESULT)):
        raise RuntimeError("BRIDGE_RESTORE_PRIOR_ARTIFACTS_REFUSED")
    if target_metadata(source_settings) is not None:
        raise RuntimeError("BRIDGE_RESTORE_EXISTING_TARGET_REFUSED")
    environment = tools(password)
    manifest, baseline = retained(source)
    audit = source_audit(source)
    if audit["accounts"] != 8 or audit["registered_submissions"] != 4:
        raise RuntimeError("BRIDGE_RESTORE_SOURCE_INVENTORY_MISMATCH")
    return manifest, baseline, audit, environment


def execute_tool(name, database, environment, arguments):
    if (name, database) not in (("pg_dump", DATABASE), ("pg_restore", RESTORED)):
        raise RuntimeError("BRIDGE_RESTORE_TOOL_TARGET_MISMATCH")
    command = [
        str(BIN / (name + ".exe")),
        "--host=" + HOST,
        "--port=" + str(PORT),
        "--username=" + ROLE,
        "--dbname=" + database,
        "--no-password",
        *arguments,
    ]
    # Raw PostgreSQL errors/parameters never enter stdout, stderr or result artifacts.
    result = subprocess.run(command, env=environment, capture_output=True, timeout=120, check=False)
    if result.returncode:
        raise RuntimeError("BRIDGE_RESTORE_" + name.upper() + "_FAILED")


def create_target(source_settings, marker):
    with connection(source_settings, autocommit=True) as original:
        if original.execute("SELECT 1 FROM pg_database WHERE datname=%s", (RESTORED,)).fetchone():
            raise RuntimeError("BRIDGE_RESTORE_EXISTING_TARGET_REFUSED")
        original.execute(
            sql.SQL("CREATE DATABASE {} OWNER {} TEMPLATE template0").format(
                sql.Identifier(RESTORED), sql.Identifier(ROLE)
            )
        )
        original.execute(
            sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(RESTORED), sql.Literal(marker)
            )
        )


def restored_engine(password):
    engine = create_database_engine(settings(RESTORED, password))
    try:
        if (engine.url.host, engine.url.port, engine.url.database) != (HOST, PORT, RESTORED):
            raise RuntimeError("BRIDGE_RESTORE_TARGET_IDENTITY_MISMATCH")
        with engine.connect() as bound:
            if bound.scalar(text("SELECT current_database()")) != RESTORED:
                raise RuntimeError("BRIDGE_RESTORE_TARGET_IDENTITY_MISMATCH")
        if database_health(engine).status != "ready":
            raise RuntimeError("BRIDGE_RESTORE_TARGET_NOT_READY")
        return engine
    except Exception:
        engine.dispose()
        raise


def validate_trigger_states(rows):
    if (
        not rows
        or any(
            len(row) != 4
            or any(not isinstance(value, str) or not value for value in row)
            or row[0] != "public"
            or row[3] not in ("O", "A")
            for row in rows
        )
        or len({tuple(row[:3]) for row in rows}) != len(rows)
    ):
        raise RuntimeError("BRIDGE_RESTORE_TRIGGER_NOT_ENABLED")
    return [
        dict(zip(("schema", "table", "name", "enabled"), row, strict=True)) for row in sorted(rows)
    ]


def trigger_states(engine):
    # pg_get_triggerdef omits tgenabled. Check actual execution status separately
    # without changing the shared baseline or any trigger/history configuration.
    with guarded_reads(engine), engine.connect() as bound:
        rows = [
            tuple(row)
            for row in bound.execute(
                text(
                    "SELECT n.nspname,c.relname,t.tgname,t.tgenabled::text "
                    "FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND NOT t.tgisinternal "
                    "ORDER BY n.nspname,c.relname,t.tgname"
                )
            )
        ]
    return validate_trigger_states(rows)


def verify(source, restored, manifest, baseline):
    if fingerprint(source) != baseline or fingerprint(restored) != baseline:
        raise RuntimeError("BRIDGE_RESTORE_FULL_FINGERPRINT_MISMATCH")
    enabled = trigger_states(source)
    if enabled != trigger_states(restored) or len(enabled) != baseline["schema"]["trigger_count"]:
        raise RuntimeError("BRIDGE_RESTORE_TRIGGER_STATE_MISMATCH")
    ledgers, reports, replayed = {}, {}, []
    with (
        guarded_reads(source),
        guarded_reads(restored),
        Session(source) as original,
        Session(restored) as copy,
        original.begin(),
        copy.begin(),
    ):
        validate_inventory(manifest, _inventory(original))
        validate_inventory(manifest, _inventory(copy))
        expected_accounts = {
            item[f"{role}_account_id"]
            for item in manifest["items"]
            for role in ("strategy", "benchmark")
        }
        identifiers = set(original.scalars(select(SimulationAccount.id)))
        if identifiers != expected_accounts or len(identifiers) != 8:
            raise RuntimeError("BRIDGE_RESTORE_ACCOUNT_SET_MISMATCH")
        for identifier in sorted(identifiers):
            a = accounts.read_account(original, identifier, test_scope=True)
            b = accounts.read_account(copy, identifier, test_scope=True)
            if a != b:
                raise RuntimeError("BRIDGE_RESTORE_ACCOUNT_REPLAY_MISMATCH")
            replayed.append(
                {
                    "id": identifier,
                    "revision": a["revision"],
                    "state_hash": a["state_hash"],
                    "binding_hash": a["binding_hash"],
                }
            )
        for item in manifest["items"]:
            identifier, revision = item["strategy_account_id"], item["revision"]
            a = account_exports.load(
                original, identifier, scope="fixture", expected_revision=revision
            )
            b = account_exports.load(copy, identifier, scope="fixture", expected_revision=revision)
            if a != b or a["ledger_id"] != item["ledger_id"]:
                raise RuntimeError("BRIDGE_RESTORE_LEDGER_MISMATCH")
            hashes = {}
            for format in ("json", "csv"):
                exported = account_exports.render(a, format).content
                if exported != account_exports.render(b, format).content:
                    raise RuntimeError("BRIDGE_RESTORE_LEDGER_BYTES_MISMATCH")
                hashes[format + "_sha256"] = hashlib.sha256(exported).hexdigest()
            ledgers[identifier] = {"ledger_id": a["ledger_id"], **hashes}
            report_id = item["current_report_id"]
            a = comparison_service.detail(original, identifier, report_id, scope="fixture")
            b = comparison_service.detail(copy, identifier, report_id, scope="fixture")
            if a != b or a["summary"]["point_count"] != 3:
                raise RuntimeError("BRIDGE_RESTORE_COMPARISON_MISMATCH")
            hashes = {}
            for format in ("json", "csv"):
                exported = comparison_exports.render(a, format).content
                if exported != comparison_exports.render(b, format).content:
                    raise RuntimeError("BRIDGE_RESTORE_COMPARISON_BYTES_MISMATCH")
                hashes[format + "_sha256"] = hashlib.sha256(exported).hexdigest()
            reports[report_id] = {"payload_hash": replay.digest(a), **hashes}
    if fingerprint(source) != baseline or fingerprint(restored) != baseline:
        raise RuntimeError("BRIDGE_RESTORE_VERIFICATION_CHANGED_DATABASE")
    if trigger_states(source) != enabled or trigger_states(restored) != enabled:
        raise RuntimeError("BRIDGE_RESTORE_TRIGGER_STATE_CHANGED")
    return {
        "accounts_replayed": replayed,
        "ledgers": ledgers,
        "comparisons": reports,
        "all_tables_schema_and_sequences_identical": True,
        "source_and_restored_unchanged_after_reads": True,
        "ledger_json_csv_bytes_identical": True,
        "comparison_json_csv_bytes_identical": True,
        "public_noninternal_trigger_states_identical_and_enabled": True,
        "enabled_trigger_count": len(enabled),
        "enabled_trigger_counts": {
            state: sum(row["enabled"] == state for row in enabled) for state in ("O", "A")
        },
        "trigger_states_hash": replay.digest(enabled),
        "trigger_states": enabled,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("preflight", "restore", "audit"))
    action = parser.parse_args().action
    if any(os.environ.get(flag) != "1" for flag in (*FLAGS, FLAG)):
        raise RuntimeError("BRIDGE_RESTORE_EXPLICIT_ISOLATION_REQUIRED")
    password = (ROOT / ".tools" / "pg-init-password").read_text(encoding="utf-8").strip()
    if not password:
        raise RuntimeError("BRIDGE_RESTORE_PASSWORD_REQUIRED")
    source_settings = settings(DATABASE, password)
    source = checked_engine(source_settings)
    restored = None
    try:
        if action in ("preflight", "restore"):
            manifest, baseline, audit, environment = preflight(source, source_settings, password)
            if action == "preflight":
                print(
                    json.dumps(
                        {
                            "preflight": True,
                            "source_database": DATABASE,
                            "restored_database": RESTORED,
                            "restore_target_absent": True,
                            "artifacts_absent": True,
                            "source_audit": audit,
                            "postgres_tools": "17.11",
                            "worker_started": False,
                        }
                    )
                )
                return
            marker = OWNER_PREFIX + uuid4().hex
            # Exclusive placeholder prevents accidental overwrite or concurrent dump runs.
            with DUMP.open("xb"):
                pass
            execute_tool("pg_dump", DATABASE, environment, ["-Fc", "--file=" + str(DUMP)])
            if fingerprint(source) != baseline:
                raise RuntimeError("BRIDGE_RESTORE_SOURCE_CHANGED_DURING_DUMP")
            create_target(source_settings, marker)
            execute_tool(
                "pg_restore",
                RESTORED,
                environment,
                [
                    "--no-owner",
                    "--exit-on-error",
                    "--single-transaction",
                    str(DUMP),
                ],
            )
        else:
            manifest, baseline = retained(source)
            previous = _read_json(RESULT)
            marker = previous.get("database_comment")
            if (
                previous.get("contract") != CONTRACT
                or previous.get("source_database") != DATABASE
                or previous.get("restored_database") != RESTORED
                or previous.get("source_fingerprint") != manifest["fingerprint"]
                or not isinstance(marker, str)
                or not marker.startswith(OWNER_PREFIX)
                or previous.get("dump_sha256") != sha256_file(DUMP)
            ):
                raise RuntimeError("BRIDGE_RESTORE_RETAINED_ARTIFACT_MISMATCH")
        if target_metadata(source_settings) != (ROLE, marker):
            raise RuntimeError("BRIDGE_RESTORE_TARGET_OWNER_MISMATCH")
        restored = restored_engine(password)
        verification = verify(source, restored, manifest, baseline)
        result = {
            "contract": CONTRACT,
            "verified": True,
            "data_mode": "fixture",
            "source_database": DATABASE,
            "restored_database": RESTORED,
            "database_comment": marker,
            "source_manifest": str(MANIFEST.relative_to(ROOT)),
            "source_manifest_sha256": sha256_file(MANIFEST),
            "source_baseline_sha256": sha256_file(BASELINE),
            "source_fingerprint": manifest["fingerprint"],
            "tables": len(baseline) - 1,
            "schema": baseline["schema"],
            "dump": str(DUMP.relative_to(ROOT)),
            "dump_bytes": DUMP.stat().st_size,
            "dump_sha256": sha256_file(DUMP),
            "verified_at": replay.encode(datetime.now(UTC)),
            "worker_started": False,
            **verification,
        }
        if action == "restore":
            store_new(RESULT, result)
        elif not AUDIT.exists():
            store_new(AUDIT, result)
        print(json.dumps(result, ensure_ascii=False))
    finally:
        source.dispose()
        if restored is not None:
            restored.dispose()


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        code = (
            str(error)
            if isinstance(error, RuntimeError) and re.fullmatch(r"BRIDGE_[A-Z_]{1,100}", str(error))
            else "BRIDGE_RESTORE_FAILED"
        )
        print(
            f"Registered bridge restore failed ({type(error).__name__}, {code}).", file=sys.stderr
        )
        print(
            "Retain any newly created archive/database; never overwrite, drop or reseed.",
            file=sys.stderr,
        )
        sys.exit(1)
