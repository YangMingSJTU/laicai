"""Closed, test-only direct Worker process boundary; importing never starts anything."""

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
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from process_database_support import (
    BACKEND_ROOT,
    NAME_PATTERN,
    ProcessDatabaseLease,
    RedactedEnvironment,
)
from sqlalchemy.engine import make_url

GATES = (
    "LAICAI_MARKET_COLLECTION_ENABLED",
    "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
    "LAICAI_FUND_PROFILES_ENABLED",
    "LAICAI_FUND_CASH_SOURCES_ENABLED",
    "LAICAI_STOCK_PROFILES_ENABLED",
    "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
    "LAICAI_INCIDENT_MONITOR_ENABLED",
)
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
    "LAICAI_CURRENT_WORKER_CONFIRMATION_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
}
DIVIDEND_OPT_INS = {
    "LAICAI_CURRENT_WORKER_DIVIDEND_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
}
VALUATION_OPT_INS = {
    "LAICAI_CURRENT_WORKER_VALUATION_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
}
SPLIT_OPT_INS = {
    "LAICAI_CURRENT_WORKER_SPLIT_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
}
MANIFEST_HASH = "LAICAI_CURRENT_WORKER_MANIFEST_SHA256"
MAX_MANIFEST_BYTES = 256 * 1024
MAX_LOG_BYTES = 1024 * 1024
READ_BYTES = 64 * 1024
STOP_SECONDS = 5.0
MAX_SECONDS = 120.0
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

