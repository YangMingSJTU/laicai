"""Finite owned partial-account Worker --once; imports never start resources.

The normal Worker drains once and exits itself. Timeout termination is failure,
never graceful shutdown. Only one retained direct native handle is witnessed;
this helper does not claim observation of every short-lived descendant.
"""

import ctypes
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import sysconfig
import threading
import time
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import UTC, datetime
from pathlib import Path

from process_database_support import RedactedEnvironment

CONTRACT = "current-worker-partial-once/v1"
MANIFEST_CONTRACT = "current-worker-partial-backup-acceptance/v1"
ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
HEAD = "0048_stock_share_evidence"
MAX_SECONDS, STOP_SECONDS = 90.0, 5.0
MAX_MANIFEST_BYTES, MAX_LOG_BYTES, MAX_LINE_BYTES = 256 * 1024, 1024 * 1024, 2048
MANIFEST_HASH = "LAICAI_CURRENT_WORKER_PARTIAL_MANIFEST_SHA256"
FLAGS = {
    "LAICAI_CURRENT_WORKER_PARTIAL_BACKUP_ACCEPTANCE",
    "LAICAI_CURRENT_WORKER_PARTIAL_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
}
SETTING_GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "incident_monitor_enabled",
)
GATES = {"LAICAI_" + value.upper() for value in SETTING_GATES} | {
    "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED"
}
OS_KEYS = {"SYSTEMROOT", "SYSTEMDRIVE", "PROGRAMDATA", "ALLUSERSPROFILE", "WINDIR", "TEMP", "TMP"}
KEYS = {
    "contract",
    "source_identity",
    "target_identity",
    "fixture",
    "financial_environment",
    "valuation_environment",
    "comparison_environment",
    "created_at",
}
IDENTITY_KEYS = {"database", "oid", "owner", "owner_oid", "marker", "system_identifier"}
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_SOURCE = re.compile(r"laicai_test_process_[0-9a-f]{32}\Z", re.ASCII)
_TARGET = re.compile(r"laicai_test_restore_([0-9a-f]{32})\Z", re.ASCII)
_EVENTS = {"worker_started", "worker_stopped", "worker_failed", "process_diagnostic"}
ERROR_CODES = frozenset(
    "CURRENT_PARTIAL_WORKER_" + value
    for value in (
        "PATH_INVALID",
        "MANIFEST_INVALID",
        "ENVIRONMENT_INVALID",
        "INTERPRETER_INVALID",
        "LAUNCH_INVALID",
        "START_UNCONFIRMED",
        "BIRTH_UNCONFIRMED",
        "TIMEOUT_UNCONFIRMED",
        "EXIT_UNCONFIRMED",
        "LOG_UNCONFIRMED",
        "PROTOCOL_UNCONFIRMED",
        "CHILD_UNCONFIRMED",
    )
)


class WorkerProcessError(RuntimeError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "CURRENT_PARTIAL_WORKER_CHILD_UNCONFIRMED"
        )
        self.retain_required = True
        self.child_exit_confirmed = None
        self.process_identity = None
        self.process = None
        self.native_output = None
        super().__init__(self.code)


def reject(name):
    error = WorkerProcessError("CURRENT_PARTIAL_WORKER_" + name)
    try:
        raise error from None
    finally:
        error.__context__ = None


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def _json(raw):
    def pairs(items):
        value = {}
        for key, item in items:
            if key in value:
                raise ValueError
            value[key] = item
        return value

    def invalid(_):
        raise ValueError

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)


def _clock(value):
    if (
        type(value) is not str
        or re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?\+00:00", value
        )
        is None
    ):
        raise ValueError
    return datetime.fromisoformat(value)


