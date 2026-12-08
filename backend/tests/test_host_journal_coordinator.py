"""Closed coordinator/CLI seams and new private temp roots only; no services or PG."""

import json
import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from laicai.platform import host_journal as journal
from laicai.platform import host_journal_cli as cli
from laicai.platform import host_journal_files as files
from laicai.platform import host_journal_routes as routes
from laicai.platform.access_control import Session as AccessSession
from laicai.platform.access_observation_runtime import AccessObservationRuntime, run_sensitive_sync
from laicai.platform.config import Settings
from laicai.platform.host_journal_contract import ConfigurationSummary, Registration, digest

NOW = datetime(2026, 10, 27, 5, 6, 7, tzinfo=UTC)
PRIVATE = "private://DSN-password-or-source-receipt"
ACTOR = {"kind": "local_program", "channel": "cli"}
CONTEXT = {
    "api_instance_id": None,
    "schema_revision": None,
    "source_fingerprint": None,
    "access_policy_fingerprint": None,
}


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    for name in list(os.environ):
        if name.upper().startswith(("LAICAI_", "PG")):
            monkeypatch.delenv(name)
    monkeypatch.setattr(journal, "now", lambda: NOW)
    # Unit CLI calls cannot install process-global logging/exception hooks.
    # The separate fresh-process checks below exercise real safe setup.
    monkeypatch.setattr(cli, "configure_safe_logging", lambda **_: None)


@pytest.fixture
def root(tmp_path):
    return files.open_root(tmp_path / "journal", create=True, now=NOW)


def request(root_path=None, *, static_dir=None, plan_root=None, preview=None, authenticated=False):
    state = SimpleNamespace(
        settings=SimpleNamespace(
            host_journal_root=root_path, static_dir=static_dir, backup_schedule_root=plan_root
        ),
        restore_preview_descriptor=preview,
        host_journal_cleanup_confirmed=True,
        access_runtime=SimpleNamespace(enabled=True),
        local_runtime_identity=SimpleNamespace(
            api_instance_id="00000000-0000-0000-0000-000000000001",
            schema_revision="0050_sensitive_access",
            source_fingerprint="a" * 64,
            access_policy_fingerprint="b" * 64,
        ),
    )
    scope = (
        {"laicai.access_session": (None, AccessSession("a" * 64, 1, 1), 1)} if authenticated else {}
    )
    return SimpleNamespace(app=SimpleNamespace(state=state), scope=scope)


def forbidden(*_args, **_kwargs):
    pytest.fail("default-off/readonly must not perform root/source IO")


def test_default_off_begin_read_and_cli_never_touch_files_or_context(monkeypatch):
    monkeypatch.setattr(files, "open_root", forbidden)
    monkeypatch.setattr(files, "read_all", forbidden)
    monkeypatch.setattr(journal, "cli_context", forbidden)
    monkeypatch.setattr(journal, "PlacementOptions", forbidden)
    monkeypatch.setattr(journal, "JournalOptions", lambda: SimpleNamespace(root=None))
    attempt = journal.begin("backup.create", root_path=None, actor=ACTOR, context=forbidden)
    assert journal.registration(attempt) == Registration(occurrence_id=None, status="disabled")
    assert journal.finish_unknown(attempt).status == "disabled"
    assert journal.begin_cli("backup.create").status == "disabled"
    page = journal.read_page(None, checked_at=NOW)
    assert page.state == "disabled" and page.items == [] and page.member_count is None
    assert journal.begin_http(request(), "report.prepare_export").status == "disabled"


def test_default_off_configuration_observation_does_not_hash_or_resolve_sources(monkeypatch):
    monkeypatch.setattr(files, "open_root", forbidden)
    monkeypatch.setattr(journal, "api_context", forbidden)
    monkeypatch.setattr(journal, "PlacementOptions", forbidden)
    value = journal.observe_effective_configuration(SimpleNamespace(), Settings())
    assert value.status == "disabled" and value.occurrence_id is None


def test_restore_preview_skips_both_HTTP_attempt_and_configuration_before_any_file_IO(
    monkeypatch, tmp_path
):
    monkeypatch.setattr(files, "open_root", forbidden)
    monkeypatch.setattr(journal, "api_context", forbidden)
    monkeypatch.setattr(journal, "PlacementOptions", forbidden)
    req = request(tmp_path / "journal", preview=object())
    assert journal.begin_http(req, "report.prepare_export").status == "disabled"
    assert (
        journal.observe_effective_configuration(req.app.state, req.app.state.settings).status
        == "disabled"
    )


