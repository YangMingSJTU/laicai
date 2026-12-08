"""Coordinator tests use owned temporary files and fake IO boundaries, never PostgreSQL."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from laicai.platform import local_backup_service as service
from laicai.platform.config import Settings
from laicai.platform.local_backup_contract import ReleaseInfo, SourceInfo

NOW = datetime(2026, 10, 24, 1, tzinfo=UTC)
IDENTITY = "a" * 32
RELEASE = dict(
    manifest_sha256="b" * 64,
    backend_fingerprint="c" * 64,
    locks_fingerprint="d" * 64,
    frontend_fingerprint=None,
)
SOURCE = SourceInfo(
    database_identity="e" * 64,
    role_identity="f" * 64,
    schema_revision="0051_intraday_monitor",
    pg_server_version=170011,
)


@pytest.fixture
def boundaries(monkeypatch, tmp_path):
    events = []
    root = SimpleNamespace(path=tmp_path, descriptor=SimpleNamespace(root_id=IDENTITY))
    stage = tmp_path / (".partial-" + "1" * 32)
    archive = tmp_path / ("1" * 32)
    archives = []

    def opened(path, **kwargs):
        events.append(("open", kwargs["create"]))
        return root

    @contextmanager
    def locked(value):
        events.append("lock")
        yield value
        events.append("unlock")

    @contextmanager
    def snapshot(settings, **kwargs):
        events.append("snapshot")
        yield SimpleNamespace(
            source=SOURCE,
            snapshot_id="00000001-00000002-1",
            logical={"contract": "fake-logical", "test_scope": True},
            test_scope=True,
        )
        events.append("snapshot_closed")

    def begin(value, identity, **kwargs):
        events.append("begin")
        stage.mkdir()
        return stage

    def dump(binary, settings, path, **kwargs):
        assert kwargs["snapshot"] == "00000001-00000002-1"
        assert "snapshot_closed" not in events
        path.write_bytes(b"custom-database")
        events.append("dump")

    def bundle(workspace, path):
        path.write_bytes(b"actual-release")
        events.append("bundle")
        return SimpleNamespace(**RELEASE)

    def publish(value, path, manifest):
        events.append("publish")
        assert "snapshot_closed" in events
        archives.append(manifest)
        return archive

    monkeypatch.setattr(service.files, "open_root", opened)
    monkeypatch.setattr(service.files, "locked", locked)
    monkeypatch.setattr(service.files, "check_root", lambda _: None)
    monkeypatch.setattr(service.files, "list_archives", lambda _: tuple(archives))
    monkeypatch.setattr(service.files, "has_unconfirmed", lambda _: False)
    monkeypatch.setattr(service.files, "begin", begin)
    monkeypatch.setattr(service.files, "publish", publish)
    monkeypatch.setattr(service.files, "prune", lambda _, candidates: candidates)
    monkeypatch.setattr(service.files, "fail_stage", lambda *a, **k: events.append(("fail", k)))
    monkeypatch.setattr(service.database, "source_snapshot", snapshot)
    monkeypatch.setattr(
        service.tools,
        "verify_toolchain",
        lambda *a, **k: {
            "pg_dump": "17.11",
            "pg_restore": "17.11",
        },
    )
    monkeypatch.setattr(service.tools, "dump_database", dump)
    monkeypatch.setattr(service.tools, "inspect_archive", lambda *a: events.append("toc"))
    monkeypatch.setattr(service.tools, "build_release_bundle", bundle)
    monkeypatch.setattr(service.tools, "describe_release", lambda _: RELEASE)
    monkeypatch.setattr(service, "new_id", lambda: "1" * 32)
    options = service.BackupSettings(enabled=True, root=tmp_path, pg_bin_dir=tmp_path)
    settings = Settings(database_url="postgresql+psycopg://laicai:secret@127.0.0.1:15432/test")
    return SimpleNamespace(
        events=events,
        options=options,
        settings=settings,
        root=root,
        stage=stage,
        archive=archive,
        archives=archives,
        workspace=tmp_path,
    )


@pytest.mark.parametrize("operation", ["initialize", "create", "restore", "inspect"])
def test_disabled_does_not_touch_any_boundary(monkeypatch, operation, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("disabled operation touched an IO boundary")

    monkeypatch.setattr(service.files, "open_root", forbidden)
    options = service.BackupSettings(_env_file=None, enabled=False)
    if operation == "initialize":
        result = service.initialize(options, now=lambda: NOW)
    elif operation == "create":
        result = service.create(Settings(database_url=None), options, workspace=tmp_path)
    elif operation == "restore":
        result = service.restore(options, backup_id=IDENTITY, workspace=tmp_path)
    else:
        result = service.inspect(options, backup_id=IDENTITY)
    assert result == {"status": "disabled"}


def test_initialize_is_explicit_and_creates_no_database(boundaries):
    case = boundaries
    assert service.initialize(case.options, now=lambda: NOW) == {
        "status": "initialized",
        "root_id": IDENTITY,
    }
    assert case.events == [("open", True), "lock", "unlock"]


def test_complete_backup_closes_snapshot_before_publishing(boundaries):
    case = boundaries
    result = service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    assert result == {
        "status": "created",
        "backup_id": "1" * 32,
        "archive_verification": "toc_only",
        "retention": "confirmed",
        "removed_count": 0,
    }
    assert case.events[-1] == "unlock"
    assert (
        case.events.index("dump")
        < case.events.index("snapshot_closed")
        < case.events.index("publish")
    )
    manifest = case.archives[0]
    assert manifest.release == ReleaseInfo(**RELEASE)
    config = (case.stage / "configuration.json").read_text()
    assert '"secret"' not in config
    assert "postgresql" not in config
    assert "LAICAI_DATABASE_URL" in config
    assert manifest.files.logical.bytes > 0


@pytest.mark.parametrize("representation", ["model", "mapping"])
def test_expected_source_uses_the_original_open_snapshot(boundaries, representation):
    case = boundaries
    expected = SOURCE if representation == "model" else SOURCE.model_dump()
    result = service.create(
        case.settings,
        case.options,
        workspace=case.workspace,
        expected_source=expected,
        now=lambda: NOW,
    )
    assert result["status"] == "created"
    assert case.events.count("snapshot") == 1
    assert (
        case.events.index("snapshot")
        < case.events.index("begin")
        < case.events.index("dump")
        < case.events.index("snapshot_closed")
        < case.events.index("publish")
    )
    assert case.archives[0].source == SOURCE


@pytest.mark.parametrize(
    "field,value",
    [
        ("database_identity", "1" * 64),
        ("role_identity", "2" * 64),
        ("schema_revision", "0044_exchange_schedule"),
        ("pg_server_version", 170012),
    ],
)
def test_empty_root_expected_source_mismatch_creates_no_stage_or_dump(boundaries, field, value):
    case = boundaries
    assert case.archives == []
    # The same configured URL is insufficient: the held snapshot must match all
    # four fields frozen by the plan, even before the first archive exists.
    expected = SourceInfo.model_validate({**SOURCE.model_dump(), field: value})
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_SOURCE_MISMATCH"):
        service.create(
            case.settings,
            case.options,
            workspace=case.workspace,
            expected_source=expected,
            now=lambda: NOW,
        )
    assert case.events.count("snapshot") == 1
    assert not case.stage.exists() and case.archives == []
    assert not {"begin", "dump", "bundle", "toc", "publish"}.intersection(case.events)
    assert not any(isinstance(event, tuple) and event[0] == "fail" for event in case.events)


@pytest.mark.parametrize(
    "expected",
    [
        {},
        [],
        True,
        "not-a-source",
        {**SOURCE.model_dump(), "pg_server_version": "170011"},
        {**SOURCE.model_dump(), "database_identity": "e" * 64 + "\n"},
        SOURCE.model_copy(update={"pg_server_version": True}),
        SOURCE.model_copy(update={"unexpected": "must-not-be-ignored"}),
        SourceInfo.model_construct(database_identity="e" * 64),
    ],
    ids=[
        "missing-fields",
        "array",
        "boolean",
        "text",
        "coerced-version",
        "hash-newline",
        "copied-boolean",
        "copied-extra",
        "constructed-incomplete",
    ],
)
def test_malformed_expected_source_is_rejected_before_io(boundaries, expected):
    case = boundaries
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_CONFIGURATION_INVALID"):
        service.create(
            case.settings,
            case.options,
            workspace=case.workspace,
            expected_source=expected,
            now=lambda: NOW,
        )
    assert case.events == [] and not case.stage.exists() and case.archives == []


def test_expected_source_is_checked_even_when_daily_is_not_due(boundaries):
    case = boundaries
    service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    case.events.clear()
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_SOURCE_MISMATCH"):
        service.create(
            case.settings,
            case.options,
            workspace=case.workspace,
            expected_source=SOURCE.model_copy(update={"role_identity": "3" * 64}),
            now=lambda: NOW,
        )
    assert len(case.archives) == 1
    assert "begin" not in case.events and "dump" not in case.events


def test_disabled_backup_keeps_no_io_precedence_for_expected_source(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        pytest.fail("disabled backup touched an IO boundary")

    monkeypatch.setattr(service.files, "open_root", forbidden)
    assert service.create(
        Settings(database_url=None),
        service.BackupSettings(_env_file=None, enabled=False),
        workspace=tmp_path,
        expected_source=object(),
    ) == {"status": "disabled"}


def test_daily_not_due_does_not_start_dump(boundaries):
    case = boundaries
    service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    case.events.clear()
    assert service.create(
        case.settings, case.options, workspace=case.workspace, now=lambda: NOW
    ) == {
        "status": "not_due",
    }
    assert "begin" not in case.events and "dump" not in case.events


def test_unknown_stage_blocks_new_backup(boundaries, monkeypatch):
    case = boundaries
    monkeypatch.setattr(service.files, "has_unconfirmed", lambda _: True)
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_PENDING_UNCONFIRMED"):
        service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    assert "begin" not in case.events


def test_cleanup_uncertainty_does_not_claim_archive_failed(boundaries, monkeypatch):
    case = boundaries

    def fail(*args):
        raise OSError("private-path-must-not-escape")

    monkeypatch.setattr(service.files, "prune", fail)
    result = service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    assert result["status"] == "created"
    assert result["retention"] == "unconfirmed" and result["removed_count"] is None
    assert "fail" not in [item for item in case.events if isinstance(item, str)]


@pytest.mark.parametrize("interrupt", [KeyboardInterrupt(), SystemExit(9)])
def test_interruption_preserved_when_failure_record_also_fails(boundaries, monkeypatch, interrupt):
    case = boundaries

    def dump(*a, **k):
        raise interrupt

    def fail(*a, **k):
        raise OSError("cleanup")

    monkeypatch.setattr(service.tools, "dump_database", dump)
    monkeypatch.setattr(service.files, "fail_stage", fail)
    with pytest.raises(type(interrupt)) as caught:
        service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    assert caught.value is interrupt


def test_clock_regression_never_publishes(boundaries):
    case = boundaries
    clocks = iter([NOW, NOW - timedelta(microseconds=1)])
    with pytest.raises(service.LocalBackupError):
        service.create(
            case.settings, case.options, workspace=case.workspace, now=lambda: next(clocks)
        )
    assert "publish" not in case.events


@pytest.mark.parametrize(
    "name,value", [("root", Path("relative")), ("pg_bin_dir", Path("relative"))]
)
def test_enabled_requires_explicit_absolute_paths(name, value, tmp_path):
    values = dict(enabled=True, root=tmp_path, pg_bin_dir=tmp_path)
    values[name] = value
    options = service.BackupSettings(**values)
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_CONFIGURATION_INVALID"):
        service.initialize(options, now=lambda: NOW)


def test_snapshot_cleanup_uncertain_never_publishes(boundaries, monkeypatch):
    case = boundaries
    original = service.database.source_snapshot

    @contextmanager
    def unconfirmed(*args, **kwargs):
        with original(*args, **kwargs) as value:
            yield value
        raise service.LocalBackupError("LOCAL_BACKUP_OUTCOME_UNCONFIRMED")

    monkeypatch.setattr(service.database, "source_snapshot", unconfirmed)
    with pytest.raises(service.LocalBackupError):
        service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    assert "publish" not in case.events
    failure = next(
        value for value in case.events if isinstance(value, tuple) and value[0] == "fail"
    )
    assert failure[1] == {"code": "LOCAL_BACKUP_OUTCOME_UNCONFIRMED", "confirmed": False}


def test_manual_can_run_when_daily_is_already_satisfied(boundaries):
    case = boundaries
    service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    case.stage.rename(case.workspace / "retained-first-stage")
    case.events.clear()
    assert (
        service.create(
            case.settings, case.options, workspace=case.workspace, reason="manual", now=lambda: NOW
        )["status"]
        == "created"
    )
    assert "dump" in case.events


@pytest.fixture
def restore_case(boundaries, monkeypatch):
    case = boundaries
    service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    case.stage.rename(case.archive)
    case.events.clear()
    case.options.restore_admin_url = "postgresql+psycopg://laicai:private@127.0.0.1:15432/postgres"
    monkeypatch.setattr(service.files, "read_archive", lambda *a: case.archive)
    monkeypatch.setattr(service.database, "admit_logical", lambda value: value)
    verification = {
        "verified": True,
        "table_count": 79,
        "protection_count": 129,
        "sequence_count": 15,
        "logical_sha256": case.archives[0].files.logical.sha256,
    }

    def started(*a, **k):
        case.events.append("restore_start")
        return case.workspace / (".restore-" + "1" * 32)

    def target(*a, **k):
        assert k["restore_id"] == "1" * 32
        assert "restore_start" in case.events
        case.events.append("create_target")
        return SimpleNamespace(
            settings=case.settings,
            name="laicai_test_restore_" + "1" * 32,
            oid=12345,
            marker="laicai-local-backup-restore:" + "1" * 32,
        )

    @contextmanager
    def guarded(*a, **k):
        case.events.append("guard")
        yield
        case.events.append("guard_closed")

    def native(*a):
        assert "guard" in case.events and "guard_closed" not in case.events
        case.events.append("restore")

    def verified(*a, **k):
        assert "guard_closed" in case.events
        case.events.append("verify")
        return verification

    monkeypatch.setattr(service.files, "begin_restore", started)
    monkeypatch.setattr(service.files, "finish_restore", lambda *a: case.events.append("receipt"))
    monkeypatch.setattr(service.database, "create_restore_target", target)
    monkeypatch.setattr(service.database, "restore_target_guard", guarded)
    monkeypatch.setattr(service.database, "verify_restore_target", verified)
    monkeypatch.setattr(service.tools, "restore_database", native)
    return case


def test_restore_new_database_guard_and_fresh_verification_are_ordered(restore_case):
    case = restore_case
    result = service.restore(
        case.options, backup_id="1" * 32, workspace=case.workspace, now=lambda: NOW
    )
    assert result["status"] == "restored_verified"
    assert result["target_retained"] is True and result["services_started"] is False
    assert case.events.index("create_target") < case.events.index("guard")
    assert (
        case.events.index("restore")
        < case.events.index("guard_closed")
        < case.events.index("verify")
    )
    assert case.events[-2:] == ["receipt", "unlock"]


@pytest.mark.parametrize("key", ["backend_fingerprint", "locks_fingerprint"])
def test_restore_mismatched_version_rejects_before_new_database(restore_case, monkeypatch, key):
    case = restore_case
    changed = {**RELEASE, key: "9" * 64}
    monkeypatch.setattr(service.tools, "describe_release", lambda _: changed)
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_RELEASE_MISMATCH"):
        service.restore(case.options, backup_id="1" * 32, workspace=case.workspace, now=lambda: NOW)
    assert "create_target" not in case.events and "restore" not in case.events


def test_restore_rechecks_code_before_native_execution(restore_case, monkeypatch):
    case = restore_case
    values = iter([RELEASE, {**RELEASE, "backend_fingerprint": "9" * 64}])
    monkeypatch.setattr(service.tools, "describe_release", lambda _: next(values))
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_RELEASE_MISMATCH"):
        service.restore(case.options, backup_id="1" * 32, workspace=case.workspace, now=lambda: NOW)
    assert "create_target" in case.events and "restore" not in case.events
    assert "receipt" not in case.events


def test_changed_logical_body_rejects_before_new_database(restore_case):
    case = restore_case
    (case.archive / "logical.json").write_bytes(b'{"test_scope":false}')
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_RESOURCE_INVALID"):
        service.restore(case.options, backup_id="1" * 32, workspace=case.workspace, now=lambda: NOW)
    assert "create_target" not in case.events


def test_unknown_native_exit_never_writes_verified_receipt(restore_case, monkeypatch):
    case = restore_case

    def fail(*a):
        raise service.tools.LocalBackupToolError("LOCAL_BACKUP_TOOL_EXIT_UNCONFIRMED")

    monkeypatch.setattr(service.tools, "restore_database", fail)
    with pytest.raises(service.tools.LocalBackupToolError):
        service.restore(case.options, backup_id="1" * 32, workspace=case.workspace, now=lambda: NOW)
    assert (
        "create_target" in case.events
        and "verify" not in case.events
        and "receipt" not in case.events
    )


@pytest.mark.parametrize(
    "value",
    [
        {
            "verified": True,
            "table_count": 79,
            "protection_count": 129,
            "sequence_count": 15,
            "logical_sha256": "f" * 64,
            "private": "bad",
        },
        {
            "verified": True,
            "table_count": True,
            "protection_count": 129,
            "sequence_count": 15,
            "logical_sha256": "f" * 64,
        },
        {
            "verified": True,
            "table_count": 79,
            "protection_count": 99,
            "sequence_count": 15,
            "logical_sha256": "f" * 64,
        },
        {
            "verified": True,
            "table_count": 66,
            "protection_count": 100,
            "sequence_count": 15,
            "logical_sha256": "f" * 64,
        },
        {
            "verified": True,
            "table_count": 79,
            "protection_count": 100,
            "sequence_count": 15,
            "logical_sha256": "f" * 64,
        },
    ],
)
def test_verification_result_is_closed_and_exact(restore_case, monkeypatch, value):
    case = restore_case
    monkeypatch.setattr(service.database, "verify_restore_target", lambda *a, **k: value)
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_RESULT_INVALID"):
        service.restore(case.options, backup_id="1" * 32, workspace=case.workspace, now=lambda: NOW)
    assert "receipt" not in case.events


def test_close_failure_preserves_original_interruption():
    original = KeyboardInterrupt()

    class Stream:
        def close(self):
            raise OSError("secondary")

    with pytest.raises(KeyboardInterrupt) as caught, service._closing(Stream()):
        raise original
    assert caught.value is original


def test_secondary_database_close_unknown_is_not_confirmed_tool_failure(boundaries, monkeypatch):
    case = boundaries
    original = service.tools.LocalBackupToolError("LOCAL_BACKUP_TOOL_FAILED")
    original.child_exit_confirmed = True
    original.backup_cleanup_unconfirmed = True

    def fail(*a, **k):
        raise original

    monkeypatch.setattr(service.tools, "dump_database", fail)
    with pytest.raises(service.tools.LocalBackupToolError) as caught:
        service.create(case.settings, case.options, workspace=case.workspace, now=lambda: NOW)
    assert caught.value is original
    failure = next(
        value for value in case.events if isinstance(value, tuple) and value[0] == "fail"
    )
    assert failure[1] == {"code": "LOCAL_BACKUP_OUTCOME_UNCONFIRMED", "confirmed": False}


def test_verified_summary_must_name_this_archive_logical_hash(restore_case, monkeypatch):
    case = restore_case
    monkeypatch.setattr(
        service.database,
        "verify_restore_target",
        lambda *a, **k: {
            "verified": True,
            "table_count": 79,
            "protection_count": 129,
            "sequence_count": 15,
            "logical_sha256": "9" * 64,
        },
    )
    with pytest.raises(service.LocalBackupError, match="LOCAL_BACKUP_RESULT_INVALID"):
        service.restore(case.options, backup_id="1" * 32, workspace=case.workspace, now=lambda: NOW)
    assert "receipt" not in case.events
