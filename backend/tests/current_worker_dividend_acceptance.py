"""Explicit, owned TEST-only current Worker dividend and restart acceptance.

Only the preparation clock is synthetic. Actual Worker processing uses UTC and
the unchanged production schedule. Importing never opens a DB or starts a child.
"""

import hashlib
import json
import logging
import os
import re
import sys
import time
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import current_worker_confirmation_acceptance as common
import current_worker_dividend_fixture as fixture_module
from current_worker_process_support import (
    MANIFEST_HASH,
    MAX_MANIFEST_BYTES,
    WorkerProcessError,
    checked_child_environment,
    direct_python_command,
    external_sources_disabled,
    owned_worker,
)
from process_database_support import NAME_PATTERN, isolated_process_database
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from laicai.execution import account_exports, account_views, accounts, kernel, replay
from laicai.execution.corporate_models import CorporateActionJob, SimulationActionEvidence
from laicai.execution.models import (
    SimulationCommand,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
)
from laicai.market.profile_collection import _dispose
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION, database_health
from laicai.platform.safe_logging import configure_safe_logging
from laicai.platform.scan_records import COVERAGE
from laicai.platform.worker_guard import assert_worker_safe

CONTRACT = "current-worker-dividend/v1"
HEAD = "0048_stock_share_evidence"
ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_CURRENT_WORKER_DIVIDEND_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_CURRENT_WORKER_DIVIDEND_TEST_ADMIN_URL"
MAX_WORKER_SECONDS = 90
ROLES = ("strategy", "benchmark")
EXPECTED = {
    "strategy": {"cash": "70240", "fees": "30", "quantity": "300", "cost": "30030"},
    "benchmark": {"cash": "10720", "fees": "90", "quantity": "900", "cost": "90090"},
}
CLAIMS = {
    "strategy": {"gross": "300", "tax": "30", "net": "270"},
    "benchmark": {"gross": "900", "tax": "90", "net": "810"},
}
PRESERVE_ERRORS = frozenset(
    {
        "CURRENT_WORKER_CLEANUP_UNCONFIRMED",
        "DIVIDEND_CONNECTIONS_UNCONFIRMED",
        "DIVIDEND_ENGINE_CLEANUP_UNCONFIRMED",
        "DIVIDEND_PREPARATION_COMMIT_UNCONFIRMED",
    }
)
ERROR_CODES = PRESERVE_ERRORS | frozenset(
    {
        "DIVIDEND_OPT_IN_REQUIRED",
        "DIVIDEND_CURRENT_CODE_REQUIRED",
        "DIVIDEND_ADMIN_TARGET_INVALID",
        "DIVIDEND_IDENTITY_INVALID",
        "DIVIDEND_IDENTITY_CHANGED",
        "DIVIDEND_NEW_OUTPUT_REQUIRED",
        "DIVIDEND_MANIFEST_INVALID",
        "DIVIDEND_EXTERNAL_SOURCES_MUST_BE_OFF",
        "DIVIDEND_FIXTURE_ORACLE_CHANGED",
        "DIVIDEND_PREPARATION_ALREADY_EXECUTED",
        "DIVIDEND_FINANCIAL_ORACLE_MISMATCH",
        "DIVIDEND_ACTION_FACT_INVALID",
        "DIVIDEND_ACTION_TIME_INVALID",
        "DIVIDEND_CONFIRMATION_INVALID",
        "DIVIDEND_ACTION_JOB_INVALID",
        "DIVIDEND_FINITE_DEADLINE_EXCEEDED",
        "DIVIDEND_SCAN_INVALID",
        "DIVIDEND_RESTART_CHANGED_HISTORY",
        "DIVIDEND_STOP_CHANGED_HISTORY",
        "DIVIDEND_DIAGNOSTIC_WRITE_FAILED",
        "DIVIDEND_ACCEPTANCE_FAILED",
    }
)


class AcceptanceRejected(RuntimeError):
    def __init__(self, code):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "DIVIDEND_ACCEPTANCE_FAILED"
        )
        super().__init__(self.code)


def reject(code):
    raise AcceptanceRejected(code)


def utc_now():
    return datetime.now(UTC)


def configure_coordinator_logging():
    configure_safe_logging()
    # Polling SELECTs need not emit thousands of identical safe diagnostics.
    # Keep the closed sink and warning/error records; do not change the Worker.
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)