def _path(value, *, existing, suffix):
    try:
        path = Path(value)
        if (
            not path.is_absolute()
            or str(path).startswith(("\\\\", "//"))
            or ".." in path.parts
            or path.is_reserved()
            or path.suffix != suffix
            or any(":" in part for part in path.parts[1:])
            or any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))
            or not path.parent.is_dir()
            or (existing and path.name != "manifest.json")
            or (
                existing
                and (not path.is_file() or not 0 < path.stat().st_size <= MAX_MANIFEST_BYTES)
            )
            or (not existing and path.exists())
        ):
            raise ValueError
        return path
    except Exception:
        reject("PATH_INVALID")


def validate_identity(value, *, target):
    if (
        type(value) is not dict
        or set(value) != IDENTITY_KEYS
        or type(value["database"]) is not str
        or value["owner"] != "laicai"
        or type(value["owner"]) is not str
        or any(
            type(value[key]) is not int or not 0 < value[key] < 2**32
            for key in ("oid", "owner_oid")
        )
        or type(value["system_identifier"]) is not str
        or re.fullmatch(r"[1-9][0-9]{0,19}", value["system_identifier"]) is None
        or int(value["system_identifier"]) >= 2**64
        or type(value["marker"]) is not str
    ):
        reject("MANIFEST_INVALID")
    if target:
        matched = _TARGET.fullmatch(value["database"])
        valid = (
            matched is not None and value["marker"] == "laicai-local-backup-restore:" + matched[1]
        )
    else:
        valid = (
            _SOURCE.fullmatch(value["database"]) is not None
            and re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", value["marker"])
            is not None
        )
    if not valid:
        reject("MANIFEST_INVALID")
    return dict(value)


def load_manifest(path, *, expected_hash=None):
    try:
        path = _path(path, existing=True, suffix=".json")
        expected = os.environ.get(MANIFEST_HASH) if expected_hash is None else expected_hash
        raw = _manifest_bytes(path)
        if (
            type(expected) is not str
            or not _HASH.fullmatch(expected)
            or hashlib.sha256(raw).hexdigest() != expected
        ):
            raise ValueError
        value = _json(raw)
        if type(value) is not dict or set(value) != KEYS or value["contract"] != MANIFEST_CONTRACT:
            raise ValueError
        source = validate_identity(value["source_identity"], target=False)
        if value["target_identity"] is not None:
            target = validate_identity(value["target_identity"], target=True)
            if (
                target["database"] == source["database"]
                or target["oid"] == source["oid"]
                or target["system_identifier"] != source["system_identifier"]
                or target["owner_oid"] != source["owner_oid"]
            ):
                raise ValueError
        fixture = value["fixture"]
        if (
            type(fixture) is not dict
            or fixture.get("contract") != "current-worker-partial-fixture/v1"
            or fixture.get("schema_revision") != HEAD
            or fixture.get("database") != source["database"]
            or not _clock(value["created_at"]) <= datetime.now(UTC)
            or any(
                type(value[key]) is not dict or not value[key]
                for key in (
                    "financial_environment",
                    "valuation_environment",
                    "comparison_environment",
                )
            )
        ):
            raise ValueError
        return value
    except Exception:
        reject("MANIFEST_INVALID")


def _manifest_bytes(path):
    with path.open("rb") as stream:
        raw = stream.read(MAX_MANIFEST_BYTES + 1)
    if not 0 < len(raw) <= MAX_MANIFEST_BYTES:
        reject("MANIFEST_INVALID")
    return raw


def _chosen(manifest):
    return manifest["target_identity"] or manifest["source_identity"]


def _settings(settings, identity):
    from sqlalchemy.engine import make_url

    from laicai.platform.config import Settings

    try:
        url = make_url(settings.require_database_url())
        if (
            type(settings) is not Settings
            or settings.static_dir is not None
            or any(getattr(settings, name) is not False for name in SETTING_GATES)
            or url.drivername != "postgresql+psycopg"
            or url.host != "127.0.0.1"
            or type(url.port) is not int
            or not 1 <= url.port <= 65535
            or url.username != "laicai"
            or url.database != identity["database"]
            or not url.password
            or url.query
            or type(settings.db_connect_timeout) is not int
            or not 1 <= settings.db_connect_timeout <= 10
        ):
            raise ValueError
        return settings.require_database_url()
    except Exception:
        reject("ENVIRONMENT_INVALID")


