"""A copied or inconsistent plan cannot control another root's original task."""

import shutil

import pytest
from test_backup_schedule import case as case
from test_backup_schedule import read, rewrite

from laicai.platform import backup_schedule as schedule
from laicai.platform import local_backup_files as files


@pytest.mark.parametrize("state", ["disabled", "configured", "unconfirmed"])
def test_plan_freezes_v2_binding_in_both_json_and_task_xml_without_secret_fields(case, state):
    from laicai.platform import backup_schedule_windows as windows
    from laicai.platform.local_backup_contract import canonical

    root = case.workspace.parent / "journal --host-journal-mode configured & 日志"
    case.settings.host_journal_root = root if state == "configured" else None
    if state == "unconfirmed":
        case.settings.host_journal_root = case.plan_root / "unsafe"
    case.plan()
    value = read(case.plan_root / "plan.json")
    binding = {"state": state, "root": str(root) if state == "configured" else None}
    assert value["contract"] == "local-backup-schedule-plan/v2"
    assert value["host_journal_binding"] == binding
    task = windows.normalize_task_xml((case.plan_root / "task.xml").read_text(encoding="utf-8"))
    assert task["host_journal_binding"] == binding
    payload = case.native.payloads[(case.plan_root / "secret.dpapi").read_bytes()]
    import json

    secret = json.loads(payload)
    assert canonical(secret) == payload and secret["contract"] == value["contract"]
    assert set(secret) == {"contract", "plan_id", "settings", "backup_root", "pg_bin_dir"}
    status = schedule.status(case.settings, plan_root=case.plan_root)
    assert status["contract"] == "local-backup-schedule-status/v2"
    assert status["plan"]["host_journal_binding"] == state
    assert str(root) not in str(status)


@pytest.mark.parametrize("kind", ["relative", "overlap", "extra", "xml_mismatch", "legacy"])
def test_frozen_binding_corruption_or_legacy_plan_fails_before_task_query(case, kind):
    case.plan()
    path = case.plan_root / "plan.json"
    value = read(path)
    if kind == "relative":
        value["host_journal_binding"] = {"state": "configured", "root": "relative"}
    elif kind == "overlap":
        value["host_journal_binding"] = {"state": "disabled", "root": str(case.plan_root)}
    elif kind == "extra":
        value["host_journal_binding"]["extra"] = "hidden"
    elif kind == "xml_mismatch":
        value["host_journal_binding"] = {"state": "unconfirmed", "root": None}
    else:
        value["contract"] = "local-backup-schedule-plan/v1"
    rewrite(path, value)
    assert schedule.status(case.settings, plan_root=case.plan_root)["state"] == "unavailable"
    assert not any(event[0] == "query" for event in case.native.events)


@pytest.mark.parametrize("target", ["relative", "archive", "plan", "workspace", "static"])
def test_bad_audit_placement_cannot_fail_original_plan_business(case, target):
    from pathlib import Path

    case.settings.static_dir = case.workspace.parent / "static-dist"
    case.settings.host_journal_root = {
        "relative": Path("relative"),
        "archive": case.backup_root / "audit",
        "plan": case.plan_root / "audit",
        "workspace": case.workspace / "source-audit",
        "static": case.settings.static_dir / "audit",
    }[target]
    assert case.plan()["status"] == "planned"
    value = read(case.plan_root / "plan.json")
    assert value["host_journal_binding"] == {"state": "unconfirmed", "root": None}
    assert case.events.count("source_enter") == case.events.count("source_exit") == 1


@pytest.mark.parametrize("field", ["workspace", "python"])
def test_xml_must_name_the_same_frozen_paths_as_the_plan(case, field):
    case.plan()
    path = case.plan_root / "plan.json"
    value = read(path)
    value[field] += ".different"
    rewrite(path, value)
    assert schedule.status(case.settings, plan_root=case.plan_root)["state"] == "unavailable"
    assert not any(event[0] == "query" for event in case.native.events)


def test_plan_is_bound_to_the_same_current_user(case, monkeypatch):
    case.plan()
    monkeypatch.setattr(case.native, "current_sid", lambda: "S-1-5-21-100-200-300-999")
    assert schedule.status(case.settings, plan_root=case.plan_root)["state"] == "unavailable"
    assert not any(event[0] == "query" for event in case.native.events)


def test_copied_private_root_cannot_remove_the_original_task(case):
    case.plan()
    schedule.install(case.plan_root)
    original = case.native.task.copy()
    clone = case.plan_root.with_name(case.plan_root.name + "-copy")
    files.open_root(clone, create=True, now=case.clock)
    for source in case.plan_root.iterdir():
        if source.name != ".lock":
            shutil.copyfile(source, clone / source.name)
    with pytest.raises(schedule.BackupScheduleError):
        schedule.remove(clone)
    assert case.native.task == original
    assert not any(event[0] == "remove" for event in case.native.events)