def require_opt_in():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        reject("DIVIDEND_OPT_IN_REQUIRED")
    if SCHEMA_REVISION != HEAD or fixture_module.HEAD != HEAD or len(COVERAGE) != 15:
        reject("DIVIDEND_CURRENT_CODE_REQUIRED")


def source_settings():
    require_opt_in()
    try:
        value = make_url(os.environ[ADMIN_VARIABLE])
        if (
            value.drivername == "postgresql+psycopg"
            and (value.host, value.port, value.username) == ("127.0.0.1", 15432, "laicai")
            and value.database == "laicai_test_worker_dividend_admin"
            and not value.query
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
    reject("DIVIDEND_ADMIN_TARGET_INVALID")


read_session = common.read_session
process_snapshot = common.process_snapshot
enqueue_health = common._enqueue_health


def identity(engine, expected=None):
    require_opt_in()
    url = engine.url
    if (
        (url.host, url.port, url.username) != ("127.0.0.1", 15432, "laicai")
        or url.drivername != "postgresql+psycopg"
        or url.query
        or not NAME_PATTERN.fullmatch(url.database or "")
    ):
        reject("DIVIDEND_IDENTITY_INVALID")
    with read_session(engine) as session:
        name, oid, owner, user, marker = session.execute(
            text(
                "SELECT current_database(), d.oid, pg_get_userbyid(d.datdba), current_user, "
                "shobj_description(d.oid, 'pg_database') FROM pg_database d "
                "WHERE d.datname=current_database()"
            )
        ).one()
        revisions = session.scalars(text("SELECT version_num FROM public.alembic_version")).all()
        tables = session.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
        guards = session.execute(
            text(
                "SELECT c.relname,t.tgname,t.tgenabled,pg_get_triggerdef(t.oid),"
                "pg_get_functiondef(t.tgfoid) FROM pg_trigger t "
                "JOIN pg_class c ON c.oid=t.tgrelid "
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
        or revisions != [HEAD]
        or tables != 72
        or len(guards) != 112
        or any(row[2] != "O" for row in guards)
        or retired is not None
    ):
        reject("DIVIDEND_IDENTITY_INVALID")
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
        reject("DIVIDEND_IDENTITY_CHANGED")
    if database_health(engine).status != "ready":
        reject("DIVIDEND_IDENTITY_INVALID")
    assert_worker_safe(engine)
    return result


def validate_amounts(account, role, order_id):
    wanted = EXPECTED[role]
    orders = account["orders"]
    if (
        account["data_mode"] != "fixture"
        or not account["instrument_id"].startswith("TEST:")
        or account["currency"] != "CNY"
        or len(orders) != 1
        or orders[0]["id"] != order_id
        or orders[0]["status"] != "filled"
        or Decimal(orders[0]["filled_quantity"]) != Decimal(wanted["quantity"])
        or any(Decimal(account[k]) != Decimal(wanted[k]) for k in ("cash", "fees"))
        or Decimal(account["frozen_cash"]) != 0
        or sum((Decimal(v["quantity"]) for v in account["positions"]), Decimal(0))
        != Decimal(wanted["quantity"])
        or sum((Decimal(v["cost"]) for v in account["positions"]), Decimal(0))
        != Decimal(wanted["cost"])
    ):
        reject("DIVIDEND_FINANCIAL_ORACLE_MISMATCH")


def validate_action_facts(facts, descriptor, *, started_at, observed_at):
    actions = [f for f in facts if f.operation == "action"]
    if [f.payload["phase"] for f in actions] != ["record", "accrue", "pay"]:
        reject("DIVIDEND_ACTION_FACT_INVALID")
    for fact in actions:
        payload = fact.payload
        if (
            payload["action_key"] != descriptor["action_id"]
            or payload["terms_hash"] != descriptor["action_terms_hash"]
            # PostgreSQL recorded_at is the transaction start, whereas
            # processed_at is a later application clock in that transaction.
            or not started_at <= fact.processed_at <= observed_at
            or not started_at <= fact.recorded_at <= observed_at
            or not started_at
            <= replay._timestamp(payload["receipt"]["recorded_at"])
            <= fact.processed_at
        ):
            reject("DIVIDEND_ACTION_TIME_INVALID")
    return actions


def validate_dividend_events(account, role, descriptor):
    wanted = CLAIMS[role]
    action_id = descriptor["action_id"]
    events = [e for e in account.events if e.event_id.startswith(f"dividend:{action_id}:")]
    entitlements = [e for e in account.entitlements if e.dividend.action_id == action_id]
    if (
        [e.kind for e in events] != ["dividend_record", "dividend_receivable", "dividend_payment"]
        or len(entitlements) != 1
        or entitlements[0].quantity != Decimal(EXPECTED[role]["quantity"])
        or events[0].quantity != 0
        or events[1].receivable != Decimal(wanted["gross"])
        or events[1].payable != Decimal(wanted["tax"])
        or events[2].cash != Decimal(wanted["net"])
        or events[2].receivable != -Decimal(wanted["gross"])
        or events[2].payable != -Decimal(wanted["tax"])
    ):
        reject("DIVIDEND_FINANCIAL_ORACLE_MISMATCH")
    projection = kernel.project(account)
    if any(v != 0 for _, v in (*projection.receivables, *projection.payables)):
        reject("DIVIDEND_FINANCIAL_ORACLE_MISMATCH")


def ready_to_audit(session, descriptor):
    for role in ROLES:
        account_id = descriptor[f"{role}_account_id"]
        phases = session.scalars(
            text(
                "SELECT payload->>'phase' FROM simulation_facts "
                "WHERE account_id=:id AND operation='action' ORDER BY sequence"
            ),
            {"id": account_id},
        ).all()
        if phases != ["record", "accrue", "pay"]:
            # A partial prefix is normal between bounded phase transactions.
            if phases != ["record", "accrue", "pay"][: len(phases)]:
                reject("DIVIDEND_ACTION_FACT_INVALID")
            return False
        job = session.get(CorporateActionJob, account_id)
        if job is None or job.status != "ready":
            return False
    return True


def financial_snapshot(session, descriptor, *, complete, started_at=None):
    result = {}
    observed_at = utc_now()
    for role in ROLES:
        row, rebuilt, facts, account = common._read_verified(session, descriptor, role)
        prepared = descriptor["prepared_accounts"][role]
        if account["binding_hash"] != prepared["binding_hash"]:
            reject("DIVIDEND_FINANCIAL_ORACLE_MISMATCH")
        actions = [f for f in facts if f.operation == "action"]
        confirms = [f for f in facts if f.operation == "confirm"]
        runs = session.scalars(
            select(SimulationConfirmationRun).where(SimulationConfirmationRun.account_id == row.id)
        ).all()
        if len(runs) != 1 or runs[0].order_id != descriptor[f"{role}_order_id"]:
            reject("DIVIDEND_CONFIRMATION_INVALID")
        run = runs[0]
        attempts = session.scalars(
            select(SimulationConfirmationAttempt)
            .where(SimulationConfirmationAttempt.run_id == run.id)
            .order_by(SimulationConfirmationAttempt.number)
        ).all()
        if complete:
            validate_amounts(account, role, descriptor[f"{role}_order_id"])
            validate_action_facts(facts, descriptor, started_at=started_at, observed_at=observed_at)
            validate_dividend_events(rebuilt, role, descriptor)
            if (
                len(confirms) != 1
                or not started_at <= confirms[0].processed_at <= observed_at
                or not started_at <= confirms[0].recorded_at <= observed_at
                or run.status != "succeeded"
                or run.last_evidence_id != descriptor["evidence_id"]
                or len(attempts) != 1
                or attempts[0].status != "succeeded"
                or attempts[0].evidence_id != descriptor["evidence_id"]
                or attempts[0].started_at is None
                or attempts[0].finished_at is None
                or not started_at
                <= attempts[0].started_at
                <= attempts[0].finished_at
                <= observed_at
                or confirms[0].sequence >= actions[0].sequence
            ):
                reject("DIVIDEND_CONFIRMATION_INVALID")
            job = session.get(CorporateActionJob, row.id)
            if (
                job is None
                or job.status != "ready"
                or job.reason_code is not None
                or job.last_seen_revision != row.revision
            ):
                reject("DIVIDEND_ACTION_JOB_INVALID")
        elif (
            actions
            or confirms
            or len(account["orders"]) != 1
            or account["orders"][0]["status"] != "accepted"
            or account["orders"][0]["id"] != descriptor[f"{role}_order_id"]
            or Decimal(account["cash"]) != 100000
            or Decimal(account["fees"]) != 0
            or account["positions"]
            or account["frozen_cash"] != prepared["frozen"]
            or any(account[k] != prepared[k] for k in ("revision", "state_hash"))
            or run.status != "waiting"
            or run.attempt != 0
            or attempts
        ):
            reject("DIVIDEND_PREPARATION_ALREADY_EXECUTED")
        receipts = session.scalars(
            select(SimulationActionEvidence)
            .where(SimulationActionEvidence.account_id == row.id)
            .order_by(SimulationActionEvidence.recorded_at, SimulationActionEvidence.id)
        ).all()
        commands = session.scalars(
            select(SimulationCommand)
            .where(SimulationCommand.account_id == row.id)
            .order_by(SimulationCommand.created_at, SimulationCommand.key)
        ).all()
        referenced_receipts = {f.payload["receipt"]["id"] for f in actions}
        referenced_receipts.update(
            guard["receipt_id"]
            for f in facts
            if (
                guard := (
                    f.payload.get("corporate_guard")
                    if f.operation == "confirm"
                    else f.payload.get("provenance", {}).get("corporate_guard")
                    if f.operation == "submit"
                    else None
                )
            )
            is not None
        )
        # Full reconstruction above verifies every immutable receipt/command.
        # Keep every financial fact column, not only the final cash total.
        result[role] = {
            "account": {
                k: account[k]
                for k in (
                    "id",
                    "revision",
                    "cash",
                    "fees",
                    "frozen_cash",
                    "available_cash",
                    "state_hash",
                    "binding_hash",
                    "positions",
                    "orders",
                )
            },
            "facts": replay.encode(
                [{c.name: getattr(fact, c.name) for c in fact.__table__.columns} for fact in facts]
            ),
            "run": replay.encode({c.name: getattr(run, c.name) for c in run.__table__.columns}),
            "attempts": replay.encode(
                [{c.name: getattr(a, c.name) for c in a.__table__.columns} for a in attempts]
            ),
            "commands": replay.encode(
                [
                    {c.name: getattr(command, c.name) for c in command.__table__.columns}
                    for command in commands
                ]
            ),
            # Scanner rechecks may append independent nonfinancial source
            # receipts; only fact-bound immutable receipts are fixed here.
            "fact_receipts": replay.encode(
                [
                    {c.name: getattr(r, c.name) for c in r.__table__.columns}
                    for r in receipts
                    if r.id in referenced_receipts
                ]
            ),
        }
        if complete and role == "strategy":
            document = account_exports.document(
                {**account, "name": account_views._name(session, row)}, rebuilt, facts
            )
            result[role]["export_hashes"] = {
                kind: hashlib.sha256(account_exports.render(document, kind).content).hexdigest()
                for kind in ("json", "csv")
            }
    return result


def load_manifest(path):
    require_opt_in()

    def unique_object(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError
            result[key] = value
        return result

    def invalid_constant(_value):
        raise ValueError

    try:
        expected = os.environ.get(MANIFEST_HASH, "")
        if (
            not isinstance(path, Path)
            or not path.is_absolute()
            or path.is_symlink()
            or not path.is_file()
            or re.fullmatch(r"[0-9a-f]{64}", expected) is None
        ):
            raise ValueError
        with path.open("rb") as handle:
            raw = handle.read(MAX_MANIFEST_BYTES + 1)
        if len(raw) > MAX_MANIFEST_BYTES or hashlib.sha256(raw).hexdigest() != expected:
            raise ValueError
        value = json.loads(raw, object_pairs_hook=unique_object, parse_constant=invalid_constant)
        if (
            type(value) is not dict
            or set(value)
            != {"contract", "identity", "fixture", "financial_environment", "created_at"}
            or value["contract"] != CONTRACT
            or value["financial_environment"] != accounts.environment_manifest()
            or value["fixture"]["expected"] != EXPECTED
        ):
            raise ValueError
        fixture_module.validate_descriptor(value["fixture"])
        return value
    except Exception:
        reject("DIVIDEND_MANIFEST_INVALID")


def worker_fixture(path):
    manifest = load_manifest(path)
    settings = Settings()
    if settings.static_dir is not None or any(
        getattr(settings, name)
        for name in (
            "market_collection_enabled",
            "fund_distributions_enabled",
            "fund_profiles_enabled",
            "fund_cash_sources_enabled",
            "stock_profiles_enabled",
            "stock_daily_display_enabled",
            "incident_monitor_enabled",
        )
    ):
        reject("DIVIDEND_EXTERNAL_SOURCES_MUST_BE_OFF")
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
        if _dispose(engine) is not True:
            reject("DIVIDEND_ENGINE_CLEANUP_UNCONFIRMED")


def safe_failure(error):
    result = common.safe_failure(error)
    if isinstance(error, AcceptanceRejected):
        result["type"] = "dividend_acceptance_rejected"
        result["code"] = error.code
    return result


def write_json(path, value):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        handle.write("\n")


def stage(output, receipt, name):
    if re.fullmatch(r"[a-z][a-z0-9_]{1,55}", name) is None:
        reject("DIVIDEND_DIAGNOSTIC_WRITE_FAILED")
    event = {"stage": name, "at": utc_now().isoformat()}
    receipt.update(stage=name)
    receipt["stages"].append(event)
    write_json(
        output / f"stage-{len(receipt['stages']):03d}.json",
        {
            "contract": CONTRACT,
            **event,
            "worker_exit_confirmed": receipt["worker_exit_confirmed"],
            "identity": receipt.get("identity"),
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
        reject("DIVIDEND_CONNECTIONS_UNCONFIRMED")


def run_workers(engine, lease, descriptor, output, receipt, environment):
    deadline = time.monotonic() + MAX_WORKER_SECONDS
    first_started, previous_run, baseline = utc_now(), None, None
    cycles = []
    for cycle in (1, 2):
        identity(engine, receipt["identity"])
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reject("DIVIDEND_FINITE_DEADLINE_EXCEEDED")
        check_id = enqueue_health(lease.settings)
        stage(output, receipt, f"worker_{cycle}_starting")
        receipt["worker_start_attempted"] = True
        receipt["worker_exit_confirmed"] = None
        command = direct_python_command(output / "manifest.json", acceptance="dividend")
        # Identity, task registration and diagnostics consume this same budget.
        # Do not give a child the stale allowance sampled before those steps.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            reject("DIVIDEND_FINITE_DEADLINE_EXCEEDED")
        with held_worker(
            receipt,
            command,
            environment,
            output / f"worker-{cycle}.log",
            timeout=remaining,
        ) as worker:
            receipt.update(worker_started=True, worker_exit_confirmed=False)
            stage(output, receipt, f"worker_{cycle}_running")
            while time.monotonic() < deadline:
                worker.check()
                with read_session(engine) as session:
                    state = process_snapshot(session, check_id, previous_run=previous_run)
                    if state is not None and ready_to_audit(session, descriptor):
                        if state["records"]["corporate_action"] != "returned":
                            reject("DIVIDEND_SCAN_INVALID")
                        financial = financial_snapshot(
                            session, descriptor, complete=True, started_at=first_started
                        )
                        if time.monotonic() >= deadline:
                            reject("DIVIDEND_FINITE_DEADLINE_EXCEEDED")
                        break
                time.sleep(0.1)
            else:
                reject("DIVIDEND_FINITE_DEADLINE_EXCEEDED")
            if baseline is not None and financial != baseline:
                reject("DIVIDEND_RESTART_CHANGED_HISTORY")
            if cycles and (
                state["run_id"] == cycles[0]["run_id"]
                or state["presence_pid"] == cycles[0]["presence_pid"]
                or worker.pid == cycles[0]["pid"]
                or state["health_check_id"] == cycles[0]["health_check_id"]
            ):
                reject("DIVIDEND_SCAN_INVALID")
            baseline, previous_run = financial, state["run_id"]
            cycles.append({"pid": worker.pid, "observed_at": utc_now().isoformat(), **state})
            stage(output, receipt, f"worker_{cycle}_stopping")
        wait_stopped(engine)
        stage(output, receipt, f"worker_{cycle}_stopped")
        identity(engine, receipt["identity"])
        with read_session(engine) as session:
            stopped = financial_snapshot(
                session, descriptor, complete=True, started_at=first_started
            )
        if stopped != baseline:
            reject("DIVIDEND_STOP_CHANGED_HISTORY")
        cycles[-1]["process_exited_connections_closed"] = True
    return {
        "final": baseline,
        "cycles": cycles,
        "actual_worker_started_after": first_started.isoformat(),
    }


def run_acceptance(output):
    require_opt_in()
    source = source_settings()
    started, token = utc_now(), uuid4().hex.upper()
    times = fixture_module.synthetic_times(fixture_module.scenario(started, token))
    common.check_runtime_window(times["next_close"], seconds=300, now=started)
    output = output.resolve()
    if output.parent != ROOT / "artifacts" or output.exists():
        reject("DIVIDEND_NEW_OUTPUT_REQUIRED")
    output.mkdir()
    receipt = {
        "contract": CONTRACT,
        "scope": "fixture",
        "started_at": started.isoformat(),
        "status": "not_completed",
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
        with (
            external_sources_disabled(),
            isolated_process_database(source, preserve_on_error_codes=PRESERVE_ERRORS) as lease,
        ):
            receipt["owned_database_created"] = True
            engine = None
            try:
                engine = create_database_engine(lease.settings)
                receipt["identity"] = identity(engine)
                write_json(output / "identity.json", receipt["identity"])
                stage(output, receipt, "fixture_preparing")
                prepared = False
                try:
                    with engine.begin() as connection:
                        descriptor = fixture_module.prepare_submitted(connection, started, token)
                        prepared = True
                except BaseException:
                    if prepared:
                        reject("DIVIDEND_PREPARATION_COMMIT_UNCONFIRMED")
                    raise
                with read_session(engine) as session:
                    fixture_module.seal_after_commit(session, descriptor)
                    initial = financial_snapshot(session, descriptor, complete=False)
                if descriptor["expected"] != EXPECTED:
                    reject("DIVIDEND_FIXTURE_ORACLE_CHANGED")
                receipt.update(fixture=descriptor, initial=initial)
                common.check_runtime_window(
                    descriptor["synthetic_times"]["next_close"], seconds=MAX_WORKER_SECONDS + 10
                )
                manifest = output / "manifest.json"
                write_json(
                    manifest,
                    {
                        "contract": CONTRACT,
                        "identity": receipt["identity"],
                        "fixture": descriptor,
                        "financial_environment": accounts.environment_manifest(),
                        "created_at": utc_now().isoformat(),
                    },
                )
                environment = checked_child_environment(lease, manifest)
                environment.update({flag: "1" for flag in FLAGS})
                environment[MANIFEST_HASH] = hashlib.sha256(manifest.read_bytes()).hexdigest()
                stage(output, receipt, "manifest_ready")
                receipt.update(run_workers(engine, lease, descriptor, output, receipt, environment))
            except BaseException as error:
                body_error = error
                receipt.setdefault("primary_failure", safe_failure(error))
                raise
            finally:
                # Diagnostic failures cannot bypass pool cleanup or replace an
                # unknown-commit/child-exit retention code.
                active_error = sys.exc_info()[1]
                if engine is not None:
                    try:
                        cleaned = _dispose(engine) is True
                    except BaseException:
                        cleaned = False
                    if not cleaned:
                        body_error = AcceptanceRejected("DIVIDEND_ENGINE_CLEANUP_UNCONFIRMED")
                        raise body_error
                try:
                    stage(output, receipt, "database_cleanup")
                except BaseException:
                    if active_error is None:
                        body_error = AcceptanceRejected("DIVIDEND_DIAGNOSTIC_WRITE_FAILED")
                        raise body_error from None
        receipt.update(
            status="passed", owned_database_removed=True, database_cleanup_confirmed=True
        )
    except BaseException as error:
        # A clean context exit rethrows the same body error. Unknown cleanup or
        # replacement helper errors never justify claiming database removal.
        failure = safe_failure(error)
        preserved = getattr(error, "code", None) in PRESERVE_ERRORS
        receipt.update(status="failed", terminal_failure=failure)
        if body_error is error:
            receipt.update(
                database_cleanup_confirmed=not preserved, owned_database_removed=not preserved
            )
            if preserved:
                receipt["owned_database_retained"] = True
        elif preserved:
            receipt.update(database_cleanup_confirmed=False, owned_database_retained=True)
        receipt.setdefault("primary_failure", failure)
    receipt["finished_at"] = utc_now().isoformat()
    write_json(output / "receipt.json", receipt)
    return receipt


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print("Usage: current_worker_dividend_acceptance.py --once (owned TEST DB; Worker <=90s)")
        return 0
    if args != ["--once"] and not (len(args) == 2 and args[0] == "--worker-fixture"):
        print("DIVIDEND_EXPLICIT_COMMAND_REQUIRED", file=sys.stderr)
        return 2
    try:
        if args == ["--once"]:
            configure_coordinator_logging()
        else:
            configure_safe_logging()
        require_opt_in()
        if args[0] == "--worker-fixture":
            worker_fixture(Path(args[1]))
            return 0
        output = (
            ROOT / "artifacts" / f"current-worker-dividend-{utc_now():%Y%m%dT%H%M%SZ}-{uuid4().hex}"
        )
        receipt = run_acceptance(output)
        print(json.dumps({"status": receipt["status"], "artifact": str(output)}))
        return 0 if receipt["status"] == "passed" else 1
    except BaseException:
        print("DIVIDEND_ACCEPTANCE_FAILED", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
