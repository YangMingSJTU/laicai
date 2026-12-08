"""Closed owned TEST API boundary; import never opens a socket or starts a child.

Only STOP-file shutdown of the normal lifespan can be called graceful. Emergency
termination is bounded cleanup, never a substitute for that evidence.
"""

import hashlib
import json
import math
import os
import re
import socket
import stat
import subprocess
import sys
import sysconfig
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from process_database_support import (
    BACKEND_ROOT,
    NAME_PATTERN,
    ProcessDatabaseLease,
    RedactedEnvironment,
)
from sqlalchemy.engine import make_url

CONTRACT = "current-api-monitor/v1"
HEAD = "0048_stock_share_evidence"
HOST, PORT = "127.0.0.1", 8044
MAX_API_SECONDS = 300.0
GRACEFUL_SECONDS = 20.0
REAP_SECONDS = 5.0
MAX_LOG_BYTES = 1024 * 1024
MAX_MANIFEST_BYTES = 256 * 1024
MAX_CONTROL_BYTES = 1024
MAX_CHECKPOINT_BYTES = 32 * 1024
MANIFEST_HASH = "LAICAI_CURRENT_API_MONITOR_MANIFEST_SHA256"
FLAGS = ("LAICAI_CURRENT_API_MONITOR_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
EXTERNAL_GATES = (
    "LAICAI_MARKET_COLLECTION_ENABLED",
    "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
    "LAICAI_FUND_PROFILES_ENABLED",
    "LAICAI_FUND_CASH_SOURCES_ENABLED",
    "LAICAI_STOCK_PROFILES_ENABLED",
    "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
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
IDENTITY_KEYS = {
    "database",
    "oid",
    "owner",
    "marker",
    "schema_revision",
    "table_count",
    "trigger_count",
    "trigger_hash",
}
MANIFEST_KEYS = {
    "contract",
    "identity",
    "api_id",
    "stop_nonce",
    "startup_catalog",
    "static_catalog",
    "created_at",
}
PRESERVE_ERRORS = frozenset(
    {
        "CURRENT_API_MONITOR_EXIT_UNCONFIRMED",
        "CURRENT_API_MONITOR_GRACEFUL_UNCONFIRMED",
    }
)
ERROR_CODES = PRESERVE_ERRORS | frozenset(
    {
        "CURRENT_API_MONITOR_OPT_IN_REQUIRED",
        "CURRENT_API_MONITOR_PATH_INVALID",
        "CURRENT_API_MONITOR_MANIFEST_INVALID",
        "CURRENT_API_MONITOR_ENVIRONMENT_INVALID",
        "CURRENT_API_MONITOR_INTERPRETER_INVALID",
        "CURRENT_API_MONITOR_TIMEOUT_INVALID",
        "CURRENT_API_MONITOR_PORT_NOT_FREE",
        "CURRENT_API_MONITOR_LOG_OPEN_FAILED",
        "CURRENT_API_MONITOR_START_FAILED",
        "CURRENT_API_MONITOR_LOG_LIMIT",
        "CURRENT_API_MONITOR_LOG_FAILED",
        "CURRENT_API_MONITOR_PROCESS_CHECK_FAILED",
        "CURRENT_API_MONITOR_EXITED",
        "CURRENT_API_MONITOR_TIMEOUT",
        "CURRENT_API_MONITOR_BODY_FAILED",
        "CURRENT_API_MONITOR_CONTROL_INVALID",
        "CURRENT_API_MONITOR_CHECKPOINT_INVALID",
        "CURRENT_API_MONITOR_PREFLIGHT_FAILED",
        "CURRENT_API_MONITOR_SERVER_FAILED",
        "CURRENT_API_MONITOR_RUNTIME_INVALID",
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
    sys.argv[:] = ['current_api_monitor_child', '--manifest', sys.argv[4]]
    runpy.run_module('current_api_monitor_child', run_name='__main__')
except SystemExit as error:
    if error.code is None or type(error.code) is int and error.code == 0:
        raise SystemExit(0) from None
    print('CURRENT_API_MONITOR_CHILD_FAILED', file=sys.stderr)
    raise SystemExit(1) from None
except BaseException:
    print('CURRENT_API_MONITOR_CHILD_FAILED', file=sys.stderr)
    raise SystemExit(1) from None
"""


class ApiProcessError(RuntimeError):
    def __init__(self, code):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "CURRENT_API_MONITOR_BODY_FAILED"
        )
        super().__init__(self.code)


def reject(code):
    error = ApiProcessError(code)
    try:
        raise error from None
    finally:
        error.__context__ = None


def require_opt_in():
    if any(os.environ.get(key) != "1" for key in FLAGS):
        reject("CURRENT_API_MONITOR_OPT_IN_REQUIRED")


def digest_bytes(raw):
    return hashlib.sha256(raw).hexdigest()


def json_bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    ).encode()


def strict_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid(_):
        raise ValueError

    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)


def is_hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def utc(value):
    if type(value) is not str:
        raise ValueError
    result = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset().total_seconds() != 0:
        raise ValueError
    return result.astimezone(UTC)


def local_path(value):
    path = Path(value)
    if (
        not path.is_absolute()
        or str(path).startswith(("\\\\", "//"))
        or path.is_reserved()
        or ".." in path.parts
        or any(":" in part for part in path.parts[1:])
        or any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))
        or not path.parent.is_dir()
    ):
        raise ValueError
    return path


def read_bounded(path, cap):
    path = local_path(path)
    with path.open("rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not 0 < info.st_size <= cap:
            raise ValueError
        raw = source.read(cap + 1)
        if len(raw) != info.st_size or len(raw) > cap:
            raise ValueError
    return raw


def write_new(path, value, *, cap):
    path = local_path(path)
    raw = json_bytes(value)
    if not 0 < len(raw) <= cap:
        raise ValueError
    with path.open("xb") as output:
        if output.write(raw) != len(raw):
            raise ValueError
        output.flush()
        os.fsync(output.fileno())
    return digest_bytes(raw)


def publish_stop(path, value):
    """Windows publishes complete bytes with a no-overwrite rename.

    The non-Windows fallback is still x-only/fail-closed, but its reader may
    observe a partial write; it does not claim Windows atomic publication.
    """
    path = local_path(path)
    pending = local_path(path.with_name("STOP.pending"))
    if path.name != "STOP" or path.exists() or pending.exists():
        raise ValueError
    digest = write_new(pending, value, cap=MAX_CONTROL_BYTES)
    if sys.platform == "win32":
        os.rename(pending, path)  # Windows fails if the destination exists.
    else:
        write_new(path, value, cap=MAX_CONTROL_BYTES)
        pending.unlink()
    return digest


def load_manifest(path, *, database=None, expected_hash=None):
    try:
        path = local_path(path)
        if path.name != "api-manifest.json":
            raise ValueError
        raw = read_bounded(path, MAX_MANIFEST_BYTES)
        value = strict_json(raw)
        if type(value) is not dict or set(value) != MANIFEST_KEYS or value["contract"] != CONTRACT:
            raise ValueError
        identity = value["identity"]
        if (
            type(identity) is not dict
            or set(identity) != IDENTITY_KEYS
            or type(identity["database"]) is not str
            or NAME_PATTERN.fullmatch(identity["database"]) is None
            or database is not None
            and identity["database"] != database
            or type(identity["oid"]) is not int
            or identity["oid"] <= 0
            or identity["owner"] != "laicai"
            or type(identity["marker"]) is not str
            or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", identity["marker"]) is None
            or identity["schema_revision"] != HEAD
            or type(identity["table_count"]) is not int
            or identity["table_count"] != 72
            or type(identity["trigger_count"]) is not int
            or identity["trigger_count"] != 112
            or not is_hash(identity["trigger_hash"])
            or type(value["api_id"]) is not str
            or str(UUID(value["api_id"])) != value["api_id"]
            or not is_hash(value["stop_nonce"])
            or utc(value["created_at"]) > datetime.now(UTC)
            or type(value["startup_catalog"]) is not dict
            or not value["startup_catalog"]
            or type(value["static_catalog"]) is not dict
            or not 0 < len(value["static_catalog"]) <= 256
            or "index.html" not in value["static_catalog"]
        ):
            raise ValueError
        for leaf, digest in value["static_catalog"].items():
            if (
                type(leaf) is not str
                or len(leaf) > 240
                or not is_hash(digest)
                or re.fullmatch(r"[A-Za-z0-9_./-]+", leaf) is None
                or leaf.startswith(("/", "."))
                or any(part in {"", ".", ".."} for part in leaf.split("/"))
            ):
                raise ValueError
        digest = digest_bytes(raw)
        if expected_hash is not None and (not is_hash(expected_hash) or expected_hash != digest):
            raise ValueError
        return value, digest
    except Exception:
        reject("CURRENT_API_MONITOR_MANIFEST_INVALID")


def _target(url, name):
    return (
        NAME_PATTERN.fullmatch(name) is not None
        and url.drivername == "postgresql+psycopg"
        and (url.host, url.port, url.username, url.database) == (HOST, 15432, "laicai", name)
        and not url.query
        and bool(url.password)
    )


def checked_child_environment(lease, manifest_path):
    require_opt_in()
    try:
        if (
            type(lease) is not ProcessDatabaseLease
            or type(lease.environment) is not RedactedEnvironment
        ):
            raise ValueError
        _, digest = load_manifest(manifest_path, database=lease.name)
        if (
            lease.settings.static_dir is not None
            or any(getattr(lease.settings, key) is not False for key in SETTING_GATES)
            or not _target(make_url(lease.settings.require_database_url()), lease.name)
            or type(lease.settings.db_connect_timeout) is not int
            or not 1 <= lease.settings.db_connect_timeout <= 10
        ):
            raise ValueError
        for key, value in lease.environment.items():
            if type(key) is not str or type(value) is not str:
                raise ValueError
            upper = key.upper()
            if (
                upper.startswith("PG")
                or upper.endswith("_PROXY")
                or upper
                in {
                    "PYTHONPATH",
                    "PYTHONHOME",
                    "PYTHONSTARTUP",
                    "PYTHONUSERBASE",
                    "LAICAI_STATIC_DIR",
                }
                or upper
                in (
                    *EXTERNAL_GATES,
                    "LAICAI_INCIDENT_MONITOR_ENABLED",
                    "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
                )
                and value != "0"
            ):
                raise ValueError
        if any(
            lease.environment.get(key) != "0"
            for key in (*EXTERNAL_GATES, "LAICAI_INCIDENT_MONITOR_ENABLED")
        ):
            raise ValueError
        if any(
            make_url(lease.environment[key]) != make_url(lease.settings.require_database_url())
            for key in ("LAICAI_DATABASE_URL", "LAICAI_TEST_DATABASE_URL")
        ):
            raise ValueError
        result = RedactedEnvironment(
            (key.upper(), value)
            for key, value in lease.environment.items()
            if key.upper() in OS_KEYS
        )
        result.update(dict.fromkeys(EXTERNAL_GATES, "0"))
        result.update(dict.fromkeys(FLAGS, "1"))
        result.update(
            LAICAI_DATABASE_URL=lease.settings.require_database_url(),
            LAICAI_TEST_DATABASE_URL=lease.settings.require_database_url(),
            LAICAI_INCIDENT_MONITOR_ENABLED="1",
            LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED="0",
            LAICAI_DB_CONNECT_TIMEOUT=str(lease.settings.db_connect_timeout),
            PYTHONUNBUFFERED="1",
            PYTHONIOENCODING="utf-8",
        )
        result[MANIFEST_HASH] = digest
        return result
    except ApiProcessError:
        raise
    except Exception:
        reject("CURRENT_API_MONITOR_ENVIRONMENT_INVALID")


def direct_python_command(manifest_path):
    try:
        path = local_path(manifest_path)
        if path.name != "api-manifest.json":
            raise ValueError
        read_bounded(path, MAX_MANIFEST_BYTES)
        prefix, base = (
            Path(sys.prefix).resolve(strict=True),
            Path(sys._base_executable).resolve(strict=True),
        )
        packages = Path(sysconfig.get_path("purelib")).resolve(strict=True)
        if (
            prefix != (BACKEND_ROOT / ".venv").resolve(strict=True)
            or prefix == Path(sys.base_prefix).resolve(strict=True)
            or base == Path(sys.executable).resolve(strict=True)
            or not base.is_file()
            or packages
            != prefix
            / ("Lib/site-packages" if sys.platform == "win32" else "lib/python3.12/site-packages")
            or not all(p.is_dir() for p in (packages, BACKEND_ROOT / "src", BACKEND_ROOT / "tests"))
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
        reject("CURRENT_API_MONITOR_INTERPRETER_INVALID")


def require_port_free():
    require_opt_in()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if sys.platform == "win32":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((HOST, PORT))
    except Exception:
        reject("CURRENT_API_MONITOR_PORT_NOT_FREE")


def control_value(manifest, manifest_hash, pid):
    if type(pid) is not int or not 0 < pid < 2**32:
        reject("CURRENT_API_MONITOR_CONTROL_INVALID")
    return {
        "contract": "current-api-monitor-stop/v1",
        "api_id": manifest["api_id"],
        "pid": pid,
        "manifest_sha256": manifest_hash,
        "stop_nonce": manifest["stop_nonce"],
    }


def validate_checkpoint(path, manifest, manifest_hash, pid, stop_hash):
    try:
        value = strict_json(read_bounded(path, MAX_CHECKPOINT_BYTES))
        if type(value) is not dict or set(value) != {
            "contract",
            "api_id",
            "pid",
            "manifest_sha256",
            "stop_nonce",
            "stop_sha256",
            "stop_requested_at",
            "serve_returned_at",
            "recorded_at",
            "server_started",
            "force_exit",
            "lifespan",
            "monitor",
        }:
            raise ValueError
        expected = control_value(manifest, manifest_hash, pid)
        if any(
            type(value[key]) is not type(expected[key]) or value[key] != expected[key]
            for key in expected
            if key != "contract"
        ):
            raise ValueError
        if (
            value["contract"] != "current-api-monitor-shutdown/v1"
            or value["stop_sha256"] != stop_hash
            or value["server_started"] is not True
            or value["force_exit"] is not False
            or type(value["lifespan"]) is not dict
            or set(value["lifespan"]) != {"startup_failed", "shutdown_failed", "error_occurred"}
            or any(flag is not False for flag in value["lifespan"].values())
            or not utc(manifest["created_at"])
            <= utc(value["stop_requested_at"])
            <= utc(value["serve_returned_at"])
            <= utc(value["recorded_at"])
            <= datetime.now(UTC)
        ):
            raise ValueError
        from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus

        monitor = IncidentMonitorStatus.model_validate(value["monitor"])
        if (
            monitor.scope != "fixture"
            or monitor.enabled is not True
            or monitor.state != "stopped"
            or monitor.attempt is not None
            and monitor.attempt.outcome in {"queued", "running"}
            or not utc(manifest["created_at"]) <= monitor.process_started_at <= monitor.checked_at
            or not utc(value["serve_returned_at"])
            <= monitor.checked_at
            <= utc(value["recorded_at"])
        ):
            raise ValueError
        return value
    except Exception:
        reject("CURRENT_API_MONITOR_CHECKPOINT_INVALID")


def _emergency_reap(process):
    deadline = time.monotonic() + REAP_SECONDS
    try:
        if process.poll() is None:
            process.terminate()
        return type(process.wait(timeout=max(0.0, deadline - time.monotonic()))) is int
    except BaseException:
        try:
            if process.poll() is None:
                process.kill()
            return type(process.wait(timeout=max(0.0, deadline - time.monotonic()))) is int
        except BaseException:
            return False


class ApiChild:
    """Retained direct child, bounded log reader and independent stop reserve."""

    def __init__(self, process, handle, manifest_path, manifest, manifest_hash, timeout):
        self._process, self._handle = process, handle
        self._path, self._manifest, self._hash = manifest_path, manifest, manifest_hash
        self._deadline = time.monotonic() + timeout
        self._wake, self._lock = threading.Event(), threading.RLock()
        self._fault = self._stop_failure = self._checkpoint = None
        self._stop_attempted = self._reader_started = self._watcher_started = False
        self._reader = threading.Thread(target=self._read_log, daemon=True)
        self._watcher = threading.Thread(target=self._watch, daemon=True)

    def __repr__(self):
        return "<owned natural-monitor API>"

    @property
    def pid(self):
        value = self._process.pid
        if type(value) is not int or not 0 < value < 2**32:
            reject("CURRENT_API_MONITOR_EXIT_UNCONFIRMED")
        return value

    @property
    def shutdown_checkpoint(self):
        return strict_json(json_bytes(self._checkpoint)) if self._checkpoint is not None else None

    def _fail(self, code):
        with self._lock:
            if self._fault is None:
                self._fault = code

    def _read_log(self):
        written = 0
        try:
            while True:
                block = self._process.stdout.read1(64 * 1024)
                if type(block) is not bytes or len(block) > 64 * 1024:
                    raise ValueError
                if not block:
                    break
                selected = block[: MAX_LOG_BYTES - written]
                if selected and self._handle.write(selected) != len(selected):
                    raise ValueError
                written += len(selected)
                self._handle.flush()
                if len(block) > len(selected):
                    self._fail("CURRENT_API_MONITOR_LOG_LIMIT")
                    break
        except BaseException:
            self._fail("CURRENT_API_MONITOR_LOG_FAILED")
        finally:
            for handle in (self._process.stdout, self._handle):
                try:
                    handle.close()
                except BaseException:
                    self._fail("CURRENT_API_MONITOR_LOG_FAILED")

    def _watch(self):
        while not self._wake.wait(0.025):
            try:
                self.check()
            except BaseException as error:
                self._fail(
                    error.code
                    if type(error) is ApiProcessError
                    else "CURRENT_API_MONITOR_PROCESS_CHECK_FAILED"
                )
                # Never write STOP or claim graceful from the emergency path.
                _emergency_reap(self._process)
                return

    def start(self):
        self._reader.start()
        self._reader_started = True
        self._watcher.start()
        self._watcher_started = True

    def check(self):
        with self._lock:
            if self._stop_failure:
                reject(self._stop_failure)
            if self._fault:
                reject(self._fault)
            if not self._stop_attempted:
                try:
                    if self._process.poll() is not None:
                        reject("CURRENT_API_MONITOR_EXITED")
                except ApiProcessError:
                    raise
                except BaseException:
                    reject("CURRENT_API_MONITOR_PROCESS_CHECK_FAILED")
                if time.monotonic() >= self._deadline:
                    reject("CURRENT_API_MONITOR_TIMEOUT")

    def stop(self):
        if self._stop_attempted:
            if self._stop_failure:
                reject(self._stop_failure)
            return
        self._stop_attempted = True
        self._wake.set()
        deadline = time.monotonic() + GRACEFUL_SECONDS
        graceful = False
        try:
            # An already exited or watchdog-stopped child cannot certify STOP.
            if self._fault or self._process.poll() is not None:
                raise ValueError
            stop_hash = publish_stop(
                self._path.with_name("STOP"),
                control_value(self._manifest, self._hash, self.pid),
            )
            code = self._process.wait(timeout=max(0.0, deadline - time.monotonic()))
            if type(code) is not int or code != 0:
                raise ValueError
            self._checkpoint = validate_checkpoint(
                self._path.with_name("shutdown-checkpoint.json"),
                self._manifest,
                self._hash,
                self.pid,
                stop_hash,
            )
            require_port_free()
            graceful = True
        except BaseException:
            self._stop_failure = (
                "CURRENT_API_MONITOR_GRACEFUL_UNCONFIRMED"
                if _emergency_reap(self._process)
                else "CURRENT_API_MONITOR_EXIT_UNCONFIRMED"
            )
        for thread, started in (
            (self._reader, self._reader_started),
            (self._watcher, self._watcher_started),
        ):
            if started:
                try:
                    thread.join(timeout=max(0.0, deadline - time.monotonic()))
                    if thread.is_alive():
                        self._stop_failure = "CURRENT_API_MONITOR_EXIT_UNCONFIRMED"
                except BaseException:
                    self._stop_failure = "CURRENT_API_MONITOR_EXIT_UNCONFIRMED"
        if not self._reader_started:
            for handle in (self._process.stdout, self._handle):
                try:
                    handle.close()
                except BaseException:
                    self._stop_failure = "CURRENT_API_MONITOR_EXIT_UNCONFIRMED"
        if not graceful or self._stop_failure:
            reject(self._stop_failure or "CURRENT_API_MONITOR_GRACEFUL_UNCONFIRMED")
        self.check()


@contextmanager
def owned_api(lease, manifest_path, *, timeout=MAX_API_SECONDS):
    """Parent must additionally confirm owned DB sessions gone before dropping it."""
    require_opt_in()
    if (
        type(timeout) not in (int, float)
        or not math.isfinite(timeout)
        or not 0 < timeout <= MAX_API_SECONDS
    ):
        reject("CURRENT_API_MONITOR_TIMEOUT_INVALID")
    try:
        path = local_path(manifest_path)
        if any(
            path.with_name(name).exists()
            for name in ("STOP", "STOP.pending", "shutdown-checkpoint.json", "api.log")
        ):
            raise ValueError
    except Exception:
        reject("CURRENT_API_MONITOR_PATH_INVALID")
    environment = checked_child_environment(lease, path)
    manifest, digest = load_manifest(path, database=lease.name)
    command = direct_python_command(path)
    require_port_free()
    try:
        handle = path.with_name("api.log").open("xb")
    except Exception:
        reject("CURRENT_API_MONITOR_LOG_OPEN_FAILED")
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
    except BaseException:
        try:
            handle.close()
        except BaseException:
            pass
        reject("CURRENT_API_MONITOR_START_FAILED")
    child = None
    try:
        child = ApiChild(process, handle, path, manifest, digest, timeout)
        child.start()
        child.check()
        _ = child.pid
    except BaseException:
        if child is not None:
            try:
                child.stop()
            except ApiProcessError as error:
                reject(error.code)
        cleaned = _emergency_reap(process)
        if child is None:
            for resource in (process.stdout, handle):
                try:
                    resource.close()
                except BaseException:
                    cleaned = False
        reject(
            "CURRENT_API_MONITOR_START_FAILED"
            if cleaned
            else "CURRENT_API_MONITOR_EXIT_UNCONFIRMED"
        )
    failure = None
    try:
        yield child
    except ApiProcessError as error:
        failure = error.code
    except BaseException:
        failure = "CURRENT_API_MONITOR_BODY_FAILED"
    try:
        child.stop()
    except BaseException as error:
        failure = (
            error.code if type(error) is ApiProcessError else "CURRENT_API_MONITOR_EXIT_UNCONFIRMED"
        )
    if failure:
        reject(failure)
