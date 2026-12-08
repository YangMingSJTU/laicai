"""Offline-only current dividend acceptance gates, oracles and cleanup doubles."""

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import current_worker_dividend_acceptance as acceptance
import pytest
from process_database_support import RedactedEnvironment
from sqlalchemy.engine import make_url

from laicai.execution import kernel


@pytest.fixture
def opted_in(monkeypatch):
    monkeypatch.setattr(acceptance, "SCHEMA_REVISION", acceptance.HEAD)
    for flag in acceptance.FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.setenv(
        acceptance.ADMIN_VARIABLE,
        "postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/"
        "laicai_test_worker_dividend_admin",
    )


@pytest.mark.parametrize("guard_count", [106, 107, 108, 109, 111, 112, 113])
def test_identity_requires_all_current_protection_triggers(monkeypatch, opted_in, guard_count):
    name = "laicai_test_process_" + "a" * 32
    row = [name, 123, "laicai", "laicai", "laicai-process-smoke-owner:" + "b" * 32]
    guards = [("table", f"guard_{index}", "O", "ddl", "function") for index in range(guard_count)]

    class Reading:
        def execute(self, _statement):
            return SimpleNamespace(one=lambda: row, all=lambda: guards)

        def scalars(self, _statement):
            return SimpleNamespace(all=lambda: [acceptance.HEAD])

        def scalar(self, statement):
            return 72 if "count(*)" in str(statement) else None

    @contextmanager
    def reading(_engine):
        yield Reading()

    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance, "database_health", lambda _: SimpleNamespace(status="ready"))
    monkeypatch.setattr(acceptance, "assert_worker_safe", lambda _: None)
    engine = SimpleNamespace(
        url=make_url("postgresql+psycopg://laicai:private-sentinel@127.0.0.1:15432/" + name)
    )
    if guard_count == 112:
        result = acceptance.identity(engine)
        assert result["schema_revision"] == "0048_stock_share_evidence"
        assert result["table_count"] == 72 and result["trigger_count"] == 112
    else:
        with pytest.raises(acceptance.AcceptanceRejected, match="IDENTITY_INVALID"):
            acceptance.identity(engine)


@pytest.mark.parametrize("flag", acceptance.FLAGS)
def test_no_opt_in_creates_nothing(monkeypatch, tmp_path, flag):
    for name in acceptance.FLAGS:
        monkeypatch.setenv(name, "1")
    monkeypatch.delenv(flag)
    monkeypatch.setattr(acceptance, "source_settings", lambda: pytest.fail("admin"))
    with pytest.raises(acceptance.AcceptanceRejected, match="OPT_IN_REQUIRED"):
        acceptance.run_acceptance(tmp_path / "absent")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("args,code", [([], 2), (["--help"], 0), (["--unknown"], 2)])
def test_explicit_command_before_resources(monkeypatch, args, code):
    monkeypatch.setattr(acceptance, "run_acceptance", lambda *_: pytest.fail("resources"))
    monkeypatch.setattr(acceptance, "source_settings", lambda: pytest.fail("admin"))
    assert acceptance.main(args) == code


def test_parent_poll_logging_keeps_safe_sink_but_not_per_select_info_noise(monkeypatch):
    events = []
    monkeypatch.setattr(acceptance, "configure_safe_logging", lambda: events.append("safe-sink"))
    monkeypatch.setattr(
        acceptance,
        "logging",
        SimpleNamespace(
            WARNING=30,
            getLogger=lambda name: SimpleNamespace(
                setLevel=lambda level: events.append((name, level))
            ),
        ),
    )
    acceptance.configure_coordinator_logging()
    assert events == ["safe-sink", ("sqlalchemy.engine", 30)]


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
def test_exact_private_admin_placeholder_only(monkeypatch, opted_in, change):
    url = make_url(acceptance.os.environ[acceptance.ADMIN_VARIABLE]).set(**change)
    monkeypatch.setenv(acceptance.ADMIN_VARIABLE, url.render_as_string(hide_password=False))
    with pytest.raises(acceptance.AcceptanceRejected, match="ADMIN_TARGET_INVALID") as caught:
        acceptance.source_settings()
    assert "private-sentinel" not in str(caught.value)


