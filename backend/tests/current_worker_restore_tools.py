"""Closed, finite PostgreSQL17.11 tools for explicitly owned TEST databases.

Importing never connects or spawns. Raw tool output is hashed, not persisted or
printed. Only the coordinator calls these functions, after stopping all writers.
"""

import hashlib
import json
import os
import re
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import current_worker_restore_database as restore_db
import psycopg
from current_worker_process_support import SETTING_GATES
from process_database_support import NAME_PATTERN, ProcessDatabaseLease, RedactedEnvironment
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_CURRENT_WORKER_RESTORE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
MAX_DUMP_BYTES = 32 * 1024 * 1024
MAX_OUTPUT_BYTES = 1024 * 1024
MAX_VERSION_BYTES = 4096
READ_BYTES = 64 * 1024
TOOL_SECONDS = 45.0
VERSION_SECONDS = 5.0
_OS_KEYS = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ"}
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_ARTIFACT = re.compile(r"current-worker-restore-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}\Z", re.ASCII)
_MARKER = re.compile(r"laicai-process-smoke-owner:[0-9a-f]{32}\Z", re.ASCII)
PRESERVE_ERRORS = frozenset(
    {
        "CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED",
        "CURRENT_RESTORE_COMMIT_UNCONFIRMED",
        "CURRENT_RESTORE_TOOL_DATABASE_CLEANUP_UNCONFIRMED",
    }
)
TOOL_ERROR_CODES = PRESERVE_ERRORS | frozenset(
    {
        "CURRENT_RESTORE_TOOL_OPT_IN_REQUIRED",
        "CURRENT_RESTORE_TOOL_SOURCE_INVALID",
        "CURRENT_RESTORE_TOOL_TARGET_INVALID",
        "CURRENT_RESTORE_TOOL_PATH_INVALID",
        "CURRENT_RESTORE_TOOLCHAIN_INVALID",
        "CURRENT_RESTORE_TOOL_START_FAILED",
        "CURRENT_RESTORE_TOOL_FAILED",
        "CURRENT_RESTORE_TOOL_TIMEOUT",
        "CURRENT_RESTORE_TOOL_OUTPUT_LIMIT",
        "CURRENT_RESTORE_TOOL_OUTPUT_FAILED",
        "CURRENT_RESTORE_TOOL_DUMP_LIMIT",
        "CURRENT_RESTORE_TOOL_ARCHIVE_INVALID",
        "CURRENT_RESTORE_TOOL_ARTIFACT_FAILED",
    }
)


class ToolRejected(RuntimeError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in TOOL_ERROR_CODES
            else "CURRENT_RESTORE_TOOL_FAILED"
        )
        self.child_pid = None
        self.child_exit_confirmed = None
        self.output_bytes = 0
        self.output_sha256 = hashlib.sha256(b"").hexdigest()
        super().__init__(self.code)


def _reject(code):
    failure = ToolRejected(code)
    try:
        raise failure from None
    finally:
        failure.__context__ = None


def _require_opt_in():
    if any(os.environ.get(name) != "1" for name in FLAGS):
        _reject("CURRENT_RESTORE_TOOL_OPT_IN_REQUIRED")


@dataclass(frozen=True)
class BackupInfo:
    path: Path
    size: int
    sha256: str
    source_database: str
    source_oid: int


@dataclass(frozen=True)
class _Result:
    output_bytes: int
    output_sha256: str
    pid: int
    banner: bytes = field(repr=False)


def _safe_path(path):
    try:
        value = Path(path)
        return (
            value.is_absolute()
            and not str(value).startswith(("\\\\", "//"))
            and ".." not in value.parts
            and not value.is_reserved()
            and not any(":" in item for item in value.parts[1:])
            and all(
                not item.is_symlink() and not item.is_junction() for item in (value, *value.parents)
            )
        )
    except Exception:
        return False


def _artifact_directory(value):
    try:
        path = Path(value)
        if (
            _safe_path(path)
            and path.is_dir()
            and path.parent == ROOT / "artifacts"
            and _ARTIFACT.fullmatch(path.name)
        ):
            return path
    except Exception:
        pass
    _reject("CURRENT_RESTORE_TOOL_PATH_INVALID")


