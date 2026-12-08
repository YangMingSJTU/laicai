"""Offline CLI shell checks; never connect to a database or disclosure source."""

import ast
import importlib.util
import json
import logging
import runpy
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs  # noqa: F401
from sqlalchemy.log import InstanceLogger
from sqlalchemy.pool import QueuePool

from laicai.market import distribution_collection as cli

pytestmark = pytest.mark.usefixtures("safe_logs")
PRIVATE = "DISCLOSURE_CLI_PRIVATE_postgresql://user:password@host/private?token=CANARY"
PUBLISHED = {"status": "published", "snapshot_id": "a" * 64, "created": True}
UNKNOWN = {"status": "unconfirmed", "reason_code": "DISCLOSURE_COLLECTION_UNCONFIRMED"}


@pytest.fixture
def offline(monkeypatch):
    events = []
    state = SimpleNamespace(
        enabled=True,
        result=dict(PUBLISHED),
        error=None,
        cleanup=True,
        cleanup_error=None,
        now=None,
    )
    engine = object()

    def sweep(value, *, now):
        assert value is engine
        events.append("sweep")
        state.now = now
        if state.error is not None:
            raise state.error
        return state.result

    def dispose(value):
        assert value is engine
        events.append("dispose")
        if state.cleanup_error is not None:
            raise state.cleanup_error
        return state.cleanup

    monkeypatch.setattr(cli, "_load_runtime", lambda: events.append("runtime"))
    monkeypatch.setattr(
        cli, "Settings", lambda: SimpleNamespace(fund_distributions_enabled=state.enabled)
    )
    monkeypatch.setattr(cli, "create_database_engine", lambda _: events.append("engine") or engine)
    monkeypatch.setattr(cli, "sweep", sweep)
    monkeypatch.setattr(cli, "_dispose", dispose)
    return SimpleNamespace(state=state, events=events, engine=engine)


def captured(capsys):
    value = capsys.readouterr()
    assert PRIVATE not in value.out + value.err
    assert "CANARY" not in value.out + value.err
    assert "Traceback" not in value.out + value.err
    return value


def failure(capsys):
    value = captured(capsys)
    assert value.out == ""
    rows = [json.loads(line) for line in value.err.splitlines()]
    assert all(
        set(row) == {"status", "reason_code"}
        or set(row) == {"time", "level", "event"}
        and row["event"] == "process_diagnostic"
        for row in rows
    )
    return rows[-1]


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["--database", PRIVATE],
        ["--once", PRIVATE],
        ["--once", "--help"],
        ["--help", PRIVATE],
        ["--once", "--force"],
        ["--once", "--once"],
        ["-h"],
        [None],
        [True],
        "--once",
    ],
)
def test_arguments_are_closed_before_runtime_and_never_echoed(monkeypatch, capsys, args):
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("unexpected runtime"))
    assert cli.main(args) == 2
    assert failure(capsys) == {
        "status": "rejected",
        "reason_code": "DISCLOSURE_COMMAND_REQUIRED",
    }


def test_broken_argument_iterator_is_closed_without_rendering_it(monkeypatch, capsys):
    def arguments():
        raise RuntimeError(PRIVATE)
        yield  # pragma: no cover

    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("unexpected runtime"))
    assert cli.main(arguments()) == 2
    assert failure(capsys)["reason_code"] == "DISCLOSURE_COMMAND_REQUIRED"


def test_help_is_fixed_text_with_no_runtime_settings_engine_or_source(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("unexpected runtime"))
    assert cli.main(["--help"]) == 0
    value = captured(capsys)
    assert value.out == "Usage: python -m laicai.market.distribution_collection --once\n"
    assert value.err == ""


