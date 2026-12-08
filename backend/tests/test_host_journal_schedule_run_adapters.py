"""Bounded source metadata only, with no scheduler, archive, SQL or native process."""

import copy
import hashlib
from datetime import timedelta
from unittest.mock import Mock

import pytest
from test_host_journal_adapters import NOW, PATH, PLAN, Reader, admit, plan

from laicai.platform import host_journal_adapters as a
from laicai.platform import host_journal_contract as c
from laicai.platform import local_backup_contract as b

RUN, ARCHIVE = "7" * 32, "8" * 32
BINDING = {"state": "configured", "root": r"D:\private-host-journal"}


def source_started():
    return {
        "contract": "local-backup-schedule-run/v1",
        "plan_id": PLAN,
        "id": RUN,
        "started_at": b.utc_text(NOW),
        "process": {
            "pid": 1234,
            "parent_pid": 2345,
            "image": "D:/private-python/pythonw.exe",
            "created_at_ticks": str(2**63 + 101),
        },
    }


def source_result(status="created", *, archive=True):
    return {
        "run": {
            "id": RUN,
            "started_at": b.utc_text(NOW),
            "finished_at": b.utc_text(NOW + timedelta(seconds=2)),
            "status": status,
            "reason_code": {
                "created": None,
                "not_due": None,
                "rejected": "SCHEDULE_RUN_REJECTED",
                "unconfirmed": "SCHEDULE_OUTCOME_UNCONFIRMED",
            }[status],
            "backup_id": ARCHIVE if status == "created" else None,
        },
        "archive": {
            "id": ARCHIVE,
            "completed_at": b.utc_text(NOW + timedelta(seconds=1)),
            "verification": "toc_only",
        }
        if archive
        else None,
    }


def reader(status="created", *, archive=True):
    selected = plan()
    selected["host_journal_binding"] = copy.deepcopy(BINDING)
    result = Reader(schedule=selected)
    result.values[PATH / ("run-" + RUN) / "started.json"] = b.canonical(source_started())
    result.values[PATH / ("run-" + RUN) / "result.json"] = b.canonical(
        source_result(status, archive=archive)
    )
    return result


def call(selected, status="created", *, output=None, binding=None):
    return a.schedule_run_result(
        {"status": status, "plan_id": PLAN, "run_id": RUN} if output is None else output,
        plan_root=PATH,
        journal_binding=copy.deepcopy(BINDING) if binding is None else binding,
        read_private=selected,
    )


@pytest.mark.parametrize(
    "status,archive",
    [
        ("created", True),
        ("not_due", False),
        ("rejected", False),
        ("unconfirmed", False),
        ("unconfirmed", True),
    ],
)
def test_original_four_statuses_and_independent_archive_have_exact_raw_references(status, archive):
    source = reader(status, archive=archive)
    before = copy.deepcopy(source.values)
    observed = call(source, status)
    value = admit("backup.schedule.run", observed)
    assert value.journal_status == "recorded" and value.finished.outcome == status
    assert (
        value.finished.details.archive is not None
        if archive
        else value.finished.details.archive is None
    )
    assert value.finished.details.started_at == NOW
    paths = [
        PATH / "root.json",
        PATH / "plan.json",
        PATH / ("run-" + RUN) / "started.json",
        PATH / ("run-" + RUN) / "result.json",
    ]
    assert source.calls == paths + paths[1:] + paths[:1]
    assert source.values == before
    for reference, path in zip(observed["source_refs"], paths[2:], strict=True):
        assert reference["sha256"] == hashlib.sha256(before[path]).hexdigest()
        assert reference["bytes"] == len(before[path]) and reference["id"] == RUN
    assert observed["after_version"] == {
        k: v for k, v in observed["source_refs"][1].items() if k != "bytes"
    }
    public = c.canonical(observed)
    for forbidden in (
        str(PATH),
        BINDING["root"],
        "private-python",
        "created_at_ticks",
        "secret_sha256",
        "database_identity",
        "configured_target",
        "retention",
        "removed_count",
    ):
        assert forbidden.encode() not in public


@pytest.mark.parametrize(
    "output",
    [
        {"status": "unconfirmed", "reason_code": "SCHEDULE_OUTCOME_UNCONFIRMED"},
        {"status": "running", "plan_id": PLAN, "run_id": RUN},
        {"status": "created", "plan_id": True, "run_id": RUN},
        {"status": "created", "plan_id": PLAN, "run_id": "../foreign"},
        {"status": "created", "plan_id": PLAN, "run_id": RUN, "private": "hidden"},
    ],
)
def test_no_run_identity_or_invalid_result_is_not_resolved_by_scanning(output):
    source = reader()
    with pytest.raises(c.HostJournalRejected):
        call(source, output=output)
    assert source.calls == []


@pytest.mark.parametrize(
    "binding",
    [
        {"state": "disabled", "root": None},
        {"state": "unconfirmed", "root": None},
        {"state": "configured", "root": None},
        {"state": "configured", "root": "relative"},
        {"state": True, "root": None},
        {"state": "configured", "root": BINDING["root"], "extra": None},
    ],
)
def test_nonconfigured_or_invalid_actual_binding_adds_no_source_io(binding):
    source = reader()
    with pytest.raises(c.HostJournalRejected):
        call(source, binding=binding)
    assert source.calls == []


