"""Injected CLI checks only: no database, OS guard, source or process IO."""

import json
import logging
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs  # noqa: F401
from sqlalchemy.log import InstanceLogger
from sqlalchemy.pool import QueuePool

from laicai.market import fund_cash_recovery_cli as cli
from laicai.market import profile_collection as cleanup
from laicai.market.fund_cash_recovery_contract import Preview, Rearm, RecoveryRejected
from laicai.market.fund_cash_refresh_contract import EPOCH, next_check_at
from laicai.market.providers._fund_cash_process_guard import GuardCode, GuardRejected

pytestmark = pytest.mark.usefixtures("safe_logs")
PRIVATE = "PRIVATE_DSN_TOKEN_EXCEPTION_CANARY"
NOW = datetime(2026, 10, 23, 10, tzinfo=UTC)
REQUEST = "b" * 32
delta = NOW - EPOCH
MICROS = (delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds
TOKEN = f"v1:{MICROS}:" + "a" * 64
VIEW = {
    "contract": "fund-cash-recovery-preview/v1",
    "created_at": NOW.isoformat(),
    "expires_at": "2026-10-23T10:01:00+00:00",
    "next_attempt_at": "2026-10-23T16:05:00+00:00",
    "token": TOKEN,
}
REARM = {
    "contract": "fund-cash-recovery-rearm/v1",
    "request_id": REQUEST,
    "attempt_id": "a" * 32,
    "started_digest": "c" * 64,
    "approved_at": NOW.isoformat(),
    "next_attempt_at": "2026-10-23T16:05:00+00:00",
    "original_pending_digest": "d" * 64,
    "guard_proof_digest": "e" * 64,
}
COMMANDS = {
    "preview": ["preview"],
    "apply": ["apply", "--token", TOKEN, "--request-id", REQUEST],
    "result": ["result", "--request-id", REQUEST],
}
UNCONFIRMED = {"status": "unconfirmed", "reason_code": "FUND_CASH_RECOVERY_UNCONFIRMED"}
REJECTED = {"status": "rejected", "reason_code": "FUND_CASH_RECOVERY_REJECTED"}
LOAD_RUNTIME = cli._load_runtime


@pytest.fixture
def offline(monkeypatch):
    trace = []
    state = SimpleNamespace(
        enabled=True,
        response={"status": "busy"},
        error=None,
        dispose_result=True,
        dispose_error=None,
    )
    engine = object()

    def operation(name):
        def call(passed, **kwargs):
            assert passed is engine
            trace.append((name, kwargs))
            if state.error is not None:
                raise state.error
            return state.response

        return call

    def create(_settings):
        trace.append("create")
        return engine

    def dispose(passed):
        assert passed is engine
        trace.append("dispose")
        if state.dispose_error is not None:
            raise state.dispose_error
        return state.dispose_result

    monkeypatch.setattr(cli, "_load_runtime", lambda: None)
    monkeypatch.setattr(
        cli, "Settings", lambda: SimpleNamespace(fund_cash_sources_enabled=state.enabled)
    )
    monkeypatch.setattr(cli, "create_database_engine", create)
    monkeypatch.setattr(cli, "dispose", dispose)
    monkeypatch.setattr(cli, "utc_now", lambda: NOW)
    for name in COMMANDS:
        monkeypatch.setattr(cli, name, operation(name))
    for name, value in {
        "Preview": Preview,
        "Rearm": Rearm,
        "RecoveryRejected": RecoveryRejected,
        "GuardRejected": GuardRejected,
        "next_check_at": next_check_at,
    }.items():
        monkeypatch.setattr(cli, name, value)
    return SimpleNamespace(trace=trace, state=state, engine=engine)


def output(capsys):
    captured = capsys.readouterr()
    assert (
        PRIVATE not in captured.out + captured.err
        and "Traceback" not in captured.out + captured.err
    )
    return json.loads(captured.out)


@pytest.mark.parametrize(
    "command,response",
    [
        ("preview", {"status": "preview", "preview": VIEW}),
        ("apply", {"status": "rearmed", "rearm": REARM}),
        ("result", {"status": "rearmed", "rearm": REARM}),
        ("result", {"status": "not_found"}),
        *[(name, {"status": "busy"}) for name in COMMANDS],
    ],
)
def test_closed_commands_delegate_exact_arguments_after_settings_and_dispose(
    offline, capsys, command, response
):
    offline.state.response = deepcopy(response)
    assert cli.main(COMMANDS[command]) == 0
    assert output(capsys) == response
    kwargs = {"now": NOW}
    if command != "preview":
        kwargs["request_id"] = REQUEST
    if command == "apply":
        kwargs["token"] = TOKEN
    assert offline.trace == ["create", (command, kwargs), "dispose"]


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["preview", PRIVATE],
        ["preview", "--force"],
        ["--help", PRIVATE],
        ["--help", "preview"],
        ["result"],
        ["apply"],
        ["result", "--request-id", REQUEST.upper()],
        ["result", "--request-id", REQUEST + "\n"],
        ["apply", "--token", PRIVATE, "--request-id", REQUEST],
        ["apply", "--token", TOKEN, "--request-id", REQUEST, "--database", PRIVATE],
        ["result", "--request-id", REQUEST, "--path", PRIVATE],
        ["--preview"],
        ["result", "--request-id", REQUEST, "--request-id", REQUEST],
    ],
)
def test_invalid_arguments_do_not_load_runtime_or_echo_input(monkeypatch, capsys, arguments):
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("runtime must not load"))
    assert cli.main(arguments) == 2
    assert output(capsys) == {
        "status": "rejected",
        "reason_code": "FUND_CASH_RECOVERY_COMMAND_REQUIRED",
    }