def test_none_arguments_uses_the_actual_process_arguments(offline, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", [PRIVATE, "--once"])
    assert cli.main() == 0
    assert ast.literal_eval(captured(capsys).out) == PUBLISHED


@pytest.mark.parametrize("enabled", [False, None, 0, 1, "true", "false"])
def test_gate_must_be_exact_true_and_rejects_before_engine(offline, capsys, enabled):
    offline.state.enabled = enabled
    assert cli.main(["--once"]) == 2
    assert failure(capsys) == {
        "status": "rejected",
        "reason_code": "DISCLOSURE_COLLECTION_DISABLED",
    }
    assert offline.events == ["runtime"]


@pytest.mark.parametrize("status", ["busy", "not_due"])
def test_successful_no_collection_commands_keep_original_repr_and_zero_exit(
    offline, capsys, status
):
    offline.state.result = {"status": status}
    assert cli.main(["--once"]) == 0
    value = captured(capsys)
    assert value.out == repr(offline.state.result) + "\n"
    assert value.err == ""
    assert offline.events == ["runtime", "engine", "sweep", "dispose"]


@pytest.mark.parametrize("reason", sorted(cli._WAIT_REASONS))
def test_controlled_waiting_remains_zero_exit_not_a_claim_of_publication(offline, capsys, reason):
    offline.state.result = {"status": "waiting", "reason_code": reason}
    assert cli.main(["--once"]) == 0
    value = captured(capsys)
    assert value.out == repr(offline.state.result) + "\n"
    assert value.err == ""
    assert offline.events[-1] == "dispose"


@pytest.mark.parametrize("created", [False, True])
def test_published_result_is_printed_only_after_dispose_with_original_repr(
    offline, monkeypatch, capsys, created
):
    offline.state.result = {**PUBLISHED, "created": created}
    original = cli._dispose

    def dispose(engine):
        assert capsys.readouterr() == ("", "")
        return original(engine)

    monkeypatch.setattr(cli, "_dispose", dispose)
    before = datetime.now(UTC)
    assert cli.main(["--once"]) == 0
    after = datetime.now(UTC)
    assert before <= offline.state.now <= after
    assert offline.state.now.tzinfo is UTC
    value = captured(capsys)
    assert value.out == repr(offline.state.result) + "\n"
    assert value.err == ""


@pytest.mark.parametrize(
    "result",
    [
        None,
        [PRIVATE],
        {"token": PRIVATE},
        {**PUBLISHED, "private": PRIVATE},
        {**PUBLISHED, "snapshot_id": PRIVATE},
        {**PUBLISHED, "snapshot_id": "A" * 64},
        {**PUBLISHED, "snapshot_id": "a" * 63},
        {**PUBLISHED, "snapshot_id": "a" * 64 + "\n"},
        {**PUBLISHED, "snapshot_id": True},
        {**PUBLISHED, "created": 1},
        {**PUBLISHED, "created": "true"},
        {**PUBLISHED, "status": "unchanged"},
        {**PUBLISHED, "status": None},
        {"status": "published"},
        {"status": "busy", "reason_code": PRIVATE},
        {"status": "not_due", "snapshot_id": "a" * 64},
        {"status": "waiting"},
        {"status": "waiting", "reason_code": PRIVATE},
        {"status": "waiting", "reason_code": "DISCLOSURE_PRIVATE_CANARY"},
        {"status": "waiting", "reason_code": "DISCLOSURE_CLOCK_INVALID"},
        {"status": "waiting", "reason_code": "DISCLOSURE_TIMEOUT", "private": PRIVATE},
        {"status": "waiting", "reason_code": [PRIVATE]},
        {"status": True},
    ],
)
def test_nonclosed_result_never_reaches_stdout_or_error_text(offline, capsys, result):
    offline.state.result = result
    assert cli.main(["--once"]) == 1
    assert failure(capsys) == UNKNOWN
    assert offline.events[-1] == "dispose"


def test_result_subclass_or_value_repr_is_not_a_print_bypass(offline, capsys):
    class PrivateString(str):
        def __repr__(self):
            raise AssertionError(PRIVATE)

    class PrivateDict(dict):
        def __repr__(self):
            raise AssertionError(PRIVATE)

    for value in (
        PrivateDict(PUBLISHED),
        {**PUBLISHED, "snapshot_id": PrivateString("a" * 64)},
        {PrivateString("status"): "busy"},
    ):
        offline.state.result = value
        assert cli.main(["--once"]) == 1
        assert failure(capsys) == UNKNOWN


@pytest.mark.parametrize("stage", ["_load_runtime", "Settings", "create_database_engine", "sweep"])
@pytest.mark.parametrize("kind", [RuntimeError, SystemExit, KeyboardInterrupt, BaseException])
def test_import_settings_driver_and_sweep_errors_are_unknown_and_never_stringified(
    offline, monkeypatch, capsys, stage, kind
):
    class PrivateError(kind):
        def __str__(self):
            raise AssertionError("must not stringify")

        def __repr__(self):
            raise AssertionError("must not repr")

    def fail(*_args, **_kwargs):
        logging.getLogger("disclosure.cli.failure").error(PRIVATE, exc_info=True)
        raise PrivateError(PRIVATE)

    monkeypatch.setattr(cli, stage, fail)
    assert cli.main(["--once"]) == 1
    assert failure(capsys) == UNKNOWN
    assert ("dispose" in offline.events) == (stage == "sweep")


def test_safe_stderr_sink_is_installed_before_runtime_import(monkeypatch, capsys):
    def fail():
        logger = logging.getLogger("disclosure.cli.runtime")
        logger.propagate = False
        logger.error(PRIVATE)
        raise ImportError(PRIVATE)

    monkeypatch.setattr(cli, "_load_runtime", fail)
    assert cli.main(["--once"]) == 1
    value = captured(capsys)
    assert value.out == ""
    rows = [json.loads(line) for line in value.err.splitlines()]
    assert rows[0]["event"] == "process_diagnostic"
    assert rows[-1] == UNKNOWN


@pytest.mark.parametrize(
    "stage", ["_load_runtime", "Settings", "create_database_engine", "sweep", "_dispose"]
)
@pytest.mark.parametrize("raises", [False, True])
def test_runtime_direct_prints_are_discarded_without_hiding_safe_logs(
    offline, monkeypatch, capsys, stage, raises
):
    original = getattr(cli, stage)

    def noisy(*args, **kwargs):
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        logging.getLogger("disclosure.cli.direct-print").error(PRIVATE)
        if raises:
            raise RuntimeError(PRIVATE)
        return original(*args, **kwargs)

    monkeypatch.setattr(cli, stage, noisy)
    assert cli.main(["--once"]) == (1 if raises else 0)
    value = captured(capsys)
    rows = [json.loads(line) for line in value.err.splitlines()]
    assert rows[0]["event"] == "process_diagnostic"
    if raises:
        assert value.out == ""
        assert rows[-1] == (
            {"status": "unconfirmed", "reason_code": "DISCLOSURE_CLEANUP_UNCONFIRMED"}
            if stage == "_dispose"
            else UNKNOWN
        )
    else:
        assert ast.literal_eval(value.out) == PUBLISHED
        assert len(rows) == 1


def test_safe_logging_bootstrap_failure_is_static_before_runtime(monkeypatch, capsys):
    def fail(**_kwargs):
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(cli, "configure_safe_logging", fail)
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("unexpected runtime"))
    assert cli.main(["--once"]) == 1
    assert failure(capsys) == {
        "status": "unconfirmed",
        "reason_code": "DISCLOSURE_LOGGING_UNAVAILABLE",
    }