# Arguments contain only pinned import paths and a public fixture descriptor path.
# -I -S excludes environment/user imports; no subprocess or SDK is launched here.
BOOTSTRAP = """import contextlib, os, runpy, sys
try:
    if len(sys.argv) != 5:
        raise ValueError
    with open(os.devnull, 'w', encoding='utf-8') as quiet:
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            sys.path[:0] = [sys.argv[2], sys.argv[3], sys.argv[1]]
            from laicai.platform.safe_logging import configure_safe_logging
    configure_safe_logging()
    sys.argv[:] = ['current_worker_confirmation_acceptance', '--worker-fixture', sys.argv[4]]
    runpy.run_module('current_worker_confirmation_acceptance', run_name='__main__')
except SystemExit as error:
    if error.code is None or type(error.code) is int and error.code == 0:
        raise SystemExit(0) from None
    print('CURRENT_WORKER_CHILD_FAILED', file=sys.stderr)
    raise SystemExit(1) from None
except BaseException:
    print('CURRENT_WORKER_CHILD_FAILED', file=sys.stderr)
    raise SystemExit(1) from None
"""
# A second closed literal entry, not an argv-selected module or script path.
DIVIDEND_BOOTSTRAP = BOOTSTRAP.replace(
    "current_worker_confirmation_acceptance", "current_worker_dividend_acceptance"
)
VALUATION_BOOTSTRAP = BOOTSTRAP.replace(
    "current_worker_confirmation_acceptance", "current_worker_valuation_acceptance"
)
SPLIT_BOOTSTRAP = """import contextlib, os, runpy, sys
try:
    if len(sys.argv) != 5:
        raise ValueError
    with open(os.devnull, 'w', encoding='utf-8') as quiet:
        with contextlib.redirect_stdout(quiet), contextlib.redirect_stderr(quiet):
            sys.path[:0] = [sys.argv[2], sys.argv[3], sys.argv[1]]
            from laicai.platform.safe_logging import configure_safe_logging
    configure_safe_logging()
    sys.argv[:] = ['current_worker_split_acceptance', '--worker-fixture', sys.argv[4]]
    runpy.run_module('current_worker_split_acceptance', run_name='__main__')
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
    """Only closed codes, never subprocess arguments, output or environment values."""

    def __init__(self, code: str):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "CURRENT_WORKER_BODY_FAILED"
        )
        super().__init__(self.code)


def _unsafe_key(key: str) -> bool:
    upper = key.upper()
    return (
        upper.startswith("PG")
        or upper == "LAICAI_STATIC_DIR"
        or upper in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE"}
        or upper.endswith("_PROXY")
    )


@contextmanager
def external_sources_disabled() -> Iterator[None]:
    """Temporarily close all six sources and remove connection/import overrides."""
    saved = RedactedEnvironment(
        (key, value)
        for key, value in os.environ.items()
        if _unsafe_key(key) or key.upper() in GATES
    )
    try:
        for key in tuple(os.environ):
            if _unsafe_key(key) or key.upper() in GATES:
                del os.environ[key]
        os.environ.update(dict.fromkeys(GATES, "0"))
        yield
    finally:
        for key in tuple(os.environ):
            if _unsafe_key(key) or key.upper() in GATES:
                del os.environ[key]
        os.environ.update(saved)


def _local_path(value, *, existing_file: bool) -> Path:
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


def _target(url, name: str) -> bool:
    return (
        type(name) is str
        and NAME_PATTERN.fullmatch(name) is not None
        and url.drivername == "postgresql+psycopg"
        and url.host == "127.0.0.1"
        and url.port == 15432
        and url.username == "laicai"
        and url.database == name
        and not url.query
    )


def checked_child_environment(lease: ProcessDatabaseLease, manifest_path) -> RedactedEnvironment:
    """Validate the lease in memory; actual OID/schema checks belong to the driver."""
    _local_path(manifest_path, existing_file=True)
    try:
        valid = (
            type(lease) is ProcessDatabaseLease
            and type(lease.environment) is RedactedEnvironment
            and lease.settings.static_dir is None
            and all(getattr(lease.settings, gate) is False for gate in SETTING_GATES)
            and not any(_unsafe_key(key) for key in lease.environment)
            and all(lease.environment.get(gate) == "0" for gate in GATES)
            and _target(make_url(lease.settings.require_database_url()), lease.name)
            and make_url(lease.environment["LAICAI_DATABASE_URL"])
            == make_url(lease.settings.require_database_url())
            and make_url(lease.environment["LAICAI_TEST_DATABASE_URL"])
            == make_url(lease.settings.require_database_url())
        )
        if valid:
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


def direct_python_command(manifest_path, *, acceptance="confirmation") -> list[str]:
    if type(acceptance) is not str or acceptance not in {
        "confirmation",
        "dividend",
        "valuation",
        "split",
    }:
        raise WorkerProcessError("CURRENT_WORKER_LAUNCH_INVALID") from None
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
            {
                "confirmation": BOOTSTRAP,
                "dividend": DIVIDEND_BOOTSTRAP,
                "valuation": VALUATION_BOOTSTRAP,
                "split": SPLIT_BOOTSTRAP,
            }[acceptance],
            str(packages),
            str(BACKEND_ROOT / "src"),
            str(BACKEND_ROOT / "tests"),
            str(path),
        ]
    except Exception:
        pass
    raise WorkerProcessError("CURRENT_WORKER_INTERPRETER_INVALID") from None


def _manifest_valid(manifest_path, expected_hash, *, acceptance) -> bool:
    """Check only the closed descriptor envelope; never import its entry."""

    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid_constant(_value):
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
            raw.decode("utf-8"),
            object_pairs_hook=object_pairs,
            parse_constant=invalid_constant,
        )
        extra_fields = (
            {"valuation_environment", "comparison_environment"}
            if acceptance in {"valuation", "split"}
            else set()
        )
        return (
            type(value) is dict
            and set(value)
            == {"contract", "identity", "fixture", "financial_environment", "created_at"}
            | extra_fields
            and value["contract"] == f"current-worker-{acceptance}/v1"
            and type(value["fixture"]) is dict
            and value["fixture"].get("contract") == f"current-worker-{acceptance}-fixture/v1"
            and value["fixture"].get("schema_revision") == "0048_stock_share_evidence"
            and (
                acceptance != "valuation"
                or value["fixture"].get("variant") in {"missing", "priced"}
            )
            and (acceptance != "split" or value["fixture"].get("variant") == "priced")
        )
    except Exception:
        return False


def _dividend_manifest_valid(manifest_path, expected_hash) -> bool:
    return _manifest_valid(manifest_path, expected_hash, acceptance="dividend")


def _valuation_manifest_valid(manifest_path, expected_hash) -> bool:
    return _manifest_valid(manifest_path, expected_hash, acceptance="valuation")


def _split_manifest_valid(manifest_path, expected_hash) -> bool:
    return _manifest_valid(manifest_path, expected_hash, acceptance="split")


def _checked_launch(command, environment, timeout) -> None:
    try:
        if type(command) is not list or len(command) != 11:
            raise ValueError
        if command[6] == BOOTSTRAP:
            acceptance, opt_ins = "confirmation", OPT_INS
        elif command[6] == DIVIDEND_BOOTSTRAP:
            acceptance, opt_ins = "dividend", DIVIDEND_OPT_INS
        elif command[6] == VALUATION_BOOTSTRAP:
            acceptance, opt_ins = "valuation", VALUATION_OPT_INS
        elif command[6] == SPLIT_BOOTSTRAP:
            acceptance, opt_ins = "split", SPLIT_OPT_INS
        else:
            raise ValueError
        allowed = (
            OS_KEYS
            | set(GATES)
            | opt_ins
            | {
                "LAICAI_DATABASE_URL",
                "LAICAI_TEST_DATABASE_URL",
                "LAICAI_DB_CONNECT_TIMEOUT",
                "PYTHONUNBUFFERED",
                "PYTHONIOENCODING",
                MANIFEST_HASH,
            }
        )
        valid = (
            type(command) is list
            and len(command) == 11
            and command == direct_python_command(command[-1], acceptance=acceptance)
            and type(environment) is RedactedEnvironment
            and set(environment) <= allowed
            and all(type(value) is str for value in environment.values())
            and all(environment.get(gate) == "0" for gate in GATES)
            and all(environment.get(key) == "1" for key in opt_ins)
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
            and (
                acceptance == "confirmation"
                or {
                    "dividend": _dividend_manifest_valid,
                    "valuation": _valuation_manifest_valid,
                    "split": _split_manifest_valid,
                }[acceptance](command[-1], environment[MANIFEST_HASH])
            )
        )
        if valid:
            return
    except Exception:
        pass
    raise WorkerProcessError("CURRENT_WORKER_LAUNCH_INVALID") from None


def _reap_direct(process) -> bool:
    """Do not need thread resources to recover a just-spawned direct child."""
    try:
        if process.poll() is None:
            process.terminate()
        return type(process.wait(timeout=STOP_SECONDS)) is int
    except BaseException:
        return False


class OwnedWorker:
    """A single retained Popen handle, with bounded output and bounded cleanup."""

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
    """Only this direct child is stopped; an unconfirmed exit must retain its DB."""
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
        # No reader has started, so no thread can hold the pipe's read lock.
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
            # contextlib throws the caller's exception into this generator; do
            # not retain that possibly private value on our closed exception.
            failure.__context__ = None