@pytest.mark.parametrize(
    "relative", ["", "backend", "backend/src/journal", "frontend/dist/journal", "scripts/journal"]
)
def test_workspace_payload_and_ancestors_are_rejected(relative):
    workspace = Path(journal.__file__).absolute().parents[4]
    with pytest.raises(ValueError):
        journal.placement(workspace / relative)
    with pytest.raises(ValueError):
        journal.placement(workspace.parent)


def test_only_explicit_workspace_local_or_external_independent_root_is_allowed(tmp_path):
    workspace = Path(journal.__file__).absolute().parents[4]
    assert journal.placement(workspace / ".local" / "journal") == workspace / ".local" / "journal"
    assert journal.placement(tmp_path / "external-journal") == tmp_path / "external-journal"


@pytest.mark.parametrize("relationship", ["same", "inside", "ancestor"])
def test_known_backup_plan_overlap_rejects_in_both_directions(tmp_path, relationship):
    known = tmp_path / "owned-backup-or-plan"
    path = {"same": known, "inside": known / "journal", "ancestor": tmp_path}[relationship]
    with pytest.raises(ValueError):
        journal.placement(path, forbidden_roots=(known,))


def test_HTTP_known_external_static_root_is_rejected_before_journal_files(tmp_path, monkeypatch):
    static = tmp_path / "external-static"
    opened = Mock(side_effect=OSError(PRIVATE))
    monkeypatch.setattr(files, "open_root", opened)
    value = journal.begin_http(
        request(static / "journal", static_dir=static), "report.prepare_export"
    )
    assert value.status == "unconfirmed"
    opened.assert_not_called()


def test_startup_known_external_static_root_is_rejected_before_journal_files(tmp_path, monkeypatch):
    static = tmp_path / "external-static"
    opened = Mock(side_effect=OSError(PRIVATE))
    monkeypatch.setattr(files, "open_root", opened)
    settings = SimpleNamespace(
        host_journal_root=static / "journal", static_dir=static, backup_schedule_root=None
    )
    value = journal.observe_effective_configuration(SimpleNamespace(), settings)
    assert value.status == "unconfirmed"
    opened.assert_not_called()


def test_CLI_known_schedule_root_is_rejected_before_initializing_journal(
    tmp_path, monkeypatch, capsys
):
    known = tmp_path / "plan-root"
    monkeypatch.setenv("LAICAI_BACKUP_SCHEDULE_ROOT", str(known))
    opened = Mock(side_effect=OSError(PRIVATE))
    monkeypatch.setattr(files, "open_root", opened)
    assert cli.main(["init", "--root", str(known / "journal")]) == 3
    opened.assert_not_called()
    assert PRIVATE not in capsys.readouterr().out


def test_placement_options_use_actual_app_static_plan_and_independent_backup_environment(
    tmp_path, monkeypatch
):
    static, plan, backup, extra = (
        tmp_path / name for name in ("static", "plan", "backup", "extra")
    )
    monkeypatch.setenv("LAICAI_STATIC_DIR", str(tmp_path / "ambient-static"))
    monkeypatch.setenv("LAICAI_BACKUP_SCHEDULE_ROOT", str(tmp_path / "ambient-plan"))
    monkeypatch.setenv("LAICAI_BACKUP_ROOT", str(backup))
    # Independent pointer settings must not validate unrelated credentials or flags.
    monkeypatch.setenv("LAICAI_AUTH_ENABLED", "invalid-auth-flag")
    monkeypatch.setenv("LAICAI_BACKUP_ENABLED", "invalid-backup-flag")
    value = journal.configured_forbidden(
        SimpleNamespace(static_dir=static, backup_schedule_root=plan), extra=(extra,)
    )
    assert value == (static, plan, backup, extra)
    assert journal.configured_forbidden(SimpleNamespace()) == (None, None, backup)


def test_real_started_and_finished_keep_business_unconfirmed_distinct_from_file_registration(root):
    attempt = journal.begin("backup.create", root_path=root.path, actor=ACTOR, context=CONTEXT)
    assert attempt.status == "started" and attempt.started.object.id == attempt.occurrence_id
    pending = journal.read_page(root.path, checked_at=NOW)
    assert pending.member_count == 1 and pending.items[0].journal_status == "unconfirmed"
    result = journal.finish_unknown(attempt)
    assert result.status == "recorded"
    complete = journal.read_page(root.path, checked_at=NOW)
    assert complete.items[0].finished.outcome == "unconfirmed"
    assert complete.items[0].journal_status == "recorded"


