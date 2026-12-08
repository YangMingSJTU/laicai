"""Offline gates and finite orchestration doubles; no database or Worker launch."""

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import current_worker_confirmation_acceptance as acceptance
import current_worker_confirmation_fixture as fixture
import pytest
from process_database_support import RedactedEnvironment
from sqlalchemy.engine import make_url

from laicai.platform.scan_records import Profile, ScanRecord, encode_profile, encode_record


@pytest.fixture
def opted_in(monkeypatch):
    # These resource-free doubles retain the historical helper's exact head.
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv(
        acceptance.ADMIN_VARIABLE,
        "postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/"
        "laicai_test_worker_confirmation_admin",
    )


@pytest.mark.parametrize("missing", acceptance.FLAGS)
def test_default_never_connects_spawns_or_creates_output(monkeypatch, tmp_path, missing):
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv(missing)
    monkeypatch.setattr(acceptance, "source_settings", lambda: pytest.fail("read admin"))
    with pytest.raises(acceptance.AcceptanceRejected, match="EXPLICIT_OPT_IN_REQUIRED"):
        acceptance.run_acceptance(tmp_path / "not-created")
    assert list(tmp_path.iterdir()) == []


def test_unknown_code_head_is_rejected_without_io(monkeypatch, opted_in):
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", "0034_other")
    with pytest.raises(acceptance.AcceptanceRejected, match="CODE_VERSION_CHANGED"):
        acceptance.require_opt_in()


def test_current_acceptance_and_preparation_pin_the_current_schema(monkeypatch):
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    assert acceptance.HEAD == fixture.HEAD == acceptance.SCHEMA_REVISION
    assert acceptance.HEAD == "0048_stock_share_evidence"
    assert acceptance.accounts.environment_manifest()["contract"] == "forward-account/v8"


@pytest.mark.parametrize(
    "change",
    [
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"database": "laicai_local_20261020"},
        {"database": "laicai_test_process_" + "a" * 32},
        {"query": {"service": "other"}},
    ],
)
def test_admin_is_only_exact_logical_placeholder(monkeypatch, opted_in, change):
    url = make_url(acceptance.os.environ[acceptance.ADMIN_VARIABLE]).set(**change)
    monkeypatch.setenv(acceptance.ADMIN_VARIABLE, url.render_as_string(hide_password=False))
    with pytest.raises(acceptance.AcceptanceRejected, match="ADMIN_TARGET_INVALID") as caught:
        acceptance.source_settings()
    assert "private-sentinel" not in str(caught.value)


def test_all_collection_and_monitor_flags_off_even_under_parent_environment(monkeypatch, opted_in):
    for flag in (
        "MARKET_COLLECTION",
        "FUND_DISTRIBUTIONS",
        "FUND_PROFILES",
        "FUND_CASH_SOURCES",
        "STOCK_PROFILES",
        "INCIDENT_MONITOR",
    ):
        monkeypatch.setenv(f"LAICAI_{flag}_ENABLED", "1")
    settings = acceptance.source_settings()
    assert settings.static_dir is None
    assert not any(
        (
            settings.market_collection_enabled,
            settings.fund_distributions_enabled,
            settings.fund_profiles_enabled,
            settings.fund_cash_sources_enabled,
            settings.stock_profiles_enabled,
            settings.stock_daily_display_enabled,
            settings.incident_monitor_enabled,
        )
    )
    assert "private-sentinel" not in repr(settings)


def _account(role):
    expected = acceptance.EXPECTED[role]
    return {
        "data_mode": "fixture",
        "instrument_id": "TEST:WORKER",
        "currency": "CNY",
        "cash": expected["cash"],
        "fees": expected["fees"],
        "frozen_cash": "0",
        "positions": [{"quantity": expected["quantity"], "cost": expected["cost"]}],
        "orders": [
            {"id": f"{role}-order", "status": "filled", "filled_quantity": expected["quantity"]}
        ],
    }


@pytest.mark.parametrize("role", acceptance.ROLES)
def test_oracle_is_fixed_independent_full_money_not_fixture_report_totals(role):
    acceptance._validate_amounts(_account(role), role, f"{role}-order")


