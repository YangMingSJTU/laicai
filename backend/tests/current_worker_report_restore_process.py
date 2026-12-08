"""G-only restored Worker boundary; no resources or imports of its entry on load.

The reviewed short Worker lifecycle is deliberately copied here so its 120s/1MiB
contract stays untouched. Only this fixed restored entry permits 1050s/4MiB.
"""

import hashlib
import json
import math
import re
import subprocess
import sys
import sysconfig
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from current_worker_restore_database import (
    GATES,
    MARKER_PATTERN,
    NAME_PATTERN,
    RestoreDatabaseLease,
    _lease_valid,
)
from process_database_support import BACKEND_ROOT, RedactedEnvironment
from process_database_support import NAME_PATTERN as SOURCE_PATTERN
from sqlalchemy.engine import make_url

CONTRACT = "current-worker-report-restore/v2"
SETTING_GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "incident_monitor_enabled",
)
OS_KEYS = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ"}
OPT_INS = {
    "LAICAI_CURRENT_WORKER_REPORT_RESTORE_ACCEPTANCE",
    "LAICAI_CURRENT_WORKER_RESTORE_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
}
MANIFEST_HASH = "LAICAI_CURRENT_WORKER_REPORT_RESTORE_MANIFEST_SHA256"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_LOG_BYTES = 4 * 1024 * 1024
READ_BYTES = 64 * 1024
STOP_SECONDS = 5.0
MAX_SECONDS = 1050.0
ERROR_CODES = frozenset(
    {
        "CURRENT_WORKER_PATH_INVALID",
        "CURRENT_WORKER_ENVIRONMENT_INVALID",
        "CURRENT_WORKER_INTERPRETER_INVALID",
        "CURRENT_WORKER_LAUNCH_INVALID",
        "CURRENT_WORKER_LOG_LIMIT",
        "CURRENT_WORKER_LOG_FAILED",
        "CURRENT_WORKER_CLEANUP_UNCONFIRMED",
        "CURRENT_WORKER_PROCESS_CHECK_FAILED",
        "CURRENT_WORKER_EXITED",
        "CURRENT_WORKER_TIMEOUT",
        "CURRENT_WORKER_LOG_OPEN_FAILED",
        "CURRENT_WORKER_START_FAILED",
        "CURRENT_WORKER_BODY_FAILED",
    }
)
BOOTSTRAP = """import contextlib, os, runpy, sys
try:
    if len(sys.argv) != 5:
        raise ValueError
    with open(os.devnull, 'w', encoding='utf-8') as quiet:
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            sys.path[:0] = [sys.argv[2], sys.argv[3], sys.argv[1]]
            from laicai.platform.safe_logging import configure_safe_logging
    configure_safe_logging()
    sys.argv[:] = ['current_worker_report_restore_acceptance', '--worker-fixture', sys.argv[4]]
    runpy.run_module('current_worker_report_restore_acceptance', run_name='__main__')
except SystemExit as error:
    if error.code is None or type(error.code) is int and error.code == 0:
        raise SystemExit(0) from None
    print('CURRENT_WORKER_CHILD_FAILED', file=sys.stderr)
    raise SystemExit(1) from None
except BaseException:
    print('CURRENT_WORKER_CHILD_FAILED', file=sys.stderr)
    raise SystemExit(1) from None
"""


class WorkerProcessError(RuntimeError):
    """Static codes only, never arguments, environment, output or foreign text."""

    def __init__(self, code):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "CURRENT_WORKER_BODY_FAILED"
        )
        super().__init__(self.code)


def _unsafe_key(key):
    upper = key.upper()
    return (
        upper.startswith("PG")
        or upper == "LAICAI_STATIC_DIR"
        or upper in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE"}
        or upper.endswith("_PROXY")
    )


def _local_path(value, *, existing_file):
    try:
        path = Path(value)
        valid = (
            path.is_absolute()
            and not str(path).startswith(("\\\\", "//"))
            and ".." not in path.parts
            and not path.is_reserved()
            and not any(":" in part for part in path.parts[1:])
            and all(
                not part.is_symlink() and not part.is_junction() for part in (path, *path.parents)
            )
            and path.parent.is_dir()
        )
        if existing_file:
            valid = valid and (
                path.name == "manifest.json"
                and path.is_file()
                and 0 < path.stat().st_size <= MAX_MANIFEST_BYTES
            )
        else:
            valid = valid and not path.exists() and path.suffix == ".log"
        if valid:
            return path
    except Exception:
        pass
    raise WorkerProcessError("CURRENT_WORKER_PATH_INVALID") from None