def checked_child_environment(settings, manifest_path):
    path = _path(manifest_path, existing=True, suffix=".json")
    digest = hashlib.sha256(_manifest_bytes(path)).hexdigest()
    value = load_manifest(path, expected_hash=digest)
    url = _settings(settings, _chosen(value))
    result = RedactedEnvironment(
        {key.upper(): item for key, item in os.environ.items() if key.upper() in OS_KEYS}
    )
    result.update(dict.fromkeys(GATES, "0"))
    result.update(dict.fromkeys(FLAGS, "1"))
    result.update(
        LAICAI_DATABASE_URL=url,
        LAICAI_TEST_DATABASE_URL=url,
        LAICAI_DB_CONNECT_TIMEOUT=str(settings.db_connect_timeout),
        PYTHONUNBUFFERED="1",
        PYTHONIOENCODING="utf-8",
    )
    result[MANIFEST_HASH] = digest
    return result


BOOTSTRAP = """import contextlib, os, runpy, sys
try:
    if len(sys.argv) != 5:
        raise ValueError
    with open(os.devnull, 'w', encoding='utf-8') as quiet:
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            sys.path[:0] = [sys.argv[2], sys.argv[3], sys.argv[1]]
            from laicai.platform.safe_logging import configure_safe_logging
    configure_safe_logging()
    sys.argv[:] = ['current_worker_partial_process', '--child', sys.argv[4]]
    runpy.run_module('current_worker_partial_process', run_name='__main__')
except SystemExit as error:
    if error.code is None or type(error.code) is int and error.code == 0:
        raise SystemExit(0) from None
    raise SystemExit(1) from None
except BaseException:
    raise SystemExit(1) from None
"""


def direct_python_command(manifest_path):
    path = _path(manifest_path, existing=True, suffix=".json")
    try:
        prefix, base = (
            Path(sys.prefix).resolve(strict=True),
            Path(sys._base_executable).resolve(strict=True),
        )
        packages = Path(sysconfig.get_path("purelib")).resolve(strict=True)
        expected = prefix / (
            "Lib/site-packages" if sys.platform == "win32" else "lib/python3.12/site-packages"
        )
        if (
            prefix != (BACKEND / ".venv").resolve(strict=True)
            or prefix == Path(sys.base_prefix).resolve(strict=True)
            or base == Path(sys.executable).resolve(strict=True)
            or not base.is_file()
            or packages != expected
            or not packages.is_dir()
        ):
            raise ValueError
        return [
            str(base),
            "-I",
            "-S",
            "-X",
            "utf8",
            "-c",
            BOOTSTRAP,
            str(packages),
            str(BACKEND / "src"),
            str(BACKEND / "tests"),
            str(path),
        ]
    except Exception:
        reject("INTERPRETER_INVALID")