def test_all_external_gates_closed(monkeypatch, opted_in):
    for name in (
        "MARKET_COLLECTION",
        "FUND_DISTRIBUTIONS",
        "FUND_PROFILES",
        "FUND_CASH_SOURCES",
        "STOCK_PROFILES",
        "INCIDENT_MONITOR",
    ):
        monkeypatch.setenv(f"LAICAI_{name}_ENABLED", "1")
    settings = acceptance.source_settings()
    assert settings.static_dir is None
    assert not any(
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
    )
    assert "private-sentinel" not in repr(settings)


def _account(role):
    wanted = acceptance.EXPECTED[role]
    return {
        "data_mode": "fixture",
        "instrument_id": "TEST:DIVIDEND",
        "currency": "CNY",
        "cash": wanted["cash"],
        "fees": wanted["fees"],
        "frozen_cash": "0",
        "orders": [{"id": role, "status": "filled", "filled_quantity": wanted["quantity"]}],
        "positions": [{"quantity": wanted["quantity"], "cost": wanted["cost"]}],
    }


@pytest.mark.parametrize("role", acceptance.ROLES)
def test_full_money_oracle_is_independent(role):
    acceptance.validate_amounts(_account(role), role, role)


@pytest.mark.parametrize("role", acceptance.ROLES)
@pytest.mark.parametrize(
    "field,value",
    [
        ("cash", "0"),
        ("fees", "60"),
        ("frozen_cash", "1"),
        ("data_mode", "real"),
        ("instrument_id", "XSHG:510300"),
        ("currency", "USD"),
        ("positions", []),
        ("orders", []),
    ],
)
def test_wrong_totals_or_scope_rejected(role, field, value):
    account = _account(role)
    account[field] = value
    with pytest.raises(acceptance.AcceptanceRejected, match="FINANCIAL_ORACLE_MISMATCH"):
        acceptance.validate_amounts(account, role, role)


def _dividend(role):
    now = datetime(2026, 10, 20, 13, 8, 3, tzinfo=UTC)
    event = kernel.Dividend(
        "dividend-test",
        "TEST:DIVIDEND",
        "CNY",
        now - timedelta(days=4),
        now - timedelta(days=3),
        now - timedelta(days=2),
        now - timedelta(days=1),
        Decimal(1),
        Decimal("0.1"),
        Decimal("0.01"),
    )
    quantity = Decimal(acceptance.EXPECTED[role]["quantity"])
    wanted = acceptance.CLAIMS[role]
    account = kernel.Account(
        "test-account",
        "CNY",
        Decimal(100000),
        now - timedelta(days=5),
        events=(
            kernel.Event(
                "buy",
                "fill",
                now - timedelta(days=4),
                now - timedelta(days=4),
                instrument_id="TEST:DIVIDEND",
                quantity=quantity,
                cash=-Decimal(acceptance.EXPECTED[role]["cost"]),
                cost=Decimal(acceptance.EXPECTED[role]["cost"]),
            ),
            kernel.Event(
                "dividend:dividend-test:record",
                "dividend_record",
                event.record_at,
                now,
                instrument_id=event.instrument_id,
            ),
            kernel.Event(
                "dividend:dividend-test:accrue",
                "dividend_receivable",
                event.ex_at,
                now,
                claim_id="dividend:dividend-test",
                receivable=Decimal(wanted["gross"]),
                payable=Decimal(wanted["tax"]),
            ),
            kernel.Event(
                "dividend:dividend-test:pay",
                "dividend_payment",
                event.pay_at,
                now,
                claim_id="dividend:dividend-test",
                cash=Decimal(wanted["net"]),
                receivable=-Decimal(wanted["gross"]),
                payable=-Decimal(wanted["tax"]),
            ),
        ),
        entitlements=(kernel.Entitlement(event, quantity),),
    )
    return account, {"action_id": event.action_id}, now


