"""Offline migration-entry safety; no database, DDL, source or child process."""

import builtins
import importlib
import json
import logging
import runpy
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from safe_logging_support import safe_logs  # noqa: F401

from laicai.platform import migrate as cli

pytestmark = pytest.mark.usefixtures("safe_logs")
PRIVATE = "MIGRATE_PRIVATE_CONNECTION_ARGUMENT_CANARY"
SUCCESS = "Business and queue schemas are ready; source collection is configured separately.\n"
HELP = "Usage: python -m laicai.platform.migrate [--help]\n"


@pytest.fixture
def offline(monkeypatch):
    trace = []
    settings = SimpleNamespace(require_database_url=lambda: trace.append("database-required"))
    config = object()

    def configured():
        trace.append("settings")
        return settings

    def configured_alembic(path):
        assert Path(path) == Path(cli.__file__).resolve().parents[3] / "alembic.ini"
        trace.append("config")
        return config

    def upgrade(passed_config, revision):
        assert passed_config is config and revision == "head"
        trace.append("upgrade")

    def queue(passed_settings):
        assert passed_settings is settings
        trace.append("queue")

    monkeypatch.setattr(cli, "_load_runtime", lambda: None, raising=False)
    monkeypatch.setattr(cli, "Settings", configured)
    monkeypatch.setattr(cli, "Config", configured_alembic)
    monkeypatch.setattr(cli, "command", SimpleNamespace(upgrade=upgrade))
    monkeypatch.setattr(cli, "initialize_queue", queue)
    return SimpleNamespace(trace=trace, settings=settings, config=config)


def invoke(monkeypatch, arguments):
    # The old module entry called main directly. This fallback makes the red
    # baseline exercise that real boundary, without any real runtime operation.
    monkeypatch.setattr(sys, "argv", [PRIVATE, *arguments])
    try:
        return getattr(cli, "_cli", cli.main)()
    except KeyboardInterrupt:
        pytest.fail("CLI_INTERRUPT_ESCAPED")


def diagnostic(capsys, reason, *, status="unconfirmed"):
    captured = capsys.readouterr()
    assert captured.out == ""
    assert PRIVATE not in captured.err and "Traceback" not in captured.err
    rows = [json.loads(line) for line in captured.err.splitlines()]
    assert rows[-1] == {"status": status, "reason_code": reason}
    for row in rows[:-1]:
        assert set(row) == {"time", "level", "event"}
        assert row["event"] == "process_diagnostic"
    return rows


@pytest.mark.parametrize(
    "arguments",
    [["--once"], ["--database", PRIVATE], ["--help", PRIVATE], ["--", PRIVATE]],
)
def test_invalid_arguments_are_static_and_never_load_runtime(
    monkeypatch, offline, capsys, arguments
):
    monkeypatch.setattr(
        cli, "_load_runtime", lambda: pytest.fail("UNEXPECTED_RUNTIME"), raising=False
    )
    assert invoke(monkeypatch, arguments) == 2
    diagnostic(capsys, "MIGRATION_ARGUMENTS_REJECTED", status="rejected")
    assert offline.trace == []


def test_help_is_fixed_and_never_loads_runtime(monkeypatch, offline, capsys):
    monkeypatch.setattr(
        cli, "_load_runtime", lambda: pytest.fail("UNEXPECTED_RUNTIME"), raising=False
    )
    assert invoke(monkeypatch, ["--help"]) == 0
    assert capsys.readouterr() == (HELP, "")
    assert offline.trace == []


def test_cli_success_preserves_original_text_and_phase_order(monkeypatch, offline, capsys):
    assert invoke(monkeypatch, []) == 0
    assert capsys.readouterr() == (SUCCESS, "")
    assert offline.trace == ["settings", "database-required", "config", "upgrade", "queue"]


def test_direct_business_main_ignores_argv_and_does_not_configure_logging(
    monkeypatch, offline, capsys
):
    monkeypatch.setattr(sys, "argv", [PRIVATE, "--not-a-migration-option"])
    monkeypatch.setattr(
        cli,
        "configure_safe_logging",
        lambda: pytest.fail("DIRECT_CALL_CONFIGURED_LOGGING"),
        raising=False,
    )
    for _ in range(2):
        assert cli.main() is None
    assert capsys.readouterr() == (SUCCESS * 2, "")
    assert offline.trace == ["settings", "database-required", "config", "upgrade", "queue"] * 2


@pytest.mark.parametrize("phase", ["settings", "database-required", "config", "upgrade", "queue"])
def test_business_phase_failure_never_reports_success_or_rollback(
    monkeypatch, offline, capsys, phase
):
    def failed(*_args, **_kwargs):
        logging.getLogger("migration.driver").error(PRIVATE, exc_info=True)
        raise RuntimeError(PRIVATE)

    if phase == "database-required":
        offline.settings.require_database_url = failed
    elif phase == "upgrade":
        monkeypatch.setattr(cli.command, "upgrade", failed)
    else:
        monkeypatch.setattr(
            cli,
            {"settings": "Settings", "config": "Config", "queue": "initialize_queue"}[phase],
            failed,
        )
    assert invoke(monkeypatch, []) == 1
    diagnostic(capsys, "MIGRATION_UNCONFIRMED")
    assert "queue" not in offline.trace
    assert ("upgrade" in offline.trace) == (phase == "queue")