def _executable(name):
    if name not in {"pg_dump", "pg_restore"}:
        _reject("CURRENT_RESTORE_TOOLCHAIN_INVALID")
    path = ROOT / ".tools/postgresql-17.11/pgsql/bin" / (name + ".exe")
    if not _safe_path(path) or not path.is_file():
        _reject("CURRENT_RESTORE_TOOLCHAIN_INVALID")
    return path


def _environment(settings=None):
    result = RedactedEnvironment(
        (key.upper(), value) for key, value in os.environ.items() if key.upper() in _OS_KEYS
    )
    if settings is not None:
        password = make_url(settings.require_database_url()).password
        if type(password) is not str or not password:
            _reject("CURRENT_RESTORE_TOOL_SOURCE_INVALID")
        result["PGPASSWORD"] = password
    result["PGCONNECT_TIMEOUT"] = "3"
    return result


class _Output:
    """One bounded reader; no raw bytes ever enter a filesystem artifact."""

    def __init__(self, capture):
        self.capture = capture
        self.count = 0
        self.digest = hashlib.sha256()
        self.banner = bytearray()
        self.failed = False
        self.limited = False
        self.finished = threading.Event()

    def __repr__(self):
        return "<tool output redacted>"

    def read(self, pipe):
        try:
            while True:
                block = pipe.read1(READ_BYTES)
                if type(block) is not bytes or len(block) > READ_BYTES:
                    raise ValueError
                if not block:
                    break
                maximum = MAX_VERSION_BYTES if self.capture else MAX_OUTPUT_BYTES
                selected = block[: max(0, maximum - self.count)]
                self.digest.update(selected)
                self.count += len(selected)
                if self.capture:
                    self.banner.extend(selected)
                if len(selected) != len(block):
                    self.limited = True
                    break
        except BaseException:
            self.failed = True
        finally:
            try:
                pipe.close()
            except BaseException:
                self.failed = True
            self.finished.set()


