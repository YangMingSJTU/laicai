"""Schedule orchestration with real private files and explicit non-live IO fakes.

The fake cipher is a lookup key, not encryption. No test connects to PostgreSQL,
queries Windows tasks, probes native processes or starts a subprocess.
"""

import copy
import hashlib
import json
import sys
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import pytest

from laicai.platform import backup_schedule as schedule
from laicai.platform import backup_schedule_windows as windows
from laicai.platform import local_backup_files as files
from laicai.platform import local_backup_service as backup
from laicai.platform.config import Settings
from laicai.platform.local_backup_contract import SourceInfo, canonical, utc_text

NOW = datetime(2026, 10, 25, 1, 0, tzinfo=UTC)
SOURCE = SourceInfo(
    database_identity="a" * 64,
    role_identity="b" * 64,
    schema_revision="0046_forward_simulation",
    pg_server_version=170011,
)
FINGERPRINT = "f" * 64
BACKUP_ID = "c" * 32
PASSWORD = "SYNTHETIC_UNIT_TEST_PASSWORD"


class NativeUnconfirmed(ValueError):
    code = "LOCAL_BACKUP_SCHEDULE_WINDOWS_UNCONFIRMED"


class FakeNative:
    def __init__(self, case):
        self.case = case
        self.task = None
        self.payloads = {}
        self.events = []
        self.install_error = None
        self.remove_error = None
        self.publish_task = True

    def current_sid(self):
        return "S-1-5-21-100-200-300-400"

    def task_xml(self, identity, sid, python, workspace, root, boundary, *, host_journal_binding):
        self.events.append(("xml", identity, sid, python, workspace, root, boundary))
        # Reuse the real pure XML codec; registration and query remain fakes.
        return windows.task_xml(
            identity,
            sid,
            python,
            workspace,
            root,
            boundary,
            host_journal_binding=host_journal_binding,
        )

    def protect(self, raw):
        assert type(raw) is bytes
        self.events.append(("protect",))
        cipher = b"EXPLICIT-FAKE-CIPHER:" + hashlib.sha256(raw).digest()
        self.payloads[cipher] = raw
        return cipher

    def unprotect(self, cipher):
        self.events.append(("unprotect",))
        return self.payloads[cipher]

    def matching_task(self, actual, expected):
        self.events.append(("match",))
        return windows.matching_task(actual, expected)

    def query(self, name):
        self.events.append(("query", name))
        return copy.deepcopy(self.task)

    def install(self, xml, name):
        self.events.append(("install", name))
        if self.install_error is not None:
            raise self.install_error
        if self.publish_task:
            self.task = {
                "xml": xml,
                "state": "ready",
                "next_run_at": utc_text(self.case.clock + timedelta(hours=18)),
            }

    def remove(self, name):
        self.events.append(("remove", name))
        if self.remove_error is not None:
            raise self.remove_error
        self.task = None


@pytest.fixture
def case(monkeypatch, tmp_path):
    value = SimpleNamespace(
        clock=NOW,
        plan_root=tmp_path / "private-plan",
        backup_root=tmp_path / "private-backups",
        workspace=tmp_path / "workspace",
        events=[],
        alive=True,
        runtime=SimpleNamespace(executable=sys.executable),
    )
    value.workspace.mkdir()
    value.archive_root = files.open_root(value.backup_root, create=True, now=value.clock)
    value.settings = Settings(
        database_url=(
            "postgresql+psycopg://laicai:"
            + PASSWORD
            + "@127.0.0.1:15432/laicai_test_backup_schedule"
        )
    )
    value.options = backup.BackupSettings(
        enabled=True, root=value.backup_root, pg_bin_dir=tmp_path / "pg-bin"
    )
    value.native = FakeNative(value)
    monkeypatch.setattr(schedule, "_native", lambda: value.native)
    monkeypatch.setattr(schedule, "sys", value.runtime)
    monkeypatch.setattr(schedule, "now", lambda: value.clock)
    monkeypatch.setattr(schedule, "fingerprint", lambda _: FINGERPRINT)
    monkeypatch.setattr(
        schedule,
        "_process",
        lambda: {
            "pid": 12345,
            "created_at_ticks": "134373241969010463",
            "image": str(Path(value.runtime.executable).resolve()),
            "parent_pid": 54321,
        },
        raising=False,
    )
    monkeypatch.setattr(schedule, "_process_alive", lambda *a, **k: value.alive, raising=False)

    @contextmanager
    def snapshot(settings, **kwargs):
        assert settings is value.settings
        value.events.append("source_enter")
        try:
            yield SimpleNamespace(source=SOURCE)
        finally:
            value.events.append("source_exit")

    monkeypatch.setattr(schedule.database, "source_snapshot", snapshot)

    def plan():
        result = schedule.plan(
            value.settings,
            value.options,
            plan_root=value.plan_root,
            workspace=value.workspace,
        )
        # Production dispatch uses the plan's frozen pythonw on Windows. Model
        # that interpreter boundary without changing the real process/global sys.
        value.runtime.executable = read(value.plan_root / "plan.json")["python"]
        return result

    value.plan = plan
    return value


