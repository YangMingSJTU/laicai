"""Current nonempty Worker chain plus a finite, owned normal-API UI hold.

No daily database or existing process is adopted. Only generated TEST inputs
are written before the API phase; the normal UI serves GET/HEAD with SQL writes
blocked, preserving its financial read locks. Importing starts no resources.
"""

import hashlib
import json
import logging
import os
import sys
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import urlopen
from uuid import uuid4

import current_worker_dividend_fixture as dividend_fixture
import current_worker_restore_checks as database_checks
import current_worker_ui_browser_checks as browser_checks
import current_worker_ui_preview as preview
import current_worker_ui_process as process
import current_worker_valuation_acceptance as worker
import current_worker_valuation_checks as valuation_checks
import current_worker_valuation_fixture as fixture
from current_worker_process_support import (
    MANIFEST_HASH,
    checked_child_environment,
    external_sources_disabled,
)
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.execution import replay
from laicai.market.profile_collection import _dispose
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "current-worker-ui/v1"
HEAD = "0048_stock_share_evidence"
FLAGS = ("LAICAI_CURRENT_WORKER_UI_ACCEPTANCE", *worker.FLAGS)
ADMIN_VARIABLE = "LAICAI_CURRENT_WORKER_UI_TEST_ADMIN_URL"
ORIGIN = "http://127.0.0.1:8043"
MAX_UI_SECONDS = 900
READY_SECONDS = 20
PRESERVE_ERRORS = (
    worker.PRESERVE_ERRORS
    | process.PRESERVE_ERRORS
    | frozenset(
        {
            "CURRENT_UI_ENGINE_CLEANUP_UNCONFIRMED",
            "CURRENT_UI_CONNECTIONS_UNCONFIRMED",
            "CURRENT_UI_PREPARATION_COMMIT_UNCONFIRMED",
            "CURRENT_UI_NESTED_OUTCOME_UNCONFIRMED",
        }
    )
)
ERROR_CODES = PRESERVE_ERRORS | frozenset(
    {
        "CURRENT_UI_OPT_IN_REQUIRED",
        "CURRENT_UI_CURRENT_CODE_REQUIRED",
        "CURRENT_UI_ADMIN_INVALID",
        "CURRENT_UI_NEW_OUTPUT_REQUIRED",
        "CURRENT_UI_DIAGNOSTIC_INVALID",
        "CURRENT_UI_API_NOT_READY",
        "CURRENT_UI_MANIFEST_CHANGED",
        "CURRENT_UI_READ_CHANGED_DATABASE",
        "CURRENT_UI_STOP_INVALID",
        "CURRENT_UI_HOLD_EXPIRED",
        "CURRENT_UI_ACCEPTANCE_FAILED",
        "CURRENT_UI_BROWSER_FAILED",
    }
)


class AcceptanceRejected(RuntimeError):
    def __init__(self, code):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "CURRENT_UI_ACCEPTANCE_FAILED"
        )
        super().__init__(self.code)


def reject(code):
    raise AcceptanceRejected(code)


def utc_now():
    return datetime.now(UTC)


def require_opt_in():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        reject("CURRENT_UI_OPT_IN_REQUIRED")
    if SCHEMA_REVISION != HEAD or fixture.HEAD != HEAD or worker.HEAD != HEAD:
        reject("CURRENT_UI_CURRENT_CODE_REQUIRED")


def source_settings():
    require_opt_in()
    try:
        value = os.environ[ADMIN_VARIABLE]
        url = make_url(value)
        if (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_worker_ui_admin")
            and not url.query
            and bool(url.password)
        ):
            return Settings(
                database_url=SecretStr(value),
                static_dir=None,
                **dict.fromkeys(worker.SETTING_GATES, False),
            )
    except Exception:
        pass
    reject("CURRENT_UI_ADMIN_INVALID")


def write_json(path, value):
    worker.write_json(path, value)


def safe_failure(error):
    value = worker.common.safe_failure(error)
    code = vars(error).get("code")
    if type(code) is str and code in ERROR_CODES | process.ERROR_CODES:
        value["code"] = code
    return value


def preserved(error):
    pending, budget = [error], 64
    while pending and budget:
        current = pending.pop()
        budget -= 1
        code = vars(current).get("code")
        if type(code) is str and code in PRESERVE_ERRORS:
            return True
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
    return bool(pending)


def source_context_error(error):
    code = vars(error).get("code")
    if preserved(error) and not (type(code) is str and code in PRESERVE_ERRORS):
        return AcceptanceRejected("CURRENT_UI_NESTED_OUTCOME_UNCONFIRMED")
    return error


