"""Finite current-C valuation/restart checks in two newly owned TEST databases.

This coordinator never produces valuations/comparisons itself. Only the normal
Worker consumes immutable TEST inputs, with unchanged UTC and 60-second scans.
"""

import hashlib
import json
import os
import re
import sys
import time
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import current_worker_confirmation_acceptance as common
import current_worker_dividend_acceptance as dividend
import current_worker_dividend_fixture as dividend_fixture
import current_worker_valuation_checks as checks
import current_worker_valuation_fixture as fixture_module
from current_worker_process_support import (
    MANIFEST_HASH,
    MAX_MANIFEST_BYTES,
    SETTING_GATES,
    WorkerProcessError,
    checked_child_environment,
    direct_python_command,
    external_sources_disabled,
    owned_worker,
)
from process_database_support import NAME_PATTERN, isolated_process_database
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.engine import make_url

from laicai.execution import accounts, comparison_service, replay, valuation_service
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.market.profile_collection import _dispose
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION, database_health
from laicai.platform.safe_logging import configure_safe_logging
from laicai.platform.scan_records import COVERAGE
from laicai.platform.worker_guard import assert_worker_safe

CONTRACT = "current-worker-valuation/v1"
HEAD = "0048_stock_share_evidence"
ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_CURRENT_WORKER_VALUATION_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_CURRENT_WORKER_VALUATION_TEST_ADMIN_URL"
MAX_WORKER_SECONDS = 90
VARIANTS = ("missing", "priced")
PRESERVE_ERRORS = frozenset(
    {
        "CURRENT_WORKER_CLEANUP_UNCONFIRMED",
        "CURRENT_VALUATION_CONNECTIONS_UNCONFIRMED",
        "CURRENT_VALUATION_ENGINE_CLEANUP_UNCONFIRMED",
        "CURRENT_VALUATION_PREPARATION_COMMIT_UNCONFIRMED",
        "CURRENT_VALUATION_NESTED_OUTCOME_UNCONFIRMED",
    }
)
ERROR_CODES = PRESERVE_ERRORS | frozenset(
    {
        "CURRENT_VALUATION_OPT_IN_REQUIRED",
        "CURRENT_VALUATION_CURRENT_CODE_REQUIRED",
        "CURRENT_VALUATION_ADMIN_TARGET_INVALID",
        "CURRENT_VALUATION_VARIANT_INVALID",
        "CURRENT_VALUATION_IDENTITY_INVALID",
        "CURRENT_VALUATION_IDENTITY_CHANGED",
        "CURRENT_VALUATION_NEW_OUTPUT_REQUIRED",
        "CURRENT_VALUATION_MANIFEST_INVALID",
        "CURRENT_VALUATION_EXTERNAL_SOURCES_MUST_BE_OFF",
        "CURRENT_VALUATION_PREEXECUTED",
        "CURRENT_VALUATION_FINITE_DEADLINE_EXCEEDED",
        "CURRENT_VALUATION_SCAN_INVALID",
        "CURRENT_VALUATION_RESTART_CHANGED_HISTORY",
        "CURRENT_VALUATION_STOP_CHANGED_HISTORY",
        "CURRENT_VALUATION_DIAGNOSTIC_WRITE_FAILED",
        "CURRENT_VALUATION_ACCEPTANCE_FAILED",
    }
)


class AcceptanceRejected(RuntimeError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "CURRENT_VALUATION_ACCEPTANCE_FAILED"
        )
        super().__init__(self.code)


def reject(code):
    raise AcceptanceRejected(code)


def utc_now():
    return datetime.now(UTC)


def require_opt_in():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        reject("CURRENT_VALUATION_OPT_IN_REQUIRED")
    if SCHEMA_REVISION != HEAD or fixture_module.HEAD != HEAD or len(COVERAGE) != 15:
        reject("CURRENT_VALUATION_CURRENT_CODE_REQUIRED")


def source_settings():
    require_opt_in()
    try:
        url = make_url(os.environ[ADMIN_VARIABLE])
        if (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_worker_valuation_admin")
            and not url.query
            and bool(url.password)
        ):
            return Settings(
                database_url=SecretStr(os.environ[ADMIN_VARIABLE]),
                static_dir=None,
                **dict.fromkeys(SETTING_GATES, False),
            )
    except Exception:
        pass
    reject("CURRENT_VALUATION_ADMIN_TARGET_INVALID")


