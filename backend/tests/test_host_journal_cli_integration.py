"""Actual CLI protocols with explicit inert source seams; no service resources."""

import json
import os
import sys
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from laicai.platform import backup_schedule as schedule
from laicai.platform import backup_schedule_cli as schedule_cli
from laicai.platform import config
from laicai.platform import host_journal as journal
from laicai.platform import host_journal_adapters as adapters
from laicai.platform import host_journal_files as files
from laicai.platform import local_backup_cli as backup_cli

NOW = datetime(2026, 10, 27, 6, 7, 8, tzinfo=UTC)
PRIVATE = "SYNTHETIC_PRIVATE_CREDENTIAL_OR_SOURCE_VALUE"
CONTEXT = {
    "api_instance_id": None,
    "schema_revision": None,
    "source_fingerprint": None,
    "access_policy_fingerprint": None,
}


@pytest.fixture(autouse=True)
def isolated_shells(monkeypatch, tmp_path):
    for name in list(os.environ):
        if name.upper().startswith(("LAICAI_", "PG")):
            monkeypatch.delenv(name)
    monkeypatch.setattr(backup_cli, "configure_safe_logging", lambda **_: None)
    monkeypatch.setattr(schedule_cli, "configure_safe_logging", lambda **_: None)
    monkeypatch.setattr(backup_cli, "_load_runtime", lambda: None)
    options = SimpleNamespace(enabled=True, root=tmp_path / "source-backups")
    monkeypatch.setattr(backup_cli, "BackupSettings", lambda: options)
    monkeypatch.setattr(backup_cli, "Settings", lambda: SimpleNamespace())
    monkeypatch.setattr(config, "Settings", lambda: SimpleNamespace())
    monkeypatch.setattr(journal, "now", lambda: NOW)


def source_result(kind):
    if kind == "create":
        return {
            "status": "created",
            "backup_id": "a" * 32,
            "archive_verification": "toc_only",
            "retention": "confirmed",
            "removed_count": 0,
        }
    if kind == "retention_unknown":
        return {**source_result("create"), "retention": "unconfirmed", "removed_count": None}
    if kind == "inspect":
        return {
            "status": "archive_verified",
            "backup_id": "a" * 32,
            "archive_verification": "toc_only",
            "completed_at": "2026-10-27T06:07:08+00:00",
        }
    return {
        "status": {"plan": "planned", "install": "installed", "remove": "removed"}[kind],
        "plan_id": "b" * 32,
    }


def install_source(monkeypatch, tmp_path, kind, *, behavior=None):
    if kind in {"create", "retention_unknown", "inspect"}:
        command = "inspect" if kind == "inspect" else "create"
        argv = ["inspect", "--backup-id", "a" * 32] if kind == "inspect" else ["--once"]
        source = Mock(return_value=source_result(kind), side_effect=behavior)
        monkeypatch.setattr(backup_cli, command, source)
        return backup_cli, argv, source, "backup." + command
    if kind == "plan":
        from laicai.platform import local_backup_service

        monkeypatch.setattr(local_backup_service, "BackupSettings", lambda: SimpleNamespace())
    source = Mock(return_value=source_result(kind), side_effect=behavior)
    monkeypatch.setattr(schedule, kind, source)
    return (
        schedule_cli,
        [kind, "--plan-root", str(tmp_path / "source-plan")],
        source,
        ("backup.schedule." + kind),
    )


def assert_original_stdout(captured, cli, value):
    expected = (
        json.dumps(value, sort_keys=True, allow_nan=False)
        if cli is backup_cli
        else (json.dumps(value, ensure_ascii=True, allow_nan=False))
    )
    assert captured.out == expected + "\n"
    assert PRIVATE not in captured.out + captured.err


def assert_notice(raw, status, occurrence):
    value = json.loads(raw)
    assert value == {
        "contract": "host-journal-registration/v1",
        "occurrence_id": occurrence,
        "status": status,
    }


def noisy_failure(*_args, **_kwargs):
    print(PRIVATE)
    print(PRIVATE, file=sys.stderr)
    raise OSError(PRIVATE)


@pytest.mark.parametrize(
    "kind", ["create", "retention_unknown", "inspect", "plan", "install", "remove"]
)
def test_default_off_calls_source_once_without_root_hash_or_adapter_IO(
    kind, tmp_path, monkeypatch, capsys
):
    cli, argv, source, _ = install_source(monkeypatch, tmp_path, kind)
    forbidden = [Mock(side_effect=noisy_failure) for _ in range(4)]
    monkeypatch.setattr(files, "open_root", forbidden[0])
    monkeypatch.setattr(files, "read_private_file", forbidden[1])
    monkeypatch.setattr(journal, "cli_context", forbidden[2])
    monkeypatch.setattr(
        adapters, "backup_result" if cli is backup_cli else "schedule_result", forbidden[3]
    )
    assert cli.main(argv) == (3 if kind == "retention_unknown" else 0)
    assert_original_stdout(capsys.readouterr(), cli, source_result(kind))
    source.assert_called_once()
    for boundary in forbidden:
        boundary.assert_not_called()


