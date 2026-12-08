"""Explicit current-version backup/restore of a newly owned nonempty TEST chain.

No retained/daily database, API, source IO or restored Worker is involved.
Import and ordinary tests never create a database or start a process.
"""

import hashlib
import json
import os
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import current_worker_dividend_acceptance as dividend
import current_worker_dividend_fixture as fixture
import current_worker_restore_checks as checks
import current_worker_restore_database as restore_database
import current_worker_restore_tools as tools
from current_worker_process_support import (
    MANIFEST_HASH,
    checked_child_environment,
    external_sources_disabled,
)
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.execution import accounts, replay
from laicai.market.profile_collection import _dispose
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION

CONTRACT = "current-worker-restore/v1"
HEAD = "0048_stock_share_evidence"
ROOT = Path(__file__).resolve().parents[2]
FLAGS = (
    "LAICAI_CURRENT_WORKER_RESTORE_ACCEPTANCE",
    "LAICAI_CURRENT_WORKER_DIVIDEND_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
ADMIN_VARIABLE = "LAICAI_CURRENT_WORKER_RESTORE_TEST_ADMIN_URL"
PRESERVE_ERRORS = (
    dividend.PRESERVE_ERRORS
    | tools.PRESERVE_ERRORS
    | frozenset(
        {
            "CURRENT_RESTORE_ENGINE_CLEANUP_UNCONFIRMED",
            "CURRENT_RESTORE_CONNECTIONS_UNCONFIRMED",
            "CURRENT_RESTORE_TARGET_CLEANUP_UNCONFIRMED",
            "CURRENT_RESTORE_NESTED_OUTCOME_UNCONFIRMED",
        }
    )
)
ERROR_CODES = PRESERVE_ERRORS | frozenset(
    {
        "CURRENT_RESTORE_OPT_IN_REQUIRED",
        "CURRENT_RESTORE_CURRENT_VERSION_REQUIRED",
        "CURRENT_RESTORE_ADMIN_TARGET_INVALID",
        "CURRENT_RESTORE_NEW_OUTPUT_REQUIRED",
        "CURRENT_RESTORE_LOGICAL_MISMATCH",
        "CURRENT_RESTORE_FINANCIAL_MISMATCH",
        "CURRENT_RESTORE_READ_CHANGED_DATABASE",
        "CURRENT_RESTORE_DISTINCT_IDENTITIES_REQUIRED",
        "CURRENT_RESTORE_ACCEPTANCE_FAILED",
    }
)


class AcceptanceRejected(RuntimeError):
    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in ERROR_CODES
            else "CURRENT_RESTORE_ACCEPTANCE_FAILED"
        )
        super().__init__(self.code)


def reject(code):
    raise AcceptanceRejected(code)


def utc_now():
    return datetime.now(UTC)


def require_opt_in():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        reject("CURRENT_RESTORE_OPT_IN_REQUIRED")
    if SCHEMA_REVISION != HEAD or fixture.HEAD != HEAD or dividend.HEAD != HEAD:
        reject("CURRENT_RESTORE_CURRENT_VERSION_REQUIRED")


def source_settings():
    require_opt_in()
    try:
        url = make_url(os.environ[ADMIN_VARIABLE])
        if (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username) == ("127.0.0.1", 15432, "laicai")
            and url.database == "laicai_test_current_restore_admin"
            and not url.query
        ):
            return Settings(
                database_url=SecretStr(os.environ[ADMIN_VARIABLE]),
                static_dir=None,
                market_collection_enabled=False,
                fund_distributions_enabled=False,
                fund_profiles_enabled=False,
                fund_cash_sources_enabled=False,
                stock_profiles_enabled=False,
                stock_daily_display_enabled=False,
                incident_monitor_enabled=False,
            )
    except Exception:
        pass
    reject("CURRENT_RESTORE_ADMIN_TARGET_INVALID")


