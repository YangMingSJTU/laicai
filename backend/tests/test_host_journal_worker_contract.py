"""Worker result observations have no private control versions or source refs."""

import copy

import pytest
from pydantic import ValidationError
from test_host_journal_contract import NOW, started

from laicai.platform import host_journal_contract as c

ERRORS = (c.HostJournalRejected, ValidationError)


def worker_record(action="worker.control.prepare", *, unknown=False):
    start = started(action)
    prepare = action == "worker.control.prepare"
    details = (
        {"kind": "worker_control_prepared", "research_only": True}
        if prepare
        else {"kind": "worker_control_stopped", "worker_exit_code": 0, "launcher_exit_code": 0}
    )
    end = c.Finished(
        contract="host-journal-finished/v1",
        root_id=start.root_id,
        occurrence_id=start.occurrence_id,
        started_sha256=c.digest(start),
        object=None if unknown else {"kind": "worker_control_launch", "id": "a" * 32},
        after_version=None,
        outcome="unconfirmed" if unknown else "control_prepared" if prepare else "stop_verified",
        reason="SOURCE_OUTCOME_UNCONFIRMED" if unknown else "SOURCE_RESULT_OBSERVED",
        source_refs=[],
        details=None if unknown else details,
        occurred_at=NOW,
        recorded_at=NOW,
    )
    return c.make_record(start, end)


def reseal(value):
    value["finished"]["started_sha256"] = c.digest(value["started"])
    value["id"] = c.digest({k: v for k, v in value.items() if k != "id"})
    return value


@pytest.mark.parametrize("action", sorted(c.WORKER_CONTROL_ACTIONS))
@pytest.mark.parametrize("unknown", [False, True])
def test_exact_observation_roundtrip_and_empty_versions(action, unknown):
    row = worker_record(action, unknown=unknown)
    assert c.decode(c.canonical(row), c.Record) == row
    assert row.started.before_version is row.finished.after_version is None
    assert row.finished.source_refs == []
    assert row.started.actor.model_dump() == {"kind": "local_program", "channel": "cli"}
    assert c.COVERAGE == "managed_configuration_backup_restore_exports"


@pytest.mark.parametrize(
    "change",
    [
        "generic_prepared",
        "other_action",
        "other_outcome",
        "details_swap",
        "id64",
        "path",
        "nonce_hash",
        "refs",
        "after",
        "before",
        "research_int",
        "research_string",
        "http_actor",
        "unknown_with_object",
        "unknown_with_details",
        "rejected",
    ],
)
def test_resealed_prepare_mutations_reject(change):
    value = copy.deepcopy(worker_record().model_dump(mode="json"))
    s, f = value["started"], value["finished"]
    if change == "generic_prepared":
        f["outcome"] = "prepared"
    elif change == "other_action":
        s["action"] = "backup.schedule.plan"
    elif change == "other_outcome":
        f["outcome"] = "stop_verified"
    elif change == "details_swap":
        f["details"] = {
            "kind": "worker_control_stopped",
            "worker_exit_code": 0,
            "launcher_exit_code": 0,
        }
    elif change == "id64":
        f["object"]["id"] = "a" * 64
    elif change == "path":
        f["object"]["control_directory"] = "PRIVATE_PATH"
    elif change == "nonce_hash":
        f["details"]["launch_sha256"] = "b" * 64
    elif change == "refs":
        f["source_refs"] = [
            {"kind": "archive_manifest", "id": "a" * 32, "sha256": "b" * 64, "bytes": 1}
        ]
    elif change in {"after", "before"}:
        target = f if change == "after" else s
        target["after_version" if change == "after" else "before_version"] = {
            "kind": "archive_manifest",
            "id": "a" * 32,
            "sha256": "b" * 64,
        }
    elif change == "research_int":
        f["details"]["research_only"] = 1
    elif change == "research_string":
        f["details"]["research_only"] = "true"
    elif change == "http_actor":
        s["actor"] = {"kind": "authenticated_single_user", "channel": "http"}
    elif change in {"unknown_with_object", "unknown_with_details", "rejected"}:
        f["outcome"] = "rejected" if change == "rejected" else "unconfirmed"
        f["reason"] = "SOURCE_REJECTED" if change == "rejected" else "SOURCE_OUTCOME_UNCONFIRMED"
        if change != "unknown_with_details":
            f["details"] = None
        if change != "unknown_with_object":
            f["object"] = None
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(value))


@pytest.mark.parametrize("field", ["worker_exit_code", "launcher_exit_code"])
@pytest.mark.parametrize("bad", [False, True, 0.0, "0", 1, -1, None])
def test_stop_exit_codes_are_actual_integer_zero(field, bad):
    value = worker_record("worker.control.stop").model_dump(mode="json")
    value["finished"]["details"][field] = bad
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(value))


def test_old_report_prepared_does_not_admit_worker_detail_or_outcome():
    from test_host_journal_contract import finished

    start = started("report.prepare_export")
    for outcome in ("control_prepared", "stop_verified"):
        end = worker_record(
            "worker.control.prepare" if outcome == "control_prepared" else "worker.control.stop"
        ).finished
        with pytest.raises(ERRORS):
            c.admit_pair(start, end.model_copy(update={"started_sha256": c.digest(start)}))
    assert finished(start).outcome == "prepared"
