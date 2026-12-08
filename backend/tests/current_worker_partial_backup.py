"""Finite TEST bridge to the normal product backup and its own restore identity.

No resource is touched on import. The caller owns/quiesces the new source and
freezes its financial inputs. Product calls retain their original arguments,
results and exceptions; observations never become process-birth evidence.
"""

import os
import re
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch

import current_worker_restore_checks as catalog
import psycopg
from psycopg import sql
from sqlalchemy import text
from sqlalchemy.engine import make_url

from laicai.platform import local_backup_database as database
from laicai.platform import local_backup_service as service
from laicai.platform import local_backup_tools as tools
from laicai.platform.config import Settings
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.local_backup_contract import SourceInfo, utc_clock

HEAD = "0048_stock_share_evidence"
_HEX32 = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_HEX64 = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_SOURCE = re.compile(r"laicai_test_process_[0-9a-f]{32}\Z", re.ASCII)
_TARGET = re.compile(r"laicai_test_restore_([0-9a-f]{32})\Z", re.ASCII)
_SYSTEM = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
GATES = service._GATES
IDENTITY_KEYS = {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}
TRANSACTION_SQL = (
    "SELECT current_setting('transaction_read_only'),current_setting('transaction_isolation')"
)
TARGET_IDENTITY_SQL = """
    SELECT current_database(),d.oid::bigint,pg_get_userbyid(d.datdba),d.datdba::bigint,
           current_user,shobj_description(d.oid,'pg_database'),
           (pg_control_system()).system_identifier::text,
           current_setting('server_version_num')::integer,
           host(inet_server_addr()),inet_server_port()
    FROM pg_database d WHERE d.datname=current_database()
"""
_CODES = frozenset(
    "PARTIAL_BACKUP_" + name
    for name in (
        "INPUT_INVALID",
        "PRODUCT_RESULT_INVALID",
        "TARGET_IDENTITY_INVALID",
        "NATIVE_RESULT_INVALID",
        "SNAPSHOT_INVALID",
        "CLEANUP_UNCONFIRMED",
    )
)


class PartialBackupRejected(RuntimeError):
    def __init__(self, code):
        self.code = code if type(code) is str and code in _CODES else "PARTIAL_BACKUP_INPUT_INVALID"
        super().__init__(self.code)


def _reject(suffix):
    raise PartialBackupRejected("PARTIAL_BACKUP_" + suffix) from None


def _oid(value):
    return type(value) is int and 0 < value < 2**32


def _system(value):
    return type(value) is str and bool(_SYSTEM.fullmatch(value)) and int(value) < 2**64


def _endpoint(settings, *, admin=False, source=False):
    try:
        if type(settings) is not Settings or any(
            key.upper().startswith("PG") for key in os.environ
        ):
            raise ValueError
        url = make_url(settings.require_database_url())
        if (
            url.drivername != "postgresql+psycopg"
            or (url.host, url.port, url.username) != ("127.0.0.1", 15432, "laicai")
            or url.query
            or not url.password
            or type(url.database) is not str
            or (
                url.database != "postgres"
                if admin
                else not (
                    _SOURCE.fullmatch(url.database) if source else _TARGET.fullmatch(url.database)
                )
            )
            or any(getattr(settings, gate) is not False for gate in GATES)
            or settings.static_dir is not None
            or settings.auth_enabled is not False
        ):
            raise ValueError
        return url
    except Exception:
        _reject("INPUT_INVALID")


def _owned(value):
    if type(value) is not database.OwnedRestoreTarget:
        _reject("TARGET_IDENTITY_INVALID")
    actual = value.actual_identity
    match = _TARGET.fullmatch(value.name) if type(value.name) is str else None
    if (
        type(actual) is not database.ActualDatabaseIdentity
        or match is None
        or not _oid(value.oid)
        or actual.database_oid != value.oid
        or actual.database_name != value.name
        or value.marker != "laicai-local-backup-restore:" + match[1]
        or actual.marker != value.marker
        or value.owner != actual.owner
        or actual.owner != actual.current_user
        or value.owner != "laicai"
        or not _system(actual.system_identifier)
        or type(actual.server_version) is not int
        or actual.server_version != 170011
        or _endpoint(value.settings).database != value.name
    ):
        _reject("TARGET_IDENTITY_INVALID")
    return value