def safe_failure(error):
    result = dividend.safe_failure(error)
    code = vars(error).get("code")
    if type(code) is str and code in ERROR_CODES | tools.TOOL_ERROR_CODES:
        result["code"] = code
    return result


def remember(receipt, error):
    receipt.setdefault("primary_failure", safe_failure(error))


def write_json(path, value):
    dividend.write_json(path, value)


def stage(output, receipt, name):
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


def error_is_preserved(error):
    if isinstance(error, BaseExceptionGroup):
        return any(error_is_preserved(item) for item in error.exceptions)
    code = vars(error).get("code")
    return type(code) is str and code in PRESERVE_ERRORS


def source_context_error(error):
    # The established source manager recognizes only a top-level closed code.
    # Bridge nested unknown outcomes without changing that shared manager or
    # losing the original bounded diagnostic stored in primary_failure.
    code = vars(error).get("code")
    if error_is_preserved(error) and not (type(code) is str and code in PRESERVE_ERRORS):
        return AcceptanceRejected("CURRENT_RESTORE_NESTED_OUTCOME_UNCONFIRMED")
    return error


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
                reject("CURRENT_RESTORE_ENGINE_CLEANUP_UNCONFIRMED")


def close_parent_pool(engine):
    try:
        dividend.wait_stopped(engine)
        if _dispose(engine) is not True:
            reject("CURRENT_RESTORE_ENGINE_CLEANUP_UNCONFIRMED")
    except AcceptanceRejected:
        raise
    except BaseException:
        reject("CURRENT_RESTORE_CONNECTIONS_UNCONFIRMED")


def read_financial(engine, descriptor, started_at):
    # The restored physical DB name is separately owned-checked. The original
    # descriptor is never relabelled, rehashed or used to publish new facts.
    with dividend.read_session(engine) as session:
        return dividend.financial_snapshot(
            session, descriptor, complete=True, started_at=started_at
        )


def prepare_and_run(source_engine, source_lease, output, receipt):
    anchor, token = utc_now(), uuid4().hex.upper()
    times = fixture.synthetic_times(fixture.scenario(anchor, token))
    dividend.common.check_runtime_window(times["next_close"], seconds=300, now=anchor)
    stage(output, receipt, "fixture_preparing")
    prepared = False
    try:
        with source_engine.begin() as connection:
            descriptor = fixture.prepare_submitted(connection, anchor, token)
            prepared = True
    except BaseException:
        if prepared:
            dividend.reject("DIVIDEND_PREPARATION_COMMIT_UNCONFIRMED")
        raise
    with dividend.read_session(source_engine) as session:
        fixture.seal_after_commit(session, descriptor)
        receipt["initial_financial"] = dividend.financial_snapshot(
            session, descriptor, complete=False
        )
    receipt["fixture"] = descriptor
    worker_output = output / "worker"
    worker_output.mkdir()
    manifest = worker_output / "manifest.json"
    write_json(
        manifest,
        {
            "contract": dividend.CONTRACT,
            "identity": receipt["source_identity"],
            "fixture": descriptor,
            "financial_environment": accounts.environment_manifest(),
            "created_at": utc_now().isoformat(),
        },
    )
    environment = checked_child_environment(source_lease, manifest)
    environment.update({flag: "1" for flag in dividend.FLAGS})
    environment[MANIFEST_HASH] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    worker_receipt = {
        "identity": receipt["source_identity"],
        "stages": [],
        "worker_start_attempted": False,
        "worker_started": False,
        "worker_exit_confirmed": None,
    }
    receipt["workers"] = worker_receipt
    stage(output, receipt, "worker_pair_starting")
    worker_receipt.update(
        dividend.run_workers(
            source_engine, source_lease, descriptor, worker_output, worker_receipt, environment
        )
    )
    stage(output, receipt, "worker_pair_stopped")
    close_parent_pool(source_engine)
    return descriptor, replay._timestamp(worker_receipt["actual_worker_started_after"])