@pytest.mark.parametrize("role", acceptance.ROLES)
@pytest.mark.parametrize(
    "field,value",
    [
        ("cash", "0"),
        ("fees", "0"),
        ("frozen_cash", "1"),
        ("data_mode", "real"),
        ("instrument_id", "XSHG:510300"),
        ("currency", "USD"),
        ("positions", []),
        ("orders", []),
    ],
)
def test_oracle_rejects_wrong_mode_money_currency_or_missing_facts(role, field, value):
    account = _account(role)
    account[field] = value
    with pytest.raises(acceptance.AcceptanceRejected, match="FINANCIAL_ORACLE_MISMATCH"):
        acceptance._validate_amounts(account, role, f"{role}-order")


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "different-order"),
        ("status", "pending"),
        ("filled_quantity", "299"),
    ],
)
def test_oracle_does_not_accept_pending_or_another_order(field, value):
    account = _account("strategy")
    account["orders"][0][field] = value
    with pytest.raises(acceptance.AcceptanceRejected, match="FINANCIAL_ORACLE_MISMATCH"):
        acceptance._validate_amounts(account, "strategy", "strategy-order")


def _manifest(monkeypatch, opted_in, tmp_path, value=None):
    monkeypatch.setattr(acceptance.accounts, "environment_manifest", lambda: {"code": "current"})
    value = value or {
        "contract": acceptance.CONTRACT,
        "identity": {"schema_revision": acceptance.HEAD},
        "fixture": {"expected": deepcopy(acceptance.EXPECTED)},
        "financial_environment": {"code": "current"},
        "created_at": "2026-10-20T10:00:00+00:00",
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setenv(
        "LAICAI_CURRENT_WORKER_MANIFEST_SHA256", hashlib.sha256(path.read_bytes()).hexdigest()
    )
    return path


def test_manifest_requires_exact_parent_digest_before_parsing(monkeypatch, opted_in, tmp_path):
    path = _manifest(monkeypatch, opted_in, tmp_path)
    assert acceptance._load_manifest(path)["contract"] == acceptance.CONTRACT
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_CHANGED"):
        acceptance._load_manifest(path)


@pytest.mark.parametrize("kind", ("extra", "old_environment", "changed_oracle", "array"))
def test_manifest_cannot_relabel_old_environment_or_change_oracle(
    monkeypatch, opted_in, tmp_path, kind
):
    path = _manifest(monkeypatch, opted_in, tmp_path)
    value = json.loads(path.read_text(encoding="utf-8"))
    if kind == "extra":
        value["command"] = "another-module"
    elif kind == "old_environment":
        value["financial_environment"] = {"code": "old"}
    elif kind == "changed_oracle":
        value["fixture"]["expected"]["strategy"]["cash"] = "0"
    else:
        value = []
    path.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setenv(
        "LAICAI_CURRENT_WORKER_MANIFEST_SHA256", hashlib.sha256(path.read_bytes()).hexdigest()
    )
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance._load_manifest(path)


@pytest.mark.parametrize(
    "flag",
    (
        "market_collection_enabled",
        "fund_distributions_enabled",
        "fund_profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_display_enabled",
        "incident_monitor_enabled",
    ),
)
def test_child_refuses_any_external_gate_before_creating_engine(monkeypatch, opted_in, flag):
    settings = dict.fromkeys(
        (
            "market_collection_enabled",
            "fund_distributions_enabled",
            "fund_profiles_enabled",
            "fund_cash_sources_enabled",
            "stock_profiles_enabled",
            "stock_daily_display_enabled",
            "incident_monitor_enabled",
        ),
        False,
    )
    settings.update(static_dir=None)
    settings[flag] = True
    monkeypatch.setattr(acceptance, "_load_manifest", lambda _: {})
    monkeypatch.setattr(acceptance, "Settings", lambda: SimpleNamespace(**settings))
    monkeypatch.setattr(
        acceptance, "create_database_engine", lambda *_: pytest.fail("created engine")
    )
    with pytest.raises(acceptance.AcceptanceRejected, match="EXTERNAL_SOURCES_MUST_BE_OFF"):
        acceptance.worker_fixture(acceptance.ROOT / "artifacts" / "manifest.json")


def _pipeline(monkeypatch, opted_in, tmp_path, *, second_changed=False):
    events = []
    (tmp_path / "artifacts").mkdir()
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "check_runtime_window", lambda *_args, **_kwargs: None)
    fixture = {
        "expected": deepcopy(acceptance.EXPECTED),
        "synthetic_times": {"next_close": (datetime.now(UTC) + timedelta(days=1)).isoformat()},
    }
    lease = SimpleNamespace(settings=object())

    @contextmanager
    def database(_, *, preserve_on_error_codes):
        assert preserve_on_error_codes == acceptance.PRESERVE_ERRORS
        events.append("database-created")
        try:
            yield lease
        finally:
            events.append("database-cleanup")

    @contextmanager
    def connection():
        yield object()

    @contextmanager
    def worker(*_args, **_kwargs):
        cycle = events.count("worker-start") + 1
        assert "worker-stop" in events or cycle == 1
        events.append("worker-start")
        try:
            yield SimpleNamespace(pid=100 + cycle, check=lambda: None)
        finally:
            events.append("worker-stop")

    @contextmanager
    def disabled():
        events.append("sources-off")
        yield

    monkeypatch.setattr(acceptance, "external_sources_disabled", disabled)
    monkeypatch.setattr(acceptance, "isolated_process_database", database)
    monkeypatch.setattr(
        acceptance,
        "create_database_engine",
        lambda _: SimpleNamespace(
            begin=connection, dispose=lambda: events.append("engine-disposed")
        ),
    )
    monkeypatch.setattr(acceptance, "identity", lambda *_: {"schema_revision": acceptance.HEAD})
    monkeypatch.setattr(acceptance, "read_session", lambda _: connection())
    monkeypatch.setattr(acceptance, "prepare_submitted", lambda *_: fixture)
    monkeypatch.setattr(acceptance, "checked_child_environment", lambda *_: RedactedEnvironment())
    monkeypatch.setattr(
        acceptance, "direct_python_command", lambda path: ["closed-child", str(path)]
    )
    monkeypatch.setattr(acceptance, "owned_worker", worker)
    monkeypatch.setattr(acceptance, "wait_stopped", lambda _: events.append("connections-closed"))
    monkeypatch.setattr(acceptance, "_enqueue_health", lambda _: f"check-{len(events)}")
    monkeypatch.setattr(acceptance.accounts, "environment_manifest", lambda: {"code": "current"})

    def snapshot(*_, complete, **_kwargs):
        if not complete:
            return {"stage": "pending"}
        return {
            "stage": "changed"
            if second_changed and events.count("worker-start") == 2
            else "confirmed"
        }

    monkeypatch.setattr(acceptance, "financial_snapshot", snapshot)
    monkeypatch.setattr(
        acceptance,
        "process_snapshot",
        lambda *_args, **_kwargs: {"run_id": str(events.count("worker-start"))},
    )

    # One read-only query is made after a settled process snapshot.
    @contextmanager
    def session(_):
        yield SimpleNamespace(scalar=lambda *_args: False)

    monkeypatch.setattr(acceptance, "read_session", session)
    return tmp_path / "artifacts" / "new-attempt", events


