"""Candidate-only metadata; no files, source, database, CLI or permissions."""

import copy
import hashlib
import json
from datetime import timedelta

import pytest
from pydantic import ValidationError
from test_host_journal_contract import NOW, started

from laicai.platform import host_journal_contract as c

ACTION = "review_candidate.write"
CANDIDATE, RECEIPT, REVIEW = "a" * 64, "b" * 64, "c" * 64
ERRORS = (c.HostJournalRejected, ValidationError)


def record():
    start = started(ACTION)
    reference = {
        "kind": "review_candidate_receipt",
        "id": CANDIDATE,
        "sha256": RECEIPT,
        "bytes": 868,
    }
    done = c.Finished(
        contract="host-journal-finished/v1",
        root_id=start.root_id,
        occurrence_id=start.occurrence_id,
        started_sha256=c.digest(start),
        object={"kind": "private_review_candidate", "id": CANDIDATE},
        after_version={k: v for k, v in reference.items() if k != "bytes"},
        outcome="candidate_only",
        reason="SOURCE_RESULT_OBSERVED",
        source_refs=[reference],
        details={
            "kind": "review_candidate_written",
            "scope": "private_engineering_review_only",
            "financial_use": "not_approved_by_packet",
            "derived_business_export": "not_granted_by_packet",
            "read_clock_origin": "caller_supplied_reader_result",
            "read_started_at": NOW,
            "read_completed_at": NOW + timedelta(seconds=1),
            "write_started_at": NOW + timedelta(seconds=2),
            "files_verified_at": NOW + timedelta(seconds=3),
            "files": {
                "candidate": {"sha256": CANDIDATE, "bytes": 411875},
                "review": {"sha256": REVIEW, "bytes": 3656},
                "receipt": {"sha256": RECEIPT, "bytes": 868},
            },
        },
        occurred_at=NOW + timedelta(seconds=4),
        recorded_at=NOW + timedelta(seconds=4),
    )
    return c.make_record(start, done)


def reseal(value):
    def digest(raw):
        return hashlib.sha256(
            json.dumps(
                raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode()
        ).hexdigest()

    value["finished"]["started_sha256"] = digest(value["started"])
    value["id"] = digest({k: v for k, v in value.items() if k != "id"})
    return value


def test_exact_candidate_shape_preserves_distinct_payload_and_receipt_hashes():
    value = record()
    assert value.started.actor.model_dump() == {"kind": "local_program", "channel": "cli"}
    assert value.started.before_version is None and value.journal_status == "recorded"
    assert type(value.finished.object) is c.CandidateObject
    assert type(value.finished.source_refs[0]) is c.CandidateReceiptSourceRef
    assert len(c.CandidateWriteDetails.model_fields) == 10
    assert value.finished.object.id == value.finished.details.files.candidate.sha256 == CANDIDATE
    assert value.finished.after_version.sha256 == RECEIPT != CANDIDATE
    assert c.decode(c.canonical(value), c.Record) == value
    assert "receipt_prepared_at" not in value.finished.details.model_dump()
    assert c.COVERAGE == "managed_configuration_backup_restore_exports"


@pytest.mark.parametrize(
    "mutation",
    [
        "old_action",
        "wrong_object",
        "object_id",
        "candidate_sha",
        "receipt_sha",
        "receipt_bytes",
        "ref_id",
        "old_ref_kind",
        "no_refs",
        "two_refs",
        "no_after",
        "after_kind",
        "after_id",
        "after_sha",
        "wrong_detail",
        "purpose",
        "raw_payload",
        "file_path",
        "before",
        "http_actor",
        "startup_actor",
        "success_without_object",
        "unknown_with_object",
        "unknown_with_refs",
        "unknown_with_after",
        "unknown_with_details",
        "rejected_fallback",
        "boolean_receipt_bytes",
        "float_candidate_bytes",
    ],
)
def test_resealed_cross_action_or_source_binding_mutations_still_reject(mutation):
    value = record().model_dump(mode="json")
    start, done = value["started"], value["finished"]
    if mutation == "old_action":
        start["action"] = "backup.create"
    elif mutation == "wrong_object":
        done["object"] = {"kind": "backup_archive", "id": "a" * 32, "root_id": None}
    elif mutation == "object_id":
        done["object"]["id"] = "d" * 64
    elif mutation == "candidate_sha":
        done["details"]["files"]["candidate"]["sha256"] = "d" * 64
    elif mutation == "receipt_sha":
        done["details"]["files"]["receipt"]["sha256"] = "d" * 64
    elif mutation == "receipt_bytes":
        done["details"]["files"]["receipt"]["bytes"] += 1
    elif mutation == "ref_id":
        done["source_refs"][0]["id"] = "d" * 64
    elif mutation == "old_ref_kind":
        done["source_refs"][0]["kind"] = "archive_manifest"
    elif mutation == "no_refs":
        done["source_refs"] = []
    elif mutation == "two_refs":
        done["source_refs"].append(done["source_refs"][0] | {"id": "d" * 64})
    elif mutation == "no_after":
        done["after_version"] = None
    elif mutation == "after_kind":
        done["after_version"] = {"kind": "backtest_report", "id": RECEIPT, "sha256": RECEIPT}
    elif mutation == "after_id":
        done["after_version"]["id"] = "d" * 64
    elif mutation == "after_sha":
        done["after_version"]["sha256"] = "d" * 64
    elif mutation == "wrong_detail":
        done["details"]["kind"] = "report_prepared"
    elif mutation == "purpose":
        done["details"]["financial_use"] = "approved"
    elif mutation == "raw_payload":
        done["details"]["payload"] = {"prices": "forbidden"}
    elif mutation == "file_path":
        done["details"]["files"]["candidate"]["path"] = "forbidden"
    elif mutation == "before":
        start["before_version"] = dict(done["after_version"])
    elif mutation == "http_actor":
        start["actor"] = {"kind": "authenticated_single_user", "channel": "http"}
    elif mutation == "startup_actor":
        start["actor"]["channel"] = "startup"
    elif mutation == "success_without_object":
        done["object"] = None
    elif mutation.startswith("unknown_"):
        preserved = {
            "unknown_with_object": "object",
            "unknown_with_refs": "source_refs",
            "unknown_with_after": "after_version",
            "unknown_with_details": "details",
        }[mutation]
        for key, empty in (
            ("object", None),
            ("source_refs", []),
            ("after_version", None),
            ("details", None),
        ):
            if key != preserved:
                done[key] = empty
        done.update(outcome="unconfirmed", reason="SOURCE_OUTCOME_UNCONFIRMED")
    elif mutation == "rejected_fallback":
        done.update(
            object=None,
            after_version=None,
            source_refs=[],
            details=None,
            outcome="rejected",
            reason="SOURCE_REJECTED",
        )
    elif mutation == "boolean_receipt_bytes":
        done["source_refs"][0]["bytes"] = True
    elif mutation == "float_candidate_bytes":
        done["details"]["files"]["candidate"]["bytes"] = 411875.0
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(value))


