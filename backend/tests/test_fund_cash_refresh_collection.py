"""Offline CLI safety and shared-sweep delegation; no DB/source/service IO."""

import builtins
import json
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs  # noqa: F401
from sqlalchemy.log import InstanceLogger
from sqlalchemy.pool import QueuePool

from laicai.market import fund_cash_collection as cli
from laicai.market import profile_collection as cleanup

pytestmark = pytest.mark.usefixtures("safe_logs")
PRIVATE = "STOCK_CLI_PRIVATE_DSN_PASSWORD_CANARY"
NOW = datetime(2026, 10, 20, 9, tzinfo=UTC)
RESULT = {
    "status": "published",
    "snapshot_id": "a" * 64,
    "receipt_id": "b" * 64,
    "snapshot_created": True,
    "receipt_created": True,
}
FAILED_REASONS = (
    "FUND_CASH_REFRESH_SOURCE_REJECTED",
    "FUND_CASH_REFRESH_ACCESS_WITHDRAWN",
    "FUND_CASH_REFRESH_FAILED",
)


@pytest.fixture
def offline(monkeypatch):
    trace = []
    state = SimpleNamespace(
        enabled=True,
        result=dict(RESULT),
        sweep_error=None,
        dispose_result=True,
        dispose_error=None,
    )
    engine = object()

    def sweep(passed_engine, *, now):
        assert passed_engine is engine and now is NOW
        trace.append("shared-sweep")
        if state.sweep_error is not None:
            raise state.sweep_error
        return state.result

    def create_engine(_settings):
        trace.append("create-engine")
        return engine

    def dispose(passed_engine):
        assert passed_engine is engine
        trace.append("dispose")
        if state.dispose_error is not None:
            raise state.dispose_error
        return state.dispose_result

    monkeypatch.setattr(cli, "_load_runtime", lambda: None)
    monkeypatch.setattr(cli, "sweep", sweep)
    monkeypatch.setattr(cli, "utc_now", lambda: NOW)
    monkeypatch.setattr(
        cli, "Settings", lambda: SimpleNamespace(fund_cash_sources_enabled=state.enabled)
    )
    monkeypatch.setattr(cli, "create_database_engine", create_engine)
    monkeypatch.setattr(cli, "dispose", dispose)
    return SimpleNamespace(trace=trace, state=state, engine=engine)


def _output(capsys):
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err
    assert "Traceback" not in captured.out + captured.err
    return json.loads(captured.out)


def test_unresolved_attempt_is_exit_three_not_collection_success(offline, capsys):
    offline.state.result = {"status": "unconfirmed"}
    assert cli.main(["--once"]) == 3
    assert _output(capsys) == {"status": "unconfirmed"}
    assert offline.trace == ["create-engine", "shared-sweep", "dispose"]


def test_all_in_process_runtime_stdout_is_discarded(offline, monkeypatch, capsys):
    def noisy_sweep(*_a, **_k):
        print(PRIVATE)
        return RESULT

    def noisy_dispose(_engine):
        print(PRIVATE)
        return True

    monkeypatch.setattr(cli, "sweep", noisy_sweep)
    monkeypatch.setattr(cli, "dispose", noisy_dispose)
    assert cli.main(["--once"]) == 0
    assert _output(capsys) == RESULT


@pytest.mark.parametrize("classification_fails", [False, True])
def test_exception_classification_import_stays_silent_and_cannot_escape(
    offline, monkeypatch, capsys, classification_fails
):
    original = builtins.__import__

    def fail_runtime():
        raise RuntimeError(PRIVATE)

    def noisy_import(name, *args, **kwargs):
        if name == "laicai.market.providers.sse_fund_cash_collection":
            print(PRIVATE)
            if classification_fails:
                raise ImportError(PRIVATE)
        return original(name, *args, **kwargs)

    monkeypatch.setattr(cli, "_load_runtime", fail_runtime)
    monkeypatch.setattr(builtins, "__import__", noisy_import)
    assert cli.main(["--once"]) == 1
    assert _output(capsys) == {
        "status": "unconfirmed",
        "reason_code": "FUND_CASH_COLLECTION_UNCONFIRMED",
    }


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["--database", PRIVATE],
        ["--once", PRIVATE],
        ["--once", "--help"],
        ["--help", PRIVATE],
        ["--once", "--force"],
    ],
)
def test_closed_arguments_never_load_runtime_or_echo_input(monkeypatch, capsys, arguments):
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("UNEXPECTED_RUNTIME_LOAD"))
    assert cli.main(arguments) == 2
    assert _output(capsys) == {
        "status": "rejected",
        "reason_code": "FUND_CASH_COMMAND_REQUIRED",
    }


def test_help_is_fixed_text_without_settings_engine_source_or_runtime(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("UNEXPECTED_RUNTIME_LOAD"))
    assert cli.main(["--help"]) == 0
    output = capsys.readouterr()
    assert output.out == (
        "Usage: python -m laicai.market.fund_cash_collection --once "
        "(display only; shared due check; requires LAICAI_FUND_CASH_SOURCES_ENABLED=1)\n"
    )
    assert output.err == ""