@pytest.mark.parametrize(
    "error", [ImportError(PRIVATE), SystemExit(PRIVATE), RuntimeError(PRIVATE)]
)
def test_runtime_dependency_failure_is_after_safe_sink_and_is_static(
    monkeypatch, offline, capsys, error
):
    def failed():
        logging.getLogger("migration.import").warning(PRIVATE)
        raise error

    monkeypatch.setattr(cli, "_load_runtime", failed, raising=False)
    assert invoke(monkeypatch, []) == 1
    diagnostic(capsys, "MIGRATION_UNCONFIRMED")
    assert offline.trace == []


def test_interruption_is_static_nonzero_and_never_reports_success(monkeypatch, offline, capsys):
    def failed(*_args):
        raise KeyboardInterrupt(PRIVATE)

    monkeypatch.setattr(cli, "initialize_queue", failed)
    assert invoke(monkeypatch, []) == 130
    diagnostic(capsys, "MIGRATION_UNCONFIRMED")
    assert offline.trace == ["settings", "database-required", "config", "upgrade"]


def test_logging_bootstrap_failure_never_loads_runtime(monkeypatch, offline, capsys):
    def failed():
        raise RuntimeError(PRIVATE)

    monkeypatch.setattr(cli, "configure_safe_logging", failed, raising=False)
    monkeypatch.setattr(
        cli, "_load_runtime", lambda: pytest.fail("UNEXPECTED_RUNTIME"), raising=False
    )
    assert invoke(monkeypatch, []) == 1
    diagnostic(capsys, "MIGRATION_LOGGING_UNAVAILABLE")
    assert offline.trace == []


@pytest.mark.parametrize("failed", [False, True])
def test_runtime_direct_prints_never_enter_cli_output(monkeypatch, offline, capsys, failed):
    def queue(*_args):
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        logging.getLogger("migration.runtime").error(PRIVATE)
        if failed:
            raise RuntimeError(PRIVATE)

    monkeypatch.setattr(cli, "initialize_queue", queue)
    assert invoke(monkeypatch, []) == (1 if failed else 0)
    if failed:
        diagnostic(capsys, "MIGRATION_UNCONFIRMED")
    else:
        captured = capsys.readouterr()
        assert captured.out == SUCCESS
        assert PRIVATE not in captured.err
        assert json.loads(captured.err)["event"] == "process_diagnostic"


def test_exception_string_and_representation_are_never_requested(monkeypatch, offline, capsys):
    class UnprintableError(Exception):
        def __str__(self):
            raise AssertionError("EXCEPTION_STRING_REQUESTED")

        def __repr__(self):
            raise AssertionError("EXCEPTION_REPRESENTATION_REQUESTED")

    def queue(*_args):
        raise UnprintableError()

    monkeypatch.setattr(cli, "initialize_queue", queue)
    assert invoke(monkeypatch, []) == 1
    diagnostic(capsys, "MIGRATION_UNCONFIRMED")


def test_module_import_has_no_runtime_or_logging_side_effect(monkeypatch, capsys):
    imported = builtins.__import__
    handlers = logging.getLogger().handlers[:]
    hooks = (sys.excepthook, sys.unraisablehook)

    def guarded(name, *args, **kwargs):
        if name.split(".")[0] in {"psycopg", "alembic", "procrastinate"} or name == (
            "laicai.platform.config"
        ):
            pytest.fail("RUNTIME_IMPORTED_BEFORE_CLI")
        return imported(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guarded)
    namespace = runpy.run_path(cli.__file__, run_name="migrate_offline_import")
    assert all(namespace[name] is None for name in namespace["_RUNTIME"])
    assert logging.getLogger().handlers == handlers
    assert (sys.excepthook, sys.unraisablehook) == hooks
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize(
    "dependency",
    [
        "psycopg",
        "alembic.command",
        "alembic.config",
        "procrastinate.schema",
        "laicai.platform.config",
    ],
)
def test_real_module_entry_contains_dependency_import_failure(monkeypatch, capsys, dependency):
    imported = importlib.import_module
    modules = {
        "psycopg": object(),
        "alembic.command": object(),
        "alembic.config": SimpleNamespace(Config=object()),
        "procrastinate.schema": SimpleNamespace(SchemaManager=object()),
        "laicai.platform.config": SimpleNamespace(Settings=object()),
    }
    seen = []

    def controlled(name, package=None):
        if name not in modules:
            return imported(name, package)
        seen.append(name)
        if name == dependency:
            print(PRIVATE)
            print(PRIVATE, file=sys.stderr)
            logging.getLogger("migration.import.original").error(PRIVATE)
            raise ImportError(PRIVATE)
        return modules[name]

    monkeypatch.setattr(importlib, "import_module", controlled)
    monkeypatch.setattr(sys, "argv", ["migrate"])
    # Execute the actual __main__ branch in this process; all dependency loads
    # are doubles and no Python child, connection or migration can be created.
    with pytest.raises(SystemExit) as caught:
        runpy.run_path(cli.__file__, run_name="__main__")
    assert caught.value.code == 1
    assert seen[-1] == dependency
    diagnostic(capsys, "MIGRATION_UNCONFIRMED")


