"""Versioned platform-only valuation evidence, without PostgreSQL or providers."""

from copy import deepcopy
from datetime import timedelta, timezone
from types import SimpleNamespace

import pytest
from test_account_job_alert_contract import account_job_record
from test_incident_store import NOW, finding

from laicai.platform import incident_contract as contract
from laicai.platform.incident_schemas import Finding, ValuationSnapshot, parse_snapshot


def legacy(*, role="strategy", state="active"):
    return finding(
        scope="fixture",
        task=account_job_record(kind="account_valuation", state=state, role=role),
    )


def valuation_finding(
    *,
    basis="a" * 64,
    verified=True,
    reference=None,
    reference_kind="source_check",
    checked=None,
    detected=NOW,
    fingerprint="b" * 64,
    role="strategy",
    revision=12,
):
    original = legacy(role=role)
    checked = NOW - timedelta(minutes=1) if checked is None else checked
    reference = original.source_occurred_at if reference is None else reference
    evidence = {
        "basis_event_id": basis,
        "object_id": original.snapshot.task.object_id,
        "account_role": role,
        "currency": "CNY",
        "reference_kind": reference_kind if verified else "platform_observation",
        "reference_at": reference if verified else detected,
        "record_fingerprint": fingerprint,
        "verification": "verified" if verified else "unverified",
        "reason_code": "VALUATION_REPORT_VERIFIED" if verified else "VALUATION_RECOVERY_UNVERIFIED",
        "source_checked_at": checked if verified else None,
        "next_check_at": checked + timedelta(minutes=15) if verified else None,
        "checked_revision": revision if verified else None,
        "report": {
            "report_id": "c" * 64,
            "account_revision": 10,
            "last_fact_id": "d" * 64,
            "state_hash": "e" * 64,
            "binding_hash": "f" * 64,
            "input_hash": "1" * 64,
            "manifest_hash": "2" * 64,
            "payload_hash": "3" * 64,
            "as_of": checked - timedelta(minutes=5),
            "known_at": checked - timedelta(minutes=4),
            "recorded_at": checked - timedelta(minutes=3),
            "verification": "hash_and_anchor",
        }
        if verified
        else None,
    }
    return Finding(
        binding=original.binding,
        state="recovered" if verified else "unverified",
        source_occurred_at=checked if verified else None,
        snapshot={"contract": "platform-valuation-check/v1", "valuation": evidence},
    )


@pytest.mark.parametrize("verified", [False, True])
@pytest.mark.parametrize("role", ["strategy", "benchmark"])
def test_new_snapshot_is_closed_separate_shape_and_valid_controlled_evidence(verified, role):
    value = valuation_finding(verified=verified, role=role)
    assert contract.validate_finding(value, detected_at=NOW) == value
    assert isinstance(parse_snapshot(value.snapshot.model_dump(mode="json")), ValuationSnapshot)
    assert set(value.snapshot.model_dump(mode="json")) == {"contract", "valuation"}
    assert value.snapshot.task is value.snapshot.scan is value.snapshot.monitor is None
    assert len(contract.semantic_signature(value)) == 64