def _launch(command, env, timeout):
    allowed = (
        OS_KEYS
        | GATES
        | FLAGS
        | {
            MANIFEST_HASH,
            "LAICAI_DATABASE_URL",
            "LAICAI_TEST_DATABASE_URL",
            "LAICAI_DB_CONNECT_TIMEOUT",
            "PYTHONUNBUFFERED",
            "PYTHONIOENCODING",
        }
    )
    try:
        if (
            type(command) is not list
            or len(command) != 11
            or command != direct_python_command(command[-1])
            or type(env) is not RedactedEnvironment
            or not set(env) <= allowed
            or any(type(item) is not str for item in env.values())
            or any(env.get(key) != "0" for key in GATES)
            or any(env.get(key) != "1" for key in FLAGS)
            or env.get("PYTHONUNBUFFERED") != "1"
            or env.get("PYTHONIOENCODING") != "utf-8"
            or env.get("LAICAI_DATABASE_URL") != env.get("LAICAI_TEST_DATABASE_URL")
            or re.fullmatch(r"[1-9]|10", env.get("LAICAI_DB_CONNECT_TIMEOUT", "")) is None
            or type(timeout) not in (int, float)
            or not math.isfinite(timeout)
            or not 0 < timeout <= MAX_SECONDS
        ):
            raise ValueError
        manifest = load_manifest(command[-1], expected_hash=env[MANIFEST_HASH])
        from pydantic import SecretStr

        from laicai.platform.config import Settings

        settings = Settings(
            database_url=SecretStr(env["LAICAI_DATABASE_URL"]),
            static_dir=None,
            db_connect_timeout=int(env["LAICAI_DB_CONNECT_TIMEOUT"]),
            **dict.fromkeys(SETTING_GATES, False),
        )
        _settings(settings, _chosen(manifest))
    except Exception:
        reject("LAUNCH_INVALID")


def _birth(child):
    """Creation ticks from the original Windows process handle, not a PID lookup."""
    try:
        if sys.platform != "win32" or type(child.pid) is not int or not 0 < child.pid < 2**32:
            raise ValueError
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        function = kernel.GetProcessTimes
        function.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
        function.restype = wintypes.BOOL
        values = [wintypes.FILETIME() for _ in range(4)]
        if not function(int(child._handle), *(ctypes.byref(value) for value in values)):
            raise ValueError
        ticks = (values[0].dwHighDateTime << 32) | values[0].dwLowDateTime
        if not 0 < ticks < 2**64:
            raise ValueError
        return {
            "pid": child.pid,
            "created_at_ticks": str(ticks),
            "witness": "original_windows_process_handle",
        }
    except Exception:
        reject("BIRTH_UNCONFIRMED")


def _log_line(raw):
    if not raw.endswith(b"\n") or len(raw) > MAX_LINE_BYTES:
        raise ValueError
    value = _json(raw)
    if (
        type(value) is not dict
        or set(value) != {"time", "level", "event"}
        or type(value["event"]) is not str
        or type(value["level"]) is not str
        or value["event"] not in _EVENTS
        or value["level"] not in {"INFO", "WARNING", "ERROR", "CRITICAL"}
    ):
        raise ValueError
    _clock(value["time"])
    if value["event"] in {"worker_started", "worker_stopped"} and value["level"] != "INFO":
        raise ValueError
    return value


class _Reader:
    def __init__(self, stream, destination=None):
        self.stream, self.destination = stream, destination
        self.bytes, self.digest, self.events = 0, hashlib.sha256(), []
        self.failed, self.finished = False, False

    def read(self):
        pending = b""
        try:
            while True:
                block = self.stream.read1(65536)
                if type(block) is not bytes:
                    raise ValueError
                if not block:
                    break
                self.bytes += len(block)
                self.digest.update(block)
                if self.destination is None or self.bytes > MAX_LOG_BYTES:
                    raise ValueError  # Worker stdout must remain genuinely empty.
                pending += block
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    raw = line + b"\n"
                    event = _log_line(raw)
                    if self.destination.write(raw) != len(raw):
                        raise ValueError
                    self.destination.flush()
                    self.events.append(event)
                if len(pending) > MAX_LINE_BYTES:
                    raise ValueError
            if pending:
                raise ValueError
            self.finished = True
        except BaseException:
            self.failed = True
        finally:
            try:
                self.stream.close()
                if self.destination is not None:
                    self.destination.close()
            except BaseException:
                self.failed = True