def test_mocked_two_cycles_stop_before_cleanup_and_preserve_financial_signature(
    monkeypatch, opted_in, tmp_path
):
    output, events = _pipeline(monkeypatch, opted_in, tmp_path)
    receipt = acceptance.run_acceptance(output)
    assert receipt["status"] == "passed"
    assert receipt["owned_database_removed"] is True
    assert events.count("worker-start") == events.count("worker-stop") == 2
    assert events.index("sources-off") < events.index("database-created")
    assert events[-2:] == ["engine-disposed", "database-cleanup"]
    assert receipt["cycles"][0]["run_id"] != receipt["cycles"][1]["run_id"]
    assert "private-sentinel" not in (output / "manifest.json").read_text(encoding="utf-8")
    assert "private-sentinel" not in (output / "receipt.json").read_text(encoding="utf-8")


def test_mocked_restart_difference_fails_after_owned_processes_stop(
    monkeypatch, opted_in, tmp_path
):
    output, events = _pipeline(monkeypatch, opted_in, tmp_path, second_changed=True)
    with pytest.raises(acceptance.AcceptanceRejected, match="ACCEPTANCE_FAILED"):
        acceptance.run_acceptance(output)
    receipt = json.loads((output / "receipt.json").read_text(encoding="utf-8"))
    assert receipt["status"] == "failed" and "owned_database_removed" not in receipt
    assert events.count("worker-start") == events.count("worker-stop") == 2
    assert events[-2:] == ["engine-disposed", "database-cleanup"]