def classify_context_failure(state, error, body_error):
    if error is body_error:
        if error_is_preserved(error):
            state.update(cleanup_confirmed=False, retained=True, removed=False)
        else:
            state.update(cleanup_confirmed=True, removed=True)
    else:
        state.update(cleanup_confirmed=None)


def restore_and_verify(
    source_engine,
    source_lease,
    descriptor,
    started_at,
    baseline,
    financial,
    backup,
    output,
    receipt,
):
    body_error = None
    receipt["target"].update(creation_attempted=True, created=None)
    try:
        with restore_database.empty_restore_database(
            source_lease.settings, preserve_on_error_codes=PRESERVE_ERRORS
        ) as target_lease:
            receipt["target"]["created"] = True
            try:
                target_identity = restore_database.check_empty(target_lease)
                receipt["target_identity"] = target_identity
                if (
                    target_identity["database"] == receipt["source_identity"]["database"]
                    or target_identity["oid"] == receipt["source_identity"]["oid"]
                ):
                    reject("CURRENT_RESTORE_DISTINCT_IDENTITIES_REQUIRED")
                stage(output, receipt, "restore_target_empty_verified")
                tools.restore_database(target_lease, backup)
                restored_identity = restore_database.check_identity(target_lease)
                if restored_identity != target_identity:
                    reject("CURRENT_RESTORE_DISTINCT_IDENTITIES_REQUIRED")
                with checked_engine(target_lease.settings, receipt) as target_engine:
                    target_before = checks.snapshot(target_engine)
                    if target_before != baseline:
                        reject("CURRENT_RESTORE_LOGICAL_MISMATCH")
                    restored_financial = read_financial(target_engine, descriptor, started_at)
                    if restored_financial != financial:
                        reject("CURRENT_RESTORE_FINANCIAL_MISMATCH")
                    target_after = checks.snapshot(target_engine)
                    source_after = checks.snapshot(source_engine)
                    if target_after != target_before or source_after != baseline:
                        reject("CURRENT_RESTORE_READ_CHANGED_DATABASE")
                    if read_financial(source_engine, descriptor, started_at) != financial:
                        reject("CURRENT_RESTORE_FINANCIAL_MISMATCH")
                    close_parent_pool(target_engine)
                    close_parent_pool(source_engine)
                    receipt.update(
                        restored_financial=restored_financial,
                        source_after=source_after,
                        target_before=target_before,
                        target_after=target_after,
                        logical_match=True,
                        financial_match=True,
                        read_only_unchanged=True,
                    )
                    stage(output, receipt, "restored_readonly_verified")
                restore_database.check_identity(target_lease)
            except BaseException as error:
                body_error = error
                remember(receipt, error)
                raise
        receipt["target"].update(cleanup_confirmed=True, removed=True)
    except BaseException as error:
        classify_context_failure(receipt["target"], error, body_error)
        remember(receipt, error)
        if error is not body_error:
            # Do not drop the known-good source after an unknown target cleanup.
            reject("CURRENT_RESTORE_TARGET_CLEANUP_UNCONFIRMED")
        raise