def _run_process(executable, arguments, environment, *, version=False, dump_path=None):
    """Private finite spawn: one direct handle, one reader, one overall deadline."""
    _checked_process(executable, arguments, environment, version=version, dump_path=dump_path)
    try:
        output = _Output(version)
    except BaseException:
        _reject("CURRENT_RESTORE_TOOL_START_FAILED")
    process = reader = None
    reader_started = False
    failure = None
    confirmed = False
    duration = VERSION_SECONDS if version else TOOL_SECONDS
    deadline = time.monotonic() + duration
    work_deadline = deadline - min(2.0, duration / 3)
    try:
        process = subprocess.Popen(
            [str(executable), *arguments],
            env=environment.copy(),
            cwd=ROOT,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        reader = threading.Thread(target=lambda: output.read(process.stdout), daemon=True)
        reader_started = True
        reader.start()
        while True:
            if output.limited:
                _reject("CURRENT_RESTORE_TOOL_OUTPUT_LIMIT")
            if output.failed:
                _reject("CURRENT_RESTORE_TOOL_OUTPUT_FAILED")
            if dump_path is not None and dump_path.stat().st_size > MAX_DUMP_BYTES:
                _reject("CURRENT_RESTORE_TOOL_DUMP_LIMIT")
            status = process.poll()
            if type(status) is int:
                if status:
                    _reject("CURRENT_RESTORE_TOOL_FAILED")
                break
            if status is not None:
                _reject("CURRENT_RESTORE_TOOL_FAILED")
            if time.monotonic() >= work_deadline:
                _reject("CURRENT_RESTORE_TOOL_TIMEOUT")
            time.sleep(min(0.02, max(0.0, work_deadline - time.monotonic())))
    except BaseException as error:
        failure = ToolRejected(
            error.code
            if type(error) is ToolRejected
            else (
                "CURRENT_RESTORE_TOOL_START_FAILED"
                if process is None
                else "CURRENT_RESTORE_TOOL_FAILED"
            )
        )
    finally:
        if process is not None:
            try:
                try:
                    alive = process.poll() is None
                except BaseException:
                    alive = True
                if alive:
                    try:
                        process.terminate()
                    except BaseException:
                        pass
                status = process.wait(timeout=max(0.0, deadline - time.monotonic()))
                confirmed = type(status) is int
                if confirmed and status and failure is None:
                    failure = ToolRejected("CURRENT_RESTORE_TOOL_FAILED")
            except BaseException:
                confirmed = False
            if reader_started:
                try:
                    reader.join(timeout=max(0.0, deadline - time.monotonic()))
                    if reader.is_alive() or not output.finished.is_set():
                        confirmed = False
                except BaseException:
                    confirmed = False
            else:
                try:
                    process.stdout.close()
                except BaseException:
                    confirmed = False
            if not confirmed:
                failure = ToolRejected("CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED")
        if failure is None:
            if output.limited:
                failure = ToolRejected("CURRENT_RESTORE_TOOL_OUTPUT_LIMIT")
            elif output.failed:
                failure = ToolRejected("CURRENT_RESTORE_TOOL_OUTPUT_FAILED")
            elif dump_path is not None:
                try:
                    if dump_path.stat().st_size > MAX_DUMP_BYTES:
                        failure = ToolRejected("CURRENT_RESTORE_TOOL_DUMP_LIMIT")
                except BaseException:
                    failure = ToolRejected("CURRENT_RESTORE_TOOL_ARCHIVE_INVALID")
    if failure is not None:
        pid = getattr(process, "pid", None)
        failure.child_pid = pid if type(pid) is int and 0 < pid < 2**32 else None
        failure.child_exit_confirmed = confirmed if process is not None else None
        failure.output_bytes = output.count
        failure.output_sha256 = output.digest.hexdigest()
        try:
            raise failure from None
        finally:
            failure.__context__ = None
    return _Result(output.count, output.digest.hexdigest(), process.pid, bytes(output.banner))


def _checked_process(executable, arguments, environment, *, version, dump_path):
    """Even the private runner accepts only the two exact tool protocols."""
    _require_opt_in()
    try:
        name = next(name for name in ("pg_dump", "pg_restore") if executable == _executable(name))
        valid = (
            isinstance(executable, Path)
            and type(arguments) is list
            and all(type(item) is str for item in arguments)
            and type(environment) is RedactedEnvironment
            and set(environment) <= _OS_KEYS | {"PGPASSWORD", "PGCONNECT_TIMEOUT"}
            and all(type(value) is str for value in environment.values())
            and environment.get("PGCONNECT_TIMEOUT") == "3"
            and type(version) is bool
        )
        if version:
            valid = (
                valid
                and arguments == ["--version"]
                and dump_path is None
                and "PGPASSWORD" not in environment
            )
        else:
            pattern = NAME_PATTERN if name == "pg_dump" else restore_db.NAME_PATTERN
            valid = valid and (
                bool(environment.get("PGPASSWORD"))
                and len(arguments) == (7 if name == "pg_dump" else 9)
                and arguments[:3] == ["--host=127.0.0.1", "--port=15432", "--username=laicai"]
                and arguments[3].startswith("--dbname=")
                and pattern.fullmatch(arguments[3].removeprefix("--dbname="))
                and arguments[4] == "--no-password"
            )
            if name == "pg_dump":
                valid = (
                    valid
                    and arguments[5] == "-Fc"
                    and isinstance(dump_path, Path)
                    and (
                        arguments[6] == "--file=" + str(dump_path)
                        and _safe_path(dump_path)
                        and dump_path.name == "backup.dump"
                        and _artifact_directory(dump_path.parent) == dump_path.parent
                        and dump_path.is_file()
                        and dump_path.stat().st_size == 0
                    )
                )
            else:
                archive = Path(arguments[-1])
                valid = (
                    valid
                    and dump_path is None
                    and arguments[5:8] == ["--no-owner", "--single-transaction", "--exit-on-error"]
                    and _archive(archive)[0] >= 5
                )
        if valid:
            return
    except BaseException:
        pass
    _reject("CURRENT_RESTORE_TOOL_START_FAILED")


def verify_toolchain():
    """Finite preflight, no database connection and no caller-supplied tool path."""
    _require_opt_in()
    for name in ("pg_dump", "pg_restore"):
        result = _run_process(_executable(name), ["--version"], _environment(), version=True)
        if result.banner.strip() != f"{name} (PostgreSQL) 17.11".encode("ascii"):
            _reject("CURRENT_RESTORE_TOOLCHAIN_INVALID")
    return {"pg_dump": "17.11", "pg_restore": "17.11"}


def _check_source(lease, identity):
    """Pin an independently captured source identity, never adopt a fresh one."""
    _require_opt_in()
    try:
        endpoint = make_url(lease.settings.require_database_url())
        valid = (
            type(lease) is ProcessDatabaseLease
            and type(lease.environment) is RedactedEnvironment
            and type(identity) is dict
            and set(identity)
            == {
                "database",
                "oid",
                "owner",
                "marker",
                "schema_revision",
                "table_count",
                "trigger_count",
                "trigger_hash",
            }
            and type(lease.name) is str
            and NAME_PATTERN.fullmatch(lease.name)
            and endpoint.drivername == "postgresql+psycopg"
            and (endpoint.host, endpoint.port, endpoint.username, endpoint.database)
            == ("127.0.0.1", 15432, "laicai", lease.name)
            and not endpoint.query
            and bool(endpoint.password)
            and lease.settings.static_dir is None
            and all(getattr(lease.settings, key) is False for key in SETTING_GATES)
            and identity["database"] == lease.name
            and type(identity["oid"]) is int
            and identity["oid"] > 0
            and identity["owner"] == "laicai"
            and type(identity["marker"]) is str
            and _MARKER.fullmatch(identity["marker"])
            and identity["schema_revision"] == "0048_stock_share_evidence"
            and type(identity["table_count"]) is int
            and identity["table_count"] == 72
            and type(identity["trigger_count"]) is int
            and identity["trigger_count"] > 0
            and type(identity["trigger_hash"]) is str
            and _HASH.fullmatch(identity["trigger_hash"])
        )
    except BaseException:
        valid = False
    if not valid:
        _reject("CURRENT_RESTORE_TOOL_SOURCE_INVALID")
    connection, failure = None, None
    try:
        connection = psycopg.connect(
            lease.settings.psycopg_conninfo(),
            autocommit=True,
            connect_timeout=min(3, lease.settings.db_connect_timeout),
            hostaddr="127.0.0.1",
            sslmode="disable",
            options="-c statement_timeout=5000 -c lock_timeout=3000",
            application_name="laicai-current-worker-backup-source",
        )
        connection.execute("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        row = connection.execute(
            "SELECT current_database(),d.oid,pg_get_userbyid(d.datdba),current_user,"
            "shobj_description(d.oid,'pg_database') FROM pg_database d "
            "WHERE d.datname=current_database()"
        ).fetchone()
        if (
            type(row) is not tuple
            or len(row) != 5
            or type(row[1]) is not int
            or row != (lease.name, identity["oid"], "laicai", "laicai", identity["marker"])
        ):
            _reject("CURRENT_RESTORE_TOOL_SOURCE_INVALID")
        connection.execute("ROLLBACK")
    except BaseException:
        failure = "CURRENT_RESTORE_TOOL_SOURCE_INVALID"
    finally:
        if connection is not None:
            try:
                connection.close()
            except BaseException:
                failure = "CURRENT_RESTORE_TOOL_DATABASE_CLEANUP_UNCONFIRMED"
    if failure:
        _reject(failure)


def _archive(path):
    try:
        if not _safe_path(path) or path.name != "backup.dump" or not path.is_file():
            raise ValueError
        _artifact_directory(path.parent)
        size = path.stat().st_size
        if type(size) is not int or not 5 <= size <= MAX_DUMP_BYTES or path.stat().st_nlink != 1:
            raise ValueError
        digest, count = hashlib.sha256(), 0
        with path.open("rb") as source:
            prefix = source.read(5)
            if prefix != b"PGDMP":
                raise ValueError
            digest.update(prefix)
            count += len(prefix)
            while True:
                block = source.read(min(READ_BYTES, MAX_DUMP_BYTES - count + 1))
                if not block:
                    break
                count += len(block)
                if count > MAX_DUMP_BYTES:
                    raise ValueError
                digest.update(block)
        if count != size:
            raise ValueError
        return size, digest.hexdigest()
    except BaseException:
        _reject("CURRENT_RESTORE_TOOL_ARCHIVE_INVALID")


def _log(directory, operation, result=None, error=None):
    try:
        if operation not in {"dump", "restore"} or _artifact_directory(directory) != directory:
            raise ValueError
        pid = error.child_pid if error is not None else result.pid
        with (directory / f"{operation}-tool.log").open("x", encoding="utf-8") as output:
            json.dump(
                {
                    "contract": "current-worker-restore-tool/v1",
                    "operation": operation,
                    "child_pid": pid if type(pid) is int and 0 < pid < 2**32 else None,
                    "code": error.code if error is not None else None,
                    "output_bytes": error.output_bytes
                    if error is not None
                    else result.output_bytes,
                    "output_sha256": error.output_sha256
                    if error is not None
                    else result.output_sha256,
                    "child_exit_confirmed": error.child_exit_confirmed
                    if error is not None
                    else True,
                },
                output,
                sort_keys=True,
                allow_nan=False,
            )
    except BaseException:
        if error is None:
            _reject("CURRENT_RESTORE_TOOL_ARTIFACT_FAILED")


def dump_database(lease, artifact_dir, *, source_identity):
    _require_opt_in()
    _check_source(lease, source_identity)
    directory = _artifact_directory(artifact_dir)
    archive = directory / "backup.dump"
    if archive.exists() or (directory / "dump-tool.log").exists():
        _reject("CURRENT_RESTORE_TOOL_PATH_INVALID")
    verify_toolchain()
    try:
        with archive.open("xb"):
            pass
    except BaseException:
        _reject("CURRENT_RESTORE_TOOL_ARTIFACT_FAILED")
    try:
        result = _run_process(
            _executable("pg_dump"),
            [
                "--host=127.0.0.1",
                "--port=15432",
                "--username=laicai",
                "--dbname=" + lease.name,
                "--no-password",
                "-Fc",
                "--file=" + str(archive),
            ],
            _environment(lease.settings),
            dump_path=archive,
        )
    except ToolRejected as error:
        _log(directory, "dump", error=error)
        raise
    _log(directory, "dump", result=result)
    size, digest = _archive(archive)
    _check_source(lease, source_identity)
    return BackupInfo(archive, size, digest, lease.name, source_identity["oid"])


def restore_database(lease, backup_info):
    _require_opt_in()
    if (
        type(lease) is not restore_db.RestoreDatabaseLease
        or type(backup_info) is not BackupInfo
        or type(backup_info.path) is not type(ROOT)
        or type(backup_info.size) is not int
        or not 5 <= backup_info.size <= MAX_DUMP_BYTES
        or type(backup_info.sha256) is not str
        or not _HASH.fullmatch(backup_info.sha256)
        or type(backup_info.source_database) is not str
        or not NAME_PATTERN.fullmatch(backup_info.source_database)
        or type(backup_info.source_oid) is not int
        or backup_info.source_oid <= 0
        or lease.name == backup_info.source_database
        or lease.oid == backup_info.source_oid
    ):
        _reject("CURRENT_RESTORE_TOOL_TARGET_INVALID")
    if _archive(backup_info.path) != (backup_info.size, backup_info.sha256):
        _reject("CURRENT_RESTORE_TOOL_ARCHIVE_INVALID")
    directory = backup_info.path.parent
    if (directory / "restore-tool.log").exists():
        _reject("CURRENT_RESTORE_TOOL_PATH_INVALID")
    verify_toolchain()
    restore_db.check_empty(lease)
    try:
        result = _run_process(
            _executable("pg_restore"),
            [
                "--host=127.0.0.1",
                "--port=15432",
                "--username=laicai",
                "--dbname=" + lease.name,
                "--no-password",
                "--no-owner",
                "--single-transaction",
                "--exit-on-error",
                str(backup_info.path),
            ],
            _environment(lease.settings),
        )
        restore_db.check_identity(lease)
        if _archive(backup_info.path) != (backup_info.size, backup_info.sha256):
            _reject("CURRENT_RESTORE_TOOL_ARCHIVE_INVALID")
        _log(directory, "restore", result=result)
    except BaseException as error:
        if type(error) is ToolRejected and error.code in PRESERVE_ERRORS:
            failure = error
        else:
            failure = ToolRejected("CURRENT_RESTORE_COMMIT_UNCONFIRMED")
            if type(error) is ToolRejected:
                for name in ("child_pid", "child_exit_confirmed", "output_bytes", "output_sha256"):
                    setattr(failure, name, getattr(error, name))
        _log(directory, "restore", error=failure)
        try:
            raise failure from None
        finally:
            failure.__context__ = None