def test_only_generic_unknown_fallback_can_record_without_source_originals():
    original = record()
    start = original.started
    unknown = c.Finished.model_validate(
        original.finished.model_dump()
        | {
            "object": None,
            "after_version": None,
            "source_refs": [],
            "details": None,
            "outcome": "unconfirmed",
            "reason": "SOURCE_OUTCOME_UNCONFIRMED",
        }
    )
    assert c.make_record(start, unknown).journal_status == "recorded"
    pending = c.make_record(start)
    assert pending.journal_status == "unconfirmed" and pending.finished is None


@pytest.mark.parametrize("field", ["read_completed_at", "write_started_at", "files_verified_at"])
def test_four_original_source_clocks_cannot_reverse_their_own_sequence(field):
    value = record().model_dump(mode="json")
    value["finished"]["details"][field] = (NOW - timedelta(seconds=1)).isoformat(
        timespec="microseconds"
    )
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(value))


@pytest.mark.parametrize(
    "name",
    ["write_completed_at", "receipt_prepared_at", "view_context", "database", "exception_text"],
)
def test_no_invented_completion_clock_or_private_source_field(name):
    value = record().finished.details.model_dump(mode="json")
    with pytest.raises(ERRORS):
        c.CandidateWriteDetails.model_validate(value | {name: "forbidden"})


@pytest.mark.parametrize("value", [0, -1, True, 1.0, 2**63, c.MAX_CANDIDATE_BYTES + 1])
def test_each_file_size_is_a_strict_bounded_integer(value):
    with pytest.raises(ERRORS):
        c.CandidateFileMeta(sha256=CANDIDATE, bytes=value)


def test_three_file_total_and_receipt_caps_have_exact_inclusive_boundaries():
    value = record().finished.details.files.model_dump()
    value["receipt"]["bytes"] = c.MAX_FILE_BYTES
    c.CandidateFiles.model_validate(value)
    value["receipt"]["bytes"] += 1
    with pytest.raises(ERRORS):
        c.CandidateFiles.model_validate(value)
    value = {
        "candidate": {"sha256": CANDIDATE, "bytes": c.MAX_CANDIDATE_BYTES - 2},
        "review": {"sha256": REVIEW, "bytes": 1},
        "receipt": {"sha256": RECEIPT, "bytes": 1},
    }
    c.CandidateFiles.model_validate(value)
    value["candidate"]["bytes"] += 1
    with pytest.raises(ERRORS):
        c.CandidateFiles.model_validate(value)