def validate_identity(value, owned):
    """Admit the separately observed six public fields, never a legacy lease."""
    owned = _owned(owned)
    if (
        type(value) is not dict
        or set(value) != IDENTITY_KEYS
        or value["database"] != owned.name
        or value["oid"] != owned.oid
        or not _oid(value["oid"])
        or not _oid(value["owner_oid"])
        or value["owner"] != owned.owner
        or value["marker"] != owned.marker
        or value["system_identifier"] != owned.actual_identity.system_identifier
    ):
        _reject("TARGET_IDENTITY_INVALID")
    return deepcopy(value)


def assert_target(session, owned, *, expected=None):
    """Require an existing RR/read-only Session and the product's actual target."""
    owned = _owned(owned)
    try:
        bound = session.get_bind().engine.url
        declared = _endpoint(owned.settings)
        if (
            bound.drivername != declared.drivername
            or (bound.host, bound.port, bound.username, bound.database)
            != (declared.host, declared.port, declared.username, declared.database)
            or bound.query
        ):
            _reject("TARGET_IDENTITY_INVALID")
        with session.no_autoflush:
            if tuple(session.execute(text(TRANSACTION_SQL)).one()) != ("on", "repeatable read"):
                _reject("TARGET_IDENTITY_INVALID")
            row = tuple(session.execute(text(TARGET_IDENTITY_SQL)).one())
            if (
                len(row) != 10
                or not _oid(row[1])
                or not _oid(row[3])
                or row[:3] != (owned.name, owned.oid, owned.owner)
                or row[4:8]
                != (owned.owner, owned.marker, owned.actual_identity.system_identifier, 170011)
                or row[8:] != ("127.0.0.1", 15432)
                or type(row[9]) is not int
            ):
                _reject("TARGET_IDENTITY_INVALID")
            revisions = session.scalars(
                text("SELECT version_num FROM alembic_version ORDER BY version_num")
            ).all()
            if revisions != [HEAD] or SCHEMA_REVISION != HEAD:
                _reject("TARGET_IDENTITY_INVALID")
        result = validate_identity(
            {
                "database": row[0],
                "oid": row[1],
                "owner": row[2],
                "owner_oid": row[3],
                "marker": row[5],
                "system_identifier": row[6],
            },
            owned,
        )
        if expected is not None and result != validate_identity(expected, owned):
            _reject("TARGET_IDENTITY_INVALID")
        return result
    except PartialBackupRejected:
        raise
    except Exception:
        _reject("TARGET_IDENTITY_INVALID")


@dataclass
class BackupWitness:
    initialization: dict | None = None
    created: dict | None = None
    restored: dict | None = None
    planned_target: dict | None = None
    native_results: list[dict] = field(default_factory=list)
    source: SourceInfo | None = field(default=None, repr=False)
    owned_target: database.OwnedRestoreTarget | None = field(default=None, repr=False)
    owned_target_validated: bool = False
    outcome_unconfirmed: bool = False
    restore_attempted: bool = False
    cleanup_attempted: bool = False
    cleanup: dict | None = None

    def public(self):
        owned = self.owned_target
        return deepcopy(
            {
                "contract": "current-worker-partial-product-backup/v1",
                "initialization": self.initialization,
                "created": self.created,
                "restored": self.restored,
                "planned_target": self.planned_target,
                "native_results": self.native_results,
                "outcome_unconfirmed": self.outcome_unconfirmed,
                "restore_attempted": self.restore_attempted,
                "cleanup_attempted": self.cleanup_attempted,
                "cleanup": self.cleanup,
                "owned_target": None
                if not self.owned_target_validated
                else {
                    "database": owned.name,
                    "oid": owned.oid,
                    "owner": owned.owner,
                    "marker": owned.marker,
                    "system_identifier": owned.actual_identity.system_identifier,
                },
            }
        )