def read(path):
    return json.loads(path.read_bytes())


def rewrite(path, value):
    path.write_bytes(canonical(value))


def planned(case, *, installed=False):
    result = case.plan()
    assert result["status"] == "planned"
    if installed:
        assert schedule.install(case.plan_root) == {
            "status": "installed",
            "plan_id": result["plan_id"],
        }
    return result


def fake_backup(case, monkeypatch, result=None, error=None):
    calls = []

    def create(settings, options, **kwargs):
        calls.append((settings, options, kwargs))
        assert settings.require_database_url() == case.settings.require_database_url()
        assert options.root == case.backup_root
        assert kwargs == {"workspace": case.workspace, "expected_source": SOURCE}
        if error is not None:
            raise error
        return copy.deepcopy(result)

    def inspect(options, *, backup_id):
        assert options.root == case.backup_root and backup_id == BACKUP_ID
        return {
            "status": "archive_verified",
            "backup_id": backup_id,
            "archive_verification": "toc_only",
            "completed_at": utc_text(case.clock),
        }

    monkeypatch.setattr(schedule.backup, "create", create)
    monkeypatch.setattr(schedule.backup, "inspect", inspect)
    return calls


def created_result(*, retention="confirmed"):
    return {
        "status": "created",
        "backup_id": BACKUP_ID,
        "archive_verification": "toc_only",
        "retention": retention,
        "removed_count": 0 if retention == "confirmed" else None,
    }


def test_plan_creates_only_a_fresh_private_plan_and_binds_actual_source(case):
    result = planned(case)
    plan = read(case.plan_root / "plan.json")
    assert plan["id"] == result["plan_id"]
    assert plan["source"] == SOURCE.model_dump(mode="json")
    assert plan["backup_root_id"] == case.archive_root.descriptor.root_id
    assert plan["configured_target"] == schedule.configured_target(case.settings)
    assert plan["fingerprint"] == FINGERPRINT
    assert case.events == ["source_enter", "source_exit"]
    assert not any(event[0] in {"install", "remove", "unprotect"} for event in case.native.events)
    assert set(path.name for path in case.backup_root.iterdir()) == {"root.json", ".lock"}
    assert (case.plan_root / "secret.dpapi").read_bytes().startswith(b"EXPLICIT-FAKE-CIPHER:")
    assert PASSWORD.encode() not in (case.plan_root / "task.xml").read_bytes()
    assert PASSWORD.encode() not in (case.plan_root / "plan.json").read_bytes()
    original = {path.name: path.read_bytes() for path in case.plan_root.iterdir()}
    with pytest.raises((schedule.BackupScheduleError, files.LocalBackupFilesError)):
        case.plan()
    assert {path.name: path.read_bytes() for path in case.plan_root.iterdir()} == original


def test_plan_rejects_existing_archive_from_another_source_before_creating_plan(case, monkeypatch):
    changed = SOURCE.model_copy(update={"database_identity": "d" * 64})
    monkeypatch.setattr(
        schedule.files, "list_archives", lambda _: (SimpleNamespace(source=changed),)
    )
    with pytest.raises(schedule.BackupScheduleError, match="SCHEDULE_TARGET_CHANGED"):
        case.plan()
    assert not case.plan_root.exists()
    assert case.events == ["source_enter", "source_exit"]
    assert not any(event[0] in {"protect", "install"} for event in case.native.events)


