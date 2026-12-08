"""New closed export identities; old report semantics and records stay fixed."""

from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError
from test_host_journal_contract import finished as legacy_finished
from test_host_journal_contract import started as legacy_started

from laicai.platform import host_journal_contract as c

NOW = datetime(2026, 10, 27, 8, 9, 10, tzinfo=UTC)
UUID = "00000000-0000-0000-0000-000000000001"
ERRORS = (c.HostJournalRejected, ValidationError)
ACTIONS = {
    "prediction_export": "prediction.prepare_export",
    "account_ledger": "account.prepare_export",
    "comparison_report": "comparison.prepare_export",
}


def object_value(kind):
    if kind == "prediction_export":
        return {
            "kind": kind,
            "id": "a" * 64,
            "release_id": UUID,
            "config_hash": "b" * 64,
            "data_mode": "fixture",
            "prediction_kind": "backfill",
            "context_sha256": "c" * 64,
            "as_of": NOW,
            "evaluation": {"id": "d" * 64, "version": 1},
        }
    if kind == "account_ledger":
        return {
            "kind": kind,
            "id": "a" * 64,
            "account_id": UUID,
            "release_id": UUID,
            "revision": 0,
            "state_hash": "b" * 64,
            "binding_hash": "c" * 64,
            "data_mode": "fixture",
        }
    return {
        "kind": kind,
        "id": "a" * 64,
        "pair_id": "b" * 64,
        "data_mode": "real",
        "start_at": NOW,
        "end_at": NOW + timedelta(days=1),
        "known_at": NOW - timedelta(days=1),
        "published_at": NOW - timedelta(days=2),
    }


def start(kind):
    return c.Started(
        contract="host-journal-started/v1",
        root_id="1" * 32,
        occurrence_id="2" * 32,
        action=ACTIONS[kind],
        actor={"kind": "unauthenticated_request", "channel": "http"},
        object={"kind": "operation_attempt", "id": "2" * 32},
        before_version=None,
        context={
            "api_instance_id": UUID,
            "schema_revision": "0050_sensitive_access",
            "source_fingerprint": "a" * 64,
            "access_policy_fingerprint": "b" * 64,
        },
        occurred_at=NOW,
        recorded_at=NOW,
    )


def finish(kind, *, outcome="prepared", **changes):
    begun = start(kind)
    return c.Finished.model_validate(
        {
            "contract": "host-journal-finished/v1",
            "root_id": begun.root_id,
            "occurrence_id": begun.occurrence_id,
            "started_sha256": c.digest(begun),
            "object": object_value(kind) if outcome == "prepared" else None,
            "after_version": None,
            "outcome": outcome,
            "reason": "SOURCE_RESULT_OBSERVED"
            if outcome == "prepared"
            else ("SOURCE_REJECTED" if outcome == "rejected" else "SOURCE_OUTCOME_UNCONFIRMED"),
            "source_refs": [],
            "details": {"kind": "report_prepared", "format": "csv", "bytes": 3, "sha256": "f" * 64}
            if outcome == "prepared"
            else None,
            "occurred_at": NOW,
            "recorded_at": NOW,
            **changes,
        }
    )


@pytest.mark.parametrize("kind", list(ACTIONS))
@pytest.mark.parametrize("outcome", ["prepared", "rejected", "unconfirmed"])
def test_new_domain_actions_roundtrip_without_invented_versions_or_source_receipts(kind, outcome):
    record = c.make_record(start(kind), finish(kind, outcome=outcome))
    assert c.decode(c.canonical(record), c.Record) == record
    assert record.finished.after_version is None and record.finished.source_refs == []
    assert record.journal_status == "recorded"


@pytest.mark.parametrize("kind", list(ACTIONS))
def test_each_new_action_requires_its_actual_typed_domain_object(kind):
    other = next(name for name in ACTIONS if name != kind)
    with pytest.raises(ERRORS):
        c.make_record(start(kind), finish(kind, object=object_value(other)))
    with pytest.raises(ERRORS):
        c.make_record(
            start(kind), finish(kind, object={**object_value(kind), "url_account_id": UUID})
        )


@pytest.mark.parametrize("kind", list(ACTIONS))
def test_new_actions_cannot_borrow_legacy_versions_or_arbitrary_reference_kinds(kind):
    ref = c.VersionRef(kind="backtest_report", id="a" * 64, sha256="a" * 64)
    with pytest.raises(ERRORS):
        c.Started.model_validate(start(kind).model_copy(update={"before_version": ref}))
    with pytest.raises(ERRORS):
        c.make_record(start(kind), finish(kind, after_version=ref))
    source = c.SourceRef(kind="archive_manifest", id="1" * 32, sha256="a" * 64, bytes=1)
    with pytest.raises(ERRORS):
        c.make_record(start(kind), finish(kind, source_refs=[source]))


@pytest.mark.parametrize("kind", list(ACTIONS))
def test_new_actions_are_HTTP_and_do_not_relabel_business_unknown_as_disabled(kind):
    value = start(kind).model_dump(mode="python")
    value["actor"] = {"kind": "local_program", "channel": "cli"}
    with pytest.raises(ERRORS):
        c.Started.model_validate(value)
    with pytest.raises(ERRORS):
        c.make_record(start(kind), finish(kind, outcome="disabled", reason="SOURCE_DISABLED"))


@pytest.mark.parametrize("value", [True, 1.0, "1", 0, -1])
def test_prediction_evaluation_version_is_a_positive_strict_integer(value):
    with pytest.raises(ERRORS):
        c.PredictionEvaluationRef(id="a" * 64, version=value)


@pytest.mark.parametrize("value", [False, 0.0, "0", -1])
def test_account_revision_is_a_nonnegative_strict_integer(value):
    with pytest.raises(ERRORS):
        c.AccountLedgerObject.model_validate({**object_value("account_ledger"), "revision": value})


def test_ledger_never_claims_real_export_and_pair_identity_is_hash_not_UUID():
    with pytest.raises(ERRORS):
        c.AccountLedgerObject.model_validate(
            {**object_value("account_ledger"), "data_mode": "real"}
        )
    with pytest.raises(ERRORS):
        c.ComparisonReportObject.model_validate(
            {**object_value("comparison_report"), "pair_id": UUID}
        )


def test_comparison_binds_selected_range_without_extra_cross_clock_order():
    value = c.ComparisonReportObject.model_validate(object_value("comparison_report"))
    assert value.known_at < value.start_at and value.published_at < value.known_at
    with pytest.raises(ERRORS):
        c.ComparisonReportObject.model_validate(
            {**value.model_dump(), "end_at": NOW - timedelta(seconds=1)}
        )


def test_new_closed_branch_does_not_widen_old_backtest_action_or_rewrite_old_records():
    begun = legacy_started("report.prepare_export")
    old = c.make_record(begun, legacy_finished(begun))
    raw = c.canonical(old)
    assert c.canonical(c.decode(raw, c.Record)) == raw
    with pytest.raises(ERRORS):
        c.make_record(
            begun, old.finished.model_copy(update={"object": object_value("prediction_export")})
        )


def test_current_page_coverage_is_explicit_and_does_not_admit_old_page_DTO():
    root = c.RootDescriptor(contract="host-journal-root/v1", root_id="1" * 32, created_at=NOW)
    page = c.make_page(root, [], checked_at=NOW)
    assert page.coverage == c.COVERAGE == "managed_configuration_backup_restore_exports"
    with pytest.raises(ERRORS):
        c.Page.model_validate(
            {
                **page.model_dump(),
                "coverage": "managed_configuration_backup_restore_backtest_preparation",
            }
        )