def _target(url, name):
    return (
        type(name) is str
        and NAME_PATTERN.fullmatch(name) is not None
        and url.drivername == "postgresql+psycopg"
        and (url.host, url.port, url.username, url.database) == ("127.0.0.1", 15432, "laicai", name)
        and not url.query
        and bool(url.password)
    )


def checked_child_environment(lease: RestoreDatabaseLease, manifest_path) -> RedactedEnvironment:
    """Accept the real restore lease only; coordinator/child recheck actual identity."""
    _local_path(manifest_path, existing_file=True)
    try:
        _lease_valid(lease)
        if (
            type(lease) is RestoreDatabaseLease
            and type(lease.environment) is RedactedEnvironment
            and lease.settings.static_dir is None
            and all(getattr(lease.settings, gate) is False for gate in SETTING_GATES)
            and not any(_unsafe_key(key) for key in lease.environment)
            and all(lease.environment.get(gate) == "0" for gate in GATES)
            and _target(make_url(lease.settings.require_database_url()), lease.name)
        ):
            result = RedactedEnvironment(
                (key.upper(), value)
                for key, value in lease.environment.items()
                if key.upper() in OS_KEYS
            )
            for key in ("LAICAI_DATABASE_URL", "LAICAI_TEST_DATABASE_URL"):
                result[key] = lease.settings.require_database_url()
            result.update(dict.fromkeys(GATES, "0"))
            result["LAICAI_DB_CONNECT_TIMEOUT"] = str(lease.settings.db_connect_timeout)
            result.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
            return result
    except Exception:
        pass
    raise WorkerProcessError("CURRENT_WORKER_ENVIRONMENT_INVALID") from None


def direct_python_command(manifest_path):
    path = _local_path(manifest_path, existing_file=True)
    try:
        prefix = Path(sys.prefix).resolve(strict=True)
        base = Path(sys._base_executable).resolve(strict=True)
        packages = Path(sysconfig.get_path("purelib")).resolve(strict=True)
        expected = prefix / (
            "Lib/site-packages" if sys.platform == "win32" else "lib/python3.12/site-packages"
        )
        if (
            prefix != (BACKEND_ROOT / ".venv").resolve(strict=True)
            or prefix == Path(sys.base_prefix).resolve(strict=True)
            or base == Path(sys.executable).resolve(strict=True)
            or not base.is_file()
            or packages != expected
            or not packages.is_dir()
            or not (BACKEND_ROOT / "src").is_dir()
            or not (BACKEND_ROOT / "tests").is_dir()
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
            str(BACKEND_ROOT / "src"),
            str(BACKEND_ROOT / "tests"),
            str(path),
        ]
    except Exception:
        pass
    raise WorkerProcessError("CURRENT_WORKER_INTERPRETER_INVALID") from None


def _manifest_valid(manifest_path, expected_hash, target_database):
    """Closed envelope only; no imports, database reads or semantic F relabelling."""

    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid_constant(_):
        raise ValueError

    try:
        path = _local_path(manifest_path, existing_file=True)
        with path.open("rb") as source:
            raw = source.read(MAX_MANIFEST_BYTES + 1)
        if (
            not raw
            or len(raw) > MAX_MANIFEST_BYTES
            or hashlib.sha256(raw).hexdigest() != expected_hash
        ):
            return False
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=object_pairs, parse_constant=invalid_constant
        )
        if type(value) is not dict or set(value) != {
            "contract",
            "source_identity",
            "target_identity",
            "fixture",
            "source_started_at",
            "source_financial_hash",
            "startup_catalog",
            "financial_environment",
            "valuation_environment",
            "comparison_environment",
            "created_at",
        }:
            return False
        source, target, fixture = (
            value["source_identity"],
            value["target_identity"],
            value["fixture"],
        )
        return (
            value["contract"] == CONTRACT
            and type(source) is dict
            and set(source)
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
            and type(source["database"]) is str
            and SOURCE_PATTERN.fullmatch(source["database"]) is not None
            and type(source["oid"]) is int
            and source["oid"] > 0
            and source["owner"] == "laicai"
            and type(source["marker"]) is str
            and re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", source["marker"])
            is not None
            and source["schema_revision"] == "0048_stock_share_evidence"
            and type(source["table_count"]) is int
            and source["table_count"] == 72
            and type(source["trigger_count"]) is int
            and source["trigger_count"] > 0
            and type(source["trigger_hash"]) is str
            and re.fullmatch(r"[0-9a-f]{64}", source["trigger_hash"]) is not None
            and type(target) is dict
            and set(target) == {"database", "oid", "owner", "owner_oid", "marker"}
            and target["database"] == target_database
            and type(target["database"]) is str
            and NAME_PATTERN.fullmatch(target["database"]) is not None
            and type(target["oid"]) is int
            and target["oid"] > 0
            and type(target["owner_oid"]) is int
            and target["owner_oid"] > 0
            and target["owner"] == "laicai"
            and type(target["marker"]) is str
            and MARKER_PATTERN.fullmatch(target["marker"]) is not None
            and target["database"] != source["database"]
            and target["oid"] != source["oid"]
            and type(fixture) is dict
            and fixture.get("contract") == "current-worker-split-fixture/v1"
            and fixture.get("schema_revision") == "0048_stock_share_evidence"
            and fixture.get("variant") == "priced"
            and fixture.get("database") == source["database"]
            and type(value["source_started_at"]) is str
            and type(value["created_at"]) is str
            and type(value["source_financial_hash"]) is str
            and re.fullmatch(r"[0-9a-f]{64}", value["source_financial_hash"]) is not None
            and all(
                type(value[key]) is dict
                for key in (
                    "startup_catalog",
                    "financial_environment",
                    "valuation_environment",
                    "comparison_environment",
                )
            )
        )
    except Exception:
        return False


