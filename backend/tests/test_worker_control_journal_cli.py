"""Real shell/coordinator with inert business seams and private temporary files."""

import json
import os
import socket
import subprocess
import sys
from datetime import UTC, datetime
from unittest.mock import Mock

import pytest
from test_host_journal_worker_adapter import result

from laicai import worker_control as cli
from laicai.platform import host_journal as journal
from laicai.platform import host_journal_files as files
from laicai.platform import host_journal_worker_adapter as adapter
from laicai.platform import safe_logging
from laicai.platform import worker_control as control

NOW = datetime(2026, 10, 27, 7, 0, tzinfo=UTC)
CONTEXT = {
    "api_instance_id": None,
    "schema_revision": "0051_intraday_monitor",
    "source_fingerprint": "a" * 64,
    "access_policy_fingerprint": None,
}
PRIVATE = "PRIVATE_DIAGNOSTIC_MUST_NOT_ESCAPE"


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for name in list(os.environ):
        if name.upper().startswith(("LAICAI_", "PG")):
            monkeypatch.delenv(name)
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda **_: None)
    monkeypatch.setattr(journal, "now", lambda: NOW)
    monkeypatch.setattr(journal, "cli_context", lambda: CONTEXT)

    def forbidden(*args, **kwargs):
        raise AssertionError("PROCESS_FORBIDDEN")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(control.leaf, "NativeProcess", forbidden)


def source(monkeypatch, command, *, error=None):
    value = result(command == "prepare")
    call = Mock(return_value=value, side_effect=error)
    monkeypatch.setattr(control, command, call)
    argv = (
        ["prepare", "--research-only"]
        if command == "prepare"
        else [command, "--control-directory", value["control_directory"]]
    )
    return argv, value, call


def attempt(monkeypatch, tmp_path, command):
    root = files.open_root(tmp_path / "journal", create=True, now=NOW)
    item = journal.begin(
        "worker.control." + command,
        root_path=root.path,
        actor={"kind": "local_program", "channel": "cli"},
        context=CONTEXT,
    )
    assert item.status == "started"
    monkeypatch.setattr(journal, "begin_cli", Mock(return_value=item))
    return root, item


def assert_original(captured, value):
    assert (
        captured.out
        == json.dumps(
            value, ensure_ascii=True, allow_nan=False, sort_keys=True, separators=(",", ":")
        )
        + "\n"
    )
    assert PRIVATE not in captured.out + captured.err


@pytest.mark.parametrize("command", ["prepare", "stop"])
def test_default_disabled_has_no_extra_source_or_adapter_io(command, monkeypatch, capsys):
    argv, value, call = source(monkeypatch, command)
    forbidden = Mock(side_effect=AssertionError("AUDIT_IO_WHILE_DISABLED"))
    monkeypatch.setattr(files, "open_root", forbidden)
    monkeypatch.setattr(adapter, "worker_result", forbidden)
    monkeypatch.setattr(journal, "cli_context", forbidden)
    assert cli.main(argv) == 0
    assert_original(capsys.readouterr(), value)
    call.assert_called_once()
    forbidden.assert_not_called()


@pytest.mark.parametrize("command", ["prepare", "stop"])
def test_actual_root_record_and_notice_after_discard(command, monkeypatch, tmp_path, capsys):
    argv, value, call = source(monkeypatch, command)
    root, item = attempt(monkeypatch, tmp_path, command)
    assert cli.main(argv) == 0
    captured = capsys.readouterr()
    assert_original(captured, value)
    assert json.loads(captured.err) == {
        "contract": "host-journal-registration/v1",
        "occurrence_id": item.occurrence_id,
        "status": "recorded",
    }
    rows = files.read_all(root)
    assert len(rows) == 1
    assert rows[0].finished.outcome == (
        "control_prepared" if command == "prepare" else "stop_verified"
    )
    assert rows[0].finished.source_refs == [] and rows[0].finished.after_version is None
    call.assert_called_once()