@pytest.mark.parametrize("role", acceptance.ROLES)
def test_record_event_zero_quantity_and_entitlement_full_quantity_are_both_correct(role):
    account, descriptor, _ = _dividend(role)
    assert account.events[1].quantity == 0
    acceptance.validate_dividend_events(account, role, descriptor)


@pytest.mark.parametrize(
    "kind", ["entitlement", "record_quantity", "gross", "tax", "net", "missing", "duplicate"]
)
def test_dividend_oracle_rejects_bad_entitlement_or_cash(kind):
    from dataclasses import replace

    account, descriptor, _ = _dividend("strategy")
    events = list(account.events)
    if kind == "entitlement":
        account = replace(
            account, entitlements=(replace(account.entitlements[0], quantity=Decimal(0)),)
        )
    elif kind == "record_quantity":
        events[1] = replace(events[1], quantity=Decimal(300))
    elif kind == "gross":
        events[2] = replace(events[2], receivable=Decimal(301))
    elif kind == "tax":
        events[2] = replace(events[2], payable=Decimal(31))
    elif kind == "net":
        events[3] = replace(events[3], cash=Decimal(300))
    elif kind == "missing":
        events.pop(1)
    else:
        events.append(events[1])
    account = replace(account, events=tuple(events))
    with pytest.raises(acceptance.AcceptanceRejected, match="FINANCIAL_ORACLE_MISMATCH"):
        acceptance.validate_dividend_events(account, "strategy", descriptor)


def _facts():
    started = datetime(2026, 10, 20, 13, 8, tzinfo=UTC)
    # Legal actual T18A pattern: transaction timestamp precedes application time.
    recorded = started.replace(second=3, microsecond=844236)
    processed = started.replace(second=3, microsecond=922499)
    descriptor = {"action_id": "dividend-test", "action_terms_hash": "a" * 64}
    facts = [
        SimpleNamespace(
            operation="action",
            processed_at=processed,
            recorded_at=recorded,
            payload={
                "phase": phase,
                "action_key": descriptor["action_id"],
                "terms_hash": descriptor["action_terms_hash"],
                "receipt": {"recorded_at": (processed - timedelta(milliseconds=1)).isoformat()},
            },
        )
        for phase in ("record", "accrue", "pay")
    ]
    return facts, descriptor, started, started + timedelta(seconds=5)


def test_actual_transaction_time_may_precede_application_processing_time():
    facts, descriptor, started, end = _facts()
    assert facts[0].recorded_at < facts[0].processed_at
    assert (
        acceptance.validate_action_facts(facts, descriptor, started_at=started, observed_at=end)
        == facts
    )


@pytest.mark.parametrize(
    "kind",
    [
        "duplicate",
        "missing",
        "wrong_action",
        "wrong_terms",
        "preprocessed",
        "prerecorded",
        "future",
        "future_receipt",
    ],
)
def test_action_phase_identity_and_actual_time_bounds(kind):
    facts, descriptor, started, end = _facts()
    if kind == "duplicate":
        facts.append(facts[-1])
    elif kind == "missing":
        facts.pop()
    elif kind == "wrong_action":
        facts[0].payload["action_key"] = "other"
    elif kind == "wrong_terms":
        facts[0].payload["terms_hash"] = "b" * 64
    elif kind == "preprocessed":
        facts[0].processed_at = started - timedelta(microseconds=1)
    elif kind == "prerecorded":
        facts[0].recorded_at = started - timedelta(microseconds=1)
    elif kind == "future":
        facts[0].recorded_at = end + timedelta(microseconds=1)
    else:
        facts[0].payload["receipt"]["recorded_at"] = (end + timedelta(seconds=1)).isoformat()
    with pytest.raises(acceptance.AcceptanceRejected, match="ACTION_(FACT|TIME)_INVALID"):
        acceptance.validate_action_facts(facts, descriptor, started_at=started, observed_at=end)