def run_acceptance(output):
    require_opt_in()
    source = source_settings()
    output = output.resolve()
    if output.parent != ROOT / "artifacts" or output.exists():
        reject("CURRENT_RESTORE_NEW_OUTPUT_REQUIRED")
    output.mkdir()
    receipt = {
        "contract": CONTRACT,
        "status": "not_completed",
        "scope": "fixture",
        "started_at": utc_now().isoformat(),
        "stages": [],
        "daily_services_changed": False,
        "source": {"created": False, "cleanup_confirmed": None},
        "target": {"created": False, "cleanup_confirmed": None},
    }
    body_error = None
    try:
        stage(output, receipt, "preflight")
        receipt["toolchain"] = tools.verify_toolchain()
        # Reject the known rollover gap before even creating a new TEST source.
        anchor = utc_now()
        times = fixture.synthetic_times(fixture.scenario(anchor, uuid4().hex.upper()))
        dividend.common.check_runtime_window(times["next_close"], seconds=300, now=anchor)
        receipt["source"].update(creation_attempted=True, created=None)
        with (
            external_sources_disabled(),
            isolated_process_database(
                source, preserve_on_error_codes=PRESERVE_ERRORS
            ) as source_lease,
        ):
            receipt["source"]["created"] = True
            try:
                with checked_engine(source_lease.settings, receipt) as source_engine:
                    receipt["source_identity"] = dividend.identity(source_engine)
                    write_json(output / "source-identity.json", receipt["source_identity"])
                    stage(output, receipt, "source_identity_verified")
                    descriptor, started_at = prepare_and_run(
                        source_engine, source_lease, output, receipt
                    )
                    baseline = checks.snapshot(source_engine)
                    financial = read_financial(source_engine, descriptor, started_at)
                    if financial != receipt["workers"]["final"]:
                        reject("CURRENT_RESTORE_FINANCIAL_MISMATCH")
                    if checks.snapshot(source_engine) != baseline:
                        reject("CURRENT_RESTORE_READ_CHANGED_DATABASE")
                    receipt.update(source_before=baseline, source_financial=financial)
                    close_parent_pool(source_engine)
                    dividend.identity(source_engine, receipt["source_identity"])
                    close_parent_pool(source_engine)
                    stage(output, receipt, "dump_starting")
                    backup = tools.dump_database(
                        source_lease, output, source_identity=receipt["source_identity"]
                    )
                    receipt["backup"] = {
                        "path": str(backup.path),
                        "size": backup.size,
                        "sha256": backup.sha256,
                        "source_database": backup.source_database,
                        "source_oid": backup.source_oid,
                    }
                    stage(output, receipt, "dump_complete")
                    if checks.snapshot(source_engine) != baseline:
                        reject("CURRENT_RESTORE_READ_CHANGED_DATABASE")
                    close_parent_pool(source_engine)
                    restore_and_verify(
                        source_engine,
                        source_lease,
                        descriptor,
                        started_at,
                        baseline,
                        financial,
                        backup,
                        output,
                        receipt,
                    )
                    dividend.identity(source_engine, receipt["source_identity"])
                    close_parent_pool(source_engine)
                    stage(output, receipt, "source_final_verified")
            except BaseException as error:
                remember(receipt, error)
                body_error = source_context_error(error)
                if body_error is error:
                    raise
                raise body_error from None
        receipt["source"].update(cleanup_confirmed=True, removed=True)
        receipt.update(status="passed", actual_dump_restore=True, restored_worker_started=False)
    except BaseException as error:
        if receipt["source"]["created"] and receipt["source"].get("removed") is not True:
            classify_context_failure(receipt["source"], error, body_error)
        remember(receipt, error)
        receipt.update(status="failed", terminal_failure=safe_failure(error))
    receipt["finished_at"] = utc_now().isoformat()
    write_json(output / "receipt.json", receipt)
    return receipt


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print("Usage: current_worker_restore_acceptance.py --once (two new owned TEST DBs)")
        return 0
    if args != ["--once"]:
        print("CURRENT_RESTORE_EXPLICIT_COMMAND_REQUIRED", file=sys.stderr)
        return 2
    try:
        dividend.configure_coordinator_logging()
        require_opt_in()
        output = (
            ROOT / "artifacts" / f"current-worker-restore-{utc_now():%Y%m%dT%H%M%SZ}-{uuid4().hex}"
        )
        receipt = run_acceptance(output)
        print(json.dumps({"status": receipt["status"], "artifact": str(output)}))
        return 0 if receipt["status"] == "passed" else 1
    except BaseException:
        print("CURRENT_RESTORE_ACCEPTANCE_FAILED", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
