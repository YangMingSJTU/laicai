"""Closed corporate/comparison check evidence; fake sessions, never financial writes."""

from copy import deepcopy
from datetime import timedelta, timezone

import pytest
from incident_history_fixtures import legacy_not_reported
from test_account_job_alert_contract import account_job_record
from test_extended_alert_routes import comparison_record
from test_incident_store import NOW, append, command, finding, rows
from test_incident_timeline_store import TimelineSession, timeline

from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store
from laicai.platform.incident_schemas import Finding, parse_snapshot

KINDS = ("corporate_action", "account_comparison")


def legacy(kind):
    task = (
        account_job_record(kind=kind, state="active")
        if kind == "corporate_action"
        else comparison_record(scope="fixture")
    )
    return finding(scope="fixture", task=task)


def check_finding(
    kind, *, previous=None, verified=True, checked=None, at=NOW, fingerprint="b" * 64
):
    original = legacy(kind)
    context = contract.financial_context(previous or original, kind=kind)
    checked = NOW - timedelta(minutes=1) if checked is None else checked
    evidence = {
        "basis_event_id": previous.id if previous is not None else "a" * 64,
        "object_id": context["object_id"],
        "currency": context["currency"],
        "reference_kind": context["reference_kind"] if verified else "platform_observation",
        "reference_at": context["reference_at"] if verified else at,
        "record_fingerprint": fingerprint,
        "verification": "verified" if verified else "unverified",
        "source_checked_at": checked if verified else None,
        "next_check_at": checked + timedelta(minutes=15) if verified else None,
    }
    if kind == "corporate_action":
        evidence.update(
            account_role=context["account_role"],
            reason_code="CORPORATE_RECEIPT_VERIFIED"
            if verified
            else "CORPORATE_RECOVERY_UNVERIFIED",
            checked_revision=12 if verified else None,
            receipt={
                "receipt_id": "c" * 64,
                "input_hash": "d" * 64,
                "covered_from": NOW - timedelta(days=10),
                "covered_through": NOW + timedelta(days=10),
                "available_at": NOW - timedelta(days=1),
                "recorded_at": NOW - timedelta(days=1),
                "valid_until": NOW + timedelta(hours=1),
                "verification": "hash_and_metadata",
            }
            if verified
            else None,
        )
        snapshot = {"contract": "platform-corporate-check/v1", "corporate": evidence}
    else:
        evidence.update(
            reason_code="COMPARISON_REFERENCE_VERIFIED"
            if verified
            else "COMPARISON_RECOVERY_UNVERIFIED",
            checked_strategy_revision=12 if verified else None,
            checked_benchmark_revision=8 if verified else None,
            checked_strategy_valuation_sequence=30 if verified else None,
            checked_benchmark_valuation_sequence=40 if verified else None,
            report={
                "report_id": "c" * 64,
                "strategy_revision": 12,
                "benchmark_revision": 8,
                "strategy_state_hash": "d" * 64,
                "benchmark_state_hash": "e" * 64,
                "strategy_watermark": 30,
                "benchmark_watermark": 40,
                "input_hash": "f" * 64,
                "manifest_hash": "1" * 64,
                "payload_hash": "2" * 64,
                "start_at": NOW - timedelta(days=1),
                "end_at": NOW - timedelta(hours=2),
                "known_at": NOW - timedelta(minutes=3),
                "recorded_at": NOW - timedelta(minutes=2),
                "verification": "hash_and_heads",
            }
            if verified
            else None,
        )
        snapshot = {"contract": "platform-comparison-check/v1", "comparison": evidence}
    return Finding(
        binding=original.binding,
        state="recovered" if verified else "unverified",
        source_occurred_at=checked if verified else None,
        snapshot=snapshot,
    )


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("verified", [False, True])
def test_distinct_closed_shapes_preserve_old_task_snapshot_exactly(kind, verified):
    original = legacy(kind)
    assert set(original.snapshot.model_dump()) == {"task", "scan", "monitor"}
    value = check_finding(kind, verified=verified)
    assert contract.validate_finding(value, detected_at=NOW) == value
    assert parse_snapshot(value.snapshot.model_dump(mode="json")) == value.snapshot
    assert len(value.snapshot.model_dump()) == 2
    assert value.snapshot.task is value.snapshot.scan is value.snapshot.monitor is None


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("case", ["real", "wrong_kind", "open", "no_test", "future", "extra"])
def test_new_observation_cannot_escape_source_scope_state_clock_or_closed_shape(kind, case):
    value = check_finding(kind).model_dump()
    if case == "real":
        value["binding"].update(source_scope="real")
    elif case == "wrong_kind":
        value["binding"]["source_key"] = "account_valuation"
    elif case == "open":
        value["state"] = "open"
    elif case == "no_test":
        value["binding"]["instrument_id"] = None
    elif case == "future":
        value = check_finding(kind, checked=NOW + timedelta(seconds=1)).model_dump()
    else:
        value["snapshot"]["task"] = None
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(value, detected_at=NOW)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize(
    "clock", [NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_nested_source_clocks_must_remain_strict_utc(kind, clock):
    data = check_finding(kind).model_dump()
    _, evidence = next((key, item) for key, item in data["snapshot"].items() if key != "contract")
    evidence["reference_at"] = clock
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(data, detected_at=NOW)


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("verified", [False, True])
def test_no_ready_or_rejected_baseline_without_existing_fault(kind, verified):
    session = TimelineSession()
    with pytest.raises(store.IncidentError):
        append(session, check_finding(kind, verified=verified))
    assert session.events == [] and session.bindings == {}


@pytest.mark.parametrize("kind", KINDS)
def test_ready_check_can_reuse_old_sealed_reference_and_keep_old_watermark(kind):
    session = TimelineSession()
    first = append(session, legacy(kind))
    frozen = rows(session, scope="fixture", watermark=1)
    second = append(session, check_finding(kind, previous=first))
    assert second.state == "recovered"
    assert rows(session, scope="fixture", watermark=1) == frozen
    assert (
        contract.financial_context(second, kind=kind)["reference_at"] == second.source_occurred_at
    )
    assert append(session, check_finding(kind, previous=second, checked=NOW)) is None
    assert len(session.events) == 2


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("verified", [False, True])
def test_exact_basis_includes_a_new_acknowledgement_head(kind, verified):
    session = TimelineSession()
    first = append(session, legacy(kind))
    stale = check_finding(kind, previous=first, verified=verified)
    store.acknowledge(
        session, incident_id=first.incident_id, command=command(first, scope="fixture"), now=NOW
    )
    with pytest.raises(store.IncidentError, match="^INCIDENT_HEAD_CHANGED$") as caught:
        append(session, stale)
    assert caught.value.status == 409
    assert append(session, check_finding(kind, previous=session.events[-1], verified=verified))


@pytest.mark.parametrize("kind", KINDS)
def test_same_rejected_fingerprint_cannot_slide_reference_across_missing_and_ack(kind):
    session = TimelineSession()
    first = append(session, legacy(kind))
    second = append(session, check_finding(kind, previous=first, verified=False))
    missing = legacy_not_reported(session, first.incident_id, detected_at=NOW, recorded_at=NOW)
    store.acknowledge(
        session, incident_id=first.incident_id, command=command(missing, scope="fixture"), now=NOW
    )
    later = NOW + timedelta(minutes=1)
    same = check_finding(kind, previous=session.events[-1], verified=False, at=later)
    assert append(session, same, at=later) is None
    row = rows(session, scope="fixture", at=later)[1][0]
    assert contract.financial_context(row, kind=kind)["reference_at"] == second.detected_at
    assert len(session.events) == 4
    changed = check_finding(
        kind, previous=session.events[-1], verified=False, at=later, fingerprint="f" * 64
    )
    assert append(session, changed, at=later).ordinal == 5


@pytest.mark.parametrize("kind", KINDS)
def test_future_record_becoming_past_cannot_recover_without_different_fingerprint(kind):
    session = TimelineSession()
    first = append(session, legacy(kind))
    rejected = append(session, check_finding(kind, previous=first, verified=False))
    later = NOW + timedelta(minutes=1)
    same = check_finding(kind, previous=rejected, checked=later)
    with pytest.raises(store.IncidentError):
        append(session, same, at=later)
    value = check_finding(kind, previous=rejected, checked=later, fingerprint="f" * 64)
    assert append(session, value, at=later).state == "recovered"


@pytest.mark.parametrize("kind", KINDS)
def test_verified_copy_requires_new_source_check_not_new_reference_table_row(kind):
    session = TimelineSession()
    first = append(session, legacy(kind))
    second = append(session, check_finding(kind, previous=first))
    missing = legacy_not_reported(session, first.incident_id, detected_at=NOW, recorded_at=NOW)
    positive = check_finding(kind, previous=missing, checked=NOW, fingerprint="f" * 64)
    last = append(session, positive)
    entries = timeline(session, last, scope="fixture")
    assert [entry.event_type for entry in entries] == [
        "observed",
        "not_reported",
        "observed",
        "observed",
    ]
    assert entries[1].record.snapshot == entries[2].record.snapshot
    field = "corporate" if kind == "corporate_action" else "comparison"
    reference = "receipt" if kind == "corporate_action" else "report"
    assert second.snapshot[field][reference] == last.snapshot[field][reference]


@pytest.mark.parametrize("kind", KINDS)
def test_resealed_routine_ready_observation_is_still_rejected_on_read(kind):
    session = TimelineSession()
    first = append(session, legacy(kind))
    second = append(session, check_finding(kind, previous=first))
    forged = deepcopy(second)
    forged.ordinal = forged.sequence = 3
    forged.previous_event_id = second.id
    field = "corporate" if kind == "corporate_action" else "comparison"
    forged.snapshot[field]["basis_event_id"] = second.id
    forged.id = contract.event_id(forged)
    session.events.append(forged)
    with pytest.raises(store.IncidentError):
        rows(session, scope="fixture")


@pytest.mark.parametrize("kind", KINDS)
@pytest.mark.parametrize("field", ["object_id", "currency", "reference_at", "minimum"])
def test_existing_visible_subject_reference_and_heads_cannot_drift(kind, field):
    session = TimelineSession()
    first = append(session, legacy(kind))
    value = check_finding(kind, previous=first).model_dump()
    key = "corporate" if kind == "corporate_action" else "comparison"
    evidence = value["snapshot"][key]
    if field == "object_id":
        evidence[field] = "20000000-0000-4000-8000-000000000001"
    elif field == "currency":
        evidence[field] = "USD"
    elif field == "reference_at":
        evidence[field] -= timedelta(seconds=1)
    elif kind == "corporate_action":
        evidence["checked_revision"] = 11
    else:
        evidence["checked_strategy_revision"] = evidence["report"]["strategy_revision"] = 11
    with pytest.raises(store.IncidentError):
        append(session, value)
    assert len(session.events) == 1


@pytest.mark.parametrize(
    "field",
    [
        "checked_strategy_revision",
        "checked_benchmark_revision",
        "checked_strategy_valuation_sequence",
        "checked_benchmark_valuation_sequence",
    ],
)
def test_comparison_report_heads_and_watermarks_must_equal_checked_values(field):
    value = check_finding("account_comparison").model_dump()
    value["snapshot"]["comparison"][field] += 1
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(value, detected_at=NOW)


@pytest.mark.parametrize("field", ["source_checked_at", "checked_revision", "receipt"])
def test_rejected_corporate_candidate_cannot_publish_untrusted_source_fields(field):
    data = check_finding("corporate_action", verified=False).model_dump()
    good = check_finding("corporate_action").model_dump()["snapshot"]["corporate"]
    data["snapshot"]["corporate"][field] = good[field]
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(data, detected_at=NOW)
