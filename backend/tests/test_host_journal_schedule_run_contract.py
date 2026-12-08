"""One new run branch; old result families retain their original admission."""

import copy
from datetime import timedelta

import pytest
from pydantic import ValidationError
from test_host_journal_contract import NOW, PLAN, finished, started

from laicai.platform import host_journal_contract as c

RUN = "7" * 32
ARCHIVE = "8" * 32
ERRORS = (c.HostJournalRejected, ValidationError)


def record(status="created", *, archive=True):
    start = started("backup.schedule.run")
    refs = [
        {"kind": "schedule_run_started", "id": RUN, "sha256": "c" * 64, "bytes": 456},
        {"kind": "schedule_run_result", "id": RUN, "sha256": "d" * 64, "bytes": 234},
    ]
    detail = {
        "kind": "schedule_run_observed",
        "status": status,
        "started_at": NOW,
        "finished_at": NOW + timedelta(seconds=2),
        "archive": {
            "id": ARCHIVE,
            "completed_at": NOW + timedelta(seconds=1),
            "verification": "toc_only",
        }
        if archive
        else None,
    }
    done = c.Finished(
        contract="host-journal-finished/v1",
        root_id=start.root_id,
        occurrence_id=start.occurrence_id,
        started_sha256=c.digest(start),
        object={"kind": "backup_schedule_run", "id": RUN, "plan_id": PLAN},
        after_version={k: v for k, v in refs[1].items() if k != "bytes"},
        outcome=status,
        reason={
            "created": "SOURCE_RESULT_OBSERVED",
            "not_due": "SOURCE_NOT_DUE",
            "rejected": "SOURCE_REJECTED",
            "unconfirmed": "SOURCE_OUTCOME_UNCONFIRMED",
        }[status],
        source_refs=refs,
        details=detail,
        occurred_at=NOW,
        recorded_at=NOW,
    )
    return c.make_record(start, done)


def reseal(value):
    value["id"] = c.digest({k: v for k, v in value.items() if k != "id"})
    return value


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
def test_known_original_result_is_recorded_even_when_business_result_unconfirmed(status, archive):
    value = record(status, archive=archive)
    assert value.journal_status == "recorded" and value.finished.outcome == status
    assert c.decode(c.canonical(value), c.Record) == value
    assert value.finished.details.status == status
    assert "retention" not in value.finished.details.model_dump()
    assert "removed_count" not in value.finished.details.model_dump()


def test_started_only_and_generic_unknown_do_not_invent_a_running_or_created_run():
    start = started("backup.schedule.run")
    assert c.make_record(start).journal_status == "unconfirmed"
    done = finished(start, outcome="unconfirmed")
    value = c.make_record(start, done)
    assert value.finished.object is value.finished.details is value.finished.after_version is None
    assert value.finished.source_refs == []
    with pytest.raises(ERRORS):
        c.make_record(start, finished(start, outcome="rejected"))


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_ref",
        "reordered_refs",
        "foreign_ref_id",
        "after_hash",
        "after_kind",
        "missing_after",
        "foreign_object",
        "wrong_outcome",
        "wrong_reason",
        "huge_ref",
        "detail_extra",
        "object_extra",
    ],
)
def test_fully_resealed_wrong_run_binding_rejects(mutation):
    value = record().model_dump(mode="json")
    done = value["finished"]
    if mutation == "missing_ref":
        done["source_refs"].pop()
    elif mutation == "reordered_refs":
        done["source_refs"].reverse()
    elif mutation == "foreign_ref_id":
        done["source_refs"][0]["id"] = "a" * 32
    elif mutation == "after_hash":
        done["after_version"]["sha256"] = "e" * 64
    elif mutation == "after_kind":
        done["after_version"]["kind"] = "schedule_run_started"
    elif mutation == "missing_after":
        done["after_version"] = None
    elif mutation == "foreign_object":
        done["object"]["id"] = "a" * 32
    elif mutation == "wrong_outcome":
        done["outcome"] = "unconfirmed"
        done["reason"] = "SOURCE_OUTCOME_UNCONFIRMED"
    elif mutation == "wrong_reason":
        done["reason"] = "SOURCE_OUTCOME_UNCONFIRMED"
    elif mutation == "huge_ref":
        done["source_refs"][0]["bytes"] = 65537
    elif mutation == "detail_extra":
        done["details"]["retention"] = "confirmed"
    else:
        done["object"]["path"] = "D:/private"
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(value))


@pytest.mark.parametrize(
    "status,archive", [("created", False), ("not_due", True), ("rejected", True)]
)
def test_archive_presence_is_independent_and_never_invented(status, archive):
    with pytest.raises(ERRORS):
        record(status, archive=archive)


@pytest.mark.parametrize(
    "field,value",
    [
        ("started_at", NOW + timedelta(seconds=3)),
        ("finished_at", NOW - timedelta(seconds=1)),
        ("archive_clock", NOW + timedelta(seconds=3)),
        ("verification", "fully_restored"),
    ],
)
def test_original_source_clock_and_toc_only_constraints(field, value):
    raw = record().model_dump(mode="json")
    if field == "archive_clock":
        raw["finished"]["details"]["archive"]["completed_at"] = value
    elif field == "verification":
        raw["finished"]["details"]["archive"]["verification"] = value
    else:
        raw["finished"]["details"][field] = value
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(raw))


def test_new_run_details_and_non_success_rule_do_not_widen_old_backup_actions():
    run = record("unconfirmed", archive=True)
    old = started("backup.create")
    done = run.finished.model_dump(mode="json")
    done.update(root_id=old.root_id, occurrence_id=old.occurrence_id, started_sha256=c.digest(old))
    with pytest.raises(ERRORS):
        c.make_record(old, done)
    done["object"] = {"kind": "backup_archive", "id": ARCHIVE, "root_id": old.root_id}
    with pytest.raises(ERRORS):
        c.Finished.model_validate(done)


def test_run_before_reference_or_http_actor_cannot_be_borrowed():
    for changes in (
        {"before_version": {"kind": "schedule_run_result", "id": RUN, "sha256": "a" * 64}},
        {"actor": {"kind": "authenticated_single_user", "channel": "http"}},
    ):
        with pytest.raises(ERRORS):
            started("backup.schedule.run", **changes)


def test_original_journal_clock_is_not_compared_with_source_clock():
    value = record().model_dump(mode="json")
    value["finished"]["occurred_at"] = c.utc_text(NOW - timedelta(days=1))
    assert c.Record.model_validate(reseal(copy.deepcopy(value))).finished is not None