read_session = common.read_session
process_snapshot = common.process_snapshot
enqueue_health = common._enqueue_health


def identity(engine, expected=None):
    """D's independent gate; never borrow B's flag or monkeypatch its identity."""
    require_opt_in()
    url = engine.url
    if (
        url.drivername != "postgresql+psycopg"
        or (url.host, url.port, url.username) != ("127.0.0.1", 15432, "laicai")
        or url.query
        or not NAME_PATTERN.fullmatch(url.database or "")
    ):
        reject("CURRENT_VALUATION_IDENTITY_INVALID")
    with read_session(engine) as session:
        name, oid, owner, user, marker = session.execute(
            text(
                "SELECT current_database(),d.oid,pg_get_userbyid(d.datdba),current_user,"
                "shobj_description(d.oid,'pg_database') FROM pg_database d "
                "WHERE d.datname=current_database()"
            )
        ).one()
        revision = session.scalars(text("SELECT version_num FROM public.alembic_version")).all()
        tables = session.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
        guards = session.execute(
            text(
                "SELECT c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid),"
                "pg_get_functiondef(t.tgfoid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY 1,2"
            )
        ).all()
        retired = session.scalar(text("SELECT to_regclass('public.runtime_database_identity')"))
    if (
        name != url.database
        or type(oid) is not int
        or oid <= 0
        or owner != "laicai"
        or user != owner
        or type(marker) is not str
        or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", marker) is None
        or revision != [HEAD]
        or tables != 72
        or len(guards) != 112
        or any(row[2] != "O" for row in guards)
        or retired is not None
    ):
        reject("CURRENT_VALUATION_IDENTITY_INVALID")
    result = {
        "database": name,
        "oid": oid,
        "owner": owner,
        "marker": marker,
        "schema_revision": HEAD,
        "table_count": tables,
        "trigger_count": len(guards),
        "trigger_hash": replay.digest([list(row) for row in guards]),
    }
    if expected is not None and result != expected:
        reject("CURRENT_VALUATION_IDENTITY_CHANGED")
    if database_health(engine).status != "ready":
        reject("CURRENT_VALUATION_IDENTITY_INVALID")
    assert_worker_safe(engine)
    return result


def runtime_environments():
    return {
        "financial_environment": accounts.environment_manifest(),
        "valuation_environment": valuation_service.manifest(),
        "comparison_environment": comparison_service.manifest(),
    }