def test_install_creates_once_and_requires_the_matching_readback(case):
    plan = planned(case)
    result = schedule.install(case.plan_root)
    assert result == {"status": "installed", "plan_id": plan["plan_id"]}
    operations = [event[0] for event in case.native.events]
    assert operations.index("query") < operations.index("install")
    assert operations[operations.index("install") + 1] == "query"
    assert read(case.plan_root / "installed.json")["plan_id"] == plan["plan_id"]
    assert schedule.install(case.plan_root) == result
    assert operations.count("install") == 1
    assert sum(event[0] == "install" for event in case.native.events) == 1


@pytest.mark.parametrize("failure", ["unknown-call", "missing-readback"])
def test_install_unknown_intent_never_recreates_the_task(case, failure):
    planned(case)
    original = NativeUnconfirmed("synthetic unknown native outcome")
    case.native.install_error = original if failure == "unknown-call" else None
    case.native.publish_task = failure != "missing-readback"
    expected = NativeUnconfirmed if failure == "unknown-call" else schedule.BackupScheduleError
    with pytest.raises(expected):
        schedule.install(case.plan_root)
    intent = (case.plan_root / "install-start.json").read_bytes()
    assert not (case.plan_root / "installed.json").exists()
    case.native.install_error = None
    case.native.publish_task = True
    with pytest.raises(schedule.BackupScheduleError, match="SCHEDULE_OUTCOME_UNCONFIRMED"):
        schedule.install(case.plan_root)
    assert (case.plan_root / "install-start.json").read_bytes() == intent
    assert sum(event[0] == "install" for event in case.native.events) == 1


@pytest.mark.parametrize("state", ["running", "queued"])
def test_remove_refuses_an_active_task_without_native_remove(case, state):
    planned(case, installed=True)
    case.native.task["state"] = state
    with pytest.raises(schedule.BackupScheduleError, match="SCHEDULE_RUN_REJECTED"):
        schedule.remove(case.plan_root)
    assert not any(event[0] == "remove" for event in case.native.events)
    assert not (case.plan_root / "removed.json").exists()


def test_remove_unknown_preserves_original_exception_and_private_files(case):
    planned(case, installed=True)
    before = {path.name: path.read_bytes() for path in case.plan_root.iterdir()}
    original = NativeUnconfirmed("synthetic remove outcome unknown")
    case.native.remove_error = original
    with pytest.raises(NativeUnconfirmed) as caught:
        schedule.remove(case.plan_root)
    assert caught.value is original
    assert not (case.plan_root / "removed.json").exists()
    for name, body in before.items():
        assert (case.plan_root / name).read_bytes() == body
    assert set(path.name for path in case.backup_root.iterdir()) == {"root.json", ".lock"}


def test_remove_only_the_verified_task_and_keeps_plan_and_backup_root(case):
    plan = planned(case, installed=True)
    assert schedule.remove(case.plan_root) == {"status": "removed", "plan_id": plan["plan_id"]}
    assert case.native.task is None
    assert (case.plan_root / "plan.json").is_file() and (case.plan_root / "secret.dpapi").is_file()
    assert (case.backup_root / "root.json").is_file()
    assert [event[1] for event in case.native.events if event[0] == "remove"] == [
        "\\LaicaiBackup_" + plan["plan_id"]
    ]