def test_unconfirmed_start_does_not_retry_or_allocate_replacement_identity(monkeypatch, tmp_path):
    opened = Mock(side_effect=files.HostJournalFilesError())
    appended = Mock()
    monkeypatch.setattr(files, "open_root", opened)
    monkeypatch.setattr(files, "append_finished", appended)
    context = Mock()
    attempt = journal.begin(
        "backup.create", root_path=tmp_path / "missing", actor=ACTOR, context=context
    )
    assert attempt.status == "unconfirmed" and attempt.occurrence_id is not None
    for _ in range(2):
        assert journal.finish_unknown(attempt).occurrence_id == attempt.occurrence_id
    assert opened.call_count == 1 and context.call_count == appended.call_count == 0


def test_original_finished_bytes_are_never_rewritten_after_a_repeated_finish(root):
    attempt = journal.begin("backup.create", root_path=root.path, actor=ACTOR, context=CONTEXT)
    assert journal.finish_unknown(attempt).status == "recorded"
    path = root.path / (attempt.occurrence_id + ".finished.json")
    original = path.read_bytes()
    assert journal.finish_unknown(attempt).status == "unconfirmed"
    assert path.read_bytes() == original


@pytest.mark.parametrize("phase", ["begin", "finish"])
def test_own_file_cleanup_unknown_is_folded_into_lifespan_without_changing_business_value(
    root, monkeypatch, phase
):
    state = SimpleNamespace(host_journal_cleanup_confirmed=True)
    error = files.HostJournalFilesError(cleanup_confirmed=False)
    if phase == "begin":
        monkeypatch.setattr(files, "append_started", Mock(side_effect=error))
    attempt = journal.begin(
        "backup.create", root_path=root.path, actor=ACTOR, context=CONTEXT, lifecycle_state=state
    )
    if phase == "finish":
        monkeypatch.setattr(files, "append_finished", Mock(side_effect=error))
    result = journal.finish_unknown(attempt)
    assert result.status == "unconfirmed" and state.host_journal_cleanup_confirmed is False


def test_auxiliary_source_builder_failure_preserves_business_return_and_original_identity(root):
    attempt = journal.begin("backup.create", root_path=root.path, actor=ACTOR, context=CONTEXT)
    business = object()
    builder = Mock(side_effect=ValueError(PRIVATE))

    def operation():
        result = business
        registered = journal.finish_from(attempt, builder, result)
        return result, registered

    result, registered = operation()
    assert result is business
    assert registered.status == "unconfirmed" and registered.occurrence_id == attempt.occurrence_id
    builder.assert_called_once_with(business)
    records = files.read_all(root)
    assert len(records) == 1 and records[0].finished is None


def test_malformed_source_context_is_unconfirmed_without_appending_private_shape(root):
    attempt = journal.begin(
        "backup.create", root_path=root.path, actor=ACTOR, context={**CONTEXT, "dsn": PRIVATE}
    )
    assert attempt.status == "unconfirmed" and files.read_all(root) == ()
    assert [path.name for path in root.path.iterdir()] == ["root.json"]


def test_configuration_summary_is_safe_and_binds_original_frozen_API_context(root):
    req = request(root.path)
    settings = req.app.state.settings
    for name in ConfigurationSummary.model_fields:
        if name not in {
            "database_configured",
            "static_serving_configured",
            "backup_schedule_configured",
        }:
            setattr(settings, name, 3 if name == "db_connect_timeout" else False)
    settings.database_url = PRIVATE
    settings.password_verifier = PRIVATE
    settings.access_configuration_fingerprint = PRIVATE
    value = journal.observe_effective_configuration(req.app.state, settings)
    assert value.status == "recorded"
    record = files.read_all(root)[0]
    summary = record.finished.details.summary
    assert summary.database_configured is True
    assert summary.static_serving_configured is False
    assert summary.backup_schedule_configured is False
    assert record.finished.details.kind == "configuration_effective_v2"
    assert summary.intraday_monitor_enabled is False
    assert summary.intraday_source_fingerprint is None
    assert record.started.action == "config.observed_effective"
    assert record.started.actor.channel == "startup"
    assert record.started.context.source_fingerprint == "a" * 64
    assert record.started.context.access_policy_fingerprint == "b" * 64
    assert record.finished.object.id == req.app.state.local_runtime_identity.api_instance_id
    assert record.finished.after_version.sha256 == digest(summary)
    assert PRIVATE.encode() not in b"".join(path.read_bytes() for path in root.path.iterdir())