def _checked_launch(command, environment, timeout):
    try:
        allowed = (
            OS_KEYS
            | set(GATES)
            | OPT_INS
            | {
                "LAICAI_DATABASE_URL",
                "LAICAI_TEST_DATABASE_URL",
                "LAICAI_DB_CONNECT_TIMEOUT",
                "PYTHONUNBUFFERED",
                "PYTHONIOENCODING",
                MANIFEST_HASH,
            }
        )
        if (
            type(command) is list
            and len(command) == 11
            and command == direct_python_command(command[-1])
            and type(environment) is RedactedEnvironment
            and set(environment) <= allowed
            and all(type(value) is str for value in environment.values())
            and all(environment.get(gate) == "0" for gate in GATES)
            and all(environment.get(key) == "1" for key in OPT_INS)
            and environment.get("PYTHONUNBUFFERED") == "1"
            and environment.get("PYTHONIOENCODING") == "utf-8"
            and re.fullmatch(r"[1-9]|10", environment.get("LAICAI_DB_CONNECT_TIMEOUT", ""))
            and re.fullmatch(r"[0-9a-f]{64}", environment.get(MANIFEST_HASH, ""))
            and environment["LAICAI_DATABASE_URL"] == environment["LAICAI_TEST_DATABASE_URL"]
            and _target(
                make_url(environment["LAICAI_DATABASE_URL"]),
                make_url(environment["LAICAI_DATABASE_URL"]).database,
            )
            and type(timeout) in (int, float)
            and math.isfinite(timeout)
            and 0 < timeout <= MAX_SECONDS
            and _manifest_valid(
                command[-1],
                environment[MANIFEST_HASH],
                make_url(environment["LAICAI_DATABASE_URL"]).database,
            )
        ):
            return
    except Exception:
        pass
    raise WorkerProcessError("CURRENT_WORKER_LAUNCH_INVALID") from None


def _reap_direct(process):
    try:
        if process.poll() is None:
            process.terminate()
        return type(process.wait(timeout=STOP_SECONDS)) is int
    except BaseException:
        return False