def run_once(settings, manifest_path, *, logfile, timeout=90):
    """Run exactly the validated native child; any incomplete outcome retains DBs."""
    path = _path(logfile, existing=False, suffix=".log")
    env = checked_child_environment(settings, manifest_path)
    command = direct_python_command(manifest_path)
    _launch(command, env, timeout)
    started, deadline = datetime.now(UTC), time.monotonic() + timeout
    child, readers, threads, identity, primary, result = None, [], [], None, None, None
    attempted = False
    handle = None
    try:
        handle = os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb")
        attempted = True
        child = subprocess.Popen(
            command,
            cwd=BACKEND,
            env=env.copy(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        identity = _birth(child)
        readers = [_Reader(child.stdout), _Reader(child.stderr, handle)]
        handle = None
        for reader in readers:
            thread = threading.Thread(target=reader.read, daemon=True)
            threads.append(thread)
            thread.start()
        while child.poll() is None:
            if any(reader.failed for reader in readers):
                reject("LOG_UNCONFIRMED")
            if time.monotonic() >= deadline:
                reject("TIMEOUT_UNCONFIRMED")
            time.sleep(min(0.01, max(0.0, deadline - time.monotonic())))
        code = child.wait(timeout=max(0.0, deadline - time.monotonic()))
        if type(code) is not int or code != 0 or time.monotonic() > deadline:
            reject("CHILD_UNCONFIRMED")
        for thread in threads:
            thread.join(timeout=max(0.0, deadline - time.monotonic()))
        if (
            any(thread.is_alive() for thread in threads)
            or any(not r.finished or r.failed for r in readers)
            or _birth(child) != identity
        ):
            reject("EXIT_UNCONFIRMED")
        events = readers[1].events
        selected = [event["event"] for event in events if event["event"] != "process_diagnostic"]
        if selected != ["worker_started", "worker_stopped"] or any(
            _clock(a["time"]) > _clock(b["time"]) for a, b in zip(events, events[1:], strict=False)
        ):
            reject("PROTOCOL_UNCONFIRMED")
        result = {
            "contract": CONTRACT,
            "status": "drained",
            "graceful": True,
            "process_identity": identity,
            "pid": identity["pid"],
            "exit_code": code,
            "started_at": started.isoformat(),
            "finished_at": datetime.now(UTC).isoformat(),
            "manifest_sha256": env[MANIFEST_HASH],
            "stdout": {"bytes": readers[0].bytes, "sha256": readers[0].digest.hexdigest()},
            "stderr": {
                "path": str(path),
                "bytes": readers[1].bytes,
                "sha256": readers[1].digest.hexdigest(),
            },
            "events": events,
        }
    except BaseException as error:
        primary = (
            error
            if type(error) is WorkerProcessError
            else WorkerProcessError("CURRENT_PARTIAL_WORKER_START_UNCONFIRMED")
        )
    finally:
        confirmed = not attempted
        if child is not None:
            try:
                if child.poll() is None:
                    child.terminate()  # Exact owned handle; timeout remains a failed/retained run.
                confirmed = type(child.wait(timeout=STOP_SECONDS)) is int
            except BaseException:
                confirmed = False
        for thread in threads:
            if thread.ident is not None:
                try:
                    thread.join(timeout=STOP_SECONDS)
                    confirmed = confirmed and not thread.is_alive()
                except BaseException:
                    confirmed = False
        unstarted = [
            reader
            for index, reader in enumerate(readers)
            if index >= len(threads) or threads[index].ident is None
        ]
        resources = [handle] if handle is not None else []
        for reader in unstarted:
            resources.extend((reader.stream, reader.destination))
        if child is not None and not readers:
            resources.extend((child.stdout, child.stderr))
        for resource in resources:
            if resource is None:
                continue
            try:
                resource.close()
            except BaseException:
                confirmed = False
        if not confirmed and primary is None:
            primary = WorkerProcessError("CURRENT_PARTIAL_WORKER_EXIT_UNCONFIRMED")
        if primary is not None:
            primary.child_exit_confirmed = confirmed
            primary.process_identity = identity
            primary.process = child  # Retain the original handle after an unknown exit.
            try:
                primary.native_output = {
                    ("stdout" if index == 0 else "stderr"): {
                        "bytes": reader.bytes,
                        "sha256": reader.digest.hexdigest(),
                        "capture_complete": reader.finished and not reader.failed,
                    }
                    for index, reader in enumerate(readers)
                }
            except BaseException:
                primary.native_output = None  # Secondary evidence never replaces unknown exit.
    if primary is not None:
        try:
            raise primary from None
        finally:
            primary.__context__ = None
    return result


class _Discard:
    def write(self, value):
        return len(value)

    def flush(self):
        pass


def _actual(session, expected):
    from sqlalchemy import text

    row = session.execute(
        text(
            "SELECT current_database(),d.oid,pg_get_userbyid(d.datdba),d.datdba,"
            "shobj_description(d.oid,'pg_database'),"
            "(pg_control_system()).system_identifier::text,current_user "
            "FROM pg_database d WHERE d.datname=current_database()"
        )
    ).one()
    if any(type(row[index]) is not int for index in (1, 3)) or tuple(row) != tuple(
        expected[key]
        for key in ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
    ) + ("laicai",):
        reject("CHILD_UNCONFIRMED")
    if session.scalars(text("SELECT version_num FROM public.alembic_version")).all() != [HEAD]:
        reject("CHILD_UNCONFIRMED")


def worker_fixture(path):
    """Actual current normal Worker, TEST provider inputs only, genuine --once."""
    allowed = (
        OS_KEYS
        | GATES
        | FLAGS
        | {
            MANIFEST_HASH,
            "LAICAI_DATABASE_URL",
            "LAICAI_TEST_DATABASE_URL",
            "LAICAI_DB_CONNECT_TIMEOUT",
            "PYTHONUNBUFFERED",
            "PYTHONIOENCODING",
        }
    )
    if (
        not set(os.environ) <= allowed
        or any(os.environ.get(key) != "1" for key in FLAGS)
        or any(os.environ.get(key) != "0" for key in GATES)
        or os.environ.get("LAICAI_DATABASE_URL") != os.environ.get("LAICAI_TEST_DATABASE_URL")
    ):
        reject("ENVIRONMENT_INVALID")
    with redirect_stdout(_Discard()), redirect_stderr(_Discard()):
        import current_worker_partial_fixture as fixture
        from sqlalchemy import text
        from sqlalchemy.orm import Session

        from laicai.execution import accounts, comparison_service, valuation_service
        from laicai.platform.config import Settings
        from laicai.platform.database import create_database_engine
        from laicai.platform.worker_guard import assert_worker_safe
    manifest = load_manifest(path)
    fixture.validate_descriptor(manifest["fixture"])
    if any(
        manifest[key] != value
        for key, value in {
            "financial_environment": accounts.environment_manifest(),
            "valuation_environment": valuation_service.manifest(),
            "comparison_environment": comparison_service.manifest(),
        }.items()
    ):
        reject("MANIFEST_INVALID")
    settings = Settings()
    _settings(settings, _chosen(manifest))
    engine = create_database_engine(settings)
    try:
        assert_worker_safe(engine)
        with ExitStack() as supplied:
            with Session(engine) as session, session.begin():
                session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
                _actual(session, _chosen(manifest))
                supplied.enter_context(
                    fixture.provide_inputs(
                        session,
                        manifest["fixture"],
                        datetime.now(UTC),
                        target_identity=manifest["target_identity"],
                    )
                )
            from laicai.worker import main

            sys.argv = ["laicai.worker", "--once"]
            with redirect_stdout(_Discard()):
                main()
    finally:
        engine.dispose()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print("Usage: current_worker_partial_process.py --child MANIFEST (owned TEST --once only)")
        return 0
    if len(args) != 2 or args[0] != "--child":
        return 2
    try:
        from laicai.platform.safe_logging import configure_safe_logging

        configure_safe_logging()
        worker_fixture(Path(args[1]))
        return 0
    except BaseException:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
