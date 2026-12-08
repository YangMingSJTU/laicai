"""One closed, test-only read-only API child; importing performs no resource IO.

This is not a Worker launcher. Its lifetime is independently capped at 15 minutes;
the reused retained-handle reader, watchdog and stop/join budgets stay unchanged.
"""

import hashlib
import json
import math
import os
import re
import socket
import subprocess
import sys
import sysconfig
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from current_worker_process_support import (
    GATES,
    OS_KEYS,
    SETTING_GATES,
    OwnedWorker,
    WorkerProcessError,
    _reap_direct,
)
from process_database_support import (
    BACKEND_ROOT,
    NAME_PATTERN,
    ProcessDatabaseLease,
    RedactedEnvironment,
)
from sqlalchemy.engine import make_url

PORT = 8043
HOST = "127.0.0.1"
MAX_API_SECONDS = 900
MAX_MANIFEST_BYTES = 256 * 1024
UI_MANIFEST_SHA = "LAICAI_CURRENT_WORKER_UI_MANIFEST_SHA256"
QUERY_GATE = "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED"
FLAGS = (
    "LAICAI_CURRENT_WORKER_UI_ACCEPTANCE",
    "LAICAI_CURRENT_WORKER_VALUATION_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
PRESERVE_ERRORS = frozenset({"CURRENT_UI_API_EXIT_UNCONFIRMED"})
ERROR_CODES = PRESERVE_ERRORS | frozenset(
    {
        "CURRENT_UI_API_OPT_IN_REQUIRED",
        "CURRENT_UI_API_PATH_INVALID",
        "CURRENT_UI_API_MANIFEST_INVALID",
        "CURRENT_UI_API_ENVIRONMENT_INVALID",
        "CURRENT_UI_API_INTERPRETER_INVALID",
        "CURRENT_UI_API_PORT_NOT_FREE",
        "CURRENT_UI_API_TIMEOUT_INVALID",
        "CURRENT_UI_API_LOG_OPEN_FAILED",
        "CURRENT_UI_API_START_FAILED",
        "CURRENT_UI_API_LOG_LIMIT",
        "CURRENT_UI_API_LOG_FAILED",
        "CURRENT_UI_API_PROCESS_CHECK_FAILED",
        "CURRENT_UI_API_EXITED",
        "CURRENT_UI_API_TIMEOUT",
        "CURRENT_UI_API_BODY_FAILED",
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
    sys.argv[:] = ['current_worker_ui_preview', '--ui-manifest', sys.argv[4]]
    runpy.run_module('current_worker_ui_preview', run_name='__main__')
except SystemExit as error:
    if error.code is None or type(error.code) is int and error.code == 0:
        raise SystemExit(0) from None
    print('CURRENT_UI_API_CHILD_FAILED', file=sys.stderr)
    raise SystemExit(1) from None
except BaseException:
    print('CURRENT_UI_API_CHILD_FAILED', file=sys.stderr)
    raise SystemExit(1) from None
"""


class ApiProcessError(RuntimeError):
    """Closed diagnostics only: no argv, original errors, log text or URL values."""

    def __init__(self, code):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "CURRENT_UI_API_BODY_FAILED"
        )
        super().__init__(self.code)


def _reject(code):
    failure = ApiProcessError(code)
    try:
        raise failure from None
    finally:
        failure.__context__ = None


def _require_opt_in():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        _reject("CURRENT_UI_API_OPT_IN_REQUIRED")


def _local_path(value, *, manifest):
    try:
        path = Path(value)
        if (
            not path.is_absolute()
            or str(path).startswith(("\\\\", "//"))
            or ".." in path.parts
            or path.is_reserved()
            or any(":" in part for part in path.parts[1:])
            or any(part.is_symlink() or part.is_junction() for part in (path, *path.parents))
            or not path.parent.is_dir()
        ):
            raise ValueError
        if manifest:
            if path.name != "ui-manifest.json" or not path.is_file():
                raise ValueError
            if not 0 < path.stat().st_size <= MAX_MANIFEST_BYTES:
                raise ValueError
        elif path.name != "ui-api.log" or path.exists():
            raise ValueError
        return path
    except Exception:
        _reject("CURRENT_UI_API_PATH_INVALID")


def _json_document(raw):
    def object_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid(_):
        raise ValueError

    return json.loads(raw.decode("utf-8"), object_pairs_hook=object_pairs, parse_constant=invalid)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _uuid(value):
    try:
        return type(value) is str and str(UUID(value)) == value
    except ValueError:
        return False


def _utc(value):
    if type(value) is not str:
        raise ValueError
    stamp = datetime.fromisoformat(value)
    if stamp.utcoffset() != UTC.utcoffset(stamp):
        raise ValueError
    return stamp


def _manifest(path, name):
    """Pure envelope/lease binding; the child rechecks full sealed facts/runtime."""
    try:
        with path.open("rb") as source:
            raw = source.read(MAX_MANIFEST_BYTES + 1)
        if not raw or len(raw) > MAX_MANIFEST_BYTES:
            raise ValueError
        value = _json_document(raw)
        if type(value) is not dict or set(value) != {
            "contract",
            "schema_revision",
            "created_at",
            "api_origin",
            "identity",
            "fixture",
            "worker_started_after",
            "final_snapshot_hash",
            "assets",
            "expected",
            "financial_environment",
            "valuation_environment",
            "comparison_environment",
        }:
            raise ValueError
        identity, fixture, expected = value["identity"], value["fixture"], value["expected"]
        if (
            value["contract"] != "current-worker-ui/v1"
            or value["schema_revision"] != "0048_stock_share_evidence"
            or value["api_origin"] != f"http://{HOST}:{PORT}"
            or not _utc(value["worker_started_after"])
            <= _utc(value["created_at"])
            <= datetime.now(UTC)
            or not _hash(value["final_snapshot_hash"])
            or type(identity) is not dict
            or set(identity)
            != {
                "database",
                "oid",
                "owner",
                "marker",
                "schema_revision",
                "table_count",
                "trigger_count",
                "trigger_hash",
            }
            or identity["database"] != name
            or NAME_PATTERN.fullmatch(name) is None
            or identity["owner"] != "laicai"
            or type(identity["oid"]) is not int
            or identity["oid"] <= 0
            or type(identity["marker"]) is not str
            or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", identity["marker"]) is None
            or identity["schema_revision"] != "0048_stock_share_evidence"
            or type(identity["table_count"]) is not int
            or identity["table_count"] != 72
            or type(identity["trigger_count"]) is not int
            or identity["trigger_count"] <= 0
            or not _hash(identity["trigger_hash"])
            or type(fixture) is not dict
            or set(fixture)
            != {
                "contract",
                "schema_revision",
                "database",
                "dividend",
                "variant",
                "valuation",
                "context_hash",
            }
            or fixture["contract"] != "current-worker-valuation-fixture/v1"
            or fixture["schema_revision"] != "0048_stock_share_evidence"
            or fixture["database"] != name
            or fixture["variant"] != "priced"
            or type(fixture["dividend"]) is not dict
            or not _hash(fixture["context_hash"])
            or type(fixture["valuation"]) is not dict
            or set(fixture["valuation"]) != {"supplied", "registry", "price_publication"}
            or type(fixture["valuation"]["supplied"]) is not dict
            or type(fixture["valuation"]["registry"]) is not list
            or type(fixture["valuation"]["price_publication"]) is not dict
            or set(fixture["valuation"]["price_publication"])
            != {"snapshot_id", "bar_id", "observation_id"}
            or not all(_hash(item) for item in fixture["valuation"]["price_publication"].values())
            or type(expected) is not dict
            or set(expected)
            != {
                "strategy_account_id",
                "benchmark_account_id",
                "pair_id",
                "current",
                "export_hashes",
            }
            or any(
                not _uuid(expected[key]) for key in ("strategy_account_id", "benchmark_account_id")
            )
            or expected["strategy_account_id"] == expected["benchmark_account_id"]
            or not _hash(expected["pair_id"])
            or any(
                expected[key] != fixture["dividend"][key]
                for key in ("strategy_account_id", "benchmark_account_id", "pair_id")
            )
            or any(
                type(value[key]) is not dict or not value[key]
                for key in (
                    "financial_environment",
                    "valuation_environment",
                    "comparison_environment",
                )
            )
            or type(value["assets"]) is not dict
            or not 0 < len(value["assets"]) <= 256
        ):
            raise ValueError
        for leaf, digest in value["assets"].items():
            if (
                type(leaf) is not str
                or len(leaf) > 240
                or not _hash(digest)
                or re.fullmatch(r"[A-Za-z0-9_./-]+", leaf) is None
                or leaf.startswith(("/", "."))
                or any(part in {"", ".", ".."} for part in leaf.split("/"))
            ):
                raise ValueError
        current, exports = expected["current"], expected["export_hashes"]
        if (
            type(current) is not dict
            or set(current) != {"valuation_report_ids", "comparison_report_id", "watermarks"}
            or not _hash(current["comparison_report_id"])
            or type(current["valuation_report_ids"]) is not dict
            or set(current["valuation_report_ids"]) != {"strategy", "benchmark"}
            or not all(_hash(item) for item in current["valuation_report_ids"].values())
            or type(current["watermarks"]) is not dict
            or set(current["watermarks"]) != {"strategy", "benchmark"}
            or not all(type(item) is int and item > 0 for item in current["watermarks"].values())
            or type(exports) is not dict
            or set(exports) != {"strategy", "comparison"}
            or any(
                type(item) is not dict
                or set(item) != {"json", "csv"}
                or not all(_hash(digest) for digest in item.values())
                for item in exports.values()
            )
        ):
            raise ValueError
        return value, hashlib.sha256(raw).hexdigest()
    except Exception:
        _reject("CURRENT_UI_API_MANIFEST_INVALID")


def _target(url, name):
    return (
        type(name) is str
        and NAME_PATTERN.fullmatch(name) is not None
        and url.drivername == "postgresql+psycopg"
        and (url.host, url.port, url.username, url.database) == (HOST, 15432, "laicai", name)
        and not url.query
        and bool(url.password)
    )


def _unsafe_key(key):
    key = key.upper()
    return (
        key.startswith("PG")
        or key.endswith("_PROXY")
        or key == "LAICAI_STATIC_DIR"
        or key in {"PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP", "PYTHONUSERBASE"}
    )


def _environment(lease, digest):
    try:
        if (
            type(lease) is not ProcessDatabaseLease
            or type(lease.environment) is not RedactedEnvironment
            or lease.settings.static_dir is not None
            or any(getattr(lease.settings, key) is not False for key in SETTING_GATES)
            or any(
                type(key) is not str or type(value) is not str
                for key, value in lease.environment.items()
            )
            or any(_unsafe_key(key) for key in lease.environment)
            or any(lease.environment.get(key) != "0" for key in GATES)
            or not _target(make_url(lease.settings.require_database_url()), lease.name)
            or any(
                make_url(lease.environment[key]) != make_url(lease.settings.require_database_url())
                for key in ("LAICAI_DATABASE_URL", "LAICAI_TEST_DATABASE_URL")
            )
            or not re.fullmatch(r"[1-9]|10", str(lease.settings.db_connect_timeout))
            or type(digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        ):
            raise ValueError
        result = RedactedEnvironment(
            (key.upper(), value)
            for key, value in lease.environment.items()
            if key.upper() in OS_KEYS
        )
        result.update(dict.fromkeys(GATES, "0"))
        result[QUERY_GATE] = "0"
        result.update(dict.fromkeys(FLAGS, "1"))
        for key in ("LAICAI_DATABASE_URL", "LAICAI_TEST_DATABASE_URL"):
            result[key] = lease.settings.require_database_url()
        result.update(PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        result["LAICAI_DB_CONNECT_TIMEOUT"] = str(lease.settings.db_connect_timeout)
        result[UI_MANIFEST_SHA] = digest
        return result
    except Exception:
        _reject("CURRENT_UI_API_ENVIRONMENT_INVALID")


def direct_python_command(manifest_path):
    """Only the fixed API module and controlled current-venv import directories."""
    path = _local_path(manifest_path, manifest=True)
    try:
        prefix = Path(sys.prefix).resolve(strict=True)
        base = Path(sys._base_executable).resolve(strict=True)
        packages = Path(sysconfig.get_path("purelib")).resolve(strict=True)
        if (
            prefix != (BACKEND_ROOT / ".venv").resolve(strict=True)
            or prefix == Path(sys.base_prefix).resolve(strict=True)
            or base == Path(sys.executable).resolve(strict=True)
            or not base.is_file()
            or packages
            != prefix
            / ("Lib/site-packages" if sys.platform == "win32" else "lib/python3.12/site-packages")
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
        _reject("CURRENT_UI_API_INTERPRETER_INVALID")


def require_port_free():
    """Only bind-check our fixed loopback port; never stop an occupying process."""
    _require_opt_in()
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if sys.platform == "win32":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            probe.bind((HOST, PORT))
    except Exception:
        _reject("CURRENT_UI_API_PORT_NOT_FREE")


def _mapped(error):
    if type(error) is ApiProcessError:
        return ApiProcessError(error.code)
    if isinstance(error, WorkerProcessError):
        suffix = error.code.removeprefix("CURRENT_WORKER_")
        return ApiProcessError(
            "CURRENT_UI_API_EXIT_UNCONFIRMED"
            if suffix == "CLEANUP_UNCONFIRMED"
            else "CURRENT_UI_API_" + suffix
        )
    return ApiProcessError("CURRENT_UI_API_EXIT_UNCONFIRMED")


@dataclass(repr=False)
class ApiChild:
    """One retained handle; only bounded operations on the directly owned child."""

    _owned: OwnedWorker = field(repr=False)
    _stop_attempted: bool = field(default=False, init=False, repr=False)
    _stop_failure: ApiProcessError | None = field(default=None, init=False, repr=False)

    def __repr__(self):
        return "<owned current UI API child>"

    @property
    def pid(self):
        value = self._owned.pid
        if type(value) is not int or not 0 < value < 2**32:
            _reject("CURRENT_UI_API_EXIT_UNCONFIRMED")
        return value

    def check(self):
        if self._stop_failure is not None:
            _reject(self._stop_failure.code)
        try:
            self._owned.check()
        except BaseException as error:
            _reject(_mapped(error).code)

    def stop(self):
        if self._stop_attempted:
            if self._stop_failure is not None:
                _reject(self._stop_failure.code)
            return
        self._stop_attempted = True
        try:
            self._owned.stop()
        except BaseException as error:
            # These are the frozen resource's known faults, raised only after
            # its reaped/thread-joined guard. Any other stop failure is unknown.
            known = {
                "CURRENT_WORKER_LOG_LIMIT",
                "CURRENT_WORKER_LOG_FAILED",
                "CURRENT_WORKER_PROCESS_CHECK_FAILED",
                "CURRENT_WORKER_EXITED",
                "CURRENT_WORKER_TIMEOUT",
            }
            self._stop_failure = (
                _mapped(error)
                if isinstance(error, WorkerProcessError) and error.code in known
                else ApiProcessError("CURRENT_UI_API_EXIT_UNCONFIRMED")
            )
        if self._stop_failure is not None:
            _reject(self._stop_failure.code)


@contextmanager
def owned_api(lease, manifest_path, *, timeout=MAX_API_SECONDS):
    """Run only this fixed API; unknown direct-child cleanup requires DB retention."""
    _require_opt_in()
    if (
        type(timeout) not in (int, float)
        or not math.isfinite(timeout)
        or not 0 < timeout <= MAX_API_SECONDS
    ):
        _reject("CURRENT_UI_API_TIMEOUT_INVALID")
    path = _local_path(manifest_path, manifest=True)
    if type(lease) is not ProcessDatabaseLease:
        _reject("CURRENT_UI_API_ENVIRONMENT_INVALID")
    _value, digest = _manifest(path, lease.name)
    environment = _environment(lease, digest)
    command = direct_python_command(path)
    logfile = _local_path(path.with_name("ui-api.log"), manifest=False)
    require_port_free()
    try:
        handle = logfile.open("xb")
    except Exception:
        _reject("CURRENT_UI_API_LOG_OPEN_FAILED")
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
        pass
    if process is None:
        try:
            handle.close()
        except BaseException:
            pass
        _reject("CURRENT_UI_API_START_FAILED")
    child = None
    try:
        owned = OwnedWorker(process, handle, timeout)
        child = ApiChild(owned)
    except BaseException:
        pass
    if child is None:
        cleaned = _reap_direct(process)
        # Construction has started no reader: these closes cannot contend with it.
        for resource in (process.stdout, handle):
            try:
                resource.close()
            except BaseException:
                cleaned = False
        _reject("CURRENT_UI_API_START_FAILED" if cleaned else "CURRENT_UI_API_EXIT_UNCONFIRMED")
    failure = None
    entered = False
    try:
        owned.start()
        child.check()
        _ = child.pid
        entered = True
        yield child
    except ApiProcessError as error:
        failure = ApiProcessError(error.code)
    except WorkerProcessError as error:
        failure = _mapped(error)
    except BaseException:
        failure = ApiProcessError(
            "CURRENT_UI_API_BODY_FAILED" if entered else "CURRENT_UI_API_START_FAILED"
        )
    try:
        child.stop()
    except BaseException as error:
        failure = _mapped(error)
    if failure is not None:
        try:
            raise failure from None
        finally:
            failure.__context__ = None