@pytest.mark.parametrize("arguments", [["--help"], ["--once"]])
def test_real_module_help_or_rejection_never_loads_runtime(monkeypatch, capsys, arguments):
    imported = importlib.import_module

    def controlled(name, package=None):
        if name in {package for package, _attribute in cli._RUNTIME.values()}:
            pytest.fail("RUNTIME_IMPORTED_FOR_ARGUMENTS")
        return imported(name, package)

    monkeypatch.setattr(importlib, "import_module", controlled)
    monkeypatch.setattr(sys, "argv", [PRIVATE, *arguments])
    with pytest.raises(SystemExit) as caught:
        runpy.run_path(cli.__file__, run_name="__main__")
    if arguments == ["--help"]:
        assert caught.value.code == 0
        assert capsys.readouterr() == (HELP, "")
    else:
        assert caught.value.code == 2
        diagnostic(capsys, "MIGRATION_ARGUMENTS_REJECTED", status="rejected")


@pytest.mark.parametrize(
    "exists,installed,message",
    [
        (None, None, None),
        ("jobs", ("pinned",), None),
        ("jobs", None, "Queue schema version differs; apply a reviewed queue migration"),
        ("jobs", ("other",), "Queue schema version differs; apply a reviewed queue migration"),
        (None, ("pinned",), "Queue schema is missing but its version receipt exists"),
    ],
)
def test_direct_queue_initialization_preserves_original_queries_and_transaction(
    monkeypatch, capsys, exists, installed, message
):
    calls = []

    class Connection:
        def __enter__(self):
            calls.append("enter")
            return self

        def __exit__(self, kind, _error, _traceback):
            calls.append(("exit", kind))

        def execute(self, statement, *args, **kwargs):
            calls.append((statement, args, kwargs))
            if "to_regclass" in statement:
                return SimpleNamespace(fetchone=lambda: (exists,))
            return SimpleNamespace(fetchone=lambda: installed)

    settings = SimpleNamespace(psycopg_conninfo=lambda: "offline-connection-handle")

    def connect(conninfo, *, connect_timeout):
        assert conninfo == "offline-connection-handle" and connect_timeout == 3
        return Connection()

    monkeypatch.setattr(cli, "_load_runtime", lambda: None)
    monkeypatch.setattr(cli, "psycopg", SimpleNamespace(connect=connect))
    monkeypatch.setattr(
        cli, "version", lambda package: "pinned" if package == "procrastinate" else None
    )
    monkeypatch.setattr(cli, "SchemaManager", SimpleNamespace(get_schema=lambda: "QUEUE DDL"))
    monkeypatch.setattr(cli, "configure_safe_logging", lambda: pytest.fail("DIRECT_LOGGING_SETUP"))
    monkeypatch.setattr(sys, "argv", [PRIVATE, "--unknown"])
    if message is None:
        assert cli.initialize_queue(settings) is None
    else:
        with pytest.raises(RuntimeError) as caught:
            cli.initialize_queue(settings)
        assert caught.value.args == (message,)
    assert calls[0] == "enter"
    assert calls[1] == ("SELECT pg_advisory_xact_lock(193712348)", (), {})
    assert calls[2] == ("SELECT to_regclass('public.procrastinate_jobs')", (), {})
    assert calls[3] == (
        "SELECT value FROM platform_metadata WHERE key = 'queue_schema_version'",
        (),
        {},
    )
    if exists is None and installed is None:
        assert calls[4:6] == [
            ("QUEUE DDL", (), {"prepare": False}),
            (
                "INSERT INTO platform_metadata (key, value) VALUES ('queue_schema_version', %s)",
                (("pinned",),),
                {},
            ),
        ]
    else:
        assert len(calls) == 5
    assert calls[-1] == ("exit", RuntimeError if message is not None else None)
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("arguments", [[], ["--help"], ["--unknown"]])
def test_broken_output_destination_cannot_emit_an_original_exception(
    monkeypatch, offline, capsys, arguments
):
    class BrokenOutput:
        def write(self, _text):
            raise OSError(PRIVATE)

        def flush(self):
            raise OSError(PRIVATE)

    with monkeypatch.context() as patch:
        patch.setattr(sys, "stdout", BrokenOutput())
        patch.setattr(sys, "stderr", BrokenOutput())
        assert invoke(patch, arguments) == (2 if arguments == ["--unknown"] else 1)
    assert capsys.readouterr() == ("", "")