@pytest.mark.parametrize(
    "kind", ["create", "retention_unknown", "inspect", "plan", "install", "remove"]
)
@pytest.mark.parametrize("phase", ["begin", "finish", "adapter"])
def test_journal_faults_keep_exact_business_protocol_and_single_call(
    kind, phase, tmp_path, monkeypatch, capsys
):
    cli, argv, source, action = install_source(monkeypatch, tmp_path, kind)
    occurrence = None
    if phase == "begin":
        boundary = Mock(side_effect=noisy_failure)
        monkeypatch.setattr(journal, "begin_cli", boundary)
    else:
        root = files.open_root(tmp_path / "journal", create=True, now=NOW)
        attempt = journal.begin(
            action,
            root_path=root.path,
            actor={"kind": "local_program", "channel": "cli"},
            context=CONTEXT,
        )
        assert attempt.status == "started"
        occurrence = attempt.occurrence_id
        monkeypatch.setattr(journal, "begin_cli", Mock(return_value=attempt))
        boundary = Mock(side_effect=noisy_failure)
        monkeypatch.setattr(
            journal if phase == "finish" else adapters,
            "finish_from"
            if phase == "finish"
            else ("backup_result" if cli is backup_cli else "schedule_result"),
            boundary,
        )
    assert cli.main(argv) == (3 if kind == "retention_unknown" else 0)
    captured = capsys.readouterr()
    assert_original_stdout(captured, cli, source_result(kind))
    assert_notice(captured.err, "unconfirmed", occurrence)
    source.assert_called_once()
    boundary.assert_called_once()


@pytest.mark.parametrize("shell", ["backup", "schedule"])
@pytest.mark.parametrize("failure", [OSError, KeyboardInterrupt])
@pytest.mark.parametrize("unknown_finish_fails", [False, True])
def test_original_source_error_exit_and_unknown_are_preserved_after_audit_failure(
    shell, failure, unknown_finish_fails, tmp_path, monkeypatch, capsys
):
    kind = "create" if shell == "backup" else "install"
    cli, argv, source, action = install_source(
        monkeypatch, tmp_path, kind, behavior=failure(PRIVATE)
    )
    root = files.open_root(tmp_path / "journal", create=True, now=NOW)
    attempt = journal.begin(
        action,
        root_path=root.path,
        actor={"kind": "local_program", "channel": "cli"},
        context=CONTEXT,
    )
    monkeypatch.setattr(journal, "begin_cli", Mock(return_value=attempt))
    if unknown_finish_fails:
        monkeypatch.setattr(journal, "finish_unknown", Mock(side_effect=noisy_failure))
    assert cli.main(argv) == (130 if shell == "backup" and failure is KeyboardInterrupt else 3)
    captured = capsys.readouterr()
    assert_original_stdout(
        captured,
        cli,
        {
            "status": "unconfirmed",
            "reason_code": "LOCAL_BACKUP_OUTCOME_UNCONFIRMED"
            if shell == "backup"
            else ("SCHEDULE_OUTCOME_UNCONFIRMED"),
        },
    )
    assert_notice(
        captured.err, "unconfirmed" if unknown_finish_fails else "recorded", attempt.occurrence_id
    )
    source.assert_called_once()
    record = files.read_all(root)[0]
    assert record.journal_status == ("unconfirmed" if unknown_finish_fails else "recorded")
    if not unknown_finish_fails:
        assert record.finished.outcome == "unconfirmed"


@pytest.mark.parametrize("shell", ["backup", "schedule"])
@pytest.mark.parametrize("entry", ["help", "arguments"])
def test_help_and_bad_arguments_never_admit_journal_or_business(shell, entry, monkeypatch, capsys):
    cli = backup_cli if shell == "backup" else schedule_cli
    begin, opened = Mock(side_effect=noisy_failure), Mock(side_effect=noisy_failure)
    monkeypatch.setattr(journal, "begin_cli", begin)
    monkeypatch.setattr(files, "open_root", opened)
    assert cli.main(["--help"] if entry == "help" else ["invalid-" + PRIVATE]) == (
        0 if entry == "help" else 2
    )
    captured = capsys.readouterr()
    assert PRIVATE not in captured.out + captured.err and captured.err == ""
    begin.assert_not_called()
    opened.assert_not_called()


def test_schedule_status_reads_only_source_metadata_without_host_journal(
    tmp_path, monkeypatch, capsys
):
    value = {
        "contract": "local-backup-schedule/v1",
        "checked_at": "2026-10-27T06:07:08.000000+00:00",
        "state": "unconfigured",
        "reason_code": None,
        "plan": None,
        "last_run": None,
        "last_archive": None,
    }
    source, begin = Mock(return_value=value), Mock(side_effect=noisy_failure)
    monkeypatch.setattr(schedule, "status", source)
    monkeypatch.setattr(journal, "begin_cli", begin)
    assert schedule_cli.main(["status", "--plan-root", str(tmp_path / "source-plan")]) == 0
    captured = capsys.readouterr()
    assert_original_stdout(captured, schedule_cli, value)
    assert captured.err == ""
    source.assert_called_once()
    begin.assert_not_called()