def test_help_does_not_import_runtime_and_explains_unknown_request_query(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("runtime must not load"))
    assert cli.main(["--help"]) == 0
    captured = capsys.readouterr()
    assert (
        "preview" in captured.out and "apply --token TOKEN --request-id LOWER32HEX" in captured.out
    )
    assert "result --request-id LOWER32HEX" in captured.out and "same request-id" in captured.out
    assert (
        "A rearmed result confirms the original future-check intent, "
        "not current source readiness or completion."
    ) in captured.out
    assert captured.err == "" and PRIVATE not in captured.out


@pytest.mark.parametrize("enabled", [False, None, 0, 1, "true", "false"])
@pytest.mark.parametrize("command", ["preview", "apply"])
def test_only_literal_enabled_gate_allows_preview_or_apply(offline, capsys, command, enabled):
    offline.state.enabled = enabled
    assert cli.main(COMMANDS[command]) == 2
    assert output(capsys) == {"status": "rejected", "reason_code": "FUND_CASH_RECOVERY_DISABLED"}
    assert offline.trace == []


def test_result_remains_readable_with_collection_disabled(offline, capsys):
    offline.state.enabled = False
    offline.state.response = {"status": "not_found"}
    assert cli.main(COMMANDS["result"]) == 0
    assert output(capsys) == {"status": "not_found"}
    assert offline.trace[-1] == "dispose"


@pytest.mark.parametrize(
    "error",
    [RuntimeError(PRIVATE), SystemExit(PRIVATE), KeyboardInterrupt(), BaseException(PRIVATE)],
)
def test_ordinary_and_cancellation_outcomes_are_static_unconfirmed(offline, capsys, error):
    offline.state.error = error
    assert cli.main(COMMANDS["apply"]) == 3
    assert output(capsys) == UNCONFIRMED
    assert offline.trace[-1] == "dispose"


@pytest.mark.parametrize(
    "error",
    [
        RecoveryRejected(),
        GuardRejected(GuardCode.IN_USE),
        GuardRejected(GuardCode.IDENTITY_MISMATCH),
    ],
)
def test_known_rejection_is_static_and_never_echoes_dynamic_code(offline, capsys, error):
    offline.state.error = error
    assert cli.main(COMMANDS["apply"]) == 2
    assert output(capsys) == REJECTED


@pytest.mark.parametrize("dispose_error", [None, RuntimeError(PRIVATE), KeyboardInterrupt()])
def test_unknown_guard_cleanup_stays_unconfirmed_over_secondary_disposal(
    offline, capsys, dispose_error
):
    offline.state.error = GuardRejected(GuardCode.CLEANUP_UNCONFIRMED)
    offline.state.dispose_error = dispose_error
    offline.state.dispose_result = False
    assert cli.main(COMMANDS["apply"]) == 3
    assert output(capsys) == UNCONFIRMED


def test_nested_cleanup_unknown_cannot_be_downgraded_by_a_known_rejection(offline, capsys):
    error = RecoveryRejected()
    error.__cause__ = ExceptionGroup("private", [GuardRejected(GuardCode.CLEANUP_UNCONFIRMED)])
    offline.state.error = error
    assert cli.main(COMMANDS["apply"]) == 3
    assert output(capsys) == UNCONFIRMED


@pytest.mark.parametrize(
    "response",
    [
        None,
        [PRIVATE],
        {"status": "busy", "private": PRIVATE},
        {"status": "preview", "preview": {**VIEW, "private": PRIVATE}},
        {"status": "preview", "preview": {**VIEW, "token": PRIVATE}},
        {"status": "preview", "preview": {**VIEW, "token": "v1:0:" + "a" * 64}},
        {"status": "preview", "preview": {**VIEW, "expires_at": "2026-10-23T10:02:00Z"}},
        {"status": "preview", "preview": {**VIEW, "next_attempt_at": "2026-10-24T16:05:00Z"}},
        {"status": "rearmed", "rearm": REARM},
        {"status": "not_found"},
        {"status": PRIVATE},
    ],
)
def test_bad_or_wrong_command_result_is_unconfirmed_not_raw_output(offline, capsys, response):
    offline.state.response = deepcopy(response)
    assert cli.main(COMMANDS["preview"]) == 3
    assert output(capsys) == UNCONFIRMED