def test_closed_failure_metadata_never_prints_exception_or_credentials():
    error = RuntimeError("postgresql://private-sentinel@host/sql SELECT secret")
    assert "private-sentinel" not in json.dumps(acceptance.safe_failure(error))
    assert (
        acceptance.safe_failure(acceptance.AcceptanceRejected("DIVIDEND_SCAN_INVALID"))["code"]
        == "DIVIDEND_SCAN_INVALID"
    )
    assert (
        acceptance.safe_failure(acceptance.AcceptanceRejected("private-sentinel"))["code"]
        == "DIVIDEND_ACCEPTANCE_FAILED"
    )


def _pipeline(monkeypatch, tmp_path, *, fail=None):
    events = []
    (tmp_path / "artifacts").mkdir()
    monkeypatch.setattr(acceptance, "ROOT", tmp_path)
    monkeypatch.setattr(acceptance, "require_opt_in", lambda: None)
    monkeypatch.setattr(acceptance, "source_settings", lambda: object())
    monkeypatch.setattr(acceptance.common, "check_runtime_window", lambda *_a, **_kw: None)
    monkeypatch.setattr(acceptance.fixture_module, "scenario", lambda *_: object())
    monkeypatch.setattr(
        acceptance.fixture_module, "synthetic_times", lambda _: {"next_close": "future"}
    )
    descriptor = {
        "expected": deepcopy(acceptance.EXPECTED),
        "synthetic_times": {"next_close": "future"},
    }

    @contextmanager
    def database(_, *, preserve_on_error_codes):
        events.append("database-created")
        try:
            yield SimpleNamespace(settings=object())
        except BaseException as error:
            events.append(
                "database-retained"
                if getattr(error, "code", None) in preserve_on_error_codes
                else "database-dropped"
            )
            if fail == "context_cleanup":
                raise RuntimeError("private-sentinel") from None
            raise
        else:
            if fail == "context_cleanup":
                raise RuntimeError("private-sentinel")
            events.append("database-dropped")

    @contextmanager
    def transaction():
        events.append("transaction-enter")
        yield object()
        if fail in ("commit", "commit_diagnostic"):
            raise RuntimeError("private-sentinel")
        events.append("transaction-committed")

    @contextmanager
    def reading(_):
        yield object()

    monkeypatch.setattr(acceptance, "isolated_process_database", database)
    monkeypatch.setattr(acceptance, "external_sources_disabled", lambda: reading(None))
    monkeypatch.setattr(
        acceptance, "create_database_engine", lambda _: SimpleNamespace(begin=transaction)
    )
    monkeypatch.setattr(acceptance, "identity", lambda *_: {"schema_revision": acceptance.HEAD})
    monkeypatch.setattr(acceptance.fixture_module, "prepare_submitted", lambda *_: descriptor)
    monkeypatch.setattr(acceptance.fixture_module, "seal_after_commit", lambda *_: descriptor)
    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance, "financial_snapshot", lambda *_a, **_kw: {"initial": "pending"})
    monkeypatch.setattr(acceptance.accounts, "environment_manifest", lambda: {"code": "current"})
    monkeypatch.setattr(acceptance, "checked_child_environment", lambda *_: RedactedEnvironment())

    def workers(*_args):
        events.append("workers")
        if fail in ("unknown_exit", "body"):
            raise acceptance.WorkerProcessError(
                "CURRENT_WORKER_CLEANUP_UNCONFIRMED"
                if fail == "unknown_exit"
                else "CURRENT_WORKER_BODY_FAILED"
            )
        return {"final": {"cash": "correct"}, "cycles": [{"run_id": "first"}, {"run_id": "second"}]}

    def dispose(_):
        events.append("engine-disposed")
        if fail == "dispose_raise":
            raise RuntimeError("private-sentinel")
        return fail != "dispose_false"

    monkeypatch.setattr(acceptance, "run_workers", workers)
    monkeypatch.setattr(acceptance, "_dispose", dispose)
    original_stage = acceptance.stage

    def stage(path, receipt, name):
        if fail in ("diagnostic", "commit_diagnostic") and name == "database_cleanup":
            raise OSError("private-sentinel")
        return original_stage(path, receipt, name)

    monkeypatch.setattr(acceptance, "stage", stage)
    return tmp_path / "artifacts" / "new", events