def _witness(value):
    if type(value) is not BackupWitness:
        _reject("INPUT_INVALID")
    return value


def _native_result(value, executable, arguments, started, finished):
    tool = Path(executable).name.removesuffix(".exe")
    operation = (
        "version"
        if arguments == ["--version"]
        else "dump"
        if tool == "pg_dump"
        else "toc"
        if arguments and arguments[0] == "--list"
        else "restore"
    )
    if (
        type(value) is not tools.ToolResult
        or tool not in {"pg_dump", "pg_restore"}
        or not _oid(value.pid)
        or type(value.exit_code) is not int
        or value.exit_code != 0
        or type(value.output_bytes) is not int
        or not 0
        <= value.output_bytes
        <= (tools.MAX_VERSION if operation == "version" else tools.MAX_OUTPUT)
        or type(value.output_sha256) is not str
        or not _HEX64.fullmatch(value.output_sha256)
        or (value.version != "17.11" if operation == "version" else value.version is not None)
        or utc_clock(started) > utc_clock(finished)
    ):
        _reject("NATIVE_RESULT_INVALID")
    return {
        "witness": "original_tool_result_not_independent_os_birth",
        "tool": tool,
        "operation": operation,
        "started_at": started,
        "finished_at": finished,
        "pid": value.pid,
        "exit_code": value.exit_code,
        "output_bytes": value.output_bytes,
        "output_sha256": value.output_sha256,
        "version": value.version,
    }


@contextmanager
def _observe(witness):
    original_run, original_create = tools._run, database.create_restore_target

    def run(executable, arguments, environment, **kwargs):
        started = datetime.now(UTC).isoformat()
        result = original_run(executable, arguments, environment, **kwargs)
        witness.native_results.append(
            _native_result(result, executable, arguments, started, datetime.now(UTC).isoformat())
        )
        return result

    def create(admin_settings, **kwargs):
        restore_id = kwargs.get("restore_id")
        source = kwargs.get("source")
        if (
            witness.planned_target is not None
            or witness.owned_target is not None
            or type(restore_id) is not str
            or not _HEX32.fullmatch(restore_id)
            or kwargs.get("test_scope") is not True
            or type(source) is not SourceInfo
            or source.schema_revision != HEAD
        ):
            _reject("TARGET_IDENTITY_INVALID")
        _endpoint(admin_settings, admin=True)
        witness.planned_target = {
            "restore_id": restore_id,
            "database": "laicai_test_restore_" + restore_id,
            "marker": "laicai-local-backup-restore:" + restore_id,
        }
        witness.source = source
        target = original_create(admin_settings, **kwargs)
        witness.owned_target = target  # Keep the actual returned object even if validation fails.
        _owned(target)
        if (
            target.name != witness.planned_target["database"]
            or target.marker != witness.planned_target["marker"]
            or target.actual_identity.database_identity == source.database_identity
            or target.actual_identity.role_identity != source.role_identity
        ):
            _reject("TARGET_IDENTITY_INVALID")
        witness.owned_target_validated = True
        return target

    with patch.object(tools, "_run", run), patch.object(database, "create_restore_target", create):
        yield


def _options(value, workspace):
    if (
        type(value) is not service.BackupSettings
        or value.enabled is not True
        or not isinstance(workspace, Path)
        or not workspace.is_absolute()
        or ".." in workspace.parts
        or any(
            not isinstance(path, Path) or not path.is_absolute() or ".." in path.parts
            for path in (value.root, value.pg_bin_dir)
        )
    ):
        _reject("INPUT_INVALID")


