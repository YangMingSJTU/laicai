"""Opt-in, owned TEST-only current Worker confirmation/restart acceptance.

Import and offline tests never connect or spawn. This is not a real-data source,
an ahead-of-time order decision, an action/valuation acceptance, or a deployment.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from contextlib import ExitStack, contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

from current_worker_confirmation_fixture import (
    prepare_submitted,
    provide_inputs,
    scenario,
    synthetic_times,
)
from current_worker_process_support import (
    ERROR_CODES as PROCESS_ERROR_CODES,
)
from current_worker_process_support import (
    WorkerProcessError,
    checked_child_environment,
    direct_python_command,
    external_sources_disabled,
    owned_worker,
)
from process_database_support import NAME_PATTERN, ProcessDatabaseError, isolated_process_database
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.execution import account_exports, account_views, accounts, replay
from laicai.execution.models import (
    SimulationAccount,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
)
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION, database_health
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    metadata_key,
)
from laicai.platform.tasks import create_task_app
from laicai.platform.worker_guard import assert_worker_safe
from laicai.platform.worker_presence import LOCK_KEY

CONTRACT = "current-worker-confirmation/v1"
HEAD = "0048_stock_share_evidence"
ROOT = Path(__file__).resolve().parents[2]
TRACE_ROOT = ROOT
FLAGS = ("LAICAI_CURRENT_WORKER_CONFIRMATION_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_CURRENT_WORKER_TEST_ADMIN_URL"
ROLES = ("strategy", "benchmark")
MAX_WORKER_SECONDS = 90
MAX_MANIFEST_BYTES = 256 * 1024
PRESERVE_ERRORS = frozenset(
    {
        "CURRENT_WORKER_CLEANUP_UNCONFIRMED",
        "CURRENT_WORKER_CONNECTIONS_NOT_CLOSED",
    }
)
_MARKER = re.compile(r"laicai-process-smoke-owner:[0-9a-f]{32}\Z", re.ASCII)
EXPECTED = {
    "strategy": {"cash": "69970", "fees": "30", "quantity": "300", "cost": "30030"},
    "benchmark": {"cash": "9910", "fees": "90", "quantity": "900", "cost": "90090"},
}
STAGES = frozenset(
    {
        "artifact_created",
        "database_creating",
        "database_entered",
        "identity_verifying",
        "identity_verified",
        "fixture_preparing",
        "fixture_prepared",
        "fixture_rechecking",
        "financial_initial_checking",
        "manifest_writing",
        "manifest_ready",
        "worker_1_health_queuing",
        "worker_1_starting",
        "worker_1_running",
        "worker_1_stopping",
        "worker_1_stopped",
        "worker_1_connections_closed",
        "worker_2_health_queuing",
        "worker_2_starting",
        "worker_2_running",
        "worker_2_stopping",
        "worker_2_stopped",
        "worker_2_connections_closed",
        "financial_final_verified",
        "database_cleanup",
        "completed",
    }
)
SAFE_REJECTION_CODES = frozenset(
    {
        "CURRENT_WORKER_RUNTIME_WINDOW_TOO_SHORT",
        "CURRENT_WORKER_OWNED_DATABASE_REQUIRED",
        "CURRENT_WORKER_DATABASE_IDENTITY_INVALID",
        "CURRENT_WORKER_DATABASE_IDENTITY_CHANGED",
        "CURRENT_WORKER_DATABASE_NOT_READY",
        "CURRENT_WORKER_FINANCIAL_ORACLE_MISMATCH",
        "CURRENT_WORKER_ACCOUNT_IDENTITY_INVALID",
        "CURRENT_WORKER_ACCOUNT_BINDING_CHANGED",
        "CURRENT_WORKER_PREPARATION_NOT_PENDING",
        "CURRENT_WORKER_CONFIRMATION_TIME_INVALID",
        "CURRENT_WORKER_PRECONFIRMED_FIXTURE_REJECTED",
        "CURRENT_WORKER_CONFIRMATION_BINDING_INVALID",
        "CURRENT_WORKER_CONFIRMATION_NOT_SUCCEEDED",
        "CURRENT_WORKER_PREDELIVERED_FIXTURE_REJECTED",
        "CURRENT_WORKER_SCAN_PROFILE_INVALID",
        "CURRENT_WORKER_SCAN_GENERATION_MISMATCH",
        "CURRENT_WORKER_SCAN_POLICY_INVALID",
        "CURRENT_WORKER_SINGLE_PRESENCE_REQUIRED",
        "CURRENT_WORKER_FIXTURE_ORACLE_CHANGED",
        "CURRENT_WORKER_FINITE_DEADLINE_EXCEEDED",
        "CURRENT_WORKER_RESTART_CHANGED_FINANCIAL_HISTORY",
        "CURRENT_WORKER_STOP_CHANGED_FINANCIAL_HISTORY",
        "CURRENT_WORKER_ACCEPTANCE_FAILED",
        "CURRENT_WORKER_DIAGNOSTIC_STAGE_INVALID",
        *PRESERVE_ERRORS,
    }
)


class AcceptanceRejected(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _safe_locations(error):
    """No traceback formatting: never read source lines, arguments or locals."""
    locations, cursor, budget = [], error.__traceback__, 64
    while cursor is not None and budget:
        budget -= 1
        code = cursor.tb_frame.f_code
        try:
            relative = Path(code.co_filename).resolve().relative_to(TRACE_ROOT).as_posix()
            function = code.co_name
            if (
                relative.startswith(("backend/tests/", "backend/src/laicai/"))
                and re.fullmatch(r"[A-Za-z0-9_./-]+\.py", relative)
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", function)
                and type(cursor.tb_lineno) is int
                and 0 < cursor.tb_lineno <= 10_000_000
            ):
                locations.append({"file": relative, "line": cursor.tb_lineno, "function": function})
        except (ValueError, OSError):
            pass
        cursor = cursor.tb_next
    return locations[-8:]


def safe_failure(error):
    """Finite diagnostic metadata; custom exception names/text are not public."""
    kinds = (
        (BaseExceptionGroup, "exception_group"),
        (ProcessDatabaseError, "owned_database_error"),
        (WorkerProcessError, "owned_worker_error"),
        (SQLAlchemyError, "database_error"),
        (AcceptanceRejected, "acceptance_rejected"),
        (KeyError, "key_error"),
        (TypeError, "type_error"),
        (AttributeError, "attribute_error"),
        (AssertionError, "assertion_error"),
        (TimeoutError, "timeout_error"),
        (OSError, "os_error"),
        (ValueError, "value_error"),
        (RuntimeError, "runtime_error"),
        (KeyboardInterrupt, "interrupted"),
        (SystemExit, "system_exit"),
    )
    result = {
        "type": next((name for kind, name in kinds if isinstance(error, kind)), "unexpected"),
        "locations": _safe_locations(error),
    }
    code = vars(error).get("code")
    allowed = (
        SAFE_REJECTION_CODES
        if isinstance(error, AcceptanceRejected)
        else PROCESS_ERROR_CODES
        if isinstance(error, WorkerProcessError)
        else ()
    )
    if type(code) is str and code in allowed:
        result["code"] = code
    if isinstance(error, BaseExceptionGroup):
        # One level only: no unbounded cause/context traversal or exception text.
        result["members"] = [
            {key: val for key, val in safe_failure(item).items() if key != "members"}
            for item in error.exceptions[:4]
            if not isinstance(item, BaseExceptionGroup)
        ]
    return result


def _checkpoint(output, receipt, stage):
    if stage not in STAGES:
        raise AcceptanceRejected("CURRENT_WORKER_DIAGNOSTIC_STAGE_INVALID")
    event = {"stage": stage, "at": datetime.now(UTC).isoformat()}
    receipt["stage"] = stage
    receipt["stages"].append(event)
    _write_json(
        output / f"progress-{len(receipt['stages']):03d}.json",
        {
            "contract": CONTRACT,
            "sequence": len(receipt["stages"]),
            **event,
            **{
                key: receipt[key]
                for key in (
                    "worker_started",
                    "worker_start_attempted",
                    "worker_exit_confirmed",
                    "owned_database_created",
                    "database_cleanup_confirmed",
                    "owned_database_state",
                )
            },
            **({"identity": receipt["identity"]} if "identity" in receipt else {}),
        },
    )


def _remember_failure(receipt, error):
    if "failure" not in receipt:
        receipt["failure_stage"] = receipt["stage"]
        receipt["failure"] = safe_failure(error)


@contextmanager
def diagnostic_worker(receipt, *args, **kwargs):
    """Capture the body location before the owned process boundary redacts it."""
    try:
        with owned_worker(*args, **kwargs) as process:
            try:
                yield process
            except BaseException as error:
                _remember_failure(receipt, error)
                raise
    except WorkerProcessError as error:
        # The process helper only emits non-cleanup codes after its own stop
        # confirmed exit, or before any process could remain owned and alive.
        if error.code != "CURRENT_WORKER_CLEANUP_UNCONFIRMED":
            receipt["worker_exit_confirmed"] = True
        raise


class _Parser(argparse.ArgumentParser):
    def error(self, _message):
        raise AcceptanceRejected("CURRENT_WORKER_ARGUMENTS_INVALID")


def require_opt_in():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise AcceptanceRejected("CURRENT_WORKER_EXPLICIT_OPT_IN_REQUIRED")
    if SCHEMA_REVISION != HEAD or len(COVERAGE) != 15:
        raise AcceptanceRejected("CURRENT_WORKER_CODE_VERSION_CHANGED")


def check_runtime_window(next_close, *, seconds, now=None):
    now = datetime.now(UTC) if now is None else now
    try:
        close = datetime.fromisoformat(next_close)
        if now.utcoffset() is None or close.utcoffset() is None:
            raise ValueError
        if (close - now).total_seconds() >= seconds:
            return
    except (TypeError, ValueError):
        pass
    raise AcceptanceRejected("CURRENT_WORKER_RUNTIME_WINDOW_TOO_SHORT")


def source_settings():
    """Logical admin placeholder; the helper only opens postgres and its new DB."""
    require_opt_in()
    try:
        source = make_url(os.environ[ADMIN_VARIABLE])
        valid = (
            source.drivername == "postgresql+psycopg"
            and source.host == "127.0.0.1"
            and source.port == 15432
            and source.username == "laicai"
            and source.database == "laicai_test_worker_confirmation_admin"
            and not source.query
        )
        if valid:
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
    raise AcceptanceRejected("CURRENT_WORKER_ADMIN_TARGET_INVALID") from None


@contextmanager
def read_session(engine):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(connection) as session:
                yield session


def identity(engine, expected=None):
    """No migrations/adoption: pin the actual randomly owned current test DB."""
    require_opt_in()
    if (
        engine.url.host != "127.0.0.1"
        or engine.url.port != 15432
        or engine.url.username != "laicai"
        or engine.url.query
        or NAME_PATTERN.fullmatch(engine.url.database or "") is None
    ):
        raise AcceptanceRejected("CURRENT_WORKER_OWNED_DATABASE_REQUIRED")
    with read_session(engine) as session:
        row = session.execute(
            text(
                "SELECT current_database(), d.oid, pg_get_userbyid(d.datdba), current_user, "
                "shobj_description(d.oid, 'pg_database') FROM pg_database d "
                "WHERE d.datname = current_database()"
            )
        ).one()
        name, oid, owner, user, marker = row
        revisions = session.scalars(text("SELECT version_num FROM public.alembic_version")).all()
        retired = session.scalar(text("SELECT to_regclass('public.runtime_database_identity')"))
        disabled = session.scalar(
            text(
                "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public' AND NOT t.tgisinternal AND t.tgenabled <> 'O'"
            )
        )
        guards = session.execute(
            text(
                "SELECT c.relname, t.tgname, pg_get_triggerdef(t.oid), "
                "pg_get_functiondef(t.tgfoid) FROM pg_trigger t "
                "JOIN pg_class c ON c.oid=t.tgrelid "
                "JOIN pg_namespace n ON n.oid=c.relnamespace "
                "WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY 1,2"
            )
        ).all()
        table_count = session.scalar(
            text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")
        )
    if (
        name != engine.url.database
        or type(oid) is not int
        or oid <= 0
        or owner != "laicai"
        or user != owner
        or type(marker) is not str
        or not _MARKER.fullmatch(marker)
        or revisions != [HEAD]
        or retired is not None
        or disabled != 0
        or table_count != 72
        or len(guards) != 112
    ):
        raise AcceptanceRejected("CURRENT_WORKER_DATABASE_IDENTITY_INVALID")
    result = {
        "database": name,
        "oid": oid,
        "owner": owner,
        "marker": marker,
        "schema_revision": HEAD,
        "table_count": table_count,
        "trigger_count": len(guards),
        "trigger_hash": replay.digest([list(row) for row in guards]),
    }
    if expected is not None and result != expected:
        raise AcceptanceRejected("CURRENT_WORKER_DATABASE_IDENTITY_CHANGED")
    if database_health(engine).status != "ready":
        raise AcceptanceRejected("CURRENT_WORKER_DATABASE_NOT_READY")
    assert_worker_safe(engine)
    return result


def _validate_amounts(account, role, order_id):
    """Independent fixed Decimal oracle, not a planner/replay-derived expected value."""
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
        or Decimal(account["frozen_cash"]) != 0
        or any(Decimal(account[key]) != Decimal(wanted[key]) for key in ("cash", "fees"))
        or sum((Decimal(value["quantity"]) for value in account["positions"]), Decimal(0))
        != Decimal(wanted["quantity"])
        or sum((Decimal(value["cost"]) for value in account["positions"]), Decimal(0))
        != Decimal(wanted["cost"])
    ):
        raise AcceptanceRejected("CURRENT_WORKER_FINANCIAL_ORACLE_MISMATCH")


def _read_verified(session, fixture, role):
    # read_account()/exports.load() deliberately acquire FOR UPDATE for their
    # mutating callers. This audit retains RR/READ ONLY and uses the same full
    # reconstruction with a plain SELECT, never removes the transaction guard.
    row = session.get(SimulationAccount, fixture[f"{role}_account_id"])
    if (
        row is None
        or row.role != role
        or row.instrument_id != fixture["instrument_id"]
        or row.release_id != fixture["release_id"]
        or row.data_mode != "fixture"
    ):
        raise AcceptanceRejected("CURRENT_WORKER_ACCOUNT_IDENTITY_INVALID")
    accounts.fixture_gate(session, row.instrument_id, test_scope=True)
    account, facts, _ = accounts._reconstruct(session, row)
    summary = accounts._summary(row, account, facts[-1].processed_at if facts else row.created_at)
    return row, account, facts, summary


def financial_snapshot(session, fixture, *, complete, started_at=None):
    result = {}
    for role in ROLES:
        account_id = fixture[f"{role}_account_id"]
        row, reconstructed, history, account = _read_verified(session, fixture, role)
        prepared = fixture["prepared_accounts"][role]
        if account["binding_hash"] != prepared["binding_hash"]:
            raise AcceptanceRejected("CURRENT_WORKER_ACCOUNT_BINDING_CHANGED")
        if complete:
            _validate_amounts(account, role, fixture[f"{role}_order_id"])
        elif (
            len(account["orders"]) != 1
            or account["orders"][0]["id"] != fixture[f"{role}_order_id"]
            or account["orders"][0]["status"] != "accepted"
            or Decimal(account["cash"]) != 100000
            or Decimal(account["fees"]) != 0
            or account["positions"]
            or account["frozen_cash"] != prepared["frozen"]
            or any(account[key] != prepared[key] for key in ("revision", "state_hash"))
        ):
            raise AcceptanceRejected("CURRENT_WORKER_PREPARATION_NOT_PENDING")
        facts = session.execute(
            text(
                "SELECT id, operation, payload_hash, previous_hash, result_hash, processed_at, "
                "recorded_at FROM simulation_facts WHERE account_id=:id ORDER BY sequence"
            ),
            {"id": account_id},
        ).all()
        confirmations = [row for row in facts if row.operation == "confirm"]
        if complete and (
            len(confirmations) != 1
            or (started_at is not None and confirmations[0].processed_at < started_at)
            or confirmations[0].processed_at > datetime.now(UTC)
        ):
            raise AcceptanceRejected("CURRENT_WORKER_CONFIRMATION_TIME_INVALID")
        if not complete and confirmations:
            raise AcceptanceRejected("CURRENT_WORKER_PRECONFIRMED_FIXTURE_REJECTED")
        runs = session.scalars(
            select(SimulationConfirmationRun).where(
                SimulationConfirmationRun.account_id == account_id
            )
        ).all()
        if len(runs) != 1 or runs[0].order_id != fixture[f"{role}_order_id"]:
            raise AcceptanceRejected("CURRENT_WORKER_CONFIRMATION_BINDING_INVALID")
        run = runs[0]
        attempts = session.scalars(
            select(SimulationConfirmationAttempt)
            .where(SimulationConfirmationAttempt.run_id == run.id)
            .order_by(SimulationConfirmationAttempt.number)
        ).all()
        if complete and (
            run.status != "succeeded"
            or run.last_evidence_id != fixture["evidence_id"]
            or len(attempts) != 1
            or attempts[0].status != "succeeded"
            or attempts[0].evidence_id != fixture["evidence_id"]
        ):
            raise AcceptanceRejected("CURRENT_WORKER_CONFIRMATION_NOT_SUCCEEDED")
        if not complete and (run.status != "waiting" or run.attempt != 0 or attempts):
            raise AcceptanceRejected("CURRENT_WORKER_PREDELIVERED_FIXTURE_REJECTED")
        result[role] = {
            "account": {
                key: account[key]
                for key in (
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
            "facts": replay.encode([list(row) for row in facts]),
            "run": replay.encode(
                {column.name: getattr(run, column.name) for column in run.__table__.columns}
            ),
            "attempts": replay.encode(
                [
                    {column.name: getattr(item, column.name) for column in item.__table__.columns}
                    for item in attempts
                ]
            ),
        }
        if role == "strategy" and complete:
            document = account_exports.document(
                {**account, "name": account_views._name(session, row)}, reconstructed, history
            )
            result[role]["export_hashes"] = {
                kind: hashlib.sha256(account_exports.render(document, kind).content).hexdigest()
                for kind in ("json", "csv")
            }
    return result


def process_snapshot(session, check_id, *, previous_run=None):
    stored = dict(session.execute(text("SELECT key,value FROM platform_metadata")).all())
    if PROFILE_KEY not in stored:
        return None
    profile = decode_profile(stored[PROFILE_KEY])
    if previous_run == profile.run_id:
        return None
    if (
        profile.mode != "full"
        or not profile.fixture_database
        or any(
            (
                profile.market_enabled,
                profile.disclosures_enabled,
                profile.profiles_enabled,
                profile.fund_cash_sources_enabled,
                profile.stock_profiles_enabled,
                profile.stock_daily_enabled,
            )
        )
    ):
        raise AcceptanceRejected("CURRENT_WORKER_SCAN_PROFILE_INVALID")
    records = {}
    for component in COVERAGE:
        record = decode_record(stored[metadata_key(component)])
        if record.run_id != profile.run_id or record.cycle != profile.cycle:
            raise AcceptanceRejected("CURRENT_WORKER_SCAN_GENERATION_MISMATCH")
        if record.phase in ("pending", "running"):
            return None
        records[component] = record.phase
    if (
        any(
            records[key] != "disabled"
            for key in (
                "market_collection",
                "fund_distributions",
                "fund_profiles",
                "fund_cash_sources",
                "stock_profiles",
                "stock_daily",
            )
        )
        or records["order_confirmation"] != "returned"
    ):
        raise AcceptanceRejected("CURRENT_WORKER_SCAN_POLICY_INVALID")
    health = session.scalar(
        text("SELECT EXISTS(SELECT 1 FROM worker_checks WHERE id=:id)"), {"id": check_id}
    )
    delivered = session.scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM procrastinate_jobs "
            "WHERE args->>'check_id'=:id AND status='succeeded')"
        ),
        {"id": check_id},
    )
    busy = session.scalar(
        text("SELECT EXISTS(SELECT 1 FROM procrastinate_jobs WHERE status='doing')")
    )
    presence = session.scalars(
        text(
            "SELECT l.pid FROM pg_locks l JOIN pg_database d ON d.oid=l.database "
            "WHERE d.datname=current_database() AND l.locktype='advisory' "
            "AND l.classid=:classid AND l.objid=:objid AND l.objsubid=2 "
            "AND l.mode='ExclusiveLock' AND l.granted"
        ),
        {"classid": LOCK_KEY[0], "objid": LOCK_KEY[1]},
    ).all()
    if not health or not delivered or busy:
        return None
    if len(presence) != 1:
        raise AcceptanceRejected("CURRENT_WORKER_SINGLE_PRESENCE_REQUIRED")
    return {
        "run_id": profile.run_id,
        "cycle": profile.cycle,
        "records": records,
        "presence_pid": presence[0],
        "health_check_id": check_id,
    }


def _enqueue_health(settings):
    check_id = str(uuid4())
    app = create_task_app(settings, synchronous=True)
    with app.open():
        app.tasks["platform.health_check"].defer(check_id=check_id)
    return check_id


def wait_stopped(engine):
    """Observe closure, never terminate database sessions to make cleanup pass."""
    # TEST preparation providers may have borrowed a second parent pool
    # connection. Close only this idle parent pool before counting other PIDs;
    # otherwise it would be mistaken for a surviving child. Engine is reusable.
    engine.dispose()
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        with read_session(engine) as session:
            other = session.scalar(
                text(
                    "SELECT EXISTS(SELECT 1 FROM pg_stat_activity "
                    "WHERE datname=current_database() AND pid <> pg_backend_pid())"
                )
            )
        if not other:
            return
        time.sleep(0.1)
    raise AcceptanceRejected("CURRENT_WORKER_CONNECTIONS_NOT_CLOSED")


def _write_json(path, value):
    with path.open("x", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
        handle.write("\n")


def _load_manifest(path):
    require_opt_in()
    expected_hash = os.environ.get("LAICAI_CURRENT_WORKER_MANIFEST_SHA256", "")
    if re.fullmatch(r"[0-9a-f]{64}", expected_hash) is None:
        raise AcceptanceRejected("CURRENT_WORKER_MANIFEST_HASH_REQUIRED")
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise AcceptanceRejected("CURRENT_WORKER_MANIFEST_PATH_INVALID")
    with path.open("rb") as handle:
        data = handle.read(MAX_MANIFEST_BYTES + 1)
    if len(data) > MAX_MANIFEST_BYTES or hashlib.sha256(data).hexdigest() != expected_hash:
        raise AcceptanceRejected("CURRENT_WORKER_MANIFEST_CHANGED")
    try:
        value = json.loads(data)
        if (
            set(value) != {"contract", "identity", "fixture", "financial_environment", "created_at"}
            or value["contract"] != CONTRACT
        ):
            raise ValueError
        if value["financial_environment"] != accounts.environment_manifest():
            raise ValueError
        if value["fixture"]["expected"] != EXPECTED:
            raise ValueError
        return value
    except Exception:
        raise AcceptanceRejected("CURRENT_WORKER_MANIFEST_INVALID") from None


def worker_fixture(path):
    """Only TEST provider inputs are installed; the production Worker stays intact."""
    require_opt_in()
    manifest = _load_manifest(path)
    settings = Settings()
    if settings.static_dir is not None or any(
        (
            settings.market_collection_enabled,
            settings.fund_distributions_enabled,
            settings.fund_profiles_enabled,
            settings.fund_cash_sources_enabled,
            settings.stock_profiles_enabled,
            settings.stock_daily_display_enabled,
            settings.incident_monitor_enabled,
        )
    ):
        raise AcceptanceRejected("CURRENT_WORKER_EXTERNAL_SOURCES_MUST_BE_OFF")
    engine = create_database_engine(settings)
    try:
        identity(engine, manifest["identity"])
        with ExitStack() as inputs:
            with read_session(engine) as session:
                inputs.enter_context(
                    provide_inputs(session, manifest["fixture"], datetime.now(UTC))
                )
            from laicai.worker import main

            # No --once, --research-only, clock patch, producer or runtime override.
            sys.argv = ["laicai.worker"]
            main()
    finally:
        engine.dispose()


def run_acceptance(output):
    require_opt_in()
    source = source_settings()
    started, token = datetime.now(UTC), uuid4().hex.upper()
    preview = synthetic_times(scenario(started, token))
    # Reject known rollover windows before creating even an owned database.
    check_runtime_window(preview["next_close"], seconds=300, now=started)
    output = output.resolve()
    if output.parent != ROOT / "artifacts" or output.exists():
        raise AcceptanceRejected("CURRENT_WORKER_NEW_ARTIFACT_DIRECTORY_REQUIRED")
    output.mkdir()
    receipt = {
        "contract": CONTRACT,
        "started_at": started.isoformat(),
        "scope": "fixture",
        "status": "not_completed",
        "stages": [],
        "worker_start_attempted": False,
        "worker_started": False,
        "worker_exit_confirmed": None,
        "owned_database_created": False,
        "database_cleanup_confirmed": None,
        "owned_database_state": "not_attempted",
    }
    database_body_failure = None
    try:
        _checkpoint(output, receipt, "artifact_created")
        receipt.update(owned_database_state="creation_pending", owned_database_created=None)
        _checkpoint(output, receipt, "database_creating")
        with (
            external_sources_disabled(),
            isolated_process_database(source, preserve_on_error_codes=PRESERVE_ERRORS) as lease,
        ):
            receipt.update(owned_database_created=True, owned_database_state="created")
            _checkpoint(output, receipt, "database_entered")
            engine = None
            try:
                _checkpoint(output, receipt, "identity_verifying")
                engine = create_database_engine(lease.settings)
                owned = identity(engine)
                receipt.update(identity=owned, owned_database_state="identity_verified")
                _write_json(output / "identity.json", {"contract": CONTRACT, "identity": owned})
                _checkpoint(output, receipt, "identity_verified")
                _checkpoint(output, receipt, "fixture_preparing")
                with engine.begin() as connection:
                    fixture = prepare_submitted(connection, started, token)
                receipt["fixture"] = fixture
                _checkpoint(output, receipt, "fixture_prepared")
                if fixture["expected"] != EXPECTED:
                    raise AcceptanceRejected("CURRENT_WORKER_FIXTURE_ORACLE_CHANGED")
                _checkpoint(output, receipt, "fixture_rechecking")
                identity(engine, owned)
                check_runtime_window(
                    fixture["synthetic_times"]["next_close"], seconds=MAX_WORKER_SECONDS + 10
                )
                _checkpoint(output, receipt, "financial_initial_checking")
                with read_session(engine) as session:
                    initial = financial_snapshot(session, fixture, complete=False)
                receipt["initial"] = initial
                manifest_path = output / "manifest.json"
                _checkpoint(output, receipt, "manifest_writing")
                _write_json(
                    manifest_path,
                    {
                        "contract": CONTRACT,
                        "identity": owned,
                        "fixture": fixture,
                        "financial_environment": accounts.environment_manifest(),
                        "created_at": datetime.now(UTC).isoformat(),
                    },
                )
                environment = checked_child_environment(lease, manifest_path)
                environment["LAICAI_CURRENT_WORKER_CONFIRMATION_ACCEPTANCE"] = "1"
                environment["LAICAI_E2E_DATABASE_ISOLATED"] = "1"
                environment["LAICAI_CURRENT_WORKER_MANIFEST_SHA256"] = hashlib.sha256(
                    manifest_path.read_bytes()
                ).hexdigest()
                _checkpoint(output, receipt, "manifest_ready")
                deadline = time.monotonic() + MAX_WORKER_SECONDS
                previous_run = first_financial = None
                cycles = []
                first_started = datetime.now(UTC)
                for cycle in range(2):
                    identity(engine, owned)
                    _checkpoint(output, receipt, f"worker_{cycle + 1}_health_queuing")
                    check_id = _enqueue_health(lease.settings)
                    receipt["worker_start_attempted"] = True
                    if receipt["worker_started"] is False:
                        receipt["worker_started"] = None
                    receipt["worker_exit_confirmed"] = None
                    _checkpoint(output, receipt, f"worker_{cycle + 1}_starting")
                    with diagnostic_worker(
                        receipt,
                        direct_python_command(manifest_path),
                        environment,
                        output / f"worker-{cycle + 1}.log",
                        timeout=MAX_WORKER_SECONDS,
                    ) as process:
                        receipt.update(worker_started=True, worker_exit_confirmed=False)
                        _checkpoint(output, receipt, f"worker_{cycle + 1}_running")
                        while time.monotonic() < deadline:
                            process.check()
                            with read_session(engine) as session:
                                state = process_snapshot(
                                    session, check_id, previous_run=previous_run
                                )
                                if state is not None:
                                    pending = session.scalar(
                                        text(
                                            "SELECT EXISTS(SELECT 1 FROM confirmation_runs "
                                            "WHERE status <> 'succeeded')"
                                        )
                                    )
                                    if not pending:
                                        financial = financial_snapshot(
                                            session,
                                            fixture,
                                            complete=True,
                                            started_at=first_started,
                                        )
                                        break
                            time.sleep(0.1)
                        else:
                            raise AcceptanceRejected("CURRENT_WORKER_FINITE_DEADLINE_EXCEEDED")
                        if cycle and financial != first_financial:
                            raise AcceptanceRejected(
                                "CURRENT_WORKER_RESTART_CHANGED_FINANCIAL_HISTORY"
                            )
                        first_financial = financial
                        previous_run = state["run_id"]
                        cycles.append(
                            {
                                "pid": process.pid,
                                "observed_at": datetime.now(UTC).isoformat(),
                                **state,
                            }
                        )
                        _checkpoint(output, receipt, f"worker_{cycle + 1}_stopping")
                    receipt["worker_exit_confirmed"] = True
                    _checkpoint(output, receipt, f"worker_{cycle + 1}_stopped")
                    wait_stopped(engine)
                    _checkpoint(output, receipt, f"worker_{cycle + 1}_connections_closed")
                    identity(engine, owned)
                    with read_session(engine) as session:
                        stopped = financial_snapshot(
                            session, fixture, complete=True, started_at=first_started
                        )
                    if stopped != first_financial:
                        raise AcceptanceRejected("CURRENT_WORKER_STOP_CHANGED_FINANCIAL_HISTORY")
                    cycles[-1]["process_exited_connections_closed"] = True
                receipt.update(
                    identity=owned,
                    fixture=fixture,
                    initial=initial,
                    final=first_financial,
                    cycles=cycles,
                )
                _checkpoint(output, receipt, "financial_final_verified")
            except BaseException as error:
                database_body_failure = error
                _remember_failure(receipt, error)
                raise
            finally:
                try:
                    if engine is not None:
                        engine.dispose()
                    _checkpoint(output, receipt, "database_cleanup")
                finally:
                    # The database owner uses the top-level closed code. Never
                    # let secondary cleanup replace an unconfirmed child exit,
                    # including a child that has not connected to PostgreSQL.
                    code = (
                        vars(database_body_failure).get("code")
                        if database_body_failure is not None
                        else None
                    )
                    if type(code) is str and code in PRESERVE_ERRORS:
                        raise database_body_failure from None
        # This only executes after the owned database context successfully exits.
        receipt.update(
            status="passed",
            system_clock_confirmation=True,
            worker_started=True,
            controlled_restart_verified=True,
            owned_database_removed=True,
            owned_database_state="removed_confirmed",
            database_cleanup_confirmed=True,
            completed_at=datetime.now(UTC).isoformat(),
            limitations=[
                "Synthetic past preparation, not real-time ahead-of-deadline order submission",
                "Actual UTC confirmation and one controlled restart, not multi-day stability",
                "No actions/valuations/comparison, backup/restore or real-source permission proof",
                "Only owned test processes and database; daily services and databases untouched",
            ],
        )
        _checkpoint(output, receipt, "completed")
    except BaseException as error:
        _remember_failure(receipt, error)
        code = vars(error).get("code")
        preserved = type(code) is str and code in PRESERVE_ERRORS
        clean_body_exit = (
            error is database_body_failure and receipt["owned_database_created"] is True
        )
        if clean_body_exit:
            receipt["owned_database_state"] = (
                "retained_unconfirmed_exit" if preserved else "removed_confirmed"
            )
            receipt["database_cleanup_confirmed"] = not preserved
            if preserved:
                receipt["database_retention_confirmed"] = True
        else:
            receipt["owned_database_state"] = (
                "retained_unconfirmed_exit" if preserved else "cleanup_not_confirmed"
            )
            receipt["database_cleanup_confirmed"] = None
        receipt.update(
            status="failed",
            failure_code=receipt["failure"].get("code", "CURRENT_WORKER_ACCEPTANCE_FAILED"),
            terminal_failure=safe_failure(error),
            completed_at=datetime.now(UTC).isoformat(),
        )
        _write_json(output / "receipt.json", receipt)
        raise AcceptanceRejected("CURRENT_WORKER_ACCEPTANCE_FAILED") from None
    _write_json(output / "receipt.json", receipt)
    return receipt


def main():
    try:
        require_opt_in()
        parser = _Parser(description=__doc__)
        parser.add_argument("--worker-fixture", type=Path)
        args = parser.parse_args()
        if args.worker_fixture is not None:
            worker_fixture(args.worker_fixture)
        else:
            output = (
                ROOT
                / "artifacts"
                / f"current-worker-confirmation-{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{uuid4().hex}"
            )
            run_acceptance(output)
            print("CURRENT_WORKER_CONFIRMATION_ACCEPTED")
    except AcceptanceRejected as error:
        print(error.code, file=sys.stderr)
        return 1
    except Exception:
        print("CURRENT_WORKER_ACCEPTANCE_FAILED", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