def test_unconfigured_status_does_not_touch_any_boundary(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unconfigured status performed IO")

    monkeypatch.setattr(schedule, "_native", forbidden)
    monkeypatch.setattr(schedule, "_root", forbidden)
    monkeypatch.setattr(schedule, "now", lambda: NOW)
    result = schedule.status(Settings(database_url=None, backup_schedule_root=None))
    assert result == {
        "contract": "local-backup-schedule-status/v2",
        "checked_at": utc_text(NOW),
        "state": "unconfigured",
        "reason_code": None,
        "plan": None,
        "last_run": None,
        "last_archive": None,
    }


@pytest.mark.parametrize("state", [None, "ready", "disabled", "queued", "running"])
def test_status_is_closed_and_never_decrypts_connects_backs_up_or_hashes_archives(
    case, monkeypatch, state
):
    planned(case)
    if state is not None:
        schedule.install(case.plan_root)
        case.native.task["state"] = state
        if state == "disabled":
            xml = ElementTree.fromstring(case.native.task["xml"])
            enabled = xml.find("{*}Settings/{*}Enabled")
            assert enabled is not None
            enabled.text = "false"
            case.native.task["xml"] = ElementTree.tostring(xml, encoding="unicode")
    before = {path.name: path.read_bytes() for path in case.plan_root.iterdir()}

    def forbidden(*args, **kwargs):
        pytest.fail("status crossed a write/secret/database/archive boundary")

    monkeypatch.setattr(case.native, "unprotect", forbidden)
    monkeypatch.setattr(case.native, "install", forbidden)
    monkeypatch.setattr(case.native, "remove", forbidden)
    monkeypatch.setattr(schedule.database, "source_snapshot", forbidden)
    monkeypatch.setattr(schedule.backup, "create", forbidden)
    monkeypatch.setattr(schedule.backup, "inspect", forbidden)
    monkeypatch.setattr(schedule.files, "list_archives", forbidden)
    monkeypatch.setattr(schedule.files, "prune", forbidden)
    original_read = schedule._read

    def safe_read(root, name, **kwargs):
        assert name != "secret.dpapi"
        return original_read(root, name, **kwargs)

    monkeypatch.setattr(schedule, "_read", safe_read)
    result = schedule.status(case.settings, plan_root=case.plan_root)
    assert set(result) == {
        "contract",
        "checked_at",
        "state",
        "reason_code",
        "plan",
        "last_run",
        "last_archive",
    }
    assert result["state"] == "available" and result["reason_code"] is None
    assert result["last_run"] is None and result["last_archive"] is None
    assert set(result["plan"]) == {
        "id",
        "created_at",
        "task_state",
        "next_run_at",
        "local_time",
        "timezone",
        "session_required",
        "retention_days",
        "host_journal_binding",
    }
    assert result["plan"]["host_journal_binding"] == "disabled"
    assert result["plan"]["task_state"] == (state or "absent")
    assert result["plan"]["local_time"] == "03:00"
    assert result["plan"]["timezone"] == "Asia/Shanghai"
    assert result["plan"]["retention_days"] == 30
    assert result["plan"]["session_required"] is True
    assert PASSWORD not in json.dumps(result)
    assert str(case.backup_root) not in json.dumps(result)
    assert {path.name: path.read_bytes() for path in case.plan_root.iterdir()} == before


def test_status_wrong_configured_target_does_not_show_the_old_plan(case):
    planned(case, installed=True)
    changed = Settings(database_url="postgresql+psycopg://laicai:other@127.0.0.1:15432/other_test")
    result = schedule.status(changed, plan_root=case.plan_root)
    assert result["state"] == "unavailable" and result["reason_code"] == "SCHEDULE_TARGET_CHANGED"
    assert result["plan"] is result["last_run"] is result["last_archive"] is None


@pytest.mark.parametrize("mutation", ["extra-plan-key", "future-plan", "bad-task-hash", "bad-json"])
def test_status_rejects_malformed_or_future_private_files(case, mutation):
    planned(case)
    path = case.plan_root / "plan.json"
    plan = read(path)
    if mutation == "extra-plan-key":
        plan["private_detail"] = PASSWORD
        rewrite(path, plan)
    elif mutation == "future-plan":
        plan["created_at"] = utc_text(case.clock + timedelta(microseconds=1))
        rewrite(path, plan)
    elif mutation == "bad-task-hash":
        (case.plan_root / "task.xml").write_bytes(b"different synthetic task")
    else:
        path.write_bytes(b"not-json " + PASSWORD.encode())
    result = schedule.status(case.settings, plan_root=case.plan_root)
    assert result["state"] == "unavailable"
    assert result["plan"] is result["last_run"] is result["last_archive"] is None
    assert PASSWORD not in json.dumps(result)


def test_run_created_then_not_due_keep_original_archive_and_source_binding(case, monkeypatch):
    planned(case, installed=True)
    calls = fake_backup(case, monkeypatch, result=created_result())
    first = schedule.run(case.plan_root)
    assert first["status"] == "created" and len(calls) == 1
    state = schedule.status(case.settings, plan_root=case.plan_root)
    assert state["last_run"]["backup_id"] == BACKUP_ID
    assert state["last_archive"] == {
        "id": BACKUP_ID,
        "completed_at": utc_text(case.clock),
        "verification": "toc_only",
    }
    old = (case.plan_root / ("run-" + first["run_id"]) / "result.json").read_bytes()
    case.clock += timedelta(minutes=1)
    fake_backup(case, monkeypatch, result={"status": "not_due"})
    assert schedule.run(case.plan_root)["status"] == "not_due"
    state = schedule.status(case.settings, plan_root=case.plan_root)
    assert state["last_run"]["status"] == "not_due"
    assert state["last_archive"]["id"] == BACKUP_ID
    assert (case.plan_root / ("run-" + first["run_id"]) / "result.json").read_bytes() == old


def test_unknown_run_is_immutable_and_blocks_later_backup_attempts(case, monkeypatch):
    planned(case, installed=True)
    calls = fake_backup(case, monkeypatch, error=RuntimeError(PASSWORD))
    first = schedule.run(case.plan_root)
    assert first["status"] == "unconfirmed" and len(calls) == 1
    path = case.plan_root / ("run-" + first["run_id"]) / "result.json"
    original = path.read_bytes()
    assert PASSWORD.encode() not in original
    with pytest.raises(schedule.BackupScheduleError, match="SCHEDULE_OUTCOME_UNCONFIRMED"):
        schedule.run(case.plan_root)
    assert len(calls) == 1 and path.read_bytes() == original
    state = schedule.status(case.settings, plan_root=case.plan_root)
    assert state["last_run"]["status"] == "unconfirmed" and state["last_archive"] is None


def test_retention_unconfirmed_preserves_known_archive_and_blocks_another_run(case, monkeypatch):
    planned(case, installed=True)
    calls = fake_backup(case, monkeypatch, result=created_result(retention="unconfirmed"))
    assert schedule.run(case.plan_root)["status"] == "unconfirmed"
    state = schedule.status(case.settings, plan_root=case.plan_root)
    assert state["last_run"]["status"] == "unconfirmed"
    assert state["last_run"]["backup_id"] is None
    assert state["last_archive"] == {
        "id": BACKUP_ID,
        "completed_at": utc_text(case.clock),
        "verification": "toc_only",
    }
    with pytest.raises(schedule.BackupScheduleError, match="SCHEDULE_OUTCOME_UNCONFIRMED"):
        schedule.run(case.plan_root)
    assert len(calls) == 1


@pytest.mark.parametrize(
    "alive,task_state,expected",
    [(True, "running", "running"), (False, "ready", "unconfirmed"), (False, None, "unconfirmed")],
)
def test_incomplete_run_uses_native_identity_not_started_file_as_liveness(
    case, monkeypatch, alive, task_state, expected
):
    planned(case, installed=True)
    fake_backup(case, monkeypatch, error=KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        schedule.run(case.plan_root)
    directory = next(case.plan_root.glob("run-*"))
    original = (directory / "started.json").read_bytes()
    assert not (directory / "result.json").exists()
    case.alive = alive
    if task_state is None:
        case.native.task = None
    else:
        case.native.task["state"] = task_state
    state = schedule.status(case.settings, plan_root=case.plan_root)
    assert state["last_run"]["status"] == expected
    assert state["last_run"]["finished_at"] is None
    assert (directory / "started.json").read_bytes() == original


@pytest.mark.parametrize("action", ["install", "run"])
def test_future_plan_is_rejected_before_native_create_or_backup(case, monkeypatch, action):
    planned(case, installed=action == "run")
    path = case.plan_root / "plan.json"
    value = read(path)
    value["created_at"] = utc_text(case.clock + timedelta(microseconds=1))
    rewrite(path, value)
    calls = fake_backup(case, monkeypatch, result=created_result())
    installs_before = sum(event[0] == "install" for event in case.native.events)
    with pytest.raises(schedule.BackupScheduleError):
        getattr(schedule, action)(case.plan_root)
    assert calls == []
    assert sum(event[0] == "install" for event in case.native.events) == installs_before
    assert list(case.plan_root.glob("run-*")) == []


def test_removed_uninstalled_plan_cannot_install_an_unusable_new_task(case):
    planned(case)
    schedule.remove(case.plan_root)
    original = (case.plan_root / "removed.json").read_bytes()
    with pytest.raises(schedule.BackupScheduleError, match="SCHEDULE_RUN_REJECTED"):
        schedule.install(case.plan_root)
    assert not any(event[0] == "install" for event in case.native.events)
    assert (case.plan_root / "removed.json").read_bytes() == original


@pytest.mark.parametrize("field", ["started_at", "finished_at"])
def test_future_completed_run_is_rejected_before_another_backup(case, monkeypatch, field):
    planned(case, installed=True)
    calls = fake_backup(case, monkeypatch, result=created_result())
    first = schedule.run(case.plan_root)
    assert first["status"] == "created" and len(calls) == 1
    directory = case.plan_root / ("run-" + first["run_id"])
    result = read(directory / "result.json")
    future = utc_text(case.clock + timedelta(microseconds=1))
    if field == "started_at":
        started = read(directory / "started.json")
        started["started_at"] = future
        rewrite(directory / "started.json", started)
        result["run"]["started_at"] = future
    result["run"]["finished_at"] = future
    rewrite(directory / "result.json", result)
    original = (directory / "result.json").read_bytes()
    state = schedule.status(case.settings, plan_root=case.plan_root)
    assert state["state"] == "unavailable" and state["last_archive"] is None
    with pytest.raises(schedule.BackupScheduleError):
        schedule.run(case.plan_root)
    assert len(calls) == 1
    assert (directory / "result.json").read_bytes() == original


def test_archive_admitted_at_planning_remains_visible_when_the_first_run_is_not_due(
    case, monkeypatch
):
    completed = case.clock - timedelta(minutes=1)
    manifest = SimpleNamespace(source=SOURCE, backup_id=BACKUP_ID, completed_at=completed)
    monkeypatch.setattr(schedule.files, "list_archives", lambda _: (manifest,))
    planned(case, installed=True)
    archive = {"id": BACKUP_ID, "completed_at": utc_text(completed), "verification": "toc_only"}
    assert read(case.plan_root / "plan.json")["archive_at_planning"] == archive

    def forbidden(*args, **kwargs):
        pytest.fail("status must not rehash the previously admitted archive")

    monkeypatch.setattr(schedule.files, "list_archives", forbidden)
    before = schedule.status(case.settings, plan_root=case.plan_root)
    assert before["state"] == "available" and before["last_archive"] == archive
    assert before["last_run"] is None
    fake_backup(case, monkeypatch, result={"status": "not_due"})
    assert schedule.run(case.plan_root)["status"] == "not_due"
    after = schedule.status(case.settings, plan_root=case.plan_root)
    assert after["last_run"]["status"] == "not_due" and after["last_archive"] == archive


def test_future_archive_rejects_planning_before_creating_a_private_root(case, monkeypatch):
    manifest = SimpleNamespace(
        source=SOURCE, backup_id=BACKUP_ID, completed_at=case.clock + timedelta(microseconds=1)
    )
    monkeypatch.setattr(schedule.files, "list_archives", lambda _: (manifest,))
    with pytest.raises(schedule.BackupScheduleError, match="SCHEDULE_INVALID"):
        case.plan()
    assert not case.plan_root.exists()
    assert not any(event[0] in {"protect", "install"} for event in case.native.events)


def test_invalid_planning_archive_cannot_claim_a_restore_or_start_another_task(case):
    planned(case)
    path = case.plan_root / "plan.json"
    plan = read(path)
    plan["archive_at_planning"] = {
        "id": BACKUP_ID,
        "completed_at": utc_text(case.clock),
        "verification": "restored_verified",
    }
    rewrite(path, plan)
    state = schedule.status(case.settings, plan_root=case.plan_root)
    assert state["state"] == "unavailable" and state["last_archive"] is None
    with pytest.raises(schedule.BackupScheduleError, match="SCHEDULE_INVALID"):
        schedule.install(case.plan_root)
    assert not any(event[0] == "install" for event in case.native.events)