@pytest.mark.parametrize(
    "change",
    [
        "real",
        "shared",
        "scan",
        "monitor",
        "wrong_kind",
        "no_test_identity",
        "no_identity",
        "open",
        "waiting",
        "closed",
        "wrong_source",
    ],
)
def test_new_evidence_cannot_escape_fixture_valuation_stream_or_invent_state(change):
    data = valuation_finding().model_dump()
    if change in {"real", "shared"}:
        data["binding"]["source_scope"] = change
        data["binding"]["instrument_id"] = (
            data["binding"]["instrument_id"] if change == "real" else None
        )
    elif change in {"scan", "monitor"}:
        data["binding"].update(source_type=change, source_key="market_research")
    elif change == "wrong_kind":
        data["binding"]["source_key"] = "corporate_action"
    elif change == "no_test_identity":
        data["binding"]["instrument_id"] = "SH:510300"
    elif change == "no_identity":
        data["binding"]["instrument_id"] = None
    elif change == "wrong_source":
        data["source_occurred_at"] -= timedelta(seconds=1)
    else:
        data["state"] = change
    with pytest.raises(contract.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        contract.validate_finding(data, detected_at=NOW)


@pytest.mark.parametrize("verified", [False, True])
@pytest.mark.parametrize("change", ["source", "reference", "report", "state"])
def test_verified_and_rejected_evidence_cannot_mix_clocks_or_accepted_state(verified, change):
    data = valuation_finding(verified=verified).model_dump()
    evidence = data["snapshot"]["valuation"]
    if change == "state":
        data["state"] = "unverified" if verified else "recovered"
    elif change == "source":
        data["source_occurred_at"] = None if verified else NOW
    elif change == "reference":
        evidence["reference_at"] = (
            NOW + timedelta(microseconds=1) if verified else NOW - timedelta(microseconds=1)
        )
    elif verified:
        evidence["report"]["recorded_at"] = NOW + timedelta(microseconds=1)
    else:
        evidence["report"] = valuation_finding().snapshot.valuation.report.model_dump()
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(data, detected_at=NOW)


@pytest.mark.parametrize(
    "clock", [NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_new_nested_clocks_keep_existing_strict_utc_input_boundary(clock):
    data = valuation_finding().model_dump()
    data["snapshot"]["valuation"]["report"]["known_at"] = clock
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(data, detected_at=NOW)


def test_future_observed_check_rejected_but_future_next_plan_allowed():
    assert contract.validate_finding(valuation_finding(), detected_at=NOW)
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(
            valuation_finding(checked=NOW + timedelta(microseconds=1)), detected_at=NOW
        )


@pytest.mark.parametrize("verified", [False, True])
def test_basis_is_hash_bound_event_context_but_not_repeat_semantics(verified):
    first = valuation_finding(verified=verified)
    second = valuation_finding(verified=verified, basis="f" * 64)
    assert contract.semantic_signature(first) == contract.semantic_signature(second)


def test_rejected_same_record_keeps_first_platform_reference_without_routine_spam():
    first = valuation_finding(verified=False)
    second = valuation_finding(verified=False, detected=NOW + timedelta(minutes=1))
    assert contract.semantic_signature(first) == contract.semantic_signature(second)
    third = valuation_finding(verified=False, fingerprint="4" * 64)
    assert contract.semantic_signature(first) != contract.semantic_signature(third)


@pytest.mark.parametrize(
    "field",
    [
        "record_fingerprint",
        "checked_revision",
        "object_id",
        "currency",
        "account_role",
        "reference_kind",
        "reference_at",
    ],
)
def test_new_semantics_bind_subject_checked_head_and_actual_reference(field):
    first = valuation_finding()
    data = first.model_dump()
    data["snapshot"]["valuation"][field] = {
        "record_fingerprint": "4" * 64,
        "checked_revision": 13,
        "object_id": "20000000-0000-4000-8000-000000000001",
        "currency": "USD",
        "account_role": "benchmark",
        "reference_kind": "platform_observation",
        "reference_at": first.snapshot.valuation.reference_at + timedelta(seconds=1),
    }[field]
    assert contract.semantic_signature(first) != contract.semantic_signature(data)


def test_old_snapshot_and_new_union_are_never_silently_defaulted_into_each_other():
    old = legacy().snapshot.model_dump(mode="json")
    assert parse_snapshot(old).model_dump(mode="json") == old
    data = valuation_finding().model_dump()
    data["snapshot"].update(task=None, scan=None, monitor=None)
    with pytest.raises(contract.IncidentError):
        contract.validate_finding(data, detected_at=NOW)


def test_event_envelope_hashes_new_snapshot_without_adding_legacy_null_fields():
    value = valuation_finding()
    event = SimpleNamespace(
        incident_id=contract.binding_id(value.binding),
        ordinal=2,
        previous_event_id="a" * 64,
        event_type="observed",
        state=value.state,
        snapshot=value.snapshot.model_dump(mode="json"),
        source_occurred_at=value.source_occurred_at,
        detected_at=NOW,
        recorded_at=NOW,
        signature=contract.semantic_signature(value),
        request_id=None,
        request_scope=None,
        acknowledged_event_id=None,
    )
    payload = contract.event_content(event)
    assert payload["contract"] == "platform-incident-event/v1"
    assert payload["event"]["snapshot"] == event.snapshot
    assert contract.event_id(event) == contract.digest(payload)
    copied = deepcopy(event)
    copied.snapshot["valuation"]["basis_event_id"] = "5" * 64
    assert contract.event_id(event) != contract.event_id(copied)


@pytest.mark.parametrize("serialized", [False, True])
@pytest.mark.parametrize("variant", ["legacy", "verified", "unverified"])
def test_shared_context_preserves_visible_subject_and_original_reference(serialized, variant):
    value = legacy() if variant == "legacy" else valuation_finding(verified=variant == "verified")
    previous = SimpleNamespace(
        snapshot=value.snapshot.model_dump(mode="json") if serialized else value.snapshot
    )
    context = contract.valuation_context(previous)
    assert set(context) == {
        "object_id",
        "account_role",
        "currency",
        "reference_kind",
        "reference_at",
        "record_fingerprint",
        "minimum_revision",
    }
    assert context["object_id"] == legacy().snapshot.task.object_id
    assert context["account_role"] == "strategy" and context["currency"] == "CNY"
    if variant == "legacy":
        assert context["reference_at"] == value.source_occurred_at
        assert context["reference_kind"] == "source_check"
        assert context["record_fingerprint"] is None and context["minimum_revision"] == 12
    else:
        evidence = value.snapshot.valuation
        assert context["reference_at"] == (
            evidence.source_checked_at if variant == "verified" else evidence.reference_at
        )
        assert context["reference_kind"] == (
            "source_check" if variant == "verified" else "platform_observation"
        )
        assert context["record_fingerprint"] == evidence.record_fingerprint
        assert context["minimum_revision"] == (12 if variant == "verified" else None)


@pytest.mark.parametrize(
    "snapshot",
    [
        {"task": None, "scan": None, "monitor": {"reason_code": "INCIDENT_SOURCE_UNAVAILABLE"}},
        {"contract": "private:SECRET", "valuation": {}},
        {},
    ],
)
def test_context_does_not_accept_other_or_private_sources(snapshot):
    with pytest.raises(contract.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        contract.valuation_context(SimpleNamespace(snapshot=snapshot))