def stage(output, receipt, name):
    event = {"stage": name, "at": utc_now().isoformat()}
    receipt["stage"] = name
    receipt["stages"].append(event)
    write_json(
        output / f"stage-{len(receipt['stages']):03d}.json",
        {
            "contract": CONTRACT,
            **event,
            "identity": receipt.get("identity"),
            "api_pid": receipt.get("api_pid"),
        },
    )


def quiesce(engine):
    try:
        worker.wait_stopped(engine)
        if _dispose(engine) is not True:
            reject("CURRENT_UI_ENGINE_CLEANUP_UNCONFIRMED")
    except AcceptanceRejected:
        raise
    except BaseException:
        reject("CURRENT_UI_CONNECTIONS_UNCONFIRMED")


def check_window(anchor):
    times = dividend_fixture.synthetic_times(dividend_fixture.scenario(anchor, uuid4().hex.upper()))
    worker.common.check_runtime_window(
        times["next_close"], seconds=MAX_UI_SECONDS + 150, now=anchor
    )


def prepare_workers(engine, lease, output, receipt):
    anchor, token = utc_now(), uuid4().hex.upper()
    times = dividend_fixture.synthetic_times(dividend_fixture.scenario(anchor, token))
    worker.common.check_runtime_window(
        times["next_close"], seconds=MAX_UI_SECONDS + 150, now=anchor
    )
    prepared = False
    try:
        with engine.begin() as connection:
            descriptor = fixture.prepare_submitted(connection, anchor, token, "priced")
            prepared = True
    except BaseException:
        if prepared:
            reject("CURRENT_UI_PREPARATION_COMMIT_UNCONFIRMED")
        raise
    with worker.read_session(engine) as session:
        fixture.seal_after_commit(session, descriptor)
        initial = worker.initial_snapshot(session, descriptor)
    worker_output = output / "worker"
    worker_output.mkdir()
    manifest = worker_output / "manifest.json"
    write_json(
        manifest,
        {
            "contract": worker.CONTRACT,
            "identity": receipt["identity"],
            "fixture": descriptor,
            **worker.runtime_environments(),
            "created_at": utc_now().isoformat(),
        },
    )
    environment = checked_child_environment(lease, manifest)
    environment.update(dict.fromkeys(worker.FLAGS, "1"))
    environment[MANIFEST_HASH] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    worker_receipt = {
        "variant": "priced",
        "identity": receipt["identity"],
        "stages": [],
        "worker_start_attempted": False,
        "worker_started": False,
        "worker_exit_confirmed": None,
    }
    receipt.update(fixture=descriptor, initial=initial, workers=worker_receipt)
    stage(output, receipt, "workers_starting")
    worker_receipt.update(
        worker.run_workers(engine, lease, descriptor, worker_output, worker_receipt, environment)
    )
    quiesce(engine)
    stage(output, receipt, "workers_stopped")
    return descriptor, worker_receipt


def seal_manifest(output, receipt, descriptor, final, started_at):
    original = descriptor["dividend"]
    value = {
        "contract": CONTRACT,
        "schema_revision": HEAD,
        "created_at": utc_now().isoformat(),
        "api_origin": ORIGIN,
        "identity": receipt["identity"],
        "fixture": descriptor,
        "worker_started_after": replay.encode(started_at),
        "final_snapshot_hash": replay.digest(final),
        "assets": preview.asset_manifest(),
        "expected": {
            "strategy_account_id": original["strategy_account_id"],
            "benchmark_account_id": original["benchmark_account_id"],
            "pair_id": original["pair_id"],
            "current": final["current"],
            "export_hashes": {
                "strategy": final["financial"]["strategy"]["export_hashes"],
                "comparison": final["comparison_export_hashes"],
            },
        },
        **worker.runtime_environments(),
    }
    path = output / "ui-manifest.json"
    write_json(path, value)
    return value, path, hashlib.sha256(path.read_bytes()).hexdigest()


