"""Closed protocol tests; no scheduler, real credentials, PG or backup writes."""

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from laicai.main import create_app
from laicai.platform import backup_schedule as schedule
from laicai.platform import backup_schedule_cli as cli
from laicai.platform.config import Settings


@pytest.fixture(autouse=True)
def no_global_logging(monkeypatch):
    monkeypatch.setattr(cli, "configure_safe_logging", lambda **_kwargs: None)


@pytest.mark.parametrize(
    "argv",
    [
        [],
        ["plan"],
        ["install", "--root", "x"],
        ["run", "--plan-root", "."],
        ["remove", "--plan-root", "relative"],
        ["help"],
        ["--help", "extra"],
    ],
)
def test_bad_arguments_do_not_load_service_or_reveal_input(argv, monkeypatch, capsys):
    monkeypatch.setattr(schedule, "_native", lambda: pytest.fail("Unexpected native call"))
    assert cli.main(argv) == 2
    assert json.loads(capsys.readouterr().out) == {
        "status": "rejected",
        "reason_code": "SCHEDULE_ARGUMENTS_REJECTED",
    }


def test_help_is_finite_without_runtime_calls(monkeypatch, capsys):
    monkeypatch.setattr(schedule, "_native", lambda: pytest.fail("Unexpected native call"))
    assert cli.main(["--help"]) == 0
    assert "current logged-in Windows user" in capsys.readouterr().out