class OwnedWorker:
    """One direct handle, bounded output, deadline and confirmed-only cleanup."""

    def __init__(self, process, logfile, timeout):
        self._process = process
        self._logfile = logfile
        self._deadline = time.monotonic() + timeout
        self._fault = None
        self._cleanup_failed = False
        self._stop_attempted = False
        self._reaped = False
        self._stop_requested = False
        self._lock = threading.Lock()
        self._state_lock = threading.RLock()
        self._wake = threading.Event()
        self._reader = threading.Thread(target=self._read_log, daemon=True)
        self._watchdog = threading.Thread(target=self._watch, daemon=True)
        self._reader_started = False
        self._watchdog_started = False

    @property
    def pid(self):
        return self._process.pid

    @property
    def returncode(self):
        return self._process.returncode

    def _fail(self, code):
        with self._state_lock:
            if self._fault is None:
                self._fault = code

    def _read_log(self):
        written = 0
        try:
            while True:
                block = self._process.stdout.read1(READ_BYTES)
                if not isinstance(block, bytes) or len(block) > READ_BYTES:
                    raise ValueError
                if not block:
                    break
                remaining = MAX_LOG_BYTES - written
                selected = block[:remaining]
                if selected and self._logfile.write(selected) != len(selected):
                    raise ValueError
                written += len(selected)
                self._logfile.flush()
                if len(block) > remaining:
                    self._fail("CURRENT_WORKER_LOG_LIMIT")
                    break
        except Exception:
            self._fail("CURRENT_WORKER_LOG_FAILED")
        finally:
            for handle in (self._process.stdout, self._logfile):
                try:
                    handle.close()
                except Exception:
                    self._fail("CURRENT_WORKER_LOG_FAILED")

    def _stop_process(self):
        if not self._lock.acquire(timeout=STOP_SECONDS):
            self._cleanup_failed = True
            return
        try:
            if self._stop_attempted:
                return
            self._stop_attempted = True
            self._reaped = _reap_direct(self._process)
            if not self._reaped:
                self._cleanup_failed = True
        finally:
            self._lock.release()

    def _watch(self):
        while not self._wake.wait(0.025):
            try:
                self.check()
            except WorkerProcessError:
                self._stop_process()
                return

    def start(self):
        self._reader.start()
        self._reader_started = True
        self._watchdog.start()
        self._watchdog_started = True

    def check(self):
        with self._state_lock:
            if self._cleanup_failed:
                raise WorkerProcessError("CURRENT_WORKER_CLEANUP_UNCONFIRMED")
            if not self._stop_requested:
                try:
                    exited = self._process.poll() is not None
                except Exception:
                    self._fail("CURRENT_WORKER_PROCESS_CHECK_FAILED")
                else:
                    if exited:
                        self._fail("CURRENT_WORKER_EXITED")
                if time.monotonic() >= self._deadline:
                    self._fail("CURRENT_WORKER_TIMEOUT")
            if self._fault:
                raise WorkerProcessError(self._fault)

    def stop(self):
        with self._state_lock:
            self._stop_requested = True
        self._wake.set()
        self._stop_process()
        deadline = time.monotonic() + STOP_SECONDS
        for thread, started in (
            (self._reader, self._reader_started),
            (self._watchdog, self._watchdog_started),
        ):
            if started:
                try:
                    thread.join(timeout=max(0.0, deadline - time.monotonic()))
                    if thread.is_alive():
                        self._cleanup_failed = True
                except Exception:
                    self._cleanup_failed = True
        if not self._reader_started:
            for handle in (self._process.stdout, self._logfile):
                try:
                    handle.close()
                except Exception:
                    self._cleanup_failed = True
        if self._cleanup_failed or not self._reaped:
            raise WorkerProcessError("CURRENT_WORKER_CLEANUP_UNCONFIRMED") from None
        self.check()


@contextmanager
def owned_worker(command, environment, logfile, timeout) -> Iterator[OwnedWorker]:
    """A confirmed direct exit is required before its restore lease may be dropped."""
    _checked_launch(command, environment, timeout)
    path = _local_path(logfile, existing_file=False)
    try:
        handle = path.open("xb")
    except Exception:
        raise WorkerProcessError("CURRENT_WORKER_LOG_OPEN_FAILED") from None
    process = None
    try:
        process = subprocess.Popen(
            command,
            cwd=BACKEND_ROOT,
            env=environment.copy(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except Exception:
        pass
    if process is None:
        try:
            handle.close()
        except Exception:
            pass
        raise WorkerProcessError("CURRENT_WORKER_START_FAILED") from None
    worker = None
    try:
        worker = OwnedWorker(process, handle, timeout)
    except BaseException:
        pass
    if worker is None:
        cleaned = _reap_direct(process)
        for resource in (process.stdout, handle):
            try:
                resource.close()
            except BaseException:
                cleaned = False
        raise WorkerProcessError(
            "CURRENT_WORKER_START_FAILED" if cleaned else "CURRENT_WORKER_CLEANUP_UNCONFIRMED"
        ) from None
    failure = None
    try:
        worker.start()
        worker.check()
        yield worker
    except WorkerProcessError as error:
        failure = WorkerProcessError(error.code)
    except BaseException:
        failure = WorkerProcessError("CURRENT_WORKER_BODY_FAILED")
    try:
        worker.stop()
    except WorkerProcessError as error:
        failure = WorkerProcessError(error.code)
    if failure is not None:
        try:
            raise failure from None
        finally:
            failure.__context__ = None