def diagnostic(manifest, digest):
    def unique(pairs):
        result = {}
        for name, item in pairs:
            if name in result:
                raise ValueError
            result[name] = item
        return result

    def invalid(_value):
        raise ValueError

    try:
        with urlopen(ORIGIN + "/__acceptance/current-worker-ui", timeout=3) as response:
            if response.status != 200 or "application/json" not in response.headers.get(
                "Content-Type", ""
            ):
                reject("CURRENT_UI_DIAGNOSTIC_INVALID")
            raw = response.read(16 * 1024 + 1)
        if len(raw) > 16 * 1024:
            reject("CURRENT_UI_DIAGNOSTIC_INVALID")
        result = json.loads(raw, object_pairs_hook=unique, parse_constant=invalid)
        if (
            type(result) is not dict
            or set(result)
            != {
                "contract",
                "manifest_sha256",
                "database",
                "oid",
                "snapshot_hash",
                "write_attempts",
                "sql_statements",
            }
            or result["contract"] != CONTRACT
            or result["manifest_sha256"] != digest
            or result["database"] != manifest["identity"]["database"]
            or type(result["oid"]) is not int
            or result["oid"] != manifest["identity"]["oid"]
            or result["snapshot_hash"] != manifest["final_snapshot_hash"]
            or type(result["write_attempts"]) is not int
            or result["write_attempts"] != 0
            or type(result["sql_statements"]) is not int
            or result["sql_statements"] < 0
        ):
            reject("CURRENT_UI_DIAGNOSTIC_INVALID")
        return result
    except URLError:
        raise
    except AcceptanceRejected:
        raise
    except Exception:
        reject("CURRENT_UI_DIAGNOSTIC_INVALID")


def wait_ready(api, manifest, digest):
    deadline = time.monotonic() + READY_SECONDS
    while time.monotonic() < deadline:
        api.check()
        try:
            return diagnostic(manifest, digest)
        except URLError:
            time.sleep(0.1)
    reject("CURRENT_UI_API_NOT_READY")


def stop_requested(output):
    path = output / "STOP"
    if not path.exists():
        return False
    if path.is_symlink() or path.is_junction() or not path.is_file() or path.stat().st_size > 128:
        reject("CURRENT_UI_STOP_INVALID")
    if path.read_bytes() not in (b"stop\n", b"stop\r\n"):
        reject("CURRENT_UI_STOP_INVALID")
    return True


@contextmanager
def held_api(receipt, *args, **kwargs):
    body_error = None
    try:
        with process.owned_api(*args, **kwargs) as api:
            try:
                yield api
            except BaseException as error:
                receipt.setdefault("primary_failure", safe_failure(error))
                body_error = error
                raise
    except process.ApiProcessError as error:
        receipt["api_exit_confirmed"] = error.code != "CURRENT_UI_API_EXIT_UNCONFIRMED"
        if error.code == "CURRENT_UI_API_BODY_FAILED" and body_error is not None:
            raise source_context_error(body_error) from None
        raise
    else:
        receipt["api_exit_confirmed"] = True


def hold_ui(lease, output, receipt, manifest, path, digest):
    deadline = time.monotonic() + MAX_UI_SECONDS
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        reject("CURRENT_UI_MANIFEST_CHANGED")
    stage(output, receipt, "api_starting")
    with held_api(receipt, lease, path, timeout=MAX_UI_SECONDS) as api:
        receipt.update(api_pid=api.pid, api_exit_confirmed=False)
        receipt["api_initial"] = wait_ready(api, manifest, digest)
        ready_at = utc_now()
        receipt["api_ready_at"] = ready_at.isoformat()
        stage(output, receipt, "api_ready")
        write_json(
            output / "ui-ready.json",
            {
                "contract": CONTRACT,
                "api_origin": ORIGIN,
                "manifest_path": str(path),
                "manifest_sha256": digest,
                "api_pid": api.pid,
                "ready_at": ready_at.isoformat(),
                "url": ORIGIN
                + "/?page=simulation&simulation_scope=fixture&account="
                + manifest["expected"]["strategy_account_id"],
            },
        )
        while time.monotonic() < deadline:
            api.check()
            if stop_requested(output):
                receipt["browser"] = browser_checks.verify(
                    output, manifest, digest, api_ready_at=ready_at
                )
                receipt["api_final"] = diagnostic(manifest, digest)
                break
            time.sleep(0.2)
        else:
            reject("CURRENT_UI_HOLD_EXPIRED")
    receipt["api_exit_confirmed"] = True
    if (
        hashlib.sha256(path.read_bytes()).hexdigest() != digest
        or preview.asset_manifest() != manifest["assets"]
    ):
        reject("CURRENT_UI_MANIFEST_CHANGED")
    stage(output, receipt, "api_stopped")


def _output(output):
    if (
        not isinstance(output, Path)
        or not output.is_absolute()
        or ".." in output.parts
        or output.exists()
        or output.parent != ROOT / "artifacts"
        or not output.parent.is_dir()
        or any(p.is_symlink() or p.is_junction() for p in (output, *output.parents))
    ):
        reject("CURRENT_UI_NEW_OUTPUT_REQUIRED")
    return output


