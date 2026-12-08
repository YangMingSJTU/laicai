"""Finite owned TEST restore followed by the normal 15-minute financial recheck.

The source descriptor, source history and clocks are never relabelled. Ordinary
imports/tests/help do not connect, create a database or start any Worker/tool.
"""

import hashlib
import json
import os
import re
import sys
import time
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import current_worker_report_restore_checks as checks
import current_worker_report_restore_inputs as inputs
import current_worker_report_restore_process as process
import current_worker_restore_checks as catalog
import current_worker_restore_database as restore_database
import current_worker_restore_tools as tools
import current_worker_split_acceptance as worker
import current_worker_split_checks as financial_checks
import current_worker_split_fixture as fixture
from current_worker_process_support import MANIFEST_HASH as SOURCE_MANIFEST_HASH
from current_worker_process_support import (
    SETTING_GATES,
    checked_child_environment,
    external_sources_disabled,
)
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url

from laicai.execution import replay
from laicai.market.profile_collection import _dispose
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION, database_health
from laicai.platform.safe_logging import configure_safe_logging
from laicai.platform.scan_records import COVERAGE
from laicai.platform.worker_guard import assert_worker_safe

CONTRACT = "current-worker-report-restore/v2"
HEAD = "0048_stock_share_evidence"
ROOT = Path(__file__).resolve().parents[2]
CHILD_FLAGS = (
    "LAICAI_CURRENT_WORKER_REPORT_RESTORE_ACCEPTANCE",
    "LAICAI_CURRENT_WORKER_RESTORE_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
FLAGS = (*CHILD_FLAGS, "LAICAI_CURRENT_WORKER_SPLIT_ACCEPTANCE")
ADMIN_VARIABLE = "LAICAI_CURRENT_WORKER_REPORT_RESTORE_TEST_ADMIN_URL"
MAX_TARGET_SECONDS = 1050
PRESERVE_ERRORS = (
    worker.PRESERVE_ERRORS
    | tools.PRESERVE_ERRORS
    | frozenset(
        {
            "CURRENT_REPORT_RESTORE_ENGINE_CLEANUP_UNCONFIRMED",
            "CURRENT_REPORT_RESTORE_CONNECTIONS_UNCONFIRMED",
            "CURRENT_REPORT_RESTORE_TARGET_CLEANUP_UNCONFIRMED",
            "CURRENT_REPORT_RESTORE_NESTED_OUTCOME_UNCONFIRMED",
        }
    )
)
ERROR_CODES = PRESERVE_ERRORS | frozenset(
    "CURRENT_REPORT_RESTORE_" + name
    for name in (
        "OPT_IN_REQUIRED",
        "CURRENT_CODE_REQUIRED",
        "ADMIN_INVALID",
        "NEW_OUTPUT_REQUIRED",
        "MANIFEST_INVALID",
        "IDENTITY_INVALID",
        "IDENTITY_CHANGED",
        "LOGICAL_MISMATCH",
        "FINANCIAL_MISMATCH",
        "SOURCE_CHANGED",
        "RECHECK_BUDGET_INVALID",
        "SCAN_INVALID",
        "TARGET_DEADLINE_EXCEEDED",
        "EXTERNAL_SOURCES_MUST_BE_OFF",
        "DIAGNOSTIC_FAILED",
        "ACCEPTANCE_FAILED",
    )
)
MANIFEST_KEYS = frozenset(
    {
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
    }
)


class AcceptanceRejected(RuntimeError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "CURRENT_REPORT_RESTORE_ACCEPTANCE_FAILED"
        )
        super().__init__(self.code)


def reject(code):
    raise AcceptanceRejected("CURRENT_REPORT_RESTORE_" + code)


def utc_now():
    return datetime.now(UTC)


def require_opt_in(*, child=False):
    if any(os.environ.get(flag) != "1" for flag in (CHILD_FLAGS if child else FLAGS)):
        reject("OPT_IN_REQUIRED")
    if (
        SCHEMA_REVISION != HEAD
        or fixture.HEAD != HEAD
        or len(COVERAGE) != 15
        or process.CONTRACT != CONTRACT
        or checks.CONTRACT != "current-worker-report-restore-checks/v2"
    ):
        reject("CURRENT_CODE_REQUIRED")


def source_settings():
    require_opt_in()
    try:
        value = os.environ[ADMIN_VARIABLE]
        url = make_url(value)
        if (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_worker_report_restore_admin")
            and not url.query
            and bool(url.password)
        ):
            return Settings(
                database_url=SecretStr(value),
                static_dir=None,
                **dict.fromkeys(SETTING_GATES, False),
            )
    except Exception:
        pass
    reject("ADMIN_INVALID")


def safe_failure(error):
    value = worker.safe_failure(error)
    code = vars(error).get("code")
    if type(code) is str and code in (
        ERROR_CODES
        | tools.TOOL_ERROR_CODES
        | process.ERROR_CODES
        | inputs.ERROR_CODES
        | checks.ERROR_CODES
    ):
        value["code"] = code
    return value


def remember(receipt, error):
    receipt.setdefault("primary_failure", safe_failure(error))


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
        return AcceptanceRejected("CURRENT_REPORT_RESTORE_NESTED_OUTCOME_UNCONFIRMED")
    return error


write_json = worker.write_json
read_session = worker.read_session


def stage(output, receipt, name):
    if re.fullmatch(r"[a-z][a-z0-9_]{1,59}", name) is None:
        reject("DIAGNOSTIC_FAILED")
    event = {"stage": name, "at": utc_now().isoformat()}
    receipt["stage"] = name
    receipt["stages"].append(event)
    write_json(
        output / f"stage-{len(receipt['stages']):03d}.json",
        {
            "contract": CONTRACT,
            **event,
            "source": receipt["source"],
            "target": receipt["target"],
        },
    )


@contextmanager
def checked_engine(settings, receipt):
    engine = None
    try:
        engine = create_database_engine(settings)
        yield engine
    except BaseException as error:
        remember(receipt, error)
        raise
    finally:
        if engine is not None:
            try:
                cleaned = _dispose(engine) is True
            except BaseException:
                cleaned = False
            if not cleaned:
                reject("ENGINE_CLEANUP_UNCONFIRMED")


def quiesce(engine):
    try:
        worker.wait_stopped(engine)
        if _dispose(engine) is not True:
            reject("ENGINE_CLEANUP_UNCONFIRMED")
    except AcceptanceRejected:
        raise
    except BaseException:
        reject("CONNECTIONS_UNCONFIRMED")


def financial(engine, descriptor, source_started_at):
    with read_session(engine) as session:
        return financial_checks.snapshot(session, descriptor, started_at=source_started_at)


def require_catalog(value):
    try:
        guard = value["protection_and_sequences"]
        if (
            guard["schema_revision"],
            guard["table_count"],
            guard["triggers"]["count"],
            guard["sequences"]["count"],
        ) != (HEAD, 72, 112, 13):
            raise ValueError
    except Exception:
        reject("LOGICAL_MISMATCH")
    return value


def target_identity(engine, expected):
    expected = inputs.validate_target_identity(expected)
    url = engine.url
    if (
        url.drivername != "postgresql+psycopg"
        or (url.host, url.port, url.username, url.database)
        != ("127.0.0.1", 15432, "laicai", expected["database"])
        or url.query
        or not url.password
    ):
        reject("IDENTITY_INVALID")
    with read_session(engine) as session:
        row = session.execute(
            text(
                "SELECT current_database(),d.oid,pg_get_userbyid(d.datdba),d.datdba,current_user,"
                "shobj_description(d.oid,'pg_database') FROM pg_database d "
                "WHERE d.datname=current_database()"
            )
        ).one()
        revisions = session.scalars(text("SELECT version_num FROM public.alembic_version")).all()
        retired = session.scalar(text("SELECT to_regclass('public.runtime_database_identity')"))
    if (
        tuple(row)
        != (
            expected["database"],
            expected["oid"],
            expected["owner"],
            expected["owner_oid"],
            expected["owner"],
            expected["marker"],
        )
        or revisions != [HEAD]
        or retired is not None
    ):
        reject("IDENTITY_CHANGED")
    if database_health(engine).status != "ready":
        reject("IDENTITY_INVALID")
    assert_worker_safe(engine)
    return expected


def load_manifest(path, *, expected_hash=None):
    require_opt_in(child=True)

    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid(_value):
        raise ValueError

    try:
        digest = (
            os.environ.get(process.MANIFEST_HASH, "") if expected_hash is None else expected_hash
        )
        if (
            not isinstance(path, Path)
            or not path.is_absolute()
            or path.name != "manifest.json"
            or ".." in path.parts
            or not path.is_file()
            or any(part.is_symlink() or part.is_junction() for part in (path, *path.parents))
            or type(digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", digest) is None
        ):
            raise ValueError
        with path.open("rb") as source:
            raw = source.read(process.MAX_MANIFEST_BYTES + 1)
        if (
            not raw
            or len(raw) > process.MAX_MANIFEST_BYTES
            or hashlib.sha256(raw).hexdigest() != digest
        ):
            raise ValueError
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)
        if type(value) is not dict or set(value) != MANIFEST_KEYS or value["contract"] != CONTRACT:
            raise ValueError
        fixture.validate_descriptor(value["fixture"])
        inputs.validate_target_identity(value["target_identity"])
        original = value["source_identity"]
        if (
            type(original) is not dict
            or set(original)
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
            or original["database"] != value["fixture"]["database"]
            or original["schema_revision"] != HEAD
            or original["table_count"] != 72
            or original["trigger_count"] != 112
            or type(original["oid"]) is not int
            or original["oid"] <= 0
            or original["owner"] != "laicai"
            or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", original["marker"]) is None
            or re.fullmatch(r"[0-9a-f]{64}", original["trigger_hash"]) is None
            or original["database"] == value["target_identity"]["database"]
            or original["oid"] == value["target_identity"]["oid"]
            or type(value["source_financial_hash"]) is not str
            or re.fullmatch(r"[0-9a-f]{64}", value["source_financial_hash"]) is None
            or any(value[key] != item for key, item in worker.runtime_environments().items())
        ):
            raise ValueError
        require_catalog(value["startup_catalog"])
        start, created = (
            replay._timestamp(value["source_started_at"]),
            replay._timestamp(value["created_at"]),
        )
        if not start <= created <= utc_now():
            raise ValueError
        return value
    except Exception:
        reject("MANIFEST_INVALID")


def worker_fixture(path):
    manifest = load_manifest(path)
    settings = Settings()
    if settings.static_dir is not None or any(getattr(settings, key) for key in SETTING_GATES):
        reject("EXTERNAL_SOURCES_MUST_BE_OFF")
    engine = create_database_engine(settings)
    try:
        target_identity(engine, manifest["target_identity"])
        if require_catalog(catalog.snapshot(engine)) != manifest["startup_catalog"]:
            reject("LOGICAL_MISMATCH")
        original_start = replay._timestamp(manifest["source_started_at"])
        if (
            replay.digest(financial(engine, manifest["fixture"], original_start))
            != manifest["source_financial_hash"]
        ):
            reject("FINANCIAL_MISMATCH")
        with ExitStack() as supplied:
            with read_session(engine) as session:
                supplied.enter_context(
                    inputs.provide_inputs(
                        session,
                        manifest["fixture"],
                        utc_now(),
                        target_identity=manifest["target_identity"],
                    )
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
            reject("ENGINE_CLEANUP_UNCONFIRMED")


def prepare_and_run(engine, lease, output, receipt):
    anchor, token = utc_now(), uuid4().hex.upper()
    descriptor = None
    prepared = False
    try:
        with engine.begin() as connection:
            descriptor = fixture.prepare_submitted(connection, anchor, token, "priced")
            prepared = True
    except BaseException:
        if prepared:
            raise worker.AcceptanceRejected(
                "CURRENT_SPLIT_PREPARATION_COMMIT_UNCONFIRMED"
            ) from None
        raise
    with read_session(engine) as session:
        fixture.seal_after_commit(session, descriptor)
        receipt["initial"] = worker.initial_snapshot(session, descriptor)
    receipt["fixture"] = descriptor
    source_output = output / "source-worker"
    source_output.mkdir()
    path = source_output / "manifest.json"
    write_json(
        path,
        {
            "contract": worker.CONTRACT,
            "identity": receipt["source_identity"],
            "fixture": descriptor,
            **worker.runtime_environments(),
            "created_at": utc_now().isoformat(),
        },
    )
    environment = checked_child_environment(lease, path)
    environment.update(dict.fromkeys(worker.FLAGS, "1"))
    environment[SOURCE_MANIFEST_HASH] = hashlib.sha256(path.read_bytes()).hexdigest()
    state = {
        "identity": receipt["source_identity"],
        "variant": "priced",
        "stages": [],
        "worker_exit_confirmed": None,
    }
    receipt["source_workers"] = state
    stage(output, receipt, "source_workers_starting")
    state.update(worker.run_workers(engine, lease, descriptor, source_output, state, environment))
    quiesce(engine)
    stage(output, receipt, "source_workers_stopped")
    return descriptor, replay._timestamp(state["actual_worker_started_after"])


def run_target(
    engine, lease, descriptor, original_start, baseline_financial, baseline_catalog, output, receipt
):
    target = receipt["target_identity"]
    target_identity(engine, target)
    with read_session(engine) as session:
        jobs = checks.jobs_snapshot(session, descriptor)
    deadline = time.monotonic() + MAX_TARGET_SECONDS
    if checks.max_due(jobs) >= utc_now() + timedelta(seconds=MAX_TARGET_SECONDS - 90):
        reject("RECHECK_BUDGET_INVALID")
    worker.common.check_runtime_window(
        descriptor["chain"]["synthetic_times"]["next_close"], seconds=MAX_TARGET_SECONDS + 90
    )
    check_id = worker.enqueue_health(lease.settings)
    quiesce(engine)
    startup = require_catalog(catalog.snapshot(engine))
    with read_session(engine) as session:
        operations = checks.operational_snapshot(session)
    quiesce(engine)
    target_output = output / "restored-worker"
    target_output.mkdir()
    path = target_output / "manifest.json"
    write_json(
        path,
        {
            "contract": CONTRACT,
            "source_identity": receipt["source_identity"],
            "target_identity": target,
            "fixture": descriptor,
            "source_started_at": original_start.isoformat(),
            "source_financial_hash": replay.digest(baseline_financial),
            "startup_catalog": startup,
            **worker.runtime_environments(),
            "created_at": utc_now().isoformat(),
        },
    )
    environment = process.checked_child_environment(lease, path)
    environment.update(dict.fromkeys(CHILD_FLAGS, "1"))
    environment[process.MANIFEST_HASH] = hashlib.sha256(path.read_bytes()).hexdigest()
    load_manifest(path, expected_hash=environment[process.MANIFEST_HASH])
    started = utc_now()
    receipt["target_worker"] = {
        "started_at": started.isoformat(),
        "original_jobs": jobs,
        "max_original_due_at": checks.max_due(jobs).isoformat(),
        "health_check_id": check_id,
        "startup_catalog": startup,
        "baseline_operations": operations,
        "manifest_sha256": environment[process.MANIFEST_HASH],
        "exit_confirmed": None,
    }
    state = receipt["target_worker"]
    stage(output, receipt, "restored_worker_starting")
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        reject("TARGET_DEADLINE_EXCEEDED")
    try:
        with process.owned_worker(
            process.direct_python_command(path),
            environment,
            target_output / "worker.log",
            timeout=remaining,
        ) as child:
            state.update(pid=child.pid, exit_confirmed=False)
            stage(output, receipt, "restored_worker_waiting_natural_due")
            try:
                while time.monotonic() < deadline:
                    child.check()
                    with read_session(engine) as session:
                        current = worker.process_snapshot(
                            session,
                            check_id,
                            previous_run=receipt["source_workers"]["cycles"][-1]["run_id"],
                        )
                        if current is not None:
                            if (
                                current["run_id"]
                                in {
                                    cycle["run_id"] for cycle in receipt["source_workers"]["cycles"]
                                }
                                or current["presence_pid"]
                                in {
                                    cycle["presence_pid"]
                                    for cycle in receipt["source_workers"]["cycles"]
                                }
                                or child.pid
                                in {cycle["pid"] for cycle in receipt["source_workers"]["cycles"]}
                                or check_id
                                in {
                                    cycle["health_check_id"]
                                    for cycle in receipt["source_workers"]["cycles"]
                                }
                                or any(
                                    current["records"][name] != "returned"
                                    for name in (
                                        "corporate_action",
                                        "account_valuation",
                                        "account_comparison",
                                    )
                                )
                            ):
                                reject("SCAN_INVALID")
                            if "first_scan" not in state:
                                state.update(
                                    first_scan=current,
                                    first_scan_at=utc_now().isoformat(),
                                    first_jobs=checks.jobs_snapshot(session, descriptor),
                                )
                                stage(output, receipt, "restored_worker_first_scan")
                            if checks.rechecks_ready(
                                session, descriptor, jobs, target_started_at=started
                            ):
                                state.update(
                                    final_scan=current,
                                    final_jobs=checks.jobs_snapshot(session, descriptor),
                                    rechecks_observed_at=utc_now().isoformat(),
                                )
                                if time.monotonic() >= deadline:
                                    reject("TARGET_DEADLINE_EXCEEDED")
                                break
                    time.sleep(1)
                else:
                    reject("TARGET_DEADLINE_EXCEEDED")
                stage(output, receipt, "restored_worker_rechecks_verified")
            except BaseException as error:
                remember(receipt, error)
                raise
    except process.WorkerProcessError as error:
        state["exit_confirmed"] = error.code != "CURRENT_WORKER_CLEANUP_UNCONFIRMED"
        raise
    else:
        state["exit_confirmed"] = True
    stopped = utc_now()
    state["stopped_at"] = stopped.isoformat()
    quiesce(engine)
    target_identity(engine, target)
    if (
        load_manifest(path, expected_hash=environment[process.MANIFEST_HASH])["fixture"]
        != descriptor
    ):
        reject("MANIFEST_INVALID")
    after_financial = financial(engine, descriptor, original_start)
    if after_financial != baseline_financial:
        reject("FINANCIAL_MISMATCH")
    after = require_catalog(catalog.snapshot(engine))
    with read_session(engine) as session:
        after_operations = checks.operational_snapshot(session)
    quiesce(engine)
    # Persist stopped evidence before the pure oracle: a known rejection can
    # safely clean both owned DBs without discarding its diagnostic snapshots.
    receipt.update(
        target_before=baseline_catalog,
        target_startup=startup,
        target_after=after,
        target_after_operations=after_operations,
        target_after_financial_hash=replay.digest(after_financial),
        target_after_snapshotted_at=utc_now().isoformat(),
    )
    oracle_arguments = {
        "baseline_operations": operations,
        "after_operations": after_operations,
        "baseline_financial": baseline_financial,
        "descriptor": descriptor,
        "baseline_jobs": jobs,
        "target_identity": target,
        "target_started_at": started,
        "target_stopped_at": stopped,
        "health_check_id": check_id,
    }
    write_json(
        output / "stopped-evidence.json",
        {
            "contract": CONTRACT,
            "status": "not_completed",
            "source_identity": receipt["source_identity"],
            "target_identity": target,
            "target_worker_exit_confirmed": state["exit_confirmed"],
            "oracle_inputs": replay.encode({"before": startup, "after": after, **oracle_arguments}),
            **{
                key: receipt[key]
                for key in (
                    "target_before",
                    "target_startup",
                    "target_after",
                    "target_after_operations",
                    "target_after_financial_hash",
                    "target_after_snapshotted_at",
                )
            },
        },
    )
    state["operations_verified"] = checks.after_run(
        startup,
        after,
        **oracle_arguments,
    )
    stage(output, receipt, "restored_worker_stopped_verified")


def classify_context(state, error, body_error):
    if error is body_error:
        state.update(
            cleanup_confirmed=not preserved(error),
            retained=preserved(error),
            removed=not preserved(error),
        )
    else:
        state["cleanup_confirmed"] = None


def restore_and_run(
    source_engine,
    source_lease,
    descriptor,
    original_start,
    baseline,
    baseline_financial,
    backup,
    output,
    receipt,
):
    body_error = None
    receipt["target"].update(creation_attempted=True, created=None)
    try:
        with restore_database.empty_restore_database(
            source_lease.settings, preserve_on_error_codes=PRESERVE_ERRORS
        ) as lease:
            receipt["target"]["created"] = True
            try:
                target = restore_database.check_empty(lease)
                receipt["target_identity"] = target
                if (
                    target["database"] == receipt["source_identity"]["database"]
                    or target["oid"] == receipt["source_identity"]["oid"]
                ):
                    reject("IDENTITY_INVALID")
                stage(output, receipt, "empty_restore_target_verified")
                tools.restore_database(lease, backup)
                if restore_database.check_identity(lease) != target:
                    reject("IDENTITY_CHANGED")
                with checked_engine(lease.settings, receipt) as engine:
                    target_identity(engine, target)
                    target_before = require_catalog(catalog.snapshot(engine))
                    if (
                        target_before != baseline
                        or financial(engine, descriptor, original_start) != baseline_financial
                    ):
                        reject("LOGICAL_MISMATCH")
                    if require_catalog(catalog.snapshot(source_engine)) != baseline:
                        reject("SOURCE_CHANGED")
                    quiesce(source_engine)
                    quiesce(engine)
                    receipt["restored_full_match"] = True
                    stage(output, receipt, "restored_nonempty_reports_verified")
                    run_target(
                        engine,
                        lease,
                        descriptor,
                        original_start,
                        baseline_financial,
                        target_before,
                        output,
                        receipt,
                    )
                restore_database.check_identity(lease)
            except BaseException as error:
                remember(receipt, error)
                body_error = source_context_error(error)
                raise body_error from None
        receipt["target"].update(cleanup_confirmed=True, removed=True)
    except BaseException as error:
        classify_context(receipt["target"], error, body_error)
        remember(receipt, error)
        if error is not body_error:
            reject("TARGET_CLEANUP_UNCONFIRMED")
        raise


def output_path(output):
    if (
        not isinstance(output, Path)
        or not output.is_absolute()
        or ".." in output.parts
        or output.parent != ROOT / "artifacts"
        or output.exists()
        or re.fullmatch(r"current-worker-restore-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{32}", output.name)
        is None
        or any(part.is_symlink() or part.is_junction() for part in (output, *output.parents))
        or not output.parent.is_dir()
    ):
        reject("NEW_OUTPUT_REQUIRED")
    return output


def run_acceptance(output):
    require_opt_in()
    settings = source_settings()
    output = output_path(output)
    tools.verify_toolchain()
    anchor = utc_now()
    times = fixture.synthetic_times(fixture.scenario(anchor, uuid4().hex.upper()))
    worker.common.check_runtime_window(times["next_close"], seconds=1800, now=anchor)
    output.mkdir()
    receipt = {
        "contract": CONTRACT,
        "status": "not_completed",
        "scope": "fixture",
        "started_at": anchor.isoformat(),
        "stages": [],
        "source": {"created": False, "cleanup_confirmed": None},
        "target": {"created": False, "cleanup_confirmed": None},
        "daily_services_changed": False,
    }
    body_error = None
    try:
        stage(output, receipt, "preflight")
        receipt["source"].update(creation_attempted=True, created=None)
        with (
            external_sources_disabled(),
            isolated_process_database(settings, preserve_on_error_codes=PRESERVE_ERRORS) as lease,
        ):
            receipt["source"]["created"] = True
            try:
                with checked_engine(lease.settings, receipt) as engine:
                    receipt["source_identity"] = worker.identity(engine)
                    stage(output, receipt, "source_verified")
                    descriptor, original_start = prepare_and_run(engine, lease, output, receipt)
                    baseline = require_catalog(catalog.snapshot(engine))
                    baseline_financial = financial(engine, descriptor, original_start)
                    if baseline_financial != receipt["source_workers"]["final"]:
                        reject("FINANCIAL_MISMATCH")
                    if require_catalog(catalog.snapshot(engine)) != baseline:
                        reject("SOURCE_CHANGED")
                    receipt.update(source_before=baseline, source_financial=baseline_financial)
                    quiesce(engine)
                    worker.identity(engine, receipt["source_identity"])
                    quiesce(engine)
                    stage(output, receipt, "dump_starting")
                    backup = tools.dump_database(
                        lease, output, source_identity=receipt["source_identity"]
                    )
                    receipt["backup"] = {
                        "path": str(backup.path),
                        "size": backup.size,
                        "sha256": backup.sha256,
                        "source_database": backup.source_database,
                        "source_oid": backup.source_oid,
                    }
                    if require_catalog(catalog.snapshot(engine)) != baseline:
                        reject("SOURCE_CHANGED")
                    quiesce(engine)
                    stage(output, receipt, "dump_complete")
                    restore_and_run(
                        engine,
                        lease,
                        descriptor,
                        original_start,
                        baseline,
                        baseline_financial,
                        backup,
                        output,
                        receipt,
                    )
                    source_after = require_catalog(catalog.snapshot(engine))
                    if (
                        source_after != baseline
                        or financial(engine, descriptor, original_start) != baseline_financial
                    ):
                        reject("SOURCE_CHANGED")
                    worker.identity(engine, receipt["source_identity"])
                    quiesce(engine)
                    receipt["source_after"] = source_after
                    stage(output, receipt, "source_final_verified")
            except BaseException as error:
                remember(receipt, error)
                body_error = source_context_error(error)
                raise body_error from None
        receipt["source"].update(cleanup_confirmed=True, removed=True)
        receipt.update(
            status="passed",
            actual_dump_restore=True,
            restored_worker_started=True,
            actual_natural_financial_rechecks=True,
        )
    except BaseException as error:
        if (
            receipt["source"].get("creation_attempted")
            and receipt["source"].get("removed") is not True
        ):
            classify_context(receipt["source"], error, body_error)
        remember(receipt, error)
        receipt.update(status="failed", terminal_failure=safe_failure(error))
    receipt["finished_at"] = utc_now().isoformat()
    write_json(output / "receipt.json", receipt)
    return receipt


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: current_worker_report_restore_acceptance.py --once "
            "(two owned TEST DBs; target Worker <=1050s)"
        )
        return 0
    if args != ["--once"] and not (len(args) == 2 and args[0] == "--worker-fixture"):
        print("CURRENT_REPORT_RESTORE_EXPLICIT_COMMAND_REQUIRED", file=sys.stderr)
        return 2
    try:
        if args == ["--once"]:
            worker.dividend.configure_coordinator_logging()
        else:
            configure_safe_logging()
        require_opt_in(child=args[0] == "--worker-fixture")
        if args[0] == "--worker-fixture":
            worker_fixture(Path(args[1]))
            return 0
        output = (
            ROOT / "artifacts" / f"current-worker-restore-{utc_now():%Y%m%dT%H%M%SZ}-{uuid4().hex}"
        )
        receipt = run_acceptance(output)
        print(json.dumps({"status": receipt["status"], "artifact": str(output)}))
        return 0 if receipt["status"] == "passed" else 1
    except BaseException:
        print("CURRENT_REPORT_RESTORE_ACCEPTANCE_FAILED", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