def test_rearm_request_must_match_original_input_and_nested_instances_revalidate(offline, capsys):
    for response in (
        {"status": "rearmed", "rearm": {**REARM, "request_id": "f" * 32}},
        {"status": "rearmed", "rearm": Rearm(**REARM).model_copy(update={"private": PRIVATE})},
    ):
        offline.state.response = response
        assert cli.main(COMMANDS["result"]) == 3
        assert output(capsys) == UNCONFIRMED


@pytest.mark.parametrize("result", [False, None, 1])
def test_unconfirmed_pool_cleanup_blocks_prior_success_or_rejection(offline, capsys, result):
    offline.state.dispose_result = result
    assert cli.main(COMMANDS["preview"]) == 3
    assert output(capsys) == UNCONFIRMED


def test_runtime_prints_settings_business_and_cleanup_are_discarded(offline, monkeypatch, capsys):
    def noisy(value):
        def call(*args, **kwargs):
            print(PRIVATE)
            return value

        return call

    monkeypatch.setattr(cli, "_load_runtime", noisy(None))
    monkeypatch.setattr(cli, "Settings", noisy(SimpleNamespace(fund_cash_sources_enabled=True)))
    monkeypatch.setattr(cli, "create_database_engine", noisy(offline.engine))
    monkeypatch.setattr(cli, "preview", noisy({"status": "preview", "preview": VIEW}))
    monkeypatch.setattr(cli, "dispose", noisy(True))
    assert cli.main(COMMANDS["preview"]) == 0
    assert output(capsys) == {"status": "preview", "preview": VIEW}


def test_runtime_import_failure_is_under_safe_logging_and_discard(monkeypatch, capsys):
    def failed():
        print(PRIVATE)
        logging.getLogger("recovery.import").error(PRIVATE)
        raise ImportError(PRIVATE)

    monkeypatch.setattr(cli, "_load_runtime", failed)
    assert cli.main(COMMANDS["preview"]) == 3
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err and "Traceback" not in captured.err
    assert json.loads(captured.out) == UNCONFIRMED
    assert json.loads(captured.err)["event"] == "process_diagnostic"


def test_real_lazy_loader_imports_only_declared_runtime_after_safe_sink(
    offline, monkeypatch, capsys
):
    modules = {}
    imported = []
    for name, (module, attribute) in cli._RUNTIME.items():
        modules.setdefault(module, {})[attribute] = getattr(cli, name)
        monkeypatch.setattr(cli, name, None)

    def load(module):
        print(PRIVATE)
        logging.getLogger("recovery.import").warning(PRIVATE)
        imported.append(module)
        return SimpleNamespace(**modules[module])

    monkeypatch.setattr(cli.importlib, "import_module", load)
    monkeypatch.setattr(cli, "_load_runtime", LOAD_RUNTIME)
    offline.state.response = {"status": "preview", "preview": VIEW}
    assert cli.main(COMMANDS["preview"]) == 0
    assert output(capsys) == offline.state.response
    assert imported == [module for module, _attribute in cli._RUNTIME.values()]
    assert offline.trace[0] == "create" and offline.trace[-1] == "dispose"


def test_logging_bootstrap_failure_is_closed_without_runtime(monkeypatch, capsys):
    def failed():
        print(PRIVATE)
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(cli, "configure_safe_logging", failed)
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("runtime must not load"))
    assert cli.main(COMMANDS["preview"]) == 3
    assert output(capsys) == UNCONFIRMED


def test_pool_failure_after_known_rejection_is_still_unconfirmed(offline, capsys):
    offline.state.error = RecoveryRejected()
    offline.state.dispose_result = False
    assert cli.main(COMMANDS["apply"]) == 3
    assert output(capsys) == UNCONFIRMED


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("close_fails", [False, True])
def test_in_memory_pool_swallowed_close_is_witnessed_without_db_or_private_output(
    offline, monkeypatch, capsys, wrapped, close_fails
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
    connection = pool.connect()
    connection.close()
    capsys.readouterr()  # Explicit setup logging is not CLI output.
    assert not any(isinstance(item, cleanup._CleanupWitness) for item in underlying.handlers)
    monkeypatch.setattr(
        cli,
        "create_database_engine",
        lambda _settings: SimpleNamespace(pool=pool, dispose=pool.dispose),
    )
    monkeypatch.setattr(
        cli, "preview", lambda _engine, **_kwargs: {"status": "preview", "preview": VIEW}
    )
    monkeypatch.setattr(cli, "dispose", cleanup._dispose)
    assert cli.main(COMMANDS["preview"]) == (3 if close_fails else 0)
    assert output(capsys) == (
        UNCONFIRMED if close_fails else {"status": "preview", "preview": VIEW}
    )
    assert not any(isinstance(item, cleanup._CleanupWitness) for item in underlying.handlers)
