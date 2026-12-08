"""In-process CLI seams only; no live reader, global logging hook or private export."""

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from laicai.execution import real_finance_packet_cli as cli

SECRET = "postgresql+psycopg://user:PRIVATE_CLI_SECRET@127.0.0.1/retained"
IDENTIFIER = "b" * 64
SNAPSHOT = "a" * 64
RECEIPT = "c" * 64


def arguments():
    return [
        "export",
        "--instrument",
        "XSHG:510300",
        "--snapshot",
        SNAPSHOT,
        "--view-context",
        f"v1:{SNAPSHOT}:none:1",
        "--output",
        str(Path(Path.cwd().anchor) / "private-parent" / "new-review"),
        "--calendar-receipt",
        RECEIPT,
    ]


@pytest.fixture
def runtime(monkeypatch):
    events = []
    state = SimpleNamespace(
        events=events,
        read_error=None,
        write_error=None,
        settings_error=None,
        logging_error=None,
        written={
            "status": "candidate_only",
            "candidate_id": IDENTIFIER,
            "output": str(Path(Path.cwd().anchor) / "private-parent" / "new-review"),
            "receipt": {"file": "receipt.json", "bytes": 1, "sha256": "d" * 64},
        },
        packet=object(),
        started=datetime(2026, 10, 25, 1, tzinfo=UTC),
        completed=datetime(2026, 10, 25, 2, tzinfo=UTC),
    )

    def configure(*, stream):
        events.append("configure")
        assert stream is cli.sys.__stderr__
        if state.logging_error:
            raise state.logging_error

    def settings():
        events.append("settings")
        if state.settings_error:
            raise state.settings_error
        return object()

    def read(_settings, **options):
        events.append("read")
        print(SECRET)
        print(SECRET, file=cli.sys.stderr)
        assert options["snapshot_id"] == SNAPSHOT
        assert options["calendar_receipt_id"] == RECEIPT
        if state.read_error:
            raise state.read_error
        events.append("reader_cleanup_confirmed")
        return SimpleNamespace(
            packet=state.packet, read_started_at=state.started, read_completed_at=state.completed
        )

    def write(packet, **options):
        events.append("write")
        assert events.index("reader_cleanup_confirmed") < events.index("write")
        assert packet is state.packet
        assert options["read_started_at"] is state.started
        assert options["read_completed_at"] is state.completed
        print(SECRET)
        if state.write_error:
            raise state.write_error
        return state.written

    modules = {
        "laicai.platform.safe_logging": SimpleNamespace(configure_safe_logging=configure),
        "laicai.platform.config": SimpleNamespace(Settings=settings),
        "laicai.execution.real_finance_packet_read": SimpleNamespace(read_candidate=read),
        "laicai.execution.real_finance_packet_files": SimpleNamespace(write_review=write),
    }

    def import_runtime(name):
        events.append(name)
        print(SECRET)
        if name != "laicai.platform.safe_logging":
            assert "configure" in events
        return modules[name]

    monkeypatch.setattr(cli.importlib, "import_module", import_runtime)
    return state


@pytest.mark.parametrize("args", [[], ["--help"], ["export", "--help"]])
def test_default_and_help_have_no_runtime_import_or_io(monkeypatch, capsys, args):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("runtime or path IO was attempted")

    monkeypatch.setattr(cli.importlib, "import_module", forbidden)
    monkeypatch.setattr(Path, "exists", forbidden)
    monkeypatch.setattr(Path, "stat", forbidden)
    assert cli.main(args) == 0
    captured = capsys.readouterr()
    assert captured.out.startswith("Usage: ") and captured.err == ""


@pytest.mark.parametrize(
    "alter",
    [
        lambda args: ["unknown", SECRET],
        lambda args: args[:-2] + ["--output", SECRET],
        lambda args: [*args, "--snapshot", SNAPSHOT],
        lambda args: args[:4] + ["A" * 64] + args[5:],
        lambda args: args[:6] + [f"v1:{'c' * 64}:none:1"] + args[7:],
        lambda args: args[:6] + [f"v1:{SNAPSHOT}:none:0"] + args[7:],
        lambda args: args[:6] + [""] + args[7:],
    ],
)
def test_bad_arguments_do_not_import_runtime_or_echo_values(monkeypatch, capsys, alter):
    monkeypatch.setattr(cli.importlib, "import_module", lambda _: pytest.fail("runtime import"))
    assert cli.main(alter(arguments())) == 2
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip() == cli._ARGUMENTS
    assert SECRET not in captured.err


@pytest.mark.parametrize("receipt", ["latest", "C" * 64, "c" * 63, "", SECRET])
def test_calendar_receipt_is_explicit_exact_lower_hash_before_runtime(monkeypatch, capsys, receipt):
    monkeypatch.setattr(cli.importlib, "import_module", lambda _: pytest.fail("runtime import"))
    args = arguments()
    args[-1] = receipt
    assert cli.main(args) == 2
    output = capsys.readouterr()
    assert output.out == "" and output.err.strip() == cli._ARGUMENTS
    assert SECRET not in output.err


def test_missing_or_repeated_calendar_receipt_has_no_legacy_fallback(monkeypatch, capsys):
    monkeypatch.setattr(cli.importlib, "import_module", lambda _: pytest.fail("runtime import"))
    for args in (arguments()[:-2], [*arguments(), "--calendar-receipt", RECEIPT]):
        assert cli.main(args) == 2
        output = capsys.readouterr()
        assert output.out == "" and output.err.strip() == cli._ARGUMENTS


def test_success_only_prints_id_after_reader_cleanup_and_private_reopen(runtime, capsys):
    assert cli.main(arguments()) == 0
    captured = capsys.readouterr()
    assert json.loads(captured.out) == {"status": "candidate_only", "candidate_id": IDENTIFIER}
    assert captured.err == "" and SECRET not in captured.out
    assert runtime.events.index("configure") < runtime.events.index("settings")


@pytest.mark.parametrize(
    "failure", ["read_error", "write_error", "settings_error", "logging_error"]
)
def test_all_runtime_failures_are_closed_and_preserve_no_success(runtime, capsys, failure):
    error = ValueError(SECRET)
    error.code = SECRET
    setattr(runtime, failure, error)
    assert cli.main(arguments()) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip() == cli._UNCONFIRMED
    assert SECRET not in captured.err and IDENTIFIER not in captured.err
    if failure in {"read_error", "logging_error", "settings_error"}:
        assert "write" not in runtime.events


def test_read_cleanup_failure_never_calls_writer(runtime, capsys):
    runtime.read_error = RuntimeError(SECRET)
    assert cli.main(arguments()) == 1
    assert "reader_cleanup_confirmed" not in runtime.events and "write" not in runtime.events
    assert capsys.readouterr().out == ""


def test_interrupt_is_unconfirmed_and_never_prints_exception(runtime, capsys):
    runtime.read_error = KeyboardInterrupt(SECRET)
    assert cli.main(arguments()) == 130
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip() == cli._UNCONFIRMED


@pytest.mark.parametrize(
    "written",
    [
        {"status": "approved", "candidate_id": IDENTIFIER},
        {"status": "candidate_only", "candidate_id": "B" * 64},
        None,
    ],
)
def test_bad_writer_result_does_not_become_candidate_success(runtime, capsys, written):
    runtime.written = written
    assert cli.main(arguments()) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.strip() == cli._UNCONFIRMED