@pytest.mark.parametrize("enabled", [False, None, 0, 1, "true", "false"])
def test_default_or_non_boolean_flag_closed_before_engine_or_sweep(offline, capsys, enabled):
    offline.state.enabled = enabled
    assert cli.main(["--once"]) == 2
    assert _output(capsys) == {
        "status": "rejected",
        "reason_code": "FUND_CASH_COLLECTION_DISABLED",
    }
    assert offline.trace == []


def test_single_check_delegates_to_shared_sweep_with_actual_clock_and_no_force(offline):
    assert cli.check_once(offline.engine) == RESULT
    assert offline.trace == ["shared-sweep"]
    assert not hasattr(cli, "collect_and_publish")
    assert set(cli._RUNTIME) == {"Settings", "create_database_engine", "sweep", "dispose"}
    assert cli._RUNTIME["sweep"] == ("laicai.market.fund_cash_refresh", "sweep")


@pytest.mark.parametrize("status", ["busy", "not_due"])
def test_busy_or_not_due_is_a_successful_command_not_a_collection_success(offline, capsys, status):
    offline.state.result = {"status": status}
    assert cli.main(["--once"]) == 0
    assert _output(capsys) == {"status": status}
    assert offline.trace == ["create-engine", "shared-sweep", "dispose"]


@pytest.mark.parametrize("reason", FAILED_REASONS)
def test_controlled_sweep_failures_have_only_closed_failure_output(offline, capsys, reason):
    offline.state.result = {"status": "failed", "reason_code": reason}
    assert cli.main(["--once"]) == 1
    assert _output(capsys) == offline.state.result
    assert offline.trace == ["create-engine", "shared-sweep", "dispose"]


@pytest.mark.parametrize(
    "status,created",
    [("published", True), ("published", False), ("unchanged", False)],
)
def test_only_new_receipted_successes_are_reported_after_sweep_and_cleanup(
    offline, capsys, status, created
):
    offline.state.result = {**RESULT, "status": status, "snapshot_created": created}
    assert cli.main(["--once"]) == 0
    assert _output(capsys) == offline.state.result
    assert offline.trace == ["create-engine", "shared-sweep", "dispose"]


@pytest.mark.parametrize("error", [RuntimeError(PRIVATE), SystemExit(PRIVATE)])
def test_sweep_result_loss_is_unconfirmed_not_classified_as_rollback_or_publish(
    offline, capsys, error
):
    offline.state.sweep_error = error
    assert cli.main(["--once"]) == 1
    assert _output(capsys) == {
        "status": "unconfirmed",
        "reason_code": "FUND_CASH_COLLECTION_UNCONFIRMED",
    }
    assert offline.trace == ["create-engine", "shared-sweep", "dispose"]


@pytest.mark.parametrize("case", ["settings", "engine", "sweep"])
def test_raw_settings_driver_or_sweep_exceptions_never_become_output(
    monkeypatch, offline, capsys, case
):
    def failed(*_args, **_kwargs):
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(
        cli,
        {"settings": "Settings", "engine": "create_database_engine", "sweep": "sweep"}[case],
        failed,
    )
    assert cli.main(["--once"]) == 1
    assert _output(capsys) == {
        "status": "unconfirmed",
        "reason_code": "FUND_CASH_COLLECTION_UNCONFIRMED",
    }
    assert ("dispose" in offline.trace) == (case == "sweep")


@pytest.mark.parametrize(
    "result",
    [
        {"token": PRIVATE},
        {**RESULT, "private": PRIVATE},
        {**RESULT, "snapshot_id": PRIVATE},
        {**RESULT, "receipt_id": "a" * 63},
        {**RESULT, "snapshot_created": 1},
        {**RESULT, "receipt_created": "true"},
        {**RESULT, "receipt_created": False},
        {**RESULT, "status": "unchanged"},
        {**RESULT, "status": "scheduled"},
        {**RESULT, "status": "failed"},
        {**RESULT, "status": None},
        {"status": "busy", "snapshot_id": "a" * 64},
        {"status": "not_due", "reason_code": PRIVATE},
        {"status": "failed"},
        {"status": "failed", "reason_code": PRIVATE},
        {"status": "failed", "reason_code": "PROFILE_REFRESH_FAILED"},
        {"status": "failed", "reason_code": FAILED_REASONS[0], "private": PRIVATE},
        {"status": "published"},
        None,
        [PRIVATE],
    ],
)
def test_nonclosed_sweep_result_never_prints_raw_payload(offline, capsys, result):
    offline.state.result = result
    assert cli.main(["--once"]) == 1
    assert _output(capsys) == {
        "status": "unconfirmed",
        "reason_code": "FUND_CASH_COLLECTION_UNCONFIRMED",
    }
    assert offline.trace[-1] == "dispose"