@pytest.mark.parametrize(
    "result",
    [
        PUBLISHED,
        {"status": "busy"},
        {"status": "not_due"},
        {"status": "waiting", "reason_code": "DISCLOSURE_TIMEOUT"},
    ],
)
@pytest.mark.parametrize("cleanup", [False, None, 1, "true"])
def test_cleanup_must_be_exact_true_and_withholds_any_valid_result(
    offline, capsys, result, cleanup
):
    offline.state.result, offline.state.cleanup = result, cleanup
    assert cli.main(["--once"]) == 1
    assert failure(capsys) == {
        "status": "unconfirmed",
        "reason_code": "DISCLOSURE_CLEANUP_UNCONFIRMED",
    }


@pytest.mark.parametrize("kind", [RuntimeError, SystemExit, KeyboardInterrupt, BaseException])
def test_cleanup_exception_cannot_print_success_or_raw_failure(offline, capsys, kind):
    offline.state.cleanup_error = kind(PRIVATE)
    assert cli.main(["--once"]) == 1
    assert failure(capsys)["reason_code"] == "DISCLOSURE_CLEANUP_UNCONFIRMED"


@pytest.mark.parametrize("original", ["exception", "bad-result"])
@pytest.mark.parametrize("cleanup", ["false", "exception"])
def test_secondary_cleanup_failure_preserves_original_unknown_outcome(
    offline, capsys, original, cleanup
):
    if original == "exception":
        offline.state.error = RuntimeError(PRIVATE)
    else:
        offline.state.result = {"status": "published", "private": PRIVATE}
    if cleanup == "false":
        offline.state.cleanup = False
    else:
        offline.state.cleanup_error = RuntimeError(PRIVATE)
    assert cli.main(["--once"]) == 1
    assert failure(capsys) == UNKNOWN


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("close_fails", [False, True])
def test_actual_sqlalchemy_pool_close_log_is_witnessed_not_just_dispose_return(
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
    logger = pool.logger.logger if wrapped else pool.logger
    connection = pool.connect()
    connection.close()
    capsys.readouterr()  # Deliberately echo-enabled setup is outside the CLI.
    assert not any(isinstance(item, cli._CleanupWitness) for item in logger.handlers)
    engine = SimpleNamespace(pool=pool, dispose=pool.dispose)
    monkeypatch.setattr(cli, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(cli, "sweep", lambda _engine, **_kwargs: dict(PUBLISHED))
    monkeypatch.setattr(cli, "_dispose", ORIGINAL_DISPOSE)
    assert cli.main(["--once"]) == (1 if close_fails else 0)
    if close_fails:
        assert failure(capsys)["reason_code"] == "DISCLOSURE_CLEANUP_UNCONFIRMED"
    else:
        assert ast.literal_eval(captured(capsys).out) == PUBLISHED
    assert not any(isinstance(item, cli._CleanupWitness) for item in logger.handlers)


ORIGINAL_DISPOSE = cli._dispose


def test_earlier_pool_diagnostic_is_not_misclassified_as_a_dispose_failure(
    offline, monkeypatch, capsys
):
    pool = QueuePool(lambda: None, reset_on_return=None)
    engine = SimpleNamespace(pool=pool, dispose=pool.dispose)
    monkeypatch.setattr(cli, "create_database_engine", lambda _: engine)

    def sweep(_engine, **_kwargs):
        pool.logger.error(PRIVATE)
        return dict(PUBLISHED)

    monkeypatch.setattr(cli, "sweep", sweep)
    monkeypatch.setattr(cli, "_dispose", ORIGINAL_DISPOSE)
    assert cli.main(["--once"]) == 0
    value = captured(capsys)
    assert ast.literal_eval(value.out) == PUBLISHED
    diagnostics = [json.loads(line) for line in value.err.splitlines()]
    assert diagnostics[0]["level"] == "ERROR"
    assert all(row["event"] == "process_diagnostic" for row in diagnostics)


@pytest.mark.parametrize("kind", [RuntimeError, SystemExit, KeyboardInterrupt, BaseException])
def test_real_dispose_helper_handles_raising_dispose_without_a_raw_fallback(kind):
    def fail():
        raise kind(PRIVATE)

    assert ORIGINAL_DISPOSE(SimpleNamespace(dispose=fail)) is False


def test_library_import_does_not_load_runtime_or_reconfigure_global_logging(monkeypatch):
    import laicai.platform.safe_logging as safe

    monkeypatch.setattr(safe, "configure_safe_logging", lambda **_: pytest.fail("logging changed"))
    root = logging.getLogger()
    before = (root.handlers[:], root.level, sys.excepthook, logging.lastResort)
    spec = importlib.util.spec_from_file_location("distribution_cli_import_probe", cli.__file__)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert (root.handlers, root.level, sys.excepthook, logging.lastResort) == before
    assert all(getattr(module, name) is None for name in module._RUNTIME)


def test_module_entry_dependency_import_failure_is_closed_under_the_stderr_sink(
    monkeypatch, capsys
):
    def fail(_name):
        logging.getLogger("disclosure.cli.module.import").error(PRIVATE)
        raise ImportError(PRIVATE)

    monkeypatch.delitem(sys.modules, cli.__name__)
    monkeypatch.setattr(sys, "argv", [cli.__name__, "--once"])
    monkeypatch.setattr(cli.importlib, "import_module", fail)
    with pytest.raises(SystemExit) as caught:
        runpy.run_module(cli.__name__, run_name="__main__")
    assert caught.value.code == 1
    assert failure(capsys) == UNKNOWN


def test_waiting_codes_cover_only_existing_source_and_preflight_closed_diagnoses():
    provider = Path(cli.__file__).with_name("providers") / "sse_distributions.py"
    values = {
        node.value
        for node in ast.walk(ast.parse(provider.read_text(encoding="utf-8")))
        if isinstance(node, ast.Constant)
        and type(node.value) is str
        and node.value.startswith("DISCLOSURE_")
        and node.value != "DISCLOSURE_[A-Z_]{1,80}"
    }
    assert cli._WAIT_REASONS == values | {
        "DISCLOSURE_DATABASE_NOT_READY",
        "DISCLOSURE_IDENTITY_NOT_REGISTERED",
        "DISCLOSURE_SOURCE_DISABLED",
    }