def load_manifest(path, *, expected_hash=None):
    require_opt_in()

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
        digest = os.environ.get(MANIFEST_HASH, "") if expected_hash is None else expected_hash
        if (
            not isinstance(path, Path)
            or not path.is_absolute()
            or path.name != "manifest.json"
            or ".." in path.parts
            or not path.is_file()
            or any(item.is_symlink() or item.is_junction() for item in (path, *path.parents))
            or type(digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        ):
            raise ValueError
        with path.open("rb") as source:
            raw = source.read(MAX_MANIFEST_BYTES + 1)
        if not raw or len(raw) > MAX_MANIFEST_BYTES or hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError
        value = json.loads(
            raw.decode("utf-8"), object_pairs_hook=object_pairs, parse_constant=invalid_constant
        )
        if (
            type(value) is not dict
            or set(value)
            != {
                "contract",
                "identity",
                "fixture",
                "financial_environment",
                "valuation_environment",
                "comparison_environment",
                "created_at",
            }
            or value["contract"] != CONTRACT
            or any(value[key] != item for key, item in runtime_environments().items())
        ):
            raise ValueError
        fixture_module.validate_descriptor(value["fixture"])
        created = datetime.fromisoformat(value["created_at"])
        if created.utcoffset() != UTC.utcoffset(created) or created > utc_now():
            raise ValueError
        if value["fixture"]["database"] != value["identity"]["database"]:
            raise ValueError
        return value
    except Exception:
        reject("CURRENT_VALUATION_MANIFEST_INVALID")


def worker_fixture(path):
    manifest = load_manifest(path)
    settings = Settings()
    if settings.static_dir is not None or any(getattr(settings, key) for key in SETTING_GATES):
        reject("CURRENT_VALUATION_EXTERNAL_SOURCES_MUST_BE_OFF")
    engine = create_database_engine(settings)
    try:
        identity(engine, manifest["identity"])
        with ExitStack() as inputs:
            with read_session(engine) as session:
                inputs.enter_context(
                    fixture_module.provide_inputs(session, manifest["fixture"], utc_now())
                )
            from laicai.worker import main

            sys.argv = ["laicai.worker"]
            main()
    finally:
        try:
            cleaned = _dispose(engine) is True
        except BaseException:
            cleaned = False
        if not cleaned:
            reject("CURRENT_VALUATION_ENGINE_CLEANUP_UNCONFIRMED")


def safe_failure(error):
    result = common.safe_failure(error)
    code = vars(error).get("code")
    if type(code) is str and code in ERROR_CODES:
        result["code"] = code
    return result


def error_is_preserved(error):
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
    if error_is_preserved(error) and not (type(code) is str and code in PRESERVE_ERRORS):
        return AcceptanceRejected("CURRENT_VALUATION_NESTED_OUTCOME_UNCONFIRMED")
    return error


def write_json(path, value):
    with path.open("x", encoding="utf-8") as destination:
        json.dump(value, destination, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        destination.write("\n")


def stage(output, receipt, name):
    if re.fullmatch(r"[a-z][a-z0-9_]{1,55}", name) is None:
        reject("CURRENT_VALUATION_DIAGNOSTIC_WRITE_FAILED")
    event = {"stage": name, "at": utc_now().isoformat()}
    receipt["stage"] = name
    receipt["stages"].append(event)
    write_json(
        output / f"stage-{len(receipt['stages']):03d}.json",
        {
            "contract": CONTRACT,
            **event,
            "variant": receipt["variant"],
            "identity": receipt.get("identity"),
            "worker_exit_confirmed": receipt["worker_exit_confirmed"],
        },
    )


@contextmanager
def held_worker(receipt, *args, **kwargs):
    try:
        with owned_worker(*args, **kwargs) as worker:
            try:
                yield worker
            except BaseException as error:
                receipt.setdefault("primary_failure", safe_failure(error))
                raise
    except WorkerProcessError as error:
        receipt["worker_exit_confirmed"] = error.code != "CURRENT_WORKER_CLEANUP_UNCONFIRMED"
        raise
    else:
        receipt["worker_exit_confirmed"] = True


def wait_stopped(engine):
    try:
        common.wait_stopped(engine)
    except BaseException:
        reject("CURRENT_VALUATION_CONNECTIONS_UNCONFIRMED")


def initial_snapshot(session, descriptor):
    result = dividend.financial_snapshot(session, descriptor["dividend"], complete=False)
    for model in (SimulationValuationReport, SimulationComparisonReport):
        if session.scalar(select(func.count()).select_from(model)) != 0:
            reject("CURRENT_VALUATION_PREEXECUTED")
    return result


def run_workers(engine, lease, descriptor, output, receipt, environment):
    deadline = time.monotonic() + MAX_WORKER_SECONDS
    started, previous_run, baseline = utc_now(), None, None
    cycles = []
    for cycle in (1, 2):
        identity(engine, receipt["identity"])
        manifest = load_manifest(output / "manifest.json", expected_hash=environment[MANIFEST_HASH])
        if manifest["fixture"] != descriptor or manifest["identity"] != receipt["identity"]:
            reject("CURRENT_VALUATION_MANIFEST_INVALID")
        if time.monotonic() >= deadline:
            reject("CURRENT_VALUATION_FINITE_DEADLINE_EXCEEDED")
        check_id = enqueue_health(lease.settings)
        stage(output, receipt, f"worker_{cycle}_starting")
        receipt.update(worker_start_attempted=True, worker_exit_confirmed=None)
        command = direct_python_command(output / "manifest.json", acceptance="valuation")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reject("CURRENT_VALUATION_FINITE_DEADLINE_EXCEEDED")
        with held_worker(
            receipt, command, environment, output / f"worker-{cycle}.log", timeout=remaining
        ) as worker:
            receipt.update(worker_started=True, worker_exit_confirmed=False)
            stage(output, receipt, f"worker_{cycle}_running")
            while time.monotonic() < deadline:
                worker.check()
                with read_session(engine) as session:
                    state = process_snapshot(session, check_id, previous_run=previous_run)
                    if state is not None and checks.ready_to_audit(session, descriptor):
                        if any(
                            state["records"][name] != "returned"
                            for name in (
                                "corporate_action",
                                "account_valuation",
                                "account_comparison",
                            )
                        ):
                            reject("CURRENT_VALUATION_SCAN_INVALID")
                        current = checks.snapshot(session, descriptor, started_at=started)
                        if time.monotonic() >= deadline:
                            reject("CURRENT_VALUATION_FINITE_DEADLINE_EXCEEDED")
                        break
                time.sleep(0.1)
            else:
                reject("CURRENT_VALUATION_FINITE_DEADLINE_EXCEEDED")
            if baseline is not None and current != baseline:
                reject("CURRENT_VALUATION_RESTART_CHANGED_HISTORY")
            if cycles and any(
                (
                    state["run_id"] == cycles[0]["run_id"],
                    state["presence_pid"] == cycles[0]["presence_pid"],
                    worker.pid == cycles[0]["pid"],
                    state["health_check_id"] == cycles[0]["health_check_id"],
                )
            ):
                reject("CURRENT_VALUATION_SCAN_INVALID")
            baseline, previous_run = current, state["run_id"]
            cycles.append({"pid": worker.pid, "observed_at": utc_now().isoformat(), **state})
            stage(output, receipt, f"worker_{cycle}_stopping")
        wait_stopped(engine)
        identity(engine, receipt["identity"])
        sealed = load_manifest(output / "manifest.json", expected_hash=environment[MANIFEST_HASH])
        if sealed != manifest:
            reject("CURRENT_VALUATION_MANIFEST_INVALID")
        with read_session(engine) as session:
            stopped = checks.snapshot(session, descriptor, started_at=started)
        if stopped != baseline:
            reject("CURRENT_VALUATION_STOP_CHANGED_HISTORY")
        cycles[-1]["process_exited_connections_closed"] = True
        stage(output, receipt, f"worker_{cycle}_stopped")
    return {"final": baseline, "cycles": cycles, "actual_worker_started_after": started.isoformat()}


def _output_path(output, variant):
    try:
        if (
            type(variant) is not str
            or variant not in VARIANTS
            or not isinstance(output, Path)
            or not output.is_absolute()
            or ".." in output.parts
            or output.exists()
            or not output.parent.is_dir()
            or any(item.is_symlink() or item.is_junction() for item in (output, *output.parents))
            or output.parent.parent != ROOT / "artifacts"
            or output.name != variant
        ):
            raise ValueError
        return output
    except Exception:
        reject("CURRENT_VALUATION_NEW_OUTPUT_REQUIRED")


def run_acceptance(output, variant):
    require_opt_in()
    if type(variant) is not str or variant not in VARIANTS:
        reject("CURRENT_VALUATION_VARIANT_INVALID")
    source = source_settings()
    anchor, token = utc_now(), uuid4().hex.upper()
    preview = dividend_fixture.synthetic_times(dividend_fixture.scenario(anchor, token))
    common.check_runtime_window(preview["next_close"], seconds=300, now=anchor)
    output = _output_path(output, variant)
    output.mkdir()
    receipt = {
        "contract": CONTRACT,
        "variant": variant,
        "scope": "fixture",
        "status": "not_completed",
        "started_at": anchor.isoformat(),
        "stages": [],
        "worker_start_attempted": False,
        "worker_started": False,
        "worker_exit_confirmed": None,
        "owned_database_created": False,
        "database_cleanup_confirmed": None,
        "daily_services_changed": False,
    }
    body_error = None
    try:
        stage(output, receipt, "artifact_created")
        receipt.update(creation_attempted=True, owned_database_created=None)
        stage(output, receipt, "database_creating")
        with (
            external_sources_disabled(),
            isolated_process_database(source, preserve_on_error_codes=PRESERVE_ERRORS) as lease,
        ):
            receipt["owned_database_created"] = True
            engine = None
            try:
                try:
                    engine = create_database_engine(lease.settings)
                    receipt["identity"] = identity(engine)
                    stage(output, receipt, "identity_verified")
                    prepared = False
                    try:
                        with engine.begin() as connection:
                            descriptor = fixture_module.prepare_submitted(
                                connection, anchor, token, variant
                            )
                            prepared = True
                    except BaseException:
                        if prepared:
                            reject("CURRENT_VALUATION_PREPARATION_COMMIT_UNCONFIRMED")
                        raise
                    with read_session(engine) as session:
                        fixture_module.seal_after_commit(session, descriptor)
                        initial = initial_snapshot(session, descriptor)
                    if (
                        descriptor["variant"] != variant
                        or descriptor["database"] != receipt["identity"]["database"]
                    ):
                        reject("CURRENT_VALUATION_MANIFEST_INVALID")
                    receipt.update(fixture=descriptor, initial=initial)
                    next_close = descriptor["dividend"]["synthetic_times"]["next_close"]
                    common.check_runtime_window(next_close, seconds=MAX_WORKER_SECONDS + 10)
                    manifest = output / "manifest.json"
                    write_json(
                        manifest,
                        {
                            "contract": CONTRACT,
                            "identity": receipt["identity"],
                            "fixture": descriptor,
                            **runtime_environments(),
                            "created_at": utc_now().isoformat(),
                        },
                    )
                    environment = checked_child_environment(lease, manifest)
                    environment.update(dict.fromkeys(FLAGS, "1"))
                    environment[MANIFEST_HASH] = hashlib.sha256(manifest.read_bytes()).hexdigest()
                    stage(output, receipt, "manifest_ready")
                    receipt.update(
                        run_workers(engine, lease, descriptor, output, receipt, environment)
                    )
                except BaseException as error:
                    receipt.setdefault("primary_failure", safe_failure(error))
                    raise
                finally:
                    active_error = sys.exc_info()[1]
                    if engine is not None:
                        try:
                            cleaned = _dispose(engine) is True
                        except BaseException:
                            cleaned = False
                        if not cleaned:
                            reject("CURRENT_VALUATION_ENGINE_CLEANUP_UNCONFIRMED")
                    try:
                        stage(output, receipt, "database_cleanup")
                    except BaseException:
                        if active_error is None:
                            reject("CURRENT_VALUATION_DIAGNOSTIC_WRITE_FAILED")
            except BaseException as error:
                body_error = source_context_error(error)
                raise body_error from None
        receipt.update(
            status="passed", owned_database_removed=True, database_cleanup_confirmed=True
        )
    except BaseException as error:
        receipt.update(status="failed", terminal_failure=safe_failure(error))
        receipt.setdefault("primary_failure", safe_failure(error))
        if error is body_error:
            preserved = error_is_preserved(error)
            receipt.update(
                database_cleanup_confirmed=not preserved, owned_database_removed=not preserved
            )
            if preserved:
                receipt["owned_database_retained"] = True
        elif error_is_preserved(error):
            receipt.update(database_cleanup_confirmed=False, owned_database_retained=True)
    receipt["finished_at"] = utc_now().isoformat()
    try:
        write_json(output / "receipt.json", receipt)
    except BaseException:
        receipt.update(status="failed", receipt_write_confirmed=False)
    return receipt


def run_all(output):
    require_opt_in()
    if (
        not isinstance(output, Path)
        or not output.is_absolute()
        or output.parent != ROOT / "artifacts"
        or output.exists()
        or any(item.is_symlink() or item.is_junction() for item in (output, *output.parents))
    ):
        reject("CURRENT_VALUATION_NEW_OUTPUT_REQUIRED")
    output.mkdir()
    results = []
    for variant in VARIANTS:
        try:
            result = run_acceptance(output / variant, variant)
        except BaseException as error:
            result = {
                "variant": variant,
                "status": "failed",
                "terminal_failure": safe_failure(error),
                "database_cleanup_confirmed": None,
            }
        results.append(result)
        if result["status"] != "passed":
            break
    value = {
        "contract": CONTRACT,
        "status": "passed"
        if len(results) == 2 and all(item["status"] == "passed" for item in results)
        else "failed",
        "scenarios": results,
    }
    write_json(output / "receipt.json", value)
    return value


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: current_worker_valuation_acceptance.py --once "
            "(two owned TEST scenarios; each two Workers <=90s)"
        )
        return 0
    if args != ["--once"] and not (len(args) == 2 and args[0] == "--worker-fixture"):
        print("CURRENT_VALUATION_EXPLICIT_COMMAND_REQUIRED", file=sys.stderr)
        return 2
    try:
        if args == ["--once"]:
            dividend.configure_coordinator_logging()
        else:
            configure_safe_logging()
        require_opt_in()
        if args[0] == "--worker-fixture":
            worker_fixture(Path(args[1]))
            return 0
        output = (
            ROOT
            / "artifacts"
            / f"current-worker-valuation-{utc_now():%Y%m%dT%H%M%SZ}-{uuid4().hex}"
        )
        receipt = run_all(output)
        print(json.dumps({"status": receipt["status"], "artifact": str(output)}))
        return 0 if receipt["status"] == "passed" else 1
    except BaseException:
        print("CURRENT_VALUATION_ACCEPTANCE_FAILED", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