@pytest.mark.parametrize(
    "kind",
    [
        "archive_manifest",
        "restore_receipt",
        "schedule_install_receipt",
        "schedule_remove_receipt",
        "schedule_run_started",
        "schedule_run_result",
    ],
)
def test_original_source_ref_kinds_stay_strict_identity32(kind):
    assert c.SourceRef(kind=kind, id="a" * 32, sha256=RECEIPT, bytes=1).id == "a" * 32
    with pytest.raises(ERRORS):
        c.SourceRef(kind=kind, id=CANDIDATE, sha256=RECEIPT, bytes=1)
    value = record().model_dump(mode="json")
    value["finished"]["source_refs"] = [
        {"kind": kind, "id": CANDIDATE, "sha256": RECEIPT, "bytes": 868}
    ]
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(value))


@pytest.mark.parametrize("identity", ["a" * 32, "A" * 64, "g" * 64])
def test_new_receipt_ref_accepts_only_lower_hash64(identity):
    with pytest.raises(ERRORS):
        c.CandidateReceiptSourceRef(
            kind="review_candidate_receipt", id=identity, sha256=RECEIPT, bytes=1
        )


def test_new_version_kind_does_not_weaken_original_backtest_content_id_rule():
    assert c.VersionRef(kind="review_candidate_receipt", id=CANDIDATE, sha256=RECEIPT).id != RECEIPT
    assert c.VersionRef(kind="backtest_report", id=CANDIDATE, sha256=CANDIDATE).id == CANDIDATE
    with pytest.raises(ERRORS):
        c.VersionRef(kind="backtest_report", id=CANDIDATE, sha256=RECEIPT)
    with pytest.raises(ERRORS):
        c.VersionRef(kind="review_candidate_receipt", id="a" * 32, sha256=RECEIPT)


@pytest.mark.parametrize(
    "kind",
    [
        "archive_manifest",
        "restore_receipt",
        "schedule_safe_projection",
        "schedule_install_receipt",
        "schedule_remove_receipt",
        "schedule_run_started",
        "schedule_run_result",
    ],
)
def test_old_identity_version_refs_do_not_gain_hash64_ids(kind):
    assert c.VersionRef(kind=kind, id="a" * 32, sha256=RECEIPT).id == "a" * 32
    with pytest.raises(ERRORS):
        c.VersionRef(kind=kind, id=CANDIDATE, sha256=RECEIPT)


@pytest.mark.parametrize(
    "action",
    [
        "config.observed_effective",
        "backup.create",
        "backup.inspect",
        "backup.restore",
        "backup.schedule.plan",
        "backup.schedule.install",
        "backup.schedule.remove",
        "backup.schedule.run",
        "report.prepare_export",
        "prediction.prepare_export",
        "account.prepare_export",
        "comparison.prepare_export",
    ],
)
def test_new_candidate_success_or_unknown_refs_cannot_smuggle_into_old_actions(action):
    value = record().model_dump(mode="json")
    actor = (
        {"kind": "unauthenticated_request", "channel": "http"}
        if action in c.DOMAIN_EXPORT_ACTIONS
        else {}
    )
    value["started"] = started(action, **({"actor": actor} if actor else {})).model_dump(
        mode="json"
    )
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(copy.deepcopy(value)))
    value["finished"].update(
        outcome="unconfirmed", reason="SOURCE_OUTCOME_UNCONFIRMED", details=None
    )
    with pytest.raises(ERRORS):
        c.Record.model_validate(reseal(value))


@pytest.mark.parametrize(
    "model",
    [
        c.CandidateObject,
        c.CandidateReceiptSourceRef,
        c.CandidateFileMeta,
        c.CandidateFiles,
        c.CandidateWriteDetails,
    ],
)
def test_all_candidate_models_reject_shallow_frozen_mutation(model):
    original = record()
    item = {
        c.CandidateObject: original.finished.object,
        c.CandidateReceiptSourceRef: original.finished.source_refs[0],
        c.CandidateFileMeta: original.finished.details.files.candidate,
        c.CandidateFiles: original.finished.details.files,
        c.CandidateWriteDetails: original.finished.details,
    }[model]
    forged = item.model_copy(update={"private_path": "forbidden"})
    with pytest.raises(ERRORS):
        model.model_validate(forged)