@pytest.mark.parametrize(
    "mutation",
    [
        "legacy",
        "missing_binding",
        "foreign_plan",
        "foreign_root",
        "changed_binding",
        "private_binding_extra",
        "source_start_plan",
        "source_start_id",
        "source_contract",
        "process_bool",
        "process_ticks_int",
        "process_ticks_alias",
        "process_extra",
        "run_id",
        "run_status",
        "run_reason",
        "run_start",
        "run_finish",
        "run_extra",
        "backup_id",
        "archive_id",
        "archive_verification",
        "archive_clock",
        "archive_extra",
    ],
)
def test_closed_source_binding_rejects_resealed_wrong_members(mutation):
    source = reader()
    p = copy.deepcopy(plan())
    p["host_journal_binding"] = copy.deepcopy(BINDING)
    s, result = source_started(), source_result()
    if mutation == "legacy":
        p["contract"] = "local-backup-schedule-plan/v1"
    elif mutation == "missing_binding":
        p.pop("host_journal_binding")
    elif mutation == "foreign_plan":
        p["id"] = "f" * 32
    elif mutation == "foreign_root":
        p["root_id"] = "f" * 32
    elif mutation == "changed_binding":
        p["host_journal_binding"]["root"] = "D:/different-root"
    elif mutation == "private_binding_extra":
        p["host_journal_binding"]["secret"] = "hidden"
    elif mutation == "source_start_plan":
        s["plan_id"] = "f" * 32
    elif mutation == "source_start_id":
        s["id"] = "f" * 32
    elif mutation == "source_contract":
        s["contract"] = "unknown/v1"
    elif mutation == "process_bool":
        s["process"]["pid"] = True
    elif mutation == "process_ticks_int":
        s["process"]["created_at_ticks"] = 1234
    elif mutation == "process_ticks_alias":
        s["process"]["created_at_ticks"] = "01234"
    elif mutation == "process_extra":
        s["process"]["private"] = "hidden"
    elif mutation == "run_id":
        result["run"]["id"] = "f" * 32
    elif mutation == "run_status":
        result["run"]["status"] = "unconfirmed"
    elif mutation == "run_reason":
        result["run"]["reason_code"] = "SCHEDULE_OUTCOME_UNCONFIRMED"
    elif mutation == "run_start":
        result["run"]["started_at"] = b.utc_text(NOW - timedelta(seconds=1))
    elif mutation == "run_finish":
        result["run"]["finished_at"] = b.utc_text(NOW - timedelta(seconds=1))
    elif mutation == "run_extra":
        result["run"]["retention"] = "confirmed"
    elif mutation == "backup_id":
        result["run"]["backup_id"] = "f" * 32
    elif mutation == "archive_id":
        result["archive"]["id"] = "f" * 32
    elif mutation == "archive_verification":
        result["archive"]["verification"] = "fully_restored"
    elif mutation == "archive_clock":
        result["archive"]["completed_at"] = b.utc_text(NOW + timedelta(seconds=3))
    else:
        result["archive"]["retention"] = "confirmed"
    source.values[PATH / "plan.json"] = b.canonical(p)
    source.values[PATH / ("run-" + RUN) / "started.json"] = b.canonical(s)
    source.values[PATH / ("run-" + RUN) / "result.json"] = b.canonical(result)
    with pytest.raises(c.HostJournalRejected):
        call(source)


@pytest.mark.parametrize(
    "status,archive", [("created", False), ("not_due", True), ("rejected", True)]
)
def test_archive_presence_is_not_a_substitute_for_completed_created_status(status, archive):
    with pytest.raises(c.HostJournalRejected):
        call(reader(status, archive=archive), status)


def test_started_without_result_remains_unknown_and_does_not_probe_liveness():
    source = reader()
    source.values.pop(PATH / ("run-" + RUN) / "result.json")
    with pytest.raises(c.HostJournalRejected):
        call(source)
    assert set(source.calls) <= set(source.values) | {PATH / ("run-" + RUN) / "result.json"}


@pytest.mark.parametrize("member", ["root.json", "plan.json", "started.json", "result.json"])
def test_concurrent_source_changes_are_not_blended(member):
    source = reader()
    counts = {}

    def changed(path, *, maximum):
        raw = source(path, maximum=maximum)
        counts[path] = counts.get(path, 0) + 1
        if path.name == member and counts[path] == 2:
            parsed = a._json(raw)
            if member == "root.json":
                parsed["root_id"] = "e" * 32
            elif member == "plan.json":
                parsed["fingerprint"] = "e" * 64
            elif member == "started.json":
                parsed["process"]["pid"] += 1
            else:
                parsed["archive"]["id"] = "e" * 32
            return b.canonical(parsed)
        return raw

    with pytest.raises(c.HostJournalRejected):
        call(changed)


def test_source_reader_cleanup_unknown_is_static_and_sticky():
    failure = OSError("PRIVATE_DSN_AND_PATH")
    failure.cleanup_confirmed = False
    source = Mock(side_effect=failure)
    with pytest.raises(c.HostJournalRejected) as caught:
        call(source)
    assert caught.value.cleanup_confirmed is False
    assert str(caught.value) == "HOST_JOURNAL_INVALID"


def test_plan_v2_binding_is_private_and_does_not_change_safe_projection():
    source = reader()
    observed = a.schedule_result(
        "backup.schedule.plan",
        {"status": "planned", "plan_id": PLAN},
        plan_root=PATH,
        read_private=source,
    )
    assert set(observed["details"]["safe_projection"]) == {
        "plan_id",
        "backup_root_id",
        "schema_revision",
        "workspace_fingerprint",
        "configured_target_fingerprint",
    }
    assert BINDING["root"].encode() not in c.canonical(observed)


@pytest.mark.parametrize("path", ["D:/private-host-journal", r"D:\private-%EXPAND%-root"])
def test_run_binding_rejects_paths_the_original_task_protocol_cannot_admit(path):
    source = reader()
    binding = {"state": "configured", "root": path}
    private = plan()
    private["host_journal_binding"] = binding
    source.values[PATH / "plan.json"] = b.canonical(private)
    with pytest.raises(c.HostJournalRejected):
        call(source, binding=binding)
