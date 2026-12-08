"""Offline CLI output/transaction boundaries; no database or source connection."""

import io
import json
import logging
import runpy
import sys
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs  # noqa: F401
from sqlalchemy.log import InstanceLogger
from sqlalchemy.pool import QueuePool

from laicai.research.backtests import baostock_dataset as cli

pytestmark = pytest.mark.usefixtures("safe_logs")
IDENTIFIER = "a" * 64
CONTEXT = "v1:" + "b" * 64 + ":none:0"
CANARY = "DATASET_PRIVATE_URL_SQL_PASSWORD_CANARY"


class UnprintableError(Exception):
    def __str__(self):
        raise AssertionError("Do not render private exception")

    def __repr__(self):
        raise AssertionError("Do not render private exception")

    @property
    def code(self):
        raise AssertionError("Do not inspect arbitrary error.code")


def fail():
    logging.getLogger("dataset.cli.audit").error(CANARY, exc_info=True)
    raise UnprintableError()


def assert_closed(captured, reason, status="unconfirmed"):
    assert captured.out == ""
    records = [json.loads(line) for line in captured.err.splitlines()]
    results = [item for item in records if "reason_code" in item]
    assert results == [{"status": status, "reason_code": reason}]
    for item in records:
        if "reason_code" not in item:
            assert set(item) == {"time", "level", "event"}
            assert item["event"] == "process_diagnostic"
    assert CANARY not in captured.err and "Traceback" not in captured.err


@pytest.mark.parametrize(
    "args",
    [
        [],
        [CANARY],
        ["--context"],
        ["--context", ""],
        ["--context", "--help"],
        ["--cont", CONTEXT],
        ["--context", CONTEXT, CANARY],
        ["--context=" + CANARY],
        ["--help", CANARY],
        [object()],
    ],
)
def test_bad_arguments_are_closed_before_runtime(monkeypatch, capsys, args):
    monkeypatch.setattr(cli, "_cli_runtime", lambda: pytest.fail("Runtime must not load"))
    assert cli.main(args) == 2
    assert_closed(capsys.readouterr(), "DATASET_ARGUMENTS_REJECTED", "rejected")


