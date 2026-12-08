"""One opted-in native backup/empty-target restore in new owned TEST databases.

No Worker, source collection, TCP API, scheduler or retained database is used.
The product restore retains its target; only this separately owned acceptance
cleans a fully verified target. Every incomplete case retains both databases.
"""

import hashlib
import json
import os
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import current_schema_restore_checks as catalog
import psycopg
import pytest
from process_database_support import ProcessDatabaseError, isolated_process_database
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.market.models import Instrument, WatchlistItem
from laicai.platform import local_backup_database as database
from laicai.platform import local_backup_files as files
from laicai.platform import local_backup_service as service
from laicai.platform import local_backup_tools as tools
from laicai.platform import security_audit_store as audit
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.local_backup_contract import canonical
from laicai.platform.security_audit_contract import Event
from laicai.platform.security_audit_models import SecurityAuditEvent

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_LOCAL_BACKUP_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_LOCAL_BACKUP_TEST_ADMIN_URL"
UNKNOWN = "LOCAL_BACKUP_PG_OUTCOME_UNCONFIRMED"
_PHASES = frozenset(
    {
        "source_creation",
        "source_identity",
        "migrated_baseline",
        "seed",
        "seed_validation",
        "initialize",
        "create",
        "sealed_verification",
        "restore",
        "target_identity",
        "restored_comparison",
        "schema_rejection",
        "target_cleanup",
        "source_cleanup",
        "complete",
    }
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit local backup and owned TEST database opt-ins required",
    ),
]