def run_acceptance(output):
    require_opt_in()
    settings = source_settings()
    output = _output(output)
    check_window(utc_now())
    process.require_port_free()
    output.mkdir()
    receipt = {
        "contract": CONTRACT,
        "scope": "fixture",
        "status": "not_completed",
        "started_at": utc_now().isoformat(),
        "stages": [],
        "owned_database_created": False,
        "database_cleanup_confirmed": None,
        "api_exit_confirmed": None,
        "daily_services_changed": False,
    }
    body_error = None
    try:
        stage(output, receipt, "preflight")
        receipt.update(creation_attempted=True, owned_database_created=None)
        with (
            external_sources_disabled(),
            isolated_process_database(settings, preserve_on_error_codes=PRESERVE_ERRORS) as lease,
        ):
            receipt["owned_database_created"] = True
            engine = None
            try:
                try:
                    engine = create_database_engine(lease.settings)
                    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
                    receipt["identity"] = worker.identity(engine)
                    descriptor, worker_receipt = prepare_workers(engine, lease, output, receipt)
                    started_at = replay._timestamp(worker_receipt["actual_worker_started_after"])
                    final = worker_receipt["final"]
                    before = database_checks.snapshot(engine)
                    with worker.read_session(engine) as session:
                        if (
                            valuation_checks.snapshot(session, descriptor, started_at=started_at)
                            != final
                        ):
                            reject("CURRENT_UI_READ_CHANGED_DATABASE")
                    if database_checks.snapshot(engine) != before:
                        reject("CURRENT_UI_READ_CHANGED_DATABASE")
                    quiesce(engine)
                    receipt["database_before"] = before
                    manifest, path, digest = seal_manifest(
                        output, receipt, descriptor, final, started_at
                    )
                    receipt["ui_manifest_sha256"] = digest
                    hold_ui(lease, output, receipt, manifest, path, digest)
                    quiesce(engine)
                    worker.identity(engine, receipt["identity"])
                    after = database_checks.snapshot(engine)
                    with worker.read_session(engine) as session:
                        after_financial = valuation_checks.snapshot(
                            session, descriptor, started_at=started_at
                        )
                    after_read = database_checks.snapshot(engine)
                    if after != before or after_read != before or after_financial != final:
                        reject("CURRENT_UI_READ_CHANGED_DATABASE")
                    quiesce(engine)
                    receipt.update(
                        database_after=after_read, final=after_financial, database_unchanged=True
                    )
                    stage(output, receipt, "read_effects_verified")
                except BaseException as error:
                    receipt.setdefault("primary_failure", safe_failure(error))
                    raise
                finally:
                    if engine is not None:
                        try:
                            disposed = _dispose(engine) is True
                        except BaseException:
                            disposed = False
                        if not disposed:
                            reject("CURRENT_UI_ENGINE_CLEANUP_UNCONFIRMED")
            except BaseException as error:
                receipt.setdefault("primary_failure", safe_failure(error))
                body_error = source_context_error(error)
                raise body_error from None
        receipt.update(
            status="passed", owned_database_removed=True, database_cleanup_confirmed=True
        )
    except BaseException as error:
        receipt.setdefault("primary_failure", safe_failure(error))
        receipt.update(status="failed", terminal_failure=safe_failure(error))
        if error is body_error:
            keep = preserved(error)
            receipt.update(owned_database_removed=not keep, database_cleanup_confirmed=not keep)
            if keep:
                receipt["owned_database_retained"] = True
    receipt["finished_at"] = utc_now().isoformat()
    write_json(output / "receipt.json", receipt)
    return receipt


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: current_worker_ui_acceptance.py --once (new TEST chain, then API hold <=900s)"
        )
        return 0
    if args != ["--once"]:
        print("CURRENT_UI_EXPLICIT_COMMAND_REQUIRED", file=sys.stderr)
        return 2
    try:
        worker.dividend.configure_coordinator_logging()
        require_opt_in()
        output = ROOT / "artifacts" / f"current-worker-ui-{utc_now():%Y%m%dT%H%M%SZ}-{uuid4().hex}"
        result = run_acceptance(output)
        print(json.dumps({"status": result["status"], "artifact": str(output)}))
        return 0 if result["status"] == "passed" else 1
    except BaseException:
        print("CURRENT_UI_ACCEPTANCE_FAILED", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