def test_artifact_directory_is_new_and_never_overwritten(monkeypatch, opted_in, tmp_path):
    (tmp_path / "artifacts").mkdir()
    output = tmp_path / "artifacts" / "existing"
    output.mkdir()
    (output / "receipt.json").write_text("unchanged", encoding="utf-8")
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "check_runtime_window", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(
        acceptance, "isolated_process_database", lambda _: pytest.fail("created DB")
    )
    with pytest.raises(acceptance.AcceptanceRejected, match="NEW_ARTIFACT_DIRECTORY_REQUIRED"):
        acceptance.run_acceptance(output)
    assert (output / "receipt.json").read_text(encoding="utf-8") == "unchanged"


def _identity_double(monkeypatch):
    name = "laicai_test_process_" + "a" * 32
    state = {
        "row": [name, 12345, "laicai", "laicai", "laicai-process-smoke-owner:" + "b" * 32],
        "revisions": [acceptance.HEAD],
        "retired": None,
        "disabled": 0,
        "table_count": 72,
        "guards": [
            ("simulation_facts", f"guard_{index}", "trigger SQL", "function SQL")
            for index in range(112)
        ],
    }
    engine = SimpleNamespace(url=make_url(f"postgresql+psycopg://laicai:p@127.0.0.1:15432/{name}"))

    def execute(query):
        statement = str(query)
        if "FROM pg_database d" in statement:
            return SimpleNamespace(one=lambda: state["row"])
        if "pg_get_triggerdef" in statement:
            return SimpleNamespace(all=lambda: state["guards"])
        pytest.fail("unexpected identity query")

    def scalar(query):
        statement = str(query)
        if "to_regclass" in statement:
            return state["retired"]
        if "pg_trigger" in statement:
            return state["disabled"]
        if "pg_tables" in statement:
            return state["table_count"]
        pytest.fail("unexpected identity scalar")

    @contextmanager
    def reading(_):
        yield SimpleNamespace(
            execute=execute,
            scalar=scalar,
            scalars=lambda _: SimpleNamespace(all=lambda: state["revisions"]),
        )

    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance, "database_health", lambda _: SimpleNamespace(status="ready"))
    monkeypatch.setattr(acceptance, "assert_worker_safe", lambda _: None)
    return engine, state


@pytest.mark.parametrize(
    "index,value",
    [
        (0, "laicai_local_20261020"),
        (1, True),
        (1, 0),
        (2, "postgres"),
        (3, "postgres"),
        (4, "unowned"),
        (4, None),
    ],
)
def test_actual_identity_rejects_name_oid_owner_user_or_marker(monkeypatch, opted_in, index, value):
    engine, state = _identity_double(monkeypatch)
    state["row"][index] = value
    with pytest.raises(acceptance.AcceptanceRejected, match="DATABASE_IDENTITY_INVALID"):
        acceptance.identity(engine)


@pytest.mark.parametrize(
    "key,value",
    [
        ("revisions", ["0032_fund_profiles"]),
        ("revisions", ["0033_stock_profiles"]),
        ("revisions", ["0041_fund_cash_sources"]),
        ("revisions", ["0043_unknown"]),
        ("revisions", ["0046_forward_simulation"]),
        ("revisions", ["0047_calendar_receipts"]),
        ("revisions", [acceptance.HEAD, "other"]),
        ("retired", "runtime_database_identity"),
        ("disabled", 1),
        ("table_count", 52),
        ("table_count", 53),
        ("table_count", 54),
        ("table_count", 69),
        ("table_count", 70),
        ("table_count", 71),
        ("table_count", 73),
        ("guards", []),
        ("guards", [("table", "guard", "ddl", "function")] * 106),
        ("guards", [("table", "guard", "ddl", "function")] * 109),
        ("guards", [("table", "guard", "ddl", "function")] * 108),
        ("guards", [("table", "guard", "ddl", "function")] * 111),
        ("guards", [("table", "guard", "ddl", "function")] * 113),
    ],
)
def test_current_schema_and_all_guards_are_required(monkeypatch, opted_in, key, value):
    engine, state = _identity_double(monkeypatch)
    state[key] = value
    with pytest.raises(acceptance.AcceptanceRejected, match="DATABASE_IDENTITY_INVALID"):
        acceptance.identity(engine)


def test_recheck_pins_exact_identity_and_trigger_definitions(monkeypatch, opted_in):
    engine, state = _identity_double(monkeypatch)
    initial = acceptance.identity(engine)
    assert acceptance.identity(engine, initial) == initial
    state["guards"][0] = ("simulation_facts", "guard_0", "changed SQL", "function SQL")
    with pytest.raises(acceptance.AcceptanceRejected, match="DATABASE_IDENTITY_CHANGED"):
        acceptance.identity(engine, initial)