def create_backup(source_settings, options, *, workspace, witness):
    """Initialize a new product-owned private root, then make one normal manual backup."""
    witness = _witness(witness)
    if (
        witness.initialization is not None
        or witness.created is not None
        or witness.outcome_unconfirmed
    ):
        _reject("INPUT_INVALID")
    _endpoint(source_settings, source=True)
    _options(options, workspace)
    try:
        with _observe(witness):
            initialized = service.initialize(options)
            if (
                type(initialized) is not dict
                or set(initialized) != {"status", "root_id"}
                or initialized["status"] != "initialized"
                or type(initialized["root_id"]) is not str
                or not _HEX32.fullmatch(initialized["root_id"])
            ):
                _reject("PRODUCT_RESULT_INVALID")
            witness.initialization = deepcopy(initialized)
            result = service.create(source_settings, options, workspace=workspace, reason="manual")
            if (
                type(result) is not dict
                or set(result)
                != {"status", "backup_id", "archive_verification", "retention", "removed_count"}
                or result["status"] != "created"
                or type(result["backup_id"]) is not str
                or not _HEX32.fullmatch(result["backup_id"])
                or result["archive_verification"] != "toc_only"
                or result["retention"] != "confirmed"
                or type(result["removed_count"]) is not int
                or result["removed_count"] != 0
            ):
                _reject("PRODUCT_RESULT_INVALID")
            witness.created = deepcopy(result)
        return deepcopy(witness.created)
    except BaseException:
        witness.outcome_unconfirmed = True
        raise


def restore_backup(options, *, workspace, witness):
    """Use only normal product restore; retain its original target and planned identity."""
    witness = _witness(witness)
    _options(options, workspace)
    if (
        witness.initialization is None
        or witness.created is None
        or witness.restore_attempted
        or witness.outcome_unconfirmed
    ):
        _reject("INPUT_INVALID")
    witness.restore_attempted = True
    try:
        with _observe(witness):
            result = service.restore(
                options, backup_id=witness.created["backup_id"], workspace=workspace
            )
            target = _owned(witness.owned_target)
            if (
                type(result) is not dict
                or set(result)
                != {
                    "contract",
                    "status",
                    "root_id",
                    "restore_id",
                    "backup_id",
                    "started_at",
                    "completed_at",
                    "database",
                    "database_oid",
                    "marker",
                    "target_retained",
                    "services_started",
                    "verification",
                }
                or result["contract"] != "local-backup-restore/v1"
                or result["status"] != "restored_verified"
                or result["root_id"] != witness.initialization["root_id"]
                or result["backup_id"] != witness.created["backup_id"]
                or result["restore_id"] != witness.planned_target["restore_id"]
                or result["database"] != target.name
                or result["database_oid"] != target.oid
                or type(result["database_oid"]) is not int
                or result["marker"] != target.marker
                or result["target_retained"] is not True
                or result["services_started"] is not False
                or utc_clock(result["started_at"]) > utc_clock(result["completed_at"])
            ):
                _reject("PRODUCT_RESULT_INVALID")
            service._verification(result["verification"])
            witness.restored = deepcopy(result)
        return target
    except BaseException:
        witness.outcome_unconfirmed = True
        raise


def snapshot(engine):
    """Full current catalog/content/sequence-state witness; caller stops all writers."""
    result = catalog.snapshot(engine)
    try:
        proof = result["protection_and_sequences"]
        if (
            proof["schema_revision"],
            proof["table_count"],
            proof["triggers"]["count"],
            proof["sequences"]["count"],
        ) != (HEAD, 72, 112, 13):
            raise ValueError
    except Exception:
        _reject("SNAPSHOT_INVALID")
    return result