def test_coordinator_mock_success_after_owned_context_cleanup_only(monkeypatch, tmp_path):
    output, events = _pipeline(monkeypatch, tmp_path)
    result = acceptance.run_acceptance(output)
    assert result["status"] == "passed" and result["owned_database_removed"] is True
    assert events[-2:] == ["engine-disposed", "database-dropped"]
    assert "private-sentinel" not in (output / "receipt.json").read_text()


@pytest.mark.parametrize("kind", ["commit", "unknown_exit", "dispose_false", "dispose_raise"])
def test_unknown_state_preserves_owned_database(monkeypatch, tmp_path, kind):
    output, events = _pipeline(monkeypatch, tmp_path, fail=kind)
    result = acceptance.run_acceptance(output)
    assert result["status"] == "failed" and result["database_cleanup_confirmed"] is False
    assert "database-retained" in events and "database-dropped" not in events
    assert "private-sentinel" not in (output / "receipt.json").read_text()


def test_body_failure_after_confirmed_worker_exit_can_confirm_normal_drop(monkeypatch, tmp_path):
    output, events = _pipeline(monkeypatch, tmp_path, fail="body")
    result = acceptance.run_acceptance(output)
    assert result["status"] == "failed"
    assert result["database_cleanup_confirmed"] is True and result["owned_database_removed"] is True
    assert events[-2:] == ["engine-disposed", "database-dropped"]


def test_cleanup_manager_failure_cannot_claim_removed(monkeypatch, tmp_path):
    output, _ = _pipeline(monkeypatch, tmp_path, fail="context_cleanup")
    result = acceptance.run_acceptance(output)
    assert result["status"] == "failed" and result["database_cleanup_confirmed"] is None
    assert "owned_database_removed" not in result


def test_diagnostic_write_failure_still_disposes_and_drops(monkeypatch, tmp_path):
    output, events = _pipeline(monkeypatch, tmp_path, fail="diagnostic")
    result = acceptance.run_acceptance(output)
    assert result["status"] == "failed" and result["database_cleanup_confirmed"] is True
    assert events[-2:] == ["engine-disposed", "database-dropped"]