def test_help_has_no_runtime_access(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_cli_runtime", lambda: pytest.fail("Runtime must not load"))
    assert cli.main(["--help"]) == 0
    captured = capsys.readouterr()
    assert "--context <view_context.id>" in captured.out and captured.err == ""


def test_library_import_does_not_install_global_logging(monkeypatch):
    monkeypatch.setattr(
        cli,
        "configure_safe_logging",
        lambda: pytest.fail("Library imports must not configure logging"),
    )
    before = (logging.getLogger().handlers[:], sys.excepthook)
    runpy.run_path(str(Path(cli.__file__)), run_name="dataset_library_import_test")
    assert (logging.getLogger().handlers[:], sys.excepthook) == before


def test_logging_bootstrap_failure_is_closed(monkeypatch, capsys):
    monkeypatch.setattr(cli, "configure_safe_logging", fail)
    monkeypatch.setattr(cli, "_cli_runtime", lambda: pytest.fail("Runtime must not load"))
    assert cli.main(["--context", CONTEXT]) == 1
    captured = capsys.readouterr()
    # The injected setup failure uses the already safe fixture sink, not stderr.
    assert_closed(captured, "DATASET_LOGGING_UNAVAILABLE", "failed")


@pytest.mark.parametrize("stage", ["import", "settings", "engine"])
def test_configuration_and_runtime_failures_do_not_echo(monkeypatch, capsys, stage):
    def settings():
        if stage == "settings":
            fail()
        return object()

    def engine(_):
        if stage == "engine":
            fail()
        pytest.fail("Engine must not be reached")

    def runtime():
        if stage == "import":
            fail()
        return SimpleNamespace(Settings=settings, create_database_engine=engine)

    monkeypatch.setattr(cli, "_cli_runtime", runtime)
    assert cli.main(["--context", CONTEXT]) == 1
    assert_closed(capsys.readouterr(), "DATASET_CONFIGURATION_UNAVAILABLE", "failed")


def fake_runtime(case, stdout, events):
    class Transaction:
        def __enter__(self):
            events.append("begin")
            if case == "begin":
                fail()

        def __exit__(self, exc_type, error, traceback):
            assert stdout.getvalue() == ""
            events.append("rollback" if exc_type else "commit")
            if case in {"commit", "commit-and-cleanup"}:
                fail()

    class Session:
        def __init__(self, engine):
            events.append("session")

        def __enter__(self):
            if case == "session-enter":
                fail()
            return self

        def __exit__(self, *args):
            assert stdout.getvalue() == ""
            events.append("session-close")
            if case == "session-close":
                fail()

        def begin(self):
            return Transaction()

    def dispose():
        assert stdout.getvalue() == ""
        events.append("dispose")
        if case in {"cleanup", "commit-and-cleanup"}:
            fail()

    def register(session, context):
        assert context == CONTEXT and stdout.getvalue() == ""
        events.append("register")
        if case == "register":
            fail()
        if case == "system-exit":
            raise SystemExit(CANARY)
        if case == "interrupt":
            raise KeyboardInterrupt(CANARY)
        return SimpleNamespace(id=CANARY if case == "bad-id" else IDENTIFIER)

    return SimpleNamespace(
        Settings=object,
        create_database_engine=lambda _: SimpleNamespace(dispose=dispose),
        Session=Session,
        register_reviewed_dataset=register,
    )


@pytest.mark.parametrize(
    "case",
    [
        "success",
        "session-enter",
        "begin",
        "register",
        "system-exit",
        "interrupt",
        "bad-id",
        "commit",
        "session-close",
        "cleanup",
        "commit-and-cleanup",
    ],
)
def test_id_requires_transaction_and_cleanup_confirmation(monkeypatch, capsys, case):
    stdout, events = io.StringIO(), []
    monkeypatch.setattr(cli, "_cli_runtime", lambda: fake_runtime(case, stdout, events))
    with redirect_stdout(stdout):
        code = cli.main(["--context", CONTEXT])
    assert events[-1] == "dispose"
    if case == "success":
        assert code == 0 and stdout.getvalue() == IDENTIFIER + "\n"
        assert events == ["session", "begin", "register", "commit", "session-close", "dispose"]
        assert capsys.readouterr().err == ""
    else:
        assert code == 3 and stdout.getvalue() == ""
        reason = (
            "DATASET_CLEANUP_UNCONFIRMED"
            if case == "cleanup"
            else "DATASET_REGISTRATION_UNCONFIRMED"
        )
        assert_closed(capsys.readouterr(), reason)


@pytest.mark.parametrize("wrapped", [False, True])
@pytest.mark.parametrize("close_fails", [False, True])
def test_real_pool_swallowed_close_failure_rejects_success(
    monkeypatch, capsys, wrapped, close_fails
):
    class Connection:
        def close(self):
            if close_fails:
                raise UnprintableError()

        def __repr__(self):
            raise AssertionError("Do not render connection")

    pool = QueuePool(Connection, reset_on_return=None)
    if wrapped:
        pool.logger = InstanceLogger(True, pool.logger.name)
    logger = pool.logger.logger if wrapped else pool.logger
    handle = pool.connect()
    handle.close()
    capsys.readouterr()
    stdout, events = io.StringIO(), []
    runtime = fake_runtime("success", stdout, events)
    runtime.create_database_engine = lambda _: SimpleNamespace(pool=pool, dispose=pool.dispose)
    monkeypatch.setattr(cli, "_cli_runtime", lambda: runtime)
    with redirect_stdout(stdout):
        code = cli.main(["--context", CONTEXT])
    captured = capsys.readouterr()
    assert code == (3 if close_fails else 0)
    if close_fails:
        assert stdout.getvalue() == ""
        assert_closed(captured, "DATASET_CLEANUP_UNCONFIRMED")
    else:
        assert stdout.getvalue() == IDENTIFIER + "\n"
        for line in captured.err.splitlines():
            record = json.loads(line)
            assert set(record) == {"time", "level", "event"}
            assert record["event"] == "process_diagnostic" and record["level"] == "INFO"
    assert not any(isinstance(handler, cli._CleanupWitness) for handler in logger.handlers)


@pytest.mark.parametrize("args", [["--help"], ["--context", CONTEXT]])
def test_module_shell_admits_arguments_before_converter_import(monkeypatch, capsys, args):
    # Execute the real -m branch in this process. No subprocess or resource opens.
    called = []

    def importing(name, package=None):
        called.append(name)
        fail()

    monkeypatch.setattr(cli.importlib, "import_module", importing)
    monkeypatch.setattr(sys, "argv", ["laicai.research.backtests.baostock_dataset", *args])
    with pytest.raises(SystemExit) as caught:
        runpy.run_path(str(Path(cli.__file__)), run_name="__main__")
    if args == ["--help"]:
        assert caught.value.code == 0 and called == []
        assert "Usage:" in capsys.readouterr().out
    else:
        assert caught.value.code == 1
        assert called == ["laicai.research.backtests.baostock_dataset"]
        assert_closed(capsys.readouterr(), "DATASET_CONFIGURATION_UNAVAILABLE", "failed")


@pytest.mark.parametrize("failure", [False, True])
@pytest.mark.parametrize("stage", ["import", "register", "dispose"])
def test_direct_runtime_print_is_discarded_without_storing_private_text(
    monkeypatch, capsys, stage, failure
):
    stdout, events = io.StringIO(), []
    runtime = fake_runtime("success", stdout, events)
    original_register = runtime.register_reviewed_dataset

    def leaking():
        print(CANARY)
        print(CANARY, file=sys.stderr)
        logging.getLogger("dataset.cli.print-audit").warning(CANARY)
        if failure:
            raise UnprintableError()

    def load():
        if stage == "import":
            leaking()
        return runtime

    def register(*args):
        if stage == "register":
            leaking()
        return original_register(*args)

    def dispose():
        if stage == "dispose":
            leaking()

    runtime.register_reviewed_dataset = register
    runtime.create_database_engine = lambda _: SimpleNamespace(dispose=dispose)
    monkeypatch.setattr(cli, "_cli_runtime", load)
    with redirect_stdout(stdout):
        code = cli.main(["--context", CONTEXT])
    captured = capsys.readouterr()
    assert CANARY not in stdout.getvalue() + captured.err
    if not failure:
        assert code == 0 and stdout.getvalue() == IDENTIFIER + "\n"
        assert json.loads(captured.err)["event"] == "process_diagnostic"
    else:
        assert stdout.getvalue() == ""
        reason = {
            "import": "DATASET_CONFIGURATION_UNAVAILABLE",
            "register": "DATASET_REGISTRATION_UNCONFIRMED",
            "dispose": "DATASET_CLEANUP_UNCONFIRMED",
        }[stage]
        assert code == (1 if stage == "import" else 3)
        assert_closed(captured, reason, "failed" if stage == "import" else "unconfirmed")


@pytest.mark.parametrize("primary_failure", [False, True])
def test_secondary_dispose_helper_failure_cannot_mask_primary(monkeypatch, capsys, primary_failure):
    stdout, events = io.StringIO(), []
    runtime = fake_runtime("commit" if primary_failure else "success", stdout, events)
    monkeypatch.setattr(cli, "_cli_runtime", lambda: runtime)
    monkeypatch.setattr(cli, "_dispose", lambda _: fail())
    with redirect_stdout(stdout):
        assert cli.main(["--context", CONTEXT]) == 3
    assert stdout.getvalue() == ""
    assert_closed(
        capsys.readouterr(),
        "DATASET_REGISTRATION_UNCONFIRMED" if primary_failure else "DATASET_CLEANUP_UNCONFIRMED",
    )


@pytest.mark.parametrize("help_only", [False, True])
def test_broken_stdout_never_returns_success(monkeypatch, capsys, help_only):
    class BrokenOutput:
        def write(self, _text):
            raise UnprintableError()

        def flush(self):
            pass

    stdout, events = io.StringIO(), []
    monkeypatch.setattr(cli, "_cli_runtime", lambda: fake_runtime("success", stdout, events))
    with redirect_stdout(BrokenOutput()):
        code = cli.main(["--help"] if help_only else ["--context", CONTEXT])
    assert code == (1 if help_only else 3)
    assert_closed(
        capsys.readouterr(), "DATASET_OUTPUT_UNCONFIRMED", "failed" if help_only else "unconfirmed"
    )