def cleanup_target(
    admin_settings, witness, *, expected_identity, verified, primary=None, connect=None
):
    """Optional TEST acceptance cleanup, never part of the product's restore command.

    An original failure or unknown outcome causes no cleanup IO. The caller keeps
    raising its original exception. DROP/close ambiguity is recorded unconfirmed;
    no retry, forced disconnect or old restore lease is used.
    """
    witness = _witness(witness)
    if type(verified) is not bool or (
        primary is not None and not isinstance(primary, BaseException)
    ):
        _reject("INPUT_INVALID")
    if primary is not None or witness.outcome_unconfirmed or not verified:
        if witness.cleanup is None:
            witness.cleanup = {
                "status": "retained",
                "reason": (
                    "ORIGINAL_OUTCOME_UNCONFIRMED"
                    if primary is not None or witness.outcome_unconfirmed
                    else "ACCEPTANCE_NOT_VERIFIED"
                ),
            }
        return deepcopy(witness.cleanup)
    if witness.cleanup_attempted or witness.restored is None:
        _reject("INPUT_INVALID")
    target = _owned(witness.owned_target)
    expected = validate_identity(expected_identity, target)
    url = _endpoint(admin_settings, admin=True)
    witness.cleanup_attempted = True
    connection = None
    failure = None
    try:
        connection = (connect or psycopg.connect)(
            host=url.host,
            port=url.port,
            dbname="postgres",
            user=url.username,
            password=url.password,
            connect_timeout=min(admin_settings.db_connect_timeout, 3),
            autocommit=True,
            options="-c statement_timeout=3000 -c lock_timeout=1000",
        )
        admin = connection.execute(
            "SELECT current_database(),current_user,(pg_control_system()).system_identifier::text,"
            "current_setting('server_version_num')::integer,"
            "(SELECT oid::bigint FROM pg_roles WHERE rolname=current_user)"
        ).fetchone()
        if (
            tuple(admin)
            != (
                "postgres",
                target.owner,
                expected["system_identifier"],
                170011,
                expected["owner_oid"],
            )
            or type(admin[3]) is not int
            or not _oid(admin[4])
        ):
            _reject("TARGET_IDENTITY_INVALID")
        row = connection.execute(
            "SELECT datname,oid::bigint,pg_get_userbyid(datdba),datdba::bigint,"
            "shobj_description(oid,'pg_database') FROM pg_database WHERE datname=%s",
            (target.name,),
        ).fetchone()
        if (
            type(row) is not tuple
            or len(row) != 5
            or not _oid(row[1])
            or not _oid(row[3])
            or row
            != (
                expected["database"],
                expected["oid"],
                expected["owner"],
                expected["owner_oid"],
                expected["marker"],
            )
        ):
            _reject("TARGET_IDENTITY_INVALID")
        connection.execute("SELECT pg_stat_clear_snapshot()")
        sessions = connection.execute(
            "SELECT count(*) FROM pg_stat_activity WHERE datid=%s OR datname=%s",
            (target.oid, target.name),
        ).fetchone()
        if (
            type(sessions) is not tuple
            or len(sessions) != 1
            or type(sessions[0]) is not int
            or sessions[0] != 0
        ):
            _reject("TARGET_IDENTITY_INVALID")
        connection.execute(sql.SQL("DROP DATABASE {}").format(sql.Identifier(target.name)))
        remaining = connection.execute(
            "SELECT count(*) FROM pg_database WHERE datname=%s OR oid=%s", (target.name, target.oid)
        ).fetchone()
        if type(remaining) is not tuple or remaining != (0,) or type(remaining[0]) is not int:
            _reject("TARGET_IDENTITY_INVALID")
    except BaseException as error:
        failure = error
    finally:
        if connection is not None:
            try:
                connection.close()
                if connection.closed is not True:
                    _reject("CLEANUP_UNCONFIRMED")
            except BaseException as error:
                if failure is None:
                    failure = error
    if failure is not None:
        witness.outcome_unconfirmed = True
        witness.cleanup = {"status": "unconfirmed", "database": target.name, "oid": target.oid}
        if not isinstance(failure, Exception):
            raise failure from None
        _reject("CLEANUP_UNCONFIRMED")
    witness.cleanup = {"status": "removed", **expected}
    return deepcopy(witness.cleanup)