def test_manifest_closed_hash_and_fixture_contract_before_database(monkeypatch, opted_in, tmp_path):
    monkeypatch.setattr(acceptance.accounts, "environment_manifest", lambda: {"code": "current"})
    monkeypatch.setattr(acceptance.fixture_module, "validate_descriptor", lambda _: None)
    value = {
        "contract": acceptance.CONTRACT,
        "identity": {},
        "fixture": {"expected": deepcopy(acceptance.EXPECTED)},
        "financial_environment": {"code": "current"},
        "created_at": "2026-10-20T13:00:00Z",
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    monkeypatch.setenv(acceptance.MANIFEST_HASH, hashlib.sha256(path.read_bytes()).hexdigest())
    assert acceptance.load_manifest(path) == value
    path.write_text("{}", encoding="utf-8")
    with pytest.raises(acceptance.AcceptanceRejected, match="MANIFEST_INVALID"):
        acceptance.load_manifest(path)


def test_diagnostic_failure_cannot_hide_unknown_commit_or_drop_its_database(monkeypatch, tmp_path):
    output, events = _pipeline(monkeypatch, tmp_path, fail="commit_diagnostic")
    result = acceptance.run_acceptance(output)
    assert result["terminal_failure"]["code"] == "DIVIDEND_PREPARATION_COMMIT_UNCONFIRMED"
    assert result["database_cleanup_confirmed"] is False
    assert result["owned_database_retained"] is True
    assert events[-2:] == ["engine-disposed", "database-retained"]


def _workers(monkeypatch, *, duplicate=None, delayed=None):
    clock, events, timeouts = [0.0], [], []
    state = {"cycle": 0}
    monkeypatch.setattr(
        acceptance, "time", SimpleNamespace(monotonic=lambda: clock[0], sleep=lambda _: None)
    )
    monkeypatch.setattr(acceptance, "identity", lambda *_: None)
    monkeypatch.setattr(acceptance, "stage", lambda *_: None)
    monkeypatch.setattr(acceptance, "direct_python_command", lambda *_a, **_kw: ["pinned-child"])

    def enqueue(_):
        state["cycle"] += 1
        clock[0] += 1 if delayed != "queue" else 91
        return f"check-{state['cycle']}"

    @contextmanager
    def worker(*_args, timeout):
        cycle = state["cycle"]
        timeouts.append(timeout)
        events.append(f"start-{cycle}")
        try:
            yield SimpleNamespace(
                pid=101 if duplicate == "pid" else 100 + cycle, check=lambda: None
            )
        finally:
            events.append(f"stop-{cycle}")

    @contextmanager
    def reading(_):
        yield object()

    def snapshot(*_args, **_kwargs):
        cycle = state["cycle"]
        return {
            "run_id": "same" if duplicate == "run_id" else f"run-{cycle}",
            "presence_pid": 11 if duplicate == "presence_pid" else 10 + cycle,
            "health_check_id": "same" if duplicate == "health_check_id" else f"check-{cycle}",
            "records": {"corporate_action": "returned"},
        }

    def financial(*_a, **_kw):
        if delayed == "audit":
            clock[0] = 91
        return {"fixed": "same" if delayed != "changed" or state["cycle"] == 1 else "changed"}

    def stopped(_):
        clock[0] += 1
        events.append("connections-closed")

    monkeypatch.setattr(acceptance, "enqueue_health", enqueue)
    monkeypatch.setattr(acceptance, "owned_worker", worker)
    monkeypatch.setattr(acceptance, "read_session", reading)
    monkeypatch.setattr(acceptance, "process_snapshot", snapshot)
    monkeypatch.setattr(acceptance, "ready_to_audit", lambda *_: True)
    monkeypatch.setattr(acceptance, "financial_snapshot", financial)
    monkeypatch.setattr(acceptance, "wait_stopped", stopped)
    return events, timeouts


def _run_workers(tmp_path):
    receipt = {"identity": {}, "stages": [], "worker_exit_confirmed": None}
    result = acceptance.run_workers(
        object(), SimpleNamespace(settings=object()), {}, tmp_path, receipt, {}
    )
    return result, receipt


def test_two_actual_run_identities_and_shared_remaining_budget(monkeypatch, tmp_path):
    events, timeouts = _workers(monkeypatch)
    result, receipt = _run_workers(tmp_path)
    assert receipt["worker_exit_confirmed"] is True
    assert [c["run_id"] for c in result["cycles"]] == ["run-1", "run-2"]
    assert events == [
        "start-1",
        "stop-1",
        "connections-closed",
        "start-2",
        "stop-2",
        "connections-closed",
    ]
    assert 0 < timeouts[1] < timeouts[0] < 90


@pytest.mark.parametrize("field", ["run_id", "presence_pid", "pid", "health_check_id"])
def test_restart_cannot_reuse_first_process_or_health_identity(monkeypatch, tmp_path, field):
    events, _ = _workers(monkeypatch, duplicate=field)
    with pytest.raises(acceptance.AcceptanceRejected, match="SCAN_INVALID"):
        _run_workers(tmp_path)
    assert events[-1] == "stop-2"


@pytest.mark.parametrize("delayed", ["queue", "audit"])
def test_90_second_budget_rechecked_after_queue_and_after_financial_audit(
    monkeypatch, tmp_path, delayed
):
    events, _ = _workers(monkeypatch, delayed=delayed)
    with pytest.raises(acceptance.AcceptanceRejected, match="FINITE_DEADLINE_EXCEEDED"):
        _run_workers(tmp_path)
    assert events == ([] if delayed == "queue" else ["start-1", "stop-1"])


def test_restart_changed_financial_signature_still_stops_owned_child(monkeypatch, tmp_path):
    events, _ = _workers(monkeypatch, delayed="changed")
    with pytest.raises(acceptance.AcceptanceRejected, match="RESTART_CHANGED_HISTORY"):
        _run_workers(tmp_path)
    assert events[-1] == "stop-2"