def _scan_double():
    at = datetime(2026, 10, 20, 10, 0, tzinfo=UTC)
    profile = Profile("a" * 32, 1, "full", False, False, False, False, False, False, True, at)
    disabled = {
        "market_collection",
        "fund_distributions",
        "fund_profiles",
        "fund_cash_sources",
        "stock_profiles",
        "stock_daily",
    }
    state = {"health": True, "delivered": True, "busy": False, "presence": [123]}
    stored = {acceptance.PROFILE_KEY: encode_profile(profile)}
    for component in acceptance.COVERAGE:
        stored[acceptance.metadata_key(component)] = encode_record(
            ScanRecord(
                profile.run_id,
                profile.cycle,
                "disabled" if component in disabled else "returned",
                None if component in disabled else at,
                None if component in disabled else at,
            )
        )

    def scalar(query, *_args):
        statement = str(query)
        if "worker_checks" in statement:
            return state["health"]
        if "status='succeeded'" in statement:
            return state["delivered"]
        if "status='doing'" in statement:
            return state["busy"]
        pytest.fail("unexpected process query")

    session = SimpleNamespace(
        execute=lambda _: SimpleNamespace(all=lambda: list(stored.items())),
        scalar=scalar,
        scalars=lambda *_args: SimpleNamespace(all=lambda: state["presence"]),
    )
    return session, state, stored, profile, at


def test_scan_uses_exact_complete_v5_generation_with_actual_new_health_delivery():
    session, state, stored, profile, _ = _scan_double()
    result = acceptance.process_snapshot(session, "new-check")
    assert result["run_id"] == profile.run_id
    assert len(result["records"]) == 15
    assert acceptance.process_snapshot(session, "new-check", previous_run=profile.run_id) is None
    del stored[acceptance.PROFILE_KEY]
    stored["worker_scan.v2.profile"] = "old"
    assert acceptance.process_snapshot(session, "new-check") is None
    assert state["presence"] == [123]


@pytest.mark.parametrize("key,value", [("health", False), ("delivered", False), ("busy", True)])
def test_returned_scan_without_completed_new_health_or_idle_queue_is_not_acceptance(key, value):
    session, state, _, _, _ = _scan_double()
    state[key] = value
    assert acceptance.process_snapshot(session, "new-check") is None


@pytest.mark.parametrize("presence", [[], [1, 2]])
def test_exactly_one_live_database_presence_required(presence):
    session, state, _, _, _ = _scan_double()
    state["presence"] = presence
    with pytest.raises(acceptance.AcceptanceRejected, match="SINGLE_PRESENCE_REQUIRED"):
        acceptance.process_snapshot(session, "new-check")


def test_partial_scan_and_mixed_generation_are_not_completed():
    session, _, stored, profile, at = _scan_double()
    key = acceptance.metadata_key("order_confirmation")
    stored[key] = encode_record(ScanRecord(profile.run_id, profile.cycle, "running", at, None))
    assert acceptance.process_snapshot(session, "new-check") is None
    stored[key] = encode_record(ScanRecord("b" * 32, profile.cycle, "returned", at, at))
    with pytest.raises(acceptance.AcceptanceRejected, match="SCAN_GENERATION_MISMATCH"):
        acceptance.process_snapshot(session, "new-check")


def test_audit_uses_plain_select_and_full_reconstruction_not_locking_services(monkeypatch):
    fixture = {
        "strategy_account_id": "account",
        "instrument_id": "TEST:WORKER",
        "release_id": "release",
    }
    row = SimpleNamespace(
        role="strategy",
        instrument_id="TEST:WORKER",
        release_id="release",
        data_mode="fixture",
        created_at=datetime(2026, 10, 20, tzinfo=UTC),
    )
    calls = []
    session = SimpleNamespace(
        get=lambda model, identifier: calls.append((model, identifier)) or row
    )
    monkeypatch.setattr(
        acceptance.accounts,
        "read_account",
        lambda *_args, **_kwargs: pytest.fail("locking read_account"),
    )
    monkeypatch.setattr(
        acceptance.account_exports,
        "load",
        lambda *_args, **_kwargs: pytest.fail("locking export load"),
    )
    monkeypatch.setattr(
        acceptance.accounts, "fixture_gate", lambda *_args, **_kwargs: calls.append("fixture-gate")
    )
    state = object()
    monkeypatch.setattr(acceptance.accounts, "_reconstruct", lambda *_: (state, [], False))
    monkeypatch.setattr(acceptance.accounts, "_summary", lambda *_: {"fully": "replayed"})
    result = acceptance._read_verified(session, fixture, "strategy")
    assert result == (row, state, [], {"fully": "replayed"})
    assert calls == [(acceptance.SimulationAccount, "account"), "fixture-gate"]