class Incomplete(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def _diagnostic(error):
    if type(error) is AssertionError:
        return {"test_error_kind": "AssertionError", "code": "LOCAL_BACKUP_PG_ASSERTION_FAILED"}
    for module, kind, error_type in (
        (files, "LocalBackupFilesError", files.LocalBackupFilesError),
        (service, "LocalBackupError", service.LocalBackupError),
        (tools, "LocalBackupToolError", tools.LocalBackupToolError),
        (database, "LocalBackupDatabaseError", database.LocalBackupDatabaseError),
    ):
        code = vars(error).get("code")
        if type(error) is error_type and type(code) is str and code in module._CODES:
            return {"test_error_kind": kind, "code": code}
    if type(error) is ProcessDatabaseError:
        return {"test_error_kind": "ProcessDatabaseError", "code": UNKNOWN}
    return {"test_error_kind": "UNKNOWN", "code": UNKNOWN}


def _remember(receipt, error, *, secondary=False):
    value = {"stage": receipt.get("stage", "source_creation"), **_diagnostic(error)}
    if secondary:
        receipt.setdefault("cleanup_failures", []).append(value)
    else:
        receipt.setdefault("primary_failure", value)


def _phase(output, receipt, name):
    assert name in _PHASES
    phases = receipt.setdefault("phases", [])
    assert len(phases) < 32
    value = {
        "contract": "local-backup-pg-phase/v1",
        "stage": name,
        "checked_at": datetime.now(UTC).isoformat(),
    }
    receipt["stage"] = name
    phases.append(value)
    _save(output / f"phase-{len(phases):02d}.json", value)


def _settings():
    value = os.environ.get(ADMIN, "")
    try:
        url = make_url(value)
        assert url.drivername == "postgresql+psycopg"
        assert (url.host, url.port, url.username, url.database) == (
            "127.0.0.1",
            15432,
            "laicai",
            "laicai_test_local_backup_admin",
        )
        assert url.password and not url.query
    except Exception:
        pytest.fail("LOCAL_BACKUP_PG_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(value), static_dir=None)


def _save(path, value):
    # Catalog originals include PostgreSQL bigint limits, not JS-safe HTTP numbers.
    raw = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")
    with path.open("xb") as stream:
        assert stream.write(raw) == len(raw)
        stream.flush()
        os.fsync(stream.fileno())
    return {"bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}


def _dispose(engine):
    engine.dispose()


def _identity(engine):
    with engine.connect() as connection:
        value = dict(
            connection.execute(
                text(
                    "SELECT current_database() AS database,d.oid,d.datdba::bigint AS owner,"
                    "shobj_description(d.oid,'pg_database') AS marker FROM pg_database d "
                    "WHERE d.datname=current_database()"
                )
            )
            .mappings()
            .one()
        )
    return value


def _resource(engine):
    value = _identity(engine)
    snapshot = catalog.snapshot(engine)
    proof = snapshot["protection_and_sequences"]
    assert proof["schema_revision"] == "0048_stock_share_evidence"
    assert (proof["table_count"], proof["triggers"]["count"], proof["sequences"]["count"]) == (
        72,
        112,
        13,
    )
    assert all(item["enabled"] == "O" for item in proof["triggers"]["items"])
    return {
        **value,
        "schema_revision": proof["schema_revision"],
        "table_count": 72,
        "protection_count": 112,
        "sequence_count": 13,
    }


def _seed(engine, token):
    instrument_id = "TEST:LOCAL_BACKUP:" + token
    with Session(engine) as session, session.begin():
        session.add(
            Instrument(
                id=instrument_id,
                symbol="BACKUP",
                venue="TEST",
                name="TEST: local backup fixture",
                asset_type="stock",
                currency="CNY",
                timezone="Asia/Shanghai",
                verification_status="fixture",
                capabilities={},
            )
        )
        session.flush()
        session.add(WatchlistItem(instrument_id=instrument_id))
    records = []
    for reason in ("WRITE_HOST_REJECTED", "WRITE_ORIGIN_REJECTED"):
        now = datetime.now(UTC)
        event = Event(
            contract="platform-security-audit-event/v1",
            occurrence_id=uuid4().hex,
            actor="unidentified_request",
            action="write_rejected",
            object_kind="local_write_boundary",
            object_id=None,
            before_version=None,
            after_version=None,
            reason=reason,
            occurred_at=now,
        )
        records.append(audit.persist_event(engine, event, recorded_at=now).model_dump(mode="json"))
    with Session(engine, autoflush=False) as session:
        assert session.get(Instrument, instrument_id).name == "TEST: local backup fixture"
        assert session.get(WatchlistItem, instrument_id) is not None
    return instrument_id, records


def _seed_rows(engine):
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
        return {
            name: [
                row[0]
                for row in connection.execute(
                    text("SELECT to_jsonb(t) FROM public." + name + " t ORDER BY to_jsonb(t)::text")
                )
            ]
            for name in ("instruments", "watchlist_items", "platform_security_audit_events")
        }


def _seed_delta(before, after, original_rows, seeded_rows, instrument_id):
    assert before["protection_and_sequences"] == after["protection_and_sequences"]
    assert set(before["logical"]) == set(after["logical"])
    changes = {"instruments": 1, "watchlist_items": 1, "platform_security_audit_events": 2}
    assert {
        name for name in before["logical"] if before["logical"][name] != after["logical"][name]
    } == set(changes)
    for name, increment in changes.items():
        assert after["logical"][name]["count"] == before["logical"][name]["count"] + increment
        assert len(original_rows[name]) == before["logical"][name]["count"]
        assert len(seeded_rows[name]) == after["logical"][name]["count"]
        key = "instrument_id" if name == "watchlist_items" else "id"
        old, new = (
            {row[key]: row for row in values[name]} for values in (original_rows, seeded_rows)
        )
        assert len(old) == len(original_rows[name]) and len(new) == len(seeded_rows[name])
        assert all(new.get(identity) == row for identity, row in old.items())
        assert len(set(new) - set(old)) == increment
        if name != "platform_security_audit_events":
            assert set(new) - set(old) == {instrument_id}


def _audits(engine):
    with Session(engine, autoflush=False) as session:
        return [
            audit.record_from_row(row).model_dump(mode="json")
            for row in session.scalars(
                select(SecurityAuditEvent).order_by(SecurityAuditEvent.ordinal)
            )
        ]


def _types(engine):
    """Independent catalog witness for normal enum/composite definitions, not table rows."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT t.typname,t.typtype::text,pg_get_userbyid(t.typowner),t.typacl::text,"
                "ARRAY(SELECT e.enumlabel FROM pg_enum e WHERE e.enumtypid=t.oid "
                "ORDER BY e.enumsortorder),"
                "ARRAY(SELECT a.attname||':'||format_type(a.atttypid,a.atttypmod)||':'||"
                "a.attnotnull::text||':'||a.attndims::text FROM pg_attribute a "
                "WHERE a.attrelid=t.typrelid AND a.attnum>0 AND NOT a.attisdropped "
                "ORDER BY a.attnum) "
                "FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace "
                "LEFT JOIN pg_class c ON c.oid=t.typrelid WHERE n.nspname='public' "
                "AND (t.typtype='e' OR c.relkind='c') ORDER BY t.typname"
            )
        ).all()
    assert {row[0] for row in rows} == {
        "procrastinate_job_status",
        "procrastinate_job_event_type",
        "procrastinate_job_to_defer_v1",
    }
    return [list(row) for row in rows]


def _target_settings(admin, name):
    return Settings(
        database_url=SecretStr(
            make_url(admin.require_database_url())
            .set(database=name)
            .render_as_string(hide_password=False)
        ),
        static_dir=None,
    )


def _cleanup_target(admin, expected):
    """Only a fully verified new TEST target; no force, adoption or product deletion."""
    assert re.fullmatch(r"laicai_test_restore_[0-9a-f]{32}", expected["database"])
    assert type(expected["oid"]) is int and type(expected["owner"]) is int
    maintenance = _target_settings(admin, "postgres")
    with psycopg.connect(
        maintenance.psycopg_conninfo(),
        autocommit=True,
        connect_timeout=3,
        hostaddr="127.0.0.1",
        sslmode="disable",
        options="-c statement_timeout=5000 -c lock_timeout=3000",
    ) as connection:
        assert connection.execute("SELECT current_database(),current_user").fetchone() == (
            "postgres",
            "laicai",
        )
        query = (
            "SELECT oid,datdba::bigint,shobj_description(oid,'pg_database') "
            "FROM pg_database WHERE datname=%s"
        )
        assert connection.execute(query, (expected["database"],)).fetchone() == (
            expected["oid"],
            expected["owner"],
            expected["marker"],
        )
        assert connection.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datname=%s", (expected["database"],)
        ).fetchone() == (0,)
        connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(expected["database"])))
        assert connection.execute(
            "SELECT count(*) FROM pg_database WHERE datname=%s OR oid=%s",
            (expected["database"], expected["oid"]),
        ).fetchone() == (0,)


def _observe_native_tools(monkeypatch, output, records):
    """Transparent original ToolResult witness, not independent OS birth observation."""
    original = tools._run

    def observed(executable, arguments, environment, **kwargs):
        operation = (
            "version"
            if arguments == ["--version"]
            else (
                "dump"
                if executable.stem == "pg_dump"
                else ("toc" if arguments[0] == "--list" else "restore")
            )
        )
        started_at = datetime.now(UTC).isoformat()
        try:
            result = original(executable, arguments, environment, **kwargs)
        except BaseException:
            raise  # Never replace the original unknown process/cleanup outcome.
        value = {
            "contract": "local-backup-native-result/v1",
            "operation": operation,
            "tool": executable.stem,
            "pid": result.pid,
            "exit_code": result.exit_code,
            "output_bytes": result.output_bytes,
            "output_sha256": result.output_sha256,
            "version": result.version,
            "started_at": started_at,
            "finished_at": datetime.now(UTC).isoformat(),
            "witness": "original_tool_result_not_independent_os_birth",
        }
        assert type(result.pid) is int and 0 < result.pid < 2**32
        assert type(result.exit_code) is int and result.exit_code == 0
        records.append(value)
        _save(output / f"native-{len(records):02d}.json", value)
        return result

    monkeypatch.setattr(tools, "_run", observed)


def _foreign_session_guard(admin, restored, manifest, archive, before, output):
    """A real extra client is rejected; the exact same descriptor/arguments then pass."""
    settings = _target_settings(admin, restored["database"])
    with database.source_snapshot(settings, deadline=time.monotonic() + 60) as snapshot:
        owned = database.OwnedRestoreTarget(
            settings=settings,
            marker=restored["marker"],
            oid=restored["database_oid"],
            actual_identity=snapshot.actual_identity,
            name=restored["database"],
            owner=snapshot.actual_identity.owner,
        )
    # The identity snapshot above is closed before adding the foreign client.
    logical = database.admit_logical(json.loads((archive / "logical.json").read_bytes()))
    arguments = {
        "expected_source": manifest.source,
        "expected_logical": logical,
        "deadline": time.monotonic() + 90,
    }
    public_arguments = {
        "expected_source": manifest.source.model_dump(mode="json"),
        "expected_logical": logical,
    }
    arguments_sha256 = hashlib.sha256(canonical(public_arguments)).hexdigest()
    descriptor = {
        "database": owned.name,
        "oid": owned.oid,
        "owner": owned.owner,
        "marker": owned.marker,
    }
    with psycopg.connect(
        settings.psycopg_conninfo(),
        autocommit=True,
        connect_timeout=3,
        hostaddr="127.0.0.1",
        sslmode="disable",
        options="-c statement_timeout=5000 -c lock_timeout=3000",
        application_name="laicai-owned-backup-foreign-client",
    ) as held:
        pid, name, oid = held.execute(
            "SELECT pg_backend_pid(),current_database(),"
            "(SELECT oid FROM pg_database WHERE datname=current_database())"
        ).fetchone()
        assert type(pid) is int and 0 < pid < 2**32
        assert (name, oid) == (owned.name, owned.oid)
        with pytest.raises(database.LocalBackupDatabaseError) as rejected:
            database.verify_restore_target(owned, **arguments)
        assert rejected.value.code == "LOCAL_BACKUP_RESTORE_TARGET_REJECTED"
        rejection_code = rejected.value.code
    assert held.closed is True
    retried_arguments_sha256 = hashlib.sha256(
        canonical(
            {
                "expected_source": manifest.source.model_dump(mode="json"),
                "expected_logical": logical,
            }
        )
    ).hexdigest()
    assert retried_arguments_sha256 == arguments_sha256
    verified = database.verify_restore_target(owned, **arguments)
    assert verified == restored["verification"] and verified["verified"] is True
    witness = {
        "contract": "local-backup-foreign-session/v1",
        "held_backend_pid": pid,
        "rejection_code": rejection_code,
        "held_connection_closed": True,
        "rejected_descriptor": descriptor,
        "retried_descriptor": descriptor,
        "rejected_arguments_sha256": arguments_sha256,
        "retried_arguments_sha256": retried_arguments_sha256,
        "verification_after_close": verified,
    }
    _save(output / "foreign-session-rejection.json", witness)
    engine = create_database_engine(settings)
    try:
        after = catalog.snapshot(engine)
        assert after == before
        _save(output / "target-after-session-guard.json", after)
    finally:
        active = sys.exception()
        try:
            _dispose(engine)
        except BaseException:
            if active is None:
                raise


def test_product_backup_and_new_empty_target_restore_preserve_nonempty_history(
    record_property, monkeypatch
):
    admin = _settings()
    output = ROOT / "artifacts" / ("local-backup-pg-" + uuid4().hex)
    files.open_root(
        output, create=True, now=datetime.now(UTC)
    )  # Private test container, not an archive root.
    record_property("artifact_directory", str(output))
    options = service.BackupSettings(
        enabled=True,
        root=output / "backups",
        pg_bin_dir=ROOT / ".tools/postgresql-17.11/pgsql/bin",
        restore_admin_url=_target_settings(admin, "postgres").database_url,
    )
    receipt = {
        "contract": "local-backup-pg/v1",
        "status": "unconfirmed",
        "scope": "new_owned_test_only",
        "started_at": datetime.now(UTC).isoformat(),
        "worker": False,
        "tcp_api": False,
        "sources": False,
        "scheduler": False,
        "target_cleanup_confirmed": False,
        "source_cleanup_confirmed": False,
    }
    source_resource = target_resource = None
    native_results = []
    _observe_native_tools(monkeypatch, output, native_results)
    started = time.monotonic()
    try:
        _phase(output, receipt, "source_creation")
        with isolated_process_database(
            admin, preserve_on_error_codes=frozenset({UNKNOWN})
        ) as lease:
            source = target = None
            try:
                _phase(output, receipt, "source_identity")
                source = create_database_engine(lease.settings)
                source_resource = _resource(source)
                assert source_resource["database"] == lease.name
                _save(output / "source-resource.json", source_resource)
                _phase(output, receipt, "migrated_baseline")
                migrated = catalog.snapshot(source)
                migrated_rows = _seed_rows(source)
                _save(output / "migrated-before-seed.json", migrated)
                _phase(output, receipt, "seed")
                instrument_id, original_audits = _seed(source, uuid4().hex)
                _save(output / "audit-source.json", original_audits)
                before = catalog.snapshot(source)
                original_types = _types(source)
                _save(output / "source-types-before.json", original_types)
                _phase(output, receipt, "seed_validation")
                assert before["logical"]["platform_security_audit_events"]["count"] == 2
                seeded_rows = _seed_rows(source)
                _seed_delta(migrated, before, migrated_rows, seeded_rows, instrument_id)
                _save(
                    output / "seed-evidence.json",
                    {
                        "contract": "local-backup-seed/v1",
                        "scope": "synthetic_owned_test",
                        "instrument_id": instrument_id,
                        "before": migrated_rows,
                        "after": seeded_rows,
                    },
                )
                _save(output / "source-before.json", before)
                _dispose(source)  # No background process or writer has been started.
                _phase(output, receipt, "initialize")
                receipt["initialize"] = service.initialize(options)
                assert receipt["initialize"]["status"] == "initialized"
                _phase(output, receipt, "create")
                created = service.create(lease.settings, options, workspace=ROOT, reason="manual")
                assert (
                    created["status"] == "created" and created["archive_verification"] == "toc_only"
                )
                assert created["retention"] == "confirmed" and created["removed_count"] == 0
                receipt["create"] = created
                _phase(output, receipt, "sealed_verification")
                backup_root = files.open_root(options.root, now=datetime.now(UTC))
                manifests = files.list_archives(backup_root)
                assert len(manifests) == 1 and manifests[0].backup_id == created["backup_id"]
                archive = files.read_archive(backup_root, created["backup_id"])
                receipt["sealed_files"] = {
                    name: {
                        "bytes": (archive / name).stat().st_size,
                        "sha256": hashlib.sha256((archive / name).read_bytes()).hexdigest(),
                    }
                    for name in (*files.FILES.values(), "started.json", "manifest.json")
                }
                _save(output / "backup-manifest.json", manifests[0].model_dump(mode="json"))
                assert catalog.snapshot(source) == before and _audits(source) == original_audits
                _dispose(source)
                _phase(output, receipt, "restore")
                restored = service.restore(options, backup_id=created["backup_id"], workspace=ROOT)
                receipt["restore"] = restored
                assert (
                    restored["status"] == "restored_verified"
                    and restored["target_retained"] is True
                )
                assert restored["services_started"] is False
                _phase(output, receipt, "target_identity")
                target = create_database_engine(_target_settings(admin, restored["database"]))
                target_resource = _resource(target)
                assert target_resource["database"] != source_resource["database"]
                assert target_resource["oid"] != source_resource["oid"]
                assert target_resource["database"] == restored["database"]
                assert target_resource["oid"] == restored["database_oid"]
                assert target_resource["marker"] == restored["marker"]
                _save(output / "target-resource.json", target_resource)
                _phase(output, receipt, "restored_comparison")
                target_before = catalog.snapshot(target)
                assert target_before == before and _audits(target) == original_audits
                assert _types(target) == original_types
                _save(output / "target-types.json", _types(target))
                with Session(target, autoflush=False) as session:
                    assert session.get(Instrument, instrument_id) is not None
                    assert session.get(WatchlistItem, instrument_id) is not None
                _save(output / "audit-target.json", _audits(target))
                _save(output / "target-before.json", target_before)
                target_after, source_after = catalog.snapshot(target), catalog.snapshot(source)
                assert target_after == source_after == before
                _save(output / "target-after.json", target_after)
                _save(output / "source-after.json", source_after)
                assert _identity(source) == {
                    key: source_resource[key] for key in ("database", "oid", "owner", "marker")
                }
                # pgx is an ordinary user schema, not a pg_ system namespace.
                # It belongs only to this new owned source and is never backed up.
                _phase(output, receipt, "schema_rejection")
                with source.begin() as connection:
                    connection.execute(text("CREATE SCHEMA pgx"))
                    connection.execute(text("CREATE TABLE pgx.extra(k integer)"))
                try:
                    with pytest.raises(database.LocalBackupDatabaseError) as rejected:
                        with database.source_snapshot(
                            lease.settings, deadline=time.monotonic() + 30
                        ):
                            pytest.fail("unexpected pgx admission")
                    assert rejected.value.code == "LOCAL_BACKUP_DATABASE_SCHEMA_REJECTED"
                    _save(
                        output / "schema-rejection.json",
                        {
                            "contract": "local-backup-schema-rejection/v1",
                            "schema": "pgx",
                            "code": rejected.value.code,
                            "actual_rejection": True,
                        },
                    )
                finally:
                    with source.begin() as connection:
                        connection.execute(text("DROP TABLE pgx.extra"))
                        connection.execute(text("DROP SCHEMA pgx"))
                assert catalog.snapshot(source) == before
                _save(output / "source-after-schema-cleanup.json", catalog.snapshot(source))
                assert _types(source) == original_types
                _save(output / "source-types-after.json", _types(source))
                assert tools._QUARANTINE is None
                assert [value["operation"] for value in native_results] == [
                    "version",
                    "version",
                    "dump",
                    "toc",
                    "version",
                    "version",
                    "toc",
                    "restore",
                ]
                receipt["native_results"] = _save(output / "native-results.json", native_results)
                _phase(output, receipt, "target_cleanup")
                _dispose(target)
                target = None
                _foreign_session_guard(admin, restored, manifests[0], archive, before, output)
                _cleanup_target(admin, target_resource)
                receipt["target_cleanup_confirmed"] = True
                _save(
                    output / "target-cleanup.json",
                    {**target_resource, "owned_database_cleanup_confirmed": True},
                )
                _dispose(source)
                source = None
                _phase(output, receipt, "source_cleanup")
            except BaseException as error:
                _remember(receipt, error)
                raise Incomplete() from None
            finally:
                cleanup_failed = False
                for engine in (target, source):
                    if engine is not None:
                        try:
                            _dispose(engine)
                        except BaseException as error:
                            _remember(receipt, error, secondary=True)
                            cleanup_failed = True
                if cleanup_failed:
                    raise Incomplete() from None
        receipt["source_cleanup_confirmed"] = True
        _save(
            output / "source-cleanup.json",
            {**source_resource, "owned_database_cleanup_confirmed": True},
        )
        _save(output / "resource.json", {"source": source_resource, "target": target_resource})
        _phase(output, receipt, "complete")
        receipt.update(
            status="passed",
            finished_at=datetime.now(UTC).isoformat(),
            elapsed_milliseconds=int((time.monotonic() - started) * 1000),
            backup_root=str(options.root),
        )
    except BaseException as error:
        _remember(receipt, error)
        receipt["reason_code"] = UNKNOWN
        raise
    finally:
        active = sys.exception()
        try:
            _save(output / "receipt.json", receipt)
        except BaseException:
            if active is None:
                raise
