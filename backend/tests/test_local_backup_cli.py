"""No process-wide logging changes or real backup IO in CLI unit tests."""

import json
import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from laicai.platform import local_backup_cli as cli


@pytest.fixture(autouse=True)
def safe_shell(monkeypatch):
    monkeypatch.setattr(cli, "configure_safe_logging", lambda **kwargs: None)
    monkeypatch.setattr(cli, "_load_runtime", lambda: None)
    monkeypatch.setattr(cli, "BackupSettings", lambda: SimpleNamespace(enabled=False))


def test_help_does_not_import_runtime(monkeypatch, capsys):
    monkeypatch.setattr(cli, "_load_runtime", lambda: pytest.fail("runtime import during help"))
    assert cli.main(["--help"]) == 0
    assert "--new-empty" in capsys.readouterr().out


@pytest.mark.parametrize(
    "args",
    [
        [],
        ["restore"],
        ["restore", "--backup-id", "a" * 32],
        ["create", "--reason", "daily"],
        ["inspect", "--backup-id", "../private"],
        ["init", "postgresql://unsafe"],
        [object()],
        ["--once", "extra"],
    ],
)
def test_bad_arguments_never_echo_values(args, capsys):
    assert cli.main(args) == 2
    output = json.loads(capsys.readouterr().out)
    assert output == {"status": "rejected", "reason_code": "LOCAL_BACKUP_ARGUMENTS_REJECTED"}


def test_disabled_does_not_load_database_settings(monkeypatch, capsys):
    monkeypatch.setattr(cli, "Settings", lambda: pytest.fail("database settings while disabled"))
    assert cli.main(["--once"]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "disabled"}


def test_runtime_prints_and_errors_are_not_protocol(monkeypatch, capsys):
    def fail():
        print("password-must-not-appear")
        raise RuntimeError("connection-private-url")

    monkeypatch.setattr(cli, "BackupSettings", fail)
    assert cli.main(["--once"]) == 3
    text = capsys.readouterr().out
    assert "password" not in text and "connection" not in text
    assert json.loads(text) == {
        "status": "unconfirmed",
        "reason_code": "LOCAL_BACKUP_OUTCOME_UNCONFIRMED",
    }


def test_only_closed_service_result_can_escape(monkeypatch, capsys):
    monkeypatch.setattr(cli, "BackupSettings", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr(
        cli,
        "initialize",
        lambda *a, **k: {"status": "initialized", "root_id": "a" * 32, "secret": "bad"},
    )
    assert cli.main(["init"]) == 3
    assert "bad" not in capsys.readouterr().out


def test_keyboard_interrupt_exit_is_preserved(monkeypatch, capsys):
    def fail():
        raise KeyboardInterrupt

    monkeypatch.setattr(cli, "BackupSettings", fail)
    assert cli.main(["--once"]) == 130
    assert json.loads(capsys.readouterr().out)["status"] == "unconfirmed"


def test_restore_never_constructs_source_settings(monkeypatch, capsys):
    monkeypatch.setattr(cli, "BackupSettings", lambda: SimpleNamespace(enabled=True))
    monkeypatch.setattr(cli, "Settings", lambda: pytest.fail("source settings in restore"))
    monkeypatch.setattr(cli, "restore", lambda *a, **k: {"status": "disabled"})
    assert cli.main(["restore", "--backup-id", "a" * 32, "--new-empty"]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "disabled"}


def test_logging_setup_direct_stderr_cannot_leak(monkeypatch, capsys):
    import sys

    def broken(**kwargs):
        print("SYNTHETIC_PRIVATE_STDERR", file=sys.stderr)
        raise RuntimeError("setup-private")

    monkeypatch.setattr(cli, "configure_safe_logging", broken)
    assert cli.main(["--once"]) == 3
    captured = capsys.readouterr()
    assert "PRIVATE" not in captured.err and "private" not in captured.out
    assert json.loads(captured.out)["status"] == "unconfirmed"


@pytest.mark.parametrize("arguments,expected", [(["--help"], 0), (["--once"], 0), (["bad"], 2)])
def test_fresh_process_protocol_without_any_database(arguments, expected):
    root = Path(__file__).resolve().parents[2]
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}
    }
    environment.update(
        PYTHONPATH=str(root / "backend/src"),
        LAICAI_BACKUP_ENABLED="0",
        LAICAI_DATABASE_URL="PRIVATE_INVALID_URL_MUST_NOT_BE_READ",
    )
    child = subprocess.run(
        [sys.executable, "-m", "laicai.platform.local_backup_cli", *arguments],
        cwd=root,
        env=environment,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=10,
        creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        check=False,
    )
    assert child.returncode == expected
    assert not child.stderr
    assert b"PRIVATE" not in child.stdout
    if arguments == ["--once"]:
        assert json.loads(child.stdout) == {"status": "disabled"}
    elif expected == 2:
        assert json.loads(child.stdout)["reason_code"] == "LOCAL_BACKUP_ARGUMENTS_REJECTED"
    else:
        assert b"--new-empty" in child.stdout