def test_disabled_plan_never_opens_private_path(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LAICAI_BACKUP_ENABLED", "0")
    monkeypatch.setattr(schedule, "_native", lambda: pytest.fail("Unexpected native call"))
    target = tmp_path / "never-created"
    assert cli.main(["plan", "--plan-root", str(target)]) == 0
    assert json.loads(capsys.readouterr().out) == {"status": "disabled"}
    assert not target.exists()


@pytest.mark.parametrize(
    "action,status",
    [
        ("install", "installed"),
        ("remove", "removed"),
        ("run", "not_due"),
        ("run", "created"),
        ("run", "unconfirmed"),
        ("run", "rejected"),
    ],
)
def test_closed_cli_receipts_keep_codes_separate(action, status, tmp_path, monkeypatch, capsys):
    value = {"status": status, "plan_id": "a" * 32}
    if action == "run":
        value["run_id"] = "b" * 32
    monkeypatch.setattr(schedule, action, lambda root: value)
    assert cli.main([action, "--plan-root", str(tmp_path)]) == (
        3 if status == "unconfirmed" else 2 if status == "rejected" else 0
    )
    assert json.loads(capsys.readouterr().out) == value


def test_direct_print_and_arbitrary_exception_do_not_escape_protocol(tmp_path, monkeypatch, capsys):
    sentinel = "PRIVATE_PAYLOAD_MUST_NOT_APPEAR"

    def bad(_root):
        print(sentinel)
        import sys

        print(sentinel, file=sys.stderr)
        raise RuntimeError(sentinel)

    monkeypatch.setattr(schedule, "install", bad)
    assert cli.main(["install", "--plan-root", str(tmp_path)]) == 3
    output = capsys.readouterr()
    assert sentinel not in output.out + output.err
    assert json.loads(output.out) == {
        "status": "unconfirmed",
        "reason_code": "SCHEDULE_OUTCOME_UNCONFIRMED",
    }


def test_private_keys_in_a_runtime_result_are_not_printed(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(
        schedule,
        "install",
        lambda root: {"status": "installed", "plan_id": "a" * 32, "private": "PRIVATE_VALUE"},
    )
    assert cli.main(["install", "--plan-root", str(tmp_path)]) == 3
    assert "PRIVATE_VALUE" not in capsys.readouterr().out


def test_status_get_is_independent_and_read_only(monkeypatch):
    monkeypatch.setattr(schedule, "_native", lambda: pytest.fail("Unexpected native call"))
    with TestClient(create_app(Settings())) as client:
        response = client.get("/api/v1/backup-schedule")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.json() == {
        "contract": schedule.CONTRACT,
        "checked_at": response.json()["checked_at"],
        "state": "unconfigured",
        "reason_code": None,
        "plan": None,
        "last_run": None,
        "last_archive": None,
    }


@pytest.mark.parametrize("query", ["?root=private", "?task=x", "?root=one&root=two", "?refresh=1"])
def test_get_rejects_browser_selected_targets_before_native_read(query, monkeypatch):
    monkeypatch.setattr(schedule, "_native", lambda: pytest.fail("Unexpected native call"))
    with TestClient(create_app(Settings())) as client:
        response = client.get("/api/v1/backup-schedule" + query)
    assert response.status_code == 400
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": {"code": "SCHEDULE_QUERY_INVALID"}}


def test_api_unavailable_plan_does_not_render_local_paths(monkeypatch, tmp_path):
    secret_path = tmp_path / "local-private-identifier"
    monkeypatch.setattr(
        schedule, "_native", lambda: (_ for _ in ()).throw(RuntimeError(str(secret_path)))
    )
    with TestClient(create_app(Settings(backup_schedule_root=secret_path))) as client:
        response = client.get("/api/v1/backup-schedule")
    assert response.status_code == 200
    assert response.json()["state"] == "unavailable"
    assert response.json()["plan"] is None
    assert str(secret_path) not in response.text


def test_status_never_opens_unconfigured_root(monkeypatch):
    monkeypatch.setattr(
        schedule, "_root", lambda *args, **kwargs: pytest.fail("Unexpected filesystem call")
    )
    assert schedule.status(Settings())["state"] == "unconfigured"


def test_absolute_cli_paths_are_required():
    command, path, binding = cli._arguments(["status", "--plan-root", str(Path.cwd())])
    assert binding == {"state": "disabled", "root": None}
    assert command == "status" and path.is_absolute()


@pytest.mark.parametrize(
    "extra",
    [
        ["--host-journal-mode", "configured"],
        ["--host-journal-mode", "disabled", "--host-journal-root", "relative"],
        ["--host-journal-mode", "unconfirmed", "--host-journal-root", "C:\\journal"],
        ["--host-journal-mode", "configured", "--host-journal-root", "relative"],
        ["--host-journal-mode", "unknown"],
        ["--host-journal-root", "C:\\journal"],
    ],
)
def test_run_audit_flags_are_closed_before_any_service(extra, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(schedule, "run", lambda root: pytest.fail("invalid arguments reached run"))
    assert cli.main(["run", "--plan-root", str(tmp_path), *extra]) == 2
    assert json.loads(capsys.readouterr().out) == {
        "status": "rejected",
        "reason_code": "SCHEDULE_ARGUMENTS_REJECTED",
    }


def test_run_without_flags_is_disabled_before_environment_configuration_or_metadata_io(
    tmp_path, monkeypatch, capsys
):
    from laicai.platform import host_journal as journal
    from laicai.platform import host_journal_adapters as adapters

    def forbidden(*args, **kwargs):
        pytest.fail("disabled run audit crossed its zero-IO boundary")

    monkeypatch.setenv("LAICAI_HOST_JOURNAL_ROOT", str(tmp_path / "terminal-root-MUST-NOT-ADOPT"))
    monkeypatch.setattr(journal, "JournalOptions", forbidden)
    monkeypatch.setattr(journal, "configured_forbidden", forbidden)
    monkeypatch.setattr(journal, "cli_context", forbidden)
    monkeypatch.setattr(adapters, "schedule_run_result", forbidden)
    value = {"status": "created", "plan_id": "a" * 32, "run_id": "b" * 32}
    calls = []
    monkeypatch.setattr(schedule, "run", lambda root: calls.append(root) or value)
    assert cli.main(["run", "--plan-root", str(tmp_path)]) == 0
    result = capsys.readouterr()
    assert json.loads(result.out) == value and result.err == ""
    assert calls == [tmp_path]


@pytest.mark.parametrize(
    "status,exit_code", [("created", 0), ("not_due", 0), ("rejected", 2), ("unconfirmed", 3)]
)
def test_configured_run_observes_only_after_original_closed_result_and_keeps_exit(
    tmp_path, monkeypatch, capsys, status, exit_code
):
    from laicai.platform import host_journal as journal
    from laicai.platform import host_journal_adapters as adapters

    root = tmp_path / "journal --host-journal-mode configured & 日志"
    value = {"status": status, "plan_id": "a" * 32, "run_id": "b" * 32}
    events = []

    def begin(action, *, forbidden_roots, root_path):
        assert action == "backup.schedule.run" and forbidden_roots == (tmp_path,)
        assert root_path == root
        events.append("begin")
        return journal.Attempt("c" * 32, "started")

    def run(path):
        assert path == tmp_path
        events.append("business-return-after-cleanup")
        return value

    def finish(attempt, builder, result, *, plan_root, journal_binding):
        assert builder is adapters.schedule_run_result and result is value
        assert plan_root == tmp_path
        assert journal_binding == {"state": "configured", "root": str(root)}
        events.append("observe-original-result")
        return {"occurrence_id": attempt.occurrence_id, "status": "recorded"}

    monkeypatch.setattr(journal, "begin_cli", begin)
    monkeypatch.setattr(journal, "finish_from", finish)
    monkeypatch.setattr(schedule, "run", run)
    args = [
        "run",
        "--plan-root",
        str(tmp_path),
        "--host-journal-mode",
        "configured",
        "--host-journal-root",
        str(root),
    ]
    assert cli.main(args) == exit_code
    output = capsys.readouterr()
    assert json.loads(output.out) == value
    assert json.loads(output.err)["status"] == "recorded"
    assert events == ["begin", "business-return-after-cleanup", "observe-original-result"]


def test_explicit_unconfirmed_binding_does_not_call_begin_or_adapter_and_cannot_flip_created(
    tmp_path, monkeypatch, capsys
):
    from laicai.platform import host_journal as journal
    from laicai.platform import host_journal_adapters as adapters

    def forbidden(*args, **kwargs):
        pytest.fail("unconfirmed binding attempted journal IO")

    monkeypatch.setattr(journal, "begin_cli", forbidden)
    monkeypatch.setattr(adapters, "schedule_run_result", forbidden)
    value = {"status": "created", "plan_id": "a" * 32, "run_id": "b" * 32}
    monkeypatch.setattr(schedule, "run", lambda root: value)
    assert (
        cli.main(["run", "--plan-root", str(tmp_path), "--host-journal-mode", "unconfirmed"]) == 0
    )
    output = capsys.readouterr()
    assert json.loads(output.out) == value and json.loads(output.err)["status"] == "unconfirmed"


def test_failure_before_closed_run_identity_stays_unknown_without_reopening_latest(
    tmp_path, monkeypatch, capsys
):
    from laicai.platform import host_journal as journal

    events = []
    sentinel = "PRIVATE_UNKNOWN_MUST_NOT_APPEAR"
    monkeypatch.setattr(
        journal, "begin_cli", lambda *args, **kwargs: journal.Attempt("c" * 32, "started")
    )
    monkeypatch.setattr(
        journal, "finish_from", lambda *args, **kwargs: pytest.fail("unknown run got typed adapter")
    )

    def fail(root):
        raise RuntimeError(sentinel)

    def unknown(attempt):
        events.append("unknown")
        return {"occurrence_id": attempt.occurrence_id, "status": "unconfirmed"}

    monkeypatch.setattr(schedule, "run", fail)
    monkeypatch.setattr(journal, "finish_unknown", unknown)
    args = [
        "run",
        "--plan-root",
        str(tmp_path),
        "--host-journal-mode",
        "configured",
        "--host-journal-root",
        str(tmp_path / "journal"),
    ]
    assert cli.main(args) == 3
    output = capsys.readouterr()
    assert json.loads(output.out) == {
        "status": "unconfirmed",
        "reason_code": "SCHEDULE_OUTCOME_UNCONFIRMED",
    }
    assert sentinel not in output.out + output.err and events == ["unknown"]


@pytest.mark.parametrize("result,expected", [("not_due", 0), ("unconfirmed", 3)])
def test_windowless_python_streams_preserve_original_exit(result, expected, tmp_path, monkeypatch):
    import sys

    monkeypatch.setattr(
        schedule, "run", lambda root: {"status": result, "plan_id": "a" * 32, "run_id": "b" * 32}
    )
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    assert cli.main(["run", "--plan-root", str(tmp_path)]) == expected


@pytest.mark.parametrize("value", [{}, [], 5, None], ids=["mapping", "sequence", "integer", "none"])
def test_exception_codes_cannot_inject_an_open_protocol(value):
    assert schedule.BackupScheduleError(value).code == "SCHEDULE_OUTCOME_UNCONFIRMED"


@pytest.mark.parametrize("value", [{}, [], 5, None], ids=["mapping", "sequence", "integer", "none"])
def test_non_string_dependency_codes_remain_closed(value, tmp_path, monkeypatch):
    class UnexpectedError(ValueError):
        code = value

    def bad_native():
        raise UnexpectedError("PRIVATE_ERROR_TEXT")

    monkeypatch.setattr(schedule, "_native", bad_native)
    result = schedule.status(Settings(backup_schedule_root=tmp_path))
    assert result["state"] == "unavailable"
    assert result["reason_code"] == "SCHEDULE_UNAVAILABLE"
    assert result["plan"] is None and "PRIVATE_ERROR_TEXT" not in json.dumps(result)