@pytest.mark.parametrize("phase", ["begin", "adapter", "finish", "notice"])
@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
def test_auxiliary_failure_never_changes_original_success(
    phase, failure, monkeypatch, tmp_path, capsys
):
    argv, value, call = source(monkeypatch, "stop")

    def broken(*args, **kwargs):
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        raise failure(PRIVATE)

    if phase != "begin":
        attempt(monkeypatch, tmp_path, "stop")
    target, name = (
        (adapter, "worker_result")
        if phase == "adapter"
        else (
            journal,
            {"begin": "begin_cli", "finish": "finish_from", "notice": "cli_notice"}[phase],
        )
    )
    if phase == "notice":
        # Notice itself owns only a static sink, never an arbitrary printer.
        monkeypatch.setattr(target, name, Mock(side_effect=failure(PRIVATE)))
    else:
        monkeypatch.setattr(target, name, broken)
    assert cli.main(argv) == 0
    captured = capsys.readouterr()
    assert_original(captured, value)
    if phase != "notice":
        assert json.loads(captured.err)["status"] == "unconfirmed"
    call.assert_called_once()


@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_business_primary_is_preserved_over_audit_failure(
    failure, cleanup_fails, monkeypatch, tmp_path, capsys
):
    error = failure(PRIVATE)
    argv, _, call = source(monkeypatch, "stop", error=error)
    root, _ = attempt(monkeypatch, tmp_path, "stop")
    if cleanup_fails:
        monkeypatch.setattr(journal, "finish_unknown", Mock(side_effect=SystemExit(PRIVATE)))
    if failure is KeyboardInterrupt:
        with pytest.raises(KeyboardInterrupt) as caught:
            cli.main(argv)
        assert caught.value is error
    else:
        assert cli.main(argv) == 1
    captured = capsys.readouterr()
    assert captured.out == "" and PRIVATE not in captured.err
    lines = captured.err.splitlines()
    if failure is OSError:
        assert lines.pop(0) == "LOCAL_WORKER_CONTROL_UNCONFIRMED"
    assert json.loads(lines[0])["status"] in {"recorded", "unconfirmed"}
    rows = files.read_all(root)
    assert rows[0].finished is None or rows[0].finished.outcome == "unconfirmed"
    call.assert_called_once()


def test_not_ready_code_and_read_only_ready_have_no_inferred_control_event(
    monkeypatch, tmp_path, capsys
):
    argv, _, _ = source(monkeypatch, "stop", error=control.leaf.NotReady())
    root, _ = attempt(monkeypatch, tmp_path, "stop")
    assert cli.main(argv) == 3
    assert capsys.readouterr().err.splitlines()[0] == "LOCAL_WORKER_CONTROL_NOT_READY"
    assert files.read_all(root)[0].finished.outcome == "unconfirmed"
    begin = Mock(side_effect=AssertionError("READY_MUST_NOT_AUDIT"))
    monkeypatch.setattr(journal, "begin_cli", begin)
    argv, value, call = source(monkeypatch, "ready")
    assert cli.main(argv) == 0
    assert_original(capsys.readouterr(), value)
    begin.assert_not_called()
    call.assert_called_once()


def test_stop_replay_is_another_observation_of_identical_completion(monkeypatch, tmp_path, capsys):
    argv, value, call = source(monkeypatch, "stop")
    root = files.open_root(tmp_path / "journal", create=True, now=NOW)

    def begin(action):
        return journal.begin(
            action,
            root_path=root.path,
            actor={"kind": "local_program", "channel": "cli"},
            context=CONTEXT,
        )

    monkeypatch.setattr(journal, "begin_cli", begin)
    for _ in range(2):
        assert cli.main(argv) == 0
        assert_original(capsys.readouterr(), value)
    rows = files.read_all(root)
    assert len(rows) == 2 and call.call_count == 2
    assert rows[0].finished.details == rows[1].finished.details
    assert rows[0].started.occurrence_id != rows[1].started.occurrence_id