@pytest.mark.parametrize(
    "field,value",
    [
        ("role", "benchmark"),
        ("data_mode", "real"),
        ("instrument_id", "TEST:OTHER"),
        ("release_id", "other-release"),
    ],
)
def test_plain_audit_still_enforces_original_role_mode_instrument_and_release(
    monkeypatch, field, value
):
    row = SimpleNamespace(
        role="strategy", instrument_id="TEST:WORKER", release_id="release", data_mode="fixture"
    )
    setattr(row, field, value)
    fixture = {
        "strategy_account_id": "account",
        "instrument_id": "TEST:WORKER",
        "release_id": "release",
    }
    session = SimpleNamespace(get=lambda *_: row)
    monkeypatch.setattr(
        acceptance.accounts, "_reconstruct", lambda *_: pytest.fail("unexpected reconstruction")
    )
    with pytest.raises(acceptance.AcceptanceRejected, match="ACCOUNT_IDENTITY_INVALID"):
        acceptance._read_verified(session, fixture, "strategy")


@pytest.mark.parametrize("remaining", [0, 1, 89, 299])
def test_rollover_window_refuses_without_changing_any_clock(remaining):
    now = datetime(2026, 10, 20, 14, 55, tzinfo=UTC)
    with pytest.raises(acceptance.AcceptanceRejected, match="RUNTIME_WINDOW_TOO_SHORT"):
        acceptance.check_runtime_window(
            (now + timedelta(seconds=remaining)).isoformat(), seconds=300, now=now
        )
    acceptance.check_runtime_window(
        (now + timedelta(seconds=300)).isoformat(), seconds=300, now=now
    )


def test_rollover_preflight_precedes_artifact_creation_and_database_setup(
    monkeypatch, opted_in, tmp_path
):
    monkeypatch.setattr(
        acceptance, "synthetic_times", lambda _: {"next_close": datetime.now(UTC).isoformat()}
    )
    monkeypatch.setattr(
        acceptance, "isolated_process_database", lambda *_args, **_kwargs: pytest.fail("created DB")
    )
    with pytest.raises(acceptance.AcceptanceRejected, match="RUNTIME_WINDOW_TOO_SHORT"):
        acceptance.run_acceptance(tmp_path / "no-output")
    assert list(tmp_path.iterdir()) == []


def test_stopped_process_requires_observed_database_connections_to_close(monkeypatch):
    values = iter([True, False])
    polls = []

    @contextmanager
    def reading(_):
        yield SimpleNamespace(scalar=lambda *_: next(values))

    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance.time, "sleep", lambda value: polls.append(value))
    acceptance.wait_stopped(SimpleNamespace(dispose=lambda: polls.append("parent-pool-closed")))
    assert polls == ["parent-pool-closed", 0.1]


def test_unclosed_connections_fail_with_preserved_database_code_without_termination(monkeypatch):
    ticks = iter([0, 0, 6])
    queries = []

    @contextmanager
    def reading(_):
        assert queries == ["parent-pool-closed"]
        yield SimpleNamespace(scalar=lambda query: queries.append(str(query)) or True)

    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(acceptance.time, "sleep", lambda _: None)
    with pytest.raises(acceptance.AcceptanceRejected, match="CONNECTIONS_NOT_CLOSED") as caught:
        acceptance.wait_stopped(
            SimpleNamespace(dispose=lambda: queries.append("parent-pool-closed"))
        )
    assert caught.value.code in acceptance.PRESERVE_ERRORS
    assert len(queries) == 2 and "terminate" not in queries[1].lower()


def test_cli_bad_arguments_do_not_repeat_values(monkeypatch, opted_in, capsys):
    monkeypatch.setattr(
        acceptance.sys, "argv", ["confirmation", "--unknown", "private-argument-value"]
    )
    assert acceptance.main() == 1
    output = capsys.readouterr()
    assert output.out == "" and output.err == "CURRENT_WORKER_ARGUMENTS_INVALID\n"