@pytest.mark.parametrize("source_url", [None, "http://127.0.0.1:9099/private-quotes"])
def test_configuration_v2_records_only_monitor_source_digest(root, source_url):
    from laicai.platform.access_control import intraday_configuration_summary

    req = request(root.path)
    settings = Settings(
        host_journal_root=root.path,
        intraday_monitor_enabled=True,
        intraday_source_url=source_url,
    )
    req.app.state.settings = settings
    value = journal.observe_effective_configuration(req.app.state, settings)
    assert value.status == "recorded"
    record = files.read_all(root)[0]
    assert record.finished.details.summary.intraday_monitor_enabled is True
    assert (
        record.finished.details.summary.intraday_source_fingerprint
        == intraday_configuration_summary(settings)["intraday_source_fingerprint"]
    )
    if source_url is not None:
        assert source_url.encode() not in b"".join(
            path.read_bytes() for path in root.path.iterdir()
        )


def test_read_failure_is_never_a_fake_empty_available_page(root, monkeypatch):
    monkeypatch.setattr(files, "read_all", Mock(side_effect=files.HostJournalFilesError()))
    with pytest.raises(files.HostJournalFilesError):
        journal.read_page(root.path, checked_at=NOW)


@pytest.mark.parametrize("authenticated", [False, True])
def test_HTTP_actor_comes_only_from_actual_server_session_and_frozen_context(root, authenticated):
    req = request(root.path, authenticated=authenticated)
    attempt = journal.begin_http(req, "report.prepare_export")
    assert attempt.status == "started"
    assert attempt.started.actor.kind == (
        "authenticated_single_user" if authenticated else "unauthenticated_request"
    )
    assert attempt.started.actor.channel == "http"
    assert (
        attempt.started.context.api_instance_id
        == req.app.state.local_runtime_identity.api_instance_id
    )


def test_header_metadata_is_closed_and_unknown_does_not_become_recorded():
    assert journal.headers({"occurrence_id": None, "status": "recorded"}) == {
        journal.STATUS_HEADER: "unconfirmed"
    }
    assert journal.headers(Registration(occurrence_id="a" * 32, status="unconfirmed")) == {
        journal.ID_HEADER: "a" * 32,
        journal.STATUS_HEADER: "unconfirmed",
    }


def test_sync_runtime_guard_closes_admission_and_tracks_cleanup_unknown():
    runtime = AccessObservationRuntime()
    state = SimpleNamespace(access_observation_runtime=runtime, host_journal_cleanup_confirmed=True)
    assert run_sensitive_sync(state, lambda: "completed") == "completed" and runtime.idle()
    runtime.close()
    called = Mock()
    with pytest.raises(RuntimeError, match="CLOSING"):
        run_sensitive_sync(state, called)
    called.assert_not_called()


@pytest.mark.parametrize("primary", [ValueError(PRIVATE), KeyboardInterrupt()])
def test_sync_runtime_secondary_finish_failure_preserves_exact_primary(primary):
    runtime = SimpleNamespace(
        begin=lambda: "original-token", finish=Mock(side_effect=OSError(PRIVATE))
    )
    state = SimpleNamespace(access_observation_runtime=runtime, host_journal_cleanup_confirmed=True)

    def operation():
        raise primary

    with pytest.raises(type(primary)) as caught:
        run_sensitive_sync(state, operation)
    assert caught.value is primary and state.host_journal_cleanup_confirmed is False
    runtime.finish.assert_called_once_with("original-token")


def test_sync_runtime_secondary_finish_failure_cannot_claim_completed_read():
    secondary = OSError(PRIVATE)
    runtime = SimpleNamespace(begin=lambda: "original-token", finish=Mock(side_effect=secondary))
    state = SimpleNamespace(access_observation_runtime=runtime, host_journal_cleanup_confirmed=True)
    with pytest.raises(OSError) as caught:
        run_sensitive_sync(state, lambda: "not-yet-confirmed")
    assert caught.value is secondary and state.host_journal_cleanup_confirmed is False