@pytest.mark.parametrize("result", [None, {"status": "busy", "private": PRIVATE}])
def test_direct_check_does_not_return_unvalidated_result_to_acceptance(offline, result):
    offline.state.result = result
    with pytest.raises(ValueError):
        cli.check_once(offline.engine)


@pytest.mark.parametrize(
    "result",
    [
        RESULT,
        {"status": "not_due"},
        {"status": "busy"},
        {"status": "failed", "reason_code": FAILED_REASONS[0]},
    ],
)
def test_cleanup_false_cannot_claim_success_skip_or_rollback(offline, capsys, result):
    offline.state.result = result
    offline.state.dispose_result = False
    assert cli.main(["--once"]) == 1
    assert _output(capsys) == {
        "status": "unconfirmed",
        "reason_code": "FUND_CASH_CLEANUP_UNCONFIRMED",
    }
    assert offline.trace == ["create-engine", "shared-sweep", "dispose"]


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError(PRIVATE),
        SystemExit(PRIVATE),
        KeyboardInterrupt(PRIVATE),
        BaseException(PRIVATE),
    ],
)
def test_unexpected_cleanup_helper_exception_is_static_not_traceback(offline, capsys, error):
    offline.state.dispose_error = error
    assert cli.main(["--once"]) == 1
    assert _output(capsys) == {
        "status": "unconfirmed",
        "reason_code": "FUND_CASH_CLEANUP_UNCONFIRMED",
    }
    assert offline.trace == ["create-engine", "shared-sweep", "dispose"]


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("close_fails", [False, True])
def test_real_sqlalchemy_pool_cleanup_is_witnessed_and_never_prints_raw_exception(
    monkeypatch, offline, capsys, wrapped, close_fails
):
    class Connection:
        def close(self):
            if close_fails:
                raise RuntimeError(PRIVATE)

        def __repr__(self):
            return PRIVATE

    pool = QueuePool(Connection, reset_on_return=None)
    if wrapped:
        pool.logger = InstanceLogger(True, pool.logger.name)
    underlying = pool.logger.logger if wrapped else pool.logger
    handle = pool.connect()
    handle.close()
    capsys.readouterr()  # Discard deliberate echo-pool setup output.
    assert not any(isinstance(item, cleanup._CleanupWitness) for item in underlying.handlers)
    monkeypatch.setattr(
        cli,
        "create_database_engine",
        lambda _settings: SimpleNamespace(pool=pool, dispose=pool.dispose),
    )
    monkeypatch.setattr(cli, "sweep", lambda _engine, **_options: dict(RESULT))
    monkeypatch.setattr(cli, "dispose", cleanup._dispose)
    assert cli.main(["--once"]) == (1 if close_fails else 0)
    assert _output(capsys) == (
        {"status": "unconfirmed", "reason_code": "FUND_CASH_CLEANUP_UNCONFIRMED"}
        if close_fails
        else RESULT
    )
    assert not any(isinstance(item, cleanup._CleanupWitness) for item in underlying.handlers)


def test_runtime_import_failure_occurs_under_safe_logging_without_raw_fallback(monkeypatch, capsys):
    def failed():
        logging.getLogger("stock.cli.import").error(PRIVATE)
        raise ImportError(PRIVATE)

    monkeypatch.setattr(cli, "_load_runtime", failed)
    assert cli.main(["--once"]) == 1
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err and "Traceback" not in captured.err
    assert json.loads(captured.out)["status"] == "unconfirmed"
    assert json.loads(captured.err)["event"] == "process_diagnostic"


def test_logging_bootstrap_failure_is_static_and_does_not_load_runtime(monkeypatch, capsys):
    def failed():
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(cli, "configure_safe_logging", failed)
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("UNEXPECTED_RUNTIME_LOAD"))
    assert cli.main(["--once"]) == 1
    assert _output(capsys) == {
        "status": "unconfirmed",
        "reason_code": "FUND_CASH_LOGGING_UNAVAILABLE",
    }


@pytest.mark.parametrize("dispose_fails", [False, True])
def test_source_exit_unknown_keeps_its_closed_reason_even_if_pool_cleanup_fails(
    offline, capsys, dispose_fails
):
    from laicai.market.providers.sse_fund_cash_collection import CollectionCleanupUnconfirmed

    offline.state.sweep_error = CollectionCleanupUnconfirmed()
    offline.state.dispose_result = not dispose_fails
    assert cli.main(["--once"]) == 3
    expected = {
        "status": "cleanup_unconfirmed",
        "reason_code": "FUND_CASH_COLLECTION_CLEANUP_UNCONFIRMED",
        "child_exit_confirmed": False,
    }
    if dispose_fails:
        expected["database_cleanup_confirmed"] = False
    assert _output(capsys) == expected
    assert offline.trace == ["create-engine", "shared-sweep", "dispose"]
