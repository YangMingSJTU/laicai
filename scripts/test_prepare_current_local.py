"""Offline only: no PostgreSQL, child processes, network or service operations."""

import importlib.util
import json
import socket
import subprocess
from datetime import UTC, datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace

import psycopg
import pytest
from sqlalchemy.engine import make_url

_SPEC = importlib.util.spec_from_file_location(
    "prepare_current_local_under_test", Path(__file__).with_name("prepare_current_local.py")
)
assert _SPEC is not None and _SPEC.loader is not None
prepare = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(prepare)

SECRET = "offline-secret-canary"
ADMIN = f"postgresql+psycopg://laicai:{SECRET}@127.0.0.1:15432/postgres"
FLAGS = (
    "MARKET_COLLECTION",
    "FUND_DISTRIBUTIONS",
    "FUND_PROFILES",
    "FUND_CASH_SOURCES",
    "STOCK_PROFILES",
    "STOCK_DAILY_DISPLAY",
    "INCIDENT_MONITOR",
)


@pytest.fixture(autouse=True)
def no_external_operations(monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("offline test attempted external operation")

    monkeypatch.setattr(psycopg, "connect", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(prepare, "STAGE", "not_started")
    monkeypatch.setenv(prepare.ADMIN_ENV, ADMIN)


class Rows:
    def __init__(self, values):
        self.values = values

    def fetchone(self):
        return self.values[0] if self.values else None

    def fetchall(self):
        return self.values


class Admin:
    def __init__(self):
        self.identity = ("postgres", "laicai", "127.0.0.1", 15432, 900)
        self.target = None
        self.statements = []
        self.create_error = False
        self.marker_error = False
        self.close_error = False
        self.closed = False

    def execute(self, query, params=None):
        text = query if isinstance(query, str) else query.as_string()
        self.statements.append((text, params))
        if text.startswith("SELECT current_database(),current_user,"):
            return Rows([self.identity])
        if text.startswith("SELECT oid,datdba,"):
            assert params == (prepare.TARGET,)
            return Rows([self.target] if self.target is not None else [])
        if text.startswith("CREATE DATABASE "):
            assert self.target is None
            assert (
                text == 'CREATE DATABASE "laicai_local_20261020" TEMPLATE template0 OWNER "laicai"'
            )
            self.target = (1200, 900, None)
            if self.create_error:
                raise RuntimeError(SECRET)
            return Rows([])
        if text.startswith("COMMENT ON DATABASE "):
            assert self.target is not None
            marker = text.split(" IS '", 1)[1][:-1]
            self.target = (*self.target[:2], marker)
            if self.marker_error:
                raise RuntimeError(SECRET)
            return Rows([])
        raise AssertionError("unexpected offline admin SQL")

    def close(self):
        self.closed = True
        if self.close_error:
            raise RuntimeError(SECRET)


@pytest.fixture
def scenario(monkeypatch, tmp_path):
    admin = Admin()
    admin_settings, target_settings = prepare._settings()
    calls = []
    state = SimpleNamespace(
        root=tmp_path,
        admin=admin,
        calls=calls,
        receipt=tmp_path / "artifacts/current-local-prepare-20261020.json",
        admin_settings=admin_settings,
        target_settings=target_settings,
    )
    monkeypatch.setattr(prepare, "_root", lambda: tmp_path)
    monkeypatch.setattr(prepare, "_installation", lambda root: (Path("base"), Path("purelib")))
    monkeypatch.setattr(prepare, "_settings", lambda: (admin_settings, target_settings))

    def connect(settings):
        assert settings is admin_settings
        calls.append("admin_connect")
        return admin

    def verify(settings, identity, marker, *, empty):
        assert settings is target_settings
        assert identity == (1200, 900, None)
        assert admin.target == (1200, 900, marker)
        calls.append("verify_empty" if empty else "verify_current")
        return (
            {"public_tables_before": 0}
            if empty
            else {
                "head": prepare.HEAD,
                "public_tables_after": 53,
                "business_tables_empty": True,
                "queue_jobs": 0,
                "source_collection_started": False,
            }
        )

    def migrate(settings, root, installation):
        assert settings is target_settings and root == tmp_path
        assert installation == (Path("base"), Path("purelib"))
        calls.append("migrate")

    monkeypatch.setattr(prepare, "_connect", connect)
    monkeypatch.setattr(prepare, "_verify_target", verify)
    monkeypatch.setattr(prepare, "_migrate", migrate)
    return state


@pytest.mark.parametrize("argv", [[], ["--help"], ["--prepare-new", SECRET], [SECRET]])
def test_default_help_and_closed_arguments_do_not_initialize_or_echo(monkeypatch, capsys, argv):
    def forbidden():
        raise AssertionError("default/help must not initialize")

    monkeypatch.setattr(prepare, "_root", forbidden)
    monkeypatch.setattr(prepare, "_configure_logging", forbidden)
    monkeypatch.setattr(prepare, "prepare", forbidden)
    assert prepare.main(argv) == (0 if argv == ["--help"] else 2)
    output = capsys.readouterr()
    assert SECRET not in output.out and not output.err
    assert json.loads(output.out)["status"] == ("help" if argv == ["--help"] else "rejected")


def test_main_configures_logging_before_work_and_sanitizes_unknown_failures(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(prepare, "_configure_logging", lambda: calls.append("logging"))

    def fail():
        assert calls == ["logging"]
        raise RuntimeError(SECRET)

    monkeypatch.setattr(prepare, "prepare", fail)
    assert prepare.main(["--prepare-new"]) == 1
    output = capsys.readouterr()
    assert SECRET not in output.out and not output.err
    assert json.loads(output.out) == {
        "status": "unconfirmed",
        "reason_code": "CURRENT_LOCAL_PREPARATION_UNCONFIRMED",
        "stage": "not_started",
    }


def test_settings_require_exact_private_admin_target_and_close_ambient_sources(monkeypatch):
    for flag in FLAGS:
        monkeypatch.setenv(f"LAICAI_{flag}_ENABLED", "1")
    monkeypatch.setenv("LAICAI_DATABASE_URL", "invalid ambient value")
    monkeypatch.setenv("LAICAI_STATIC_DIR", "ambient-static")
    admin, target = prepare._settings()
    assert make_url(admin.require_database_url()).database == "postgres"
    assert make_url(target.require_database_url()).database == prepare.TARGET
    assert SECRET not in repr(admin) and SECRET not in repr(target)
    for item in (admin, target):
        assert item.static_dir is None and item.db_connect_timeout == 3
        assert not any(
            (
                item.market_collection_enabled,
                item.fund_distributions_enabled,
                item.fund_profiles_enabled,
                item.fund_cash_sources_enabled,
                item.stock_profiles_enabled,
                item.incident_monitor_enabled,
            )
        )


@pytest.mark.parametrize(
    "value",
    [
        "",
        "not-a-url",
        ADMIN.replace("postgresql+psycopg", "postgresql"),
        ADMIN.replace("127.0.0.1", "localhost"),
        ADMIN.replace("15432", "5432"),
        ADMIN.replace("laicai:", "postgres:"),
        ADMIN.replace("/postgres", "/laicai_local_20261019"),
        ADMIN + "?sslmode=disable",
    ],
)
def test_settings_reject_any_other_connection_shape_without_leaking(monkeypatch, value):
    monkeypatch.setenv(prepare.ADMIN_ENV, value)
    with pytest.raises(prepare.PrepareRejected) as error:
        prepare._settings()
    assert str(error.value) == "CURRENT_LOCAL_ADMIN_TARGET_INVALID"
    assert SECRET not in repr(error.value)


def test_connect_sets_only_connection_local_statement_and_lock_timeouts(monkeypatch):
    admin, _ = prepare._settings()
    connection = object()

    def connect(conninfo, **kwargs):
        assert make_url(conninfo).database == "postgres"
        assert kwargs == {
            "autocommit": True,
            "connect_timeout": 3,
            "options": "-c statement_timeout=15000 -c lock_timeout=3000",
        }
        return connection

    monkeypatch.setattr(psycopg, "connect", connect)
    assert prepare._connect(admin) is connection


def test_receipt_is_exclusive_durable_and_checkpoints_preserve_ownership(tmp_path):
    path = tmp_path / "artifacts/receipt.json"
    receipt = prepare._Receipt(path)
    initial = path.read_bytes()
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_RECEIPT_ALREADY_EXISTS"):
        prepare._Receipt(path)
    assert path.read_bytes() == initial
    receipt.checkpoint("create_intent", creation_outcome="unconfirmed")
    saved = json.loads(path.read_text())
    assert saved["operation_id"] == receipt.value["operation_id"]
    assert saved["stage"] == "create_intent" and prepare.STAGE == "create_intent"
    assert not list(path.parent.glob("*.tmp"))
    changed = dict(saved, operation_id="different-owner")
    path.write_text(json.dumps(changed), encoding="utf-8")
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_RECEIPT_OWNERSHIP_CHANGED"):
        receipt.checkpoint("verified")
    assert json.loads(path.read_text()) == changed


def test_prepare_proves_empty_before_normal_migration_and_never_starts_services(scenario):
    result = prepare.prepare()
    assert result["status"] == "prepared_not_started" and result["services_started"] is False
    assert result["oid"] == 1200 and result["head"] == prepare.HEAD
    assert scenario.calls == ["admin_connect", "verify_empty", "migrate", "verify_current"]
    assert scenario.admin.closed
    receipt = json.loads(scenario.receipt.read_text())
    assert receipt["creation_outcome"] == receipt["migration_outcome"] == "acknowledged"
    assert receipt["public_tables_before"] == 0 and receipt["public_tables_after"] == 53
    assert receipt["business_tables_empty"] and receipt["queue_jobs"] == 0
    assert not receipt["old_database_opened"] and not receipt["database_drop_performed"]
    assert not receipt["source_collection_started"]
    assert SECRET not in scenario.receipt.read_text()
    assert all(
        "DROP" not in query and "20261019" not in query for query, _ in scenario.admin.statements
    )


def test_existing_receipt_rejects_before_any_database_connection(scenario):
    scenario.receipt.parent.mkdir()
    scenario.receipt.write_bytes(b"retained previous intent")
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_RECEIPT_ALREADY_EXISTS"):
        prepare.prepare()
    assert scenario.calls == [] and scenario.admin.statements == []
    assert scenario.receipt.read_bytes() == b"retained previous intent"


def test_existing_target_is_not_adopted_migrated_marked_or_dropped(scenario):
    scenario.admin.target = (999, 900, "another-operation")
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_TARGET_ALREADY_EXISTS"):
        prepare.prepare()
    assert scenario.admin.target == (999, 900, "another-operation")
    assert scenario.calls == ["admin_connect"]
    assert all(
        not query.startswith(("CREATE", "COMMENT", "DROP"))
        for query, _ in scenario.admin.statements
    )


@pytest.mark.parametrize(
    "phase,code",
    [
        ("create", "CURRENT_LOCAL_CREATE_UNCONFIRMED"),
        ("marker", "CURRENT_LOCAL_MARKER_UNCONFIRMED"),
        ("migration", "CURRENT_LOCAL_MIGRATION_UNCONFIRMED"),
        ("close", "CURRENT_LOCAL_CONNECTION_CLOSE_UNCONFIRMED"),
    ],
)
def test_lost_acknowledgement_retains_target_and_receipt_and_never_retries(
    scenario, monkeypatch, phase, code
):
    if phase == "migration":

        def unconfirmed(*args):
            scenario.calls.append("migration_server_may_have_committed")
            raise RuntimeError(SECRET)

        monkeypatch.setattr(prepare, "_migrate", unconfirmed)
    else:
        setattr(scenario.admin, f"{phase}_error", True)
    with pytest.raises(prepare.PrepareRejected, match=code):
        prepare.prepare()
    assert scenario.admin.target is not None and scenario.admin.closed
    saved = scenario.receipt.read_text()
    assert SECRET not in saved
    receipt = json.loads(saved)
    assert receipt["status"] == "unconfirmed" and receipt["reason_code"] == code
    assert receipt["target_disposition"] == "retained_never_dropped"
    assert not receipt["services_started"] and not receipt["database_drop_performed"]
    if phase == "create":
        assert receipt["creation_outcome"] == "unconfirmed" and "database_oid" not in receipt
    if phase == "migration":
        assert receipt["creation_outcome"] == "acknowledged"
        assert receipt["migration_outcome"] == "unconfirmed"
    statements = list(scenario.admin.statements)
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_RECEIPT_ALREADY_EXISTS"):
        prepare.prepare()
    assert scenario.admin.statements == statements and scenario.receipt.read_text() == saved


def test_failed_durable_create_intent_prevents_create(scenario, monkeypatch):
    checkpoint = prepare._Receipt.checkpoint

    def fail_intent(self, stage, **values):
        if stage == "create_intent":
            raise OSError(SECRET)
        return checkpoint(self, stage, **values)

    monkeypatch.setattr(prepare._Receipt, "checkpoint", fail_intent)
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_PREPARATION_UNCONFIRMED"):
        prepare.prepare()
    assert scenario.admin.target is None and scenario.admin.closed
    assert not any(query.startswith("CREATE") for query, _ in scenario.admin.statements)


@pytest.mark.parametrize(
    "identity",
    [
        ("postgres", "laicai", "127.0.0.1", 15432, True),
        ("postgres", "laicai", "127.0.0.1", 15432, 0),
        ("postgres", "postgres", "127.0.0.1", 15432, 900),
        ("postgres", "laicai", "127.0.0.1/32", 15432, 900),
        ("laicai_local_20261019", "laicai", "127.0.0.1", 15432, 900),
        None,
    ],
)
def test_actual_admin_identity_mismatch_prevents_create(scenario, identity):
    scenario.admin.identity = identity
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_ADMIN_IDENTITY_MISMATCH"):
        prepare.prepare()
    assert scenario.admin.target is None and scenario.admin.closed


class Target:
    def __init__(self, *, empty=False):
        from laicai.market.catalog import configured_instruments

        self.identity = (prepare.TARGET, 1200, 900, "owned-marker")
        names = [
            "alembic_version",
            "instruments",
            "platform_metadata",
            "platform_task_source_capture",
            "procrastinate_jobs",
        ]
        self.tables = [] if empty else sorted(names + [f"empty_{n}" for n in range(48)])
        self.counts = {name: 0 for name in self.tables}
        self.counts.update(
            {
                "alembic_version": 1,
                "instruments": 2,
                "platform_metadata": 1,
                "platform_task_source_capture": 1,
            }
        )
        self.head = [(prepare.HEAD,)]
        self.metadata = [("queue_schema_version", version("procrastinate"))]
        self.instruments = sorted(
            (item.model_dump(mode="json") for item in configured_instruments()),
            key=lambda item: item["id"],
        )
        self.capture = [(True, "platform-task-source/v1", datetime.now(UTC))]
        self.closed = False

    def execute(self, query):
        text = query if isinstance(query, str) else query.as_string()
        if text.startswith("SELECT current_database(),oid,"):
            return Rows([self.identity])
        if text.startswith("SELECT tablename "):
            return Rows([(name,) for name in self.tables])
        if text.startswith("SELECT count(*) FROM public."):
            return Rows([(self.counts[text.split('"')[1]],)])
        if text == "SELECT version_num FROM alembic_version":
            return Rows(self.head)
        if text == "SELECT key,value FROM platform_metadata":
            return Rows(self.metadata)
        if text.startswith("SELECT to_jsonb(i)"):
            return Rows([(item,) for item in self.instruments])
        if text.startswith("SELECT singleton,contract,started_at"):
            return Rows(self.capture)
        raise AssertionError("unexpected offline target SQL")

    def close(self):
        self.closed = True


def verify_target(monkeypatch, target, *, empty=False):
    monkeypatch.setattr(prepare, "_connect", lambda settings: target)
    return prepare._verify_target(object(), (1200, 900, None), "owned-marker", empty=empty)


def test_before_and_after_proofs_are_identity_bound_and_accept_only_bootstrap_rows(monkeypatch):
    empty = Target(empty=True)
    assert verify_target(monkeypatch, empty, empty=True) == {"public_tables_before": 0}
    assert empty.closed
    target = Target()
    result = verify_target(monkeypatch, target)
    assert result["public_tables_after"] == 53 and result["business_tables_empty"]
    assert result["table_counts"]["platform_task_source_capture"] == 1
    assert result["queue_jobs"] == 0 and not result["source_collection_started"]
    assert target.closed


@pytest.mark.parametrize(
    "change,code",
    [
        ("identity", "CURRENT_LOCAL_TARGET_IDENTITY_MISMATCH"),
        ("table_count", "CURRENT_LOCAL_SCHEMA_INVALID"),
        ("duplicate_table", "CURRENT_LOCAL_SCHEMA_INVALID"),
        ("job", "CURRENT_LOCAL_BUSINESS_NOT_EMPTY"),
        ("count_bool", "CURRENT_LOCAL_BUSINESS_NOT_EMPTY"),
        ("head", "CURRENT_LOCAL_SCHEMA_INVALID"),
        ("metadata", "CURRENT_LOCAL_QUEUE_SCHEMA_INVALID"),
        ("catalog", "CURRENT_LOCAL_CATALOG_INVALID"),
        ("capture_naive", "CURRENT_LOCAL_CAPTURE_BOOTSTRAP_INVALID"),
        ("capture_future", "CURRENT_LOCAL_CAPTURE_BOOTSTRAP_INVALID"),
    ],
)
def test_current_proof_fails_closed_and_always_closes_connection(monkeypatch, change, code):
    target = Target()
    if change == "identity":
        target.identity = (prepare.TARGET, 1201, 900, "owned-marker")
    elif change == "table_count":
        target.tables.pop()
    elif change == "duplicate_table":
        target.tables[-1] = target.tables[0]
    elif change == "job":
        target.counts["procrastinate_jobs"] = 1
    elif change == "count_bool":
        target.counts["instruments"] = True
    elif change == "head":
        target.head = [("0032",)]
    elif change == "metadata":
        target.metadata = [("queue_schema_version", "unknown")]
    elif change == "catalog":
        target.instruments[0]["capabilities"]["research"]["status"] = "available"
    elif change == "capture_naive":
        target.capture = [(True, "platform-task-source/v1", datetime.now())]
    else:
        target.capture = [(True, "platform-task-source/v1", datetime.now(UTC) + timedelta(days=1))]
    with pytest.raises(prepare.PrepareRejected, match=code):
        verify_target(monkeypatch, target)
    assert target.closed


def test_zero_table_precondition_rejects_even_one_preexisting_table(monkeypatch):
    target = Target()
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_TARGET_NOT_EMPTY"):
        verify_target(monkeypatch, target, empty=True)
    assert target.closed


@pytest.mark.parametrize(
    "outcome", ["success", "nonzero", "timeout", "cleanup_error", "spawn_error"]
)
def test_migration_runs_only_normal_module_with_private_closed_environment(
    monkeypatch, tmp_path, outcome
):
    admin, target = prepare._settings()
    monkeypatch.setenv("UNRELATED_SECRET", SECRET)
    for flag in FLAGS:
        monkeypatch.setenv(f"LAICAI_{flag}_ENABLED", "1")
    seen = {}

    class Child:
        killed = False
        waits = []

        def wait(self, *, timeout):
            self.waits.append(timeout)
            if timeout == 60 and outcome in {"timeout", "cleanup_error"}:
                raise subprocess.TimeoutExpired("private", timeout, output=SECRET)
            return 7 if outcome == "nonzero" else 0

        def poll(self):
            return None if outcome in {"timeout", "cleanup_error"} else 7

        def kill(self):
            self.killed = True
            if outcome == "cleanup_error":
                raise RuntimeError(SECRET)

    child = Child()

    def popen(command, **kwargs):
        seen.update(command=command, **kwargs)
        if outcome == "spawn_error":
            raise RuntimeError(SECRET)
        return child

    monkeypatch.setattr(prepare.subprocess, "Popen", popen)
    if outcome == "success":
        prepare._migrate(target, tmp_path, (Path("base-python"), Path("venv-purelib")))
    else:
        with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_MIGRATION_UNCONFIRMED"):
            prepare._migrate(target, tmp_path, (Path("base-python"), Path("venv-purelib")))
    assert seen["command"][:6] == ["base-python", "-I", "-S", "-X", "utf8", "-c"]
    assert seen["command"][-1] == "venv-purelib"
    assert "run_module('laicai.platform.migrate'" in seen["command"][6]
    assert all(SECRET not in part for part in seen["command"])
    assert seen["cwd"] == tmp_path / "backend"
    assert seen["stdin"] == seen["stdout"] == seen["stderr"] == subprocess.DEVNULL
    environment = seen["env"]
    assert SECRET not in repr(environment)
    assert "UNRELATED_SECRET" not in environment and prepare.ADMIN_ENV not in environment
    assert make_url(environment["LAICAI_DATABASE_URL"]).database == prepare.TARGET
    assert make_url(admin.require_database_url()).database == "postgres"
    assert all(environment[f"LAICAI_{flag}_ENABLED"] == "0" for flag in FLAGS)
    assert child.killed == (outcome in {"timeout", "cleanup_error"})


def test_installation_rejects_non_repository_interpreter_before_reserving_receipt(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(prepare.sys, "executable", str(tmp_path / "other-python.exe"))
    with pytest.raises(prepare.PrepareRejected, match="CURRENT_LOCAL_VENV_REQUIRED"):
        prepare._installation(tmp_path)
    assert not (tmp_path / "artifacts").exists()