@pytest.mark.parametrize("code", ["HOST_JOURNAL_UNCONFIRMED", "HOST_JOURNAL_CAPACITY_EXCEEDED"])
def test_read_route_error_is_closed_no_store_and_never_fake_empty(tmp_path, monkeypatch, code):
    from fastapi import HTTPException, Response

    req = request(tmp_path / "journal")
    req.query_params = {}
    error = files.HostJournalFilesError(code, cleanup_confirmed=False)
    monkeypatch.setattr(journal, "read_page", Mock(side_effect=error))
    with pytest.raises(HTTPException) as caught:
        routes.get_host_journal(req, Response())
    assert caught.value.status_code == 503
    assert set(caught.value.detail) == {"code", "message"}
    assert caught.value.detail["code"] == (
        "HOST_JOURNAL_CAPACITY"
        if code.endswith("CAPACITY_EXCEEDED")
        else "HOST_JOURNAL_UNAVAILABLE"
    )
    assert caught.value.headers == routes.HEADERS
    assert PRIVATE not in json.dumps(caught.value.detail)
    assert req.app.state.host_journal_cleanup_confirmed is False


def test_CLI_real_private_init_and_read_only_emit_closed_safe_result(tmp_path, capsys):
    path = tmp_path / "journal"
    assert cli.main(["init", "--root", str(path)]) == 0
    initialized = json.loads(capsys.readouterr().out)
    assert set(initialized) == {"status", "root_id"} and initialized["status"] == "initialized"
    assert cli.main(["read", "--root", str(path)]) == 0
    page = json.loads(capsys.readouterr().out)
    assert page["state"] == "available" and page["member_count"] == 0
    assert cli.main(["init", "--root", str(path)]) == 3
    assert json.loads(capsys.readouterr().out)["status"] == "unconfirmed"


def test_CLI_runtime_noise_and_exception_are_not_retained(tmp_path, monkeypatch, capsys):
    def failure(*_args, **_kwargs):
        print(PRIVATE)
        print(PRIVATE, file=sys.stderr)
        raise OSError(PRIVATE)

    monkeypatch.setattr(files, "open_root", failure)
    assert cli.main(["init", "--root", str(tmp_path / "journal")]) == 3
    captured = capsys.readouterr()
    assert captured.err == "" and PRIVATE not in captured.out
    assert json.loads(captured.out) == {
        "status": "unconfirmed",
        "reason_code": "HOST_JOURNAL_UNAVAILABLE",
    }


def test_CLI_logging_setup_failure_is_static_before_domain_operations(monkeypatch, capsys):
    monkeypatch.setattr(cli, "configure_safe_logging", Mock(side_effect=ValueError(PRIVATE)))
    monkeypatch.setattr(files, "open_root", forbidden)
    assert cli.main(["--help"]) == 3
    captured = capsys.readouterr()
    assert captured.err == "" and PRIVATE not in captured.out
    assert json.loads(captured.out) == {
        "status": "unconfirmed",
        "reason_code": "HOST_JOURNAL_UNAVAILABLE",
    }


@pytest.mark.parametrize("args,expected", [(["--help"], 0), (["read", "--root", "relative"], 2)])
def test_CLI_help_and_bad_arguments_fresh_process_never_import_files_or_business_sources(
    tmp_path, args, expected
):
    program = """
import sys
blocked = {
    'laicai.platform.host_journal', 'laicai.platform.host_journal_files',
    'laicai.platform.local_backup_service',
}
class Block:
    def find_spec(self, fullname, *args):
        if fullname in blocked:
            raise AssertionError('domain FS import forbidden')
sys.meta_path.insert(0, Block())
from laicai.platform import host_journal_cli as cli
assert not blocked.intersection(sys.modules)
raise SystemExit(cli.main(ARGS))
""".replace("ARGS", repr(args))
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("LAICAI_", "PG", "PYTHON"))
    }
    completed = subprocess.run(
        [sys.executable, "-I", "-B", "-c", program],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert completed.returncode == expected
    if expected == 0:
        assert "Usage:" in completed.stdout
    else:
        assert json.loads(completed.stdout) == {
            "status": "rejected",
            "reason_code": "HOST_JOURNAL_ARGUMENTS_REJECTED",
        }
    assert (
        "Traceback" not in completed.stderr and "domain FS import forbidden" not in completed.stderr
    )
