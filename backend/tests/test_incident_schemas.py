"""Public incident shapes only; source semantics/hash chains live in the contract."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError
from test_alert_routes import alert

from laicai.platform import incident_schemas as schemas

NOW = datetime(2026, 10, 16, 8, 0, 0, 123457, tzinfo=UTC)
HASH = "a" * 64
REQUEST = "10000000-0000-4000-8000-000000000001"
PRIVATE = "PRIVATE_INCIDENT_PASSWORD_NEVER_PUBLIC"
STATES = ("open", "waiting", "recovered", "closed", "unverified")
COUNT_FIELDS = ("total", "unacknowledged", "acknowledged", *STATES, "historical")


def snapshot(source="monitor"):
    item = {"task": None, "scan": None, "monitor": None}
    if source == "task":
        item[source] = alert(scope="fixture")
    elif source == "scan":
        item[source] = {
            "item": {
                "key": "market_research",
                "execution_scope": "shared",
                "state": "late",
                "reason_code": "SCAN_OVERDUE",
                "started_at": NOW - timedelta(minutes=5),
                "last_scan": NOW - timedelta(minutes=4),
                "outcome": "returned",
            },
            "worker_mode": "research_only",
            "configuration_match": "matched",
            "cycle_started_at": NOW - timedelta(minutes=5),
        }
    else:
        item[source] = {"reason_code": "INCIDENT_SOURCE_UNAVAILABLE"}
    return item


def binding(source="monitor", *, scope="shared"):
    return {
        "source_scope": scope,
        "source_type": source,
        "source_key": "incident_monitor" if source == "monitor" else "market_research",
        "source_id": HASH,
        "instrument_id": "TEST:INCIDENT" if source == "task" else None,
    }


def finding(source="monitor"):
    return {
        "binding": binding(source),
        "state": "unverified",
        "source_occurred_at": NOW,
        "snapshot": snapshot(source),
    }


def acknowledgement():
    return {
        "event_id": "b" * 64,
        "request_id": REQUEST,
        "acknowledged_event_id": HASH,
        "acknowledged_at": NOW,
    }


def row():
    return {
        "incident_id": "c" * 64,
        "binding": binding(),
        "first_detected_at": NOW - timedelta(minutes=1),
        "version": 1,
        "event_id": HASH,
        "state": "unverified",
        "snapshot": snapshot(),
        "source_occurred_at": NOW,
        "detected_at": NOW,
        "recorded_at": NOW,
        "acknowledgement": None,
        "history_terminal": False,
    }


def counts(**changes):
    value = dict.fromkeys(COUNT_FIELDS, 0)
    value.update(changes)
    return value


def page():
    return {
        "scope": "real",
        "checked_at": NOW,
        "history_complete": False,
        "watermark": 1,
        "counts": counts(total=1, unacknowledged=1, unverified=1),
        "filtered_count": 1,
        "items": [row()],
        "next_cursor": None,
    }


def command():
    return {"scope": "fixture", "expected_event_id": HASH, "request_id": REQUEST}


def receipt():
    return {
        "scope": "fixture",
        "incident_id": "c" * 64,
        "source_scope": "shared",
        "version": 2,
        "event_id": "b" * 64,
        "acknowledged_event_id": HASH,
        "request_id": REQUEST,
        "acknowledged_at": NOW,
    }


MODELS = (
    (schemas.IncidentBinding, binding),
    (schemas.IncidentSnapshot, snapshot),
    (schemas.Finding, finding),
    (schemas.Acknowledgement, acknowledgement),
    (schemas.IncidentRow, row),
    (schemas.IncidentCounts, counts),
    (schemas.IncidentPage, page),
    (schemas.AcknowledgeCommand, command),
    (schemas.AcknowledgeReceipt, receipt),
)


@pytest.mark.parametrize("source", ["task", "scan", "monitor"])
def test_three_sources_preserve_exact_one_typed_snapshot(source):
    value = schemas.IncidentSnapshot.model_validate(snapshot(source))
    assert sum(getattr(value, key) is not None for key in ("task", "scan", "monitor")) == 1
    assert schemas.IncidentSnapshot.model_validate_json(value.model_dump_json()) == value
    assert PRIVATE not in value.model_dump_json()


@pytest.mark.parametrize(
    "present",
    [(), ("task", "scan"), ("task", "monitor"), ("scan", "monitor"), ("task", "scan", "monitor")],
)
def test_zero_or_multiple_source_evidence_is_rejected(present):
    value = {
        key: snapshot(key)[key] if key in present else None for key in ("task", "scan", "monitor")
    }
    with pytest.raises(ValidationError):
        schemas.IncidentSnapshot.model_validate(value)


@pytest.mark.parametrize("model,factory", MODELS)
def test_exact_public_models_reject_extras_and_are_frozen(model, factory):
    data = factory()
    value = model.model_validate(data)
    assert set(value.model_dump()) == set(data)
    assert model.model_validate_json(value.model_dump_json()) == value
    data["private_payload"] = PRIVATE
    with pytest.raises(ValidationError) as caught:
        model.model_validate(data)
    assert PRIVATE not in str(caught.value)
    with pytest.raises(ValidationError):
        setattr(value, next(iter(model.model_fields)), PRIVATE)


@pytest.mark.parametrize("field", COUNT_FIELDS)
@pytest.mark.parametrize("bad", [-1, True, 1.0, "1", None, schemas.MAX_SAFE + 1])
def test_every_count_is_strict_nonnegative_safe_integer(field, bad):
    data = counts()
    data[field] = bad
    with pytest.raises(ValidationError):
        schemas.IncidentCounts.model_validate(data)


@pytest.mark.parametrize("state", STATES)
@pytest.mark.parametrize("reviewed", [False, True])
def test_acknowledgement_counts_do_not_relabel_source_state(state, reviewed):
    data = counts(
        total=1, historical=1, **{state: 1, "acknowledged" if reviewed else "unacknowledged": 1}
    )
    result = schemas.IncidentCounts.model_validate(data)
    assert getattr(result, state) == 1
    assert result.acknowledged == int(reviewed)
    assert result.recovered == int(state == "recovered")


@pytest.mark.parametrize(
    "changes",
    [
        {"total": 1},
        {"acknowledged": 1},
        {"open": 1},
        {"historical": 1},
        {"total": 1, "unacknowledged": 1, "open": 1, "waiting": 1},
    ],
)
def test_inconsistent_review_source_or_history_counts_fail(changes):
    with pytest.raises(ValidationError):
        schemas.IncidentCounts.model_validate(counts(**changes))


@pytest.mark.parametrize(
    "model,factory", [(schemas.IncidentRow, row), (schemas.AcknowledgeReceipt, receipt)]
)
@pytest.mark.parametrize("bad", [0, -1, True, 1.0, "1", None, schemas.MAX_SAFE + 1])
def test_versions_are_positive_strict_safe_integers(model, factory, bad):
    data = factory()
    data["version"] = bad
    with pytest.raises(ValidationError):
        model.model_validate(data)


@pytest.mark.parametrize(
    "model,factory,field",
    [
        (schemas.IncidentBinding, binding, "source_id"),
        (schemas.AcknowledgeCommand, command, "expected_event_id"),
        (schemas.IncidentRow, row, "incident_id"),
        (schemas.IncidentRow, row, "event_id"),
        (schemas.AcknowledgeReceipt, receipt, "acknowledged_event_id"),
    ],
)
@pytest.mark.parametrize(
    "bad", ["", "A" * 64, "a" * 63, "a" * 65, "a" * 64 + "\n", PRIVATE, 1, None]
)
def test_reference_hashes_are_exact_lowercase_sha256(model, factory, field, bad):
    data = factory()
    data[field] = bad
    with pytest.raises(ValidationError):
        model.model_validate(data)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "10000000-0000-4000-8000-00000000000A",
        "10000000000040008000000000000001",
        REQUEST + "\n",
        PRIVATE,
        None,
    ],
)
def test_ack_request_id_is_bounded_canonical_uuid(bad):
    data = command()
    data["request_id"] = bad
    with pytest.raises(ValidationError):
        schemas.AcknowledgeCommand.model_validate(data)


@pytest.mark.parametrize(
    "model,factory,field",
    [
        (schemas.Finding, finding, "source_occurred_at"),
        (schemas.IncidentRow, row, "first_detected_at"),
        (schemas.IncidentRow, row, "detected_at"),
        (schemas.IncidentRow, row, "recorded_at"),
        (schemas.Acknowledgement, acknowledgement, "acknowledged_at"),
        (schemas.AcknowledgeReceipt, receipt, "acknowledged_at"),
        (schemas.IncidentPage, page, "checked_at"),
    ],
)
@pytest.mark.parametrize(
    "bad", [NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_public_clocks_require_aware_utc_without_offset_normalization(model, factory, field, bad):
    data = factory()
    data[field] = bad
    with pytest.raises(ValidationError):
        model.model_validate(data)


@pytest.mark.parametrize(
    "change",
    [
        {"first_detected_at": NOW + timedelta(microseconds=1)},
        {"recorded_at": NOW - timedelta(microseconds=1)},
        {"source_occurred_at": NOW + timedelta(microseconds=1)},
    ],
)
def test_row_chronology_rejects_reordered_observation_or_future_source(change):
    data = row()
    data.update(change)
    with pytest.raises(ValidationError):
        schemas.IncidentRow.model_validate(data)


def test_equal_clocks_are_legal_and_exact_microseconds_survive_json():
    data = row()
    data["first_detected_at"] = NOW
    result = schemas.IncidentRow.model_validate(data)
    assert schemas.IncidentRow.model_validate_json(result.model_dump_json()) == result
    assert "2026-10-16T08:00:00.123457Z" in result.model_dump_json()


@pytest.mark.parametrize("bad", [0, 1, "false", "true", None])
def test_history_flags_do_not_coerce_client_values(bad):
    data = row()
    data["history_terminal"] = bad
    with pytest.raises(ValidationError):
        schemas.IncidentRow.model_validate(data)
    data = page()
    data["history_complete"] = bad
    with pytest.raises(ValidationError):
        schemas.IncidentPage.model_validate(data)


@pytest.mark.parametrize("source", ["task", "scan"])
@pytest.mark.parametrize(
    "bad", [NOW.replace(tzinfo=None), NOW.astimezone(timezone(timedelta(hours=8)))]
)
def test_nested_source_evidence_cannot_hide_naive_or_non_utc_clocks(source, bad):
    data = snapshot(source)
    if source == "task":
        data["task"]["occurred_at"] = bad
    else:
        data["scan"]["item"]["last_scan"] = bad
    with pytest.raises(ValidationError):
        schemas.IncidentSnapshot.model_validate(data)


@pytest.mark.parametrize(
    "change",
    [
        {"worker_mode": None},
        {"cycle_started_at": None},
        {"configuration_match": "unrecorded"},
        {"cycle_started_at": NOW.replace(tzinfo=None)},
        {"cycle_started_at": NOW.astimezone(timezone(timedelta(hours=8)))},
    ],
)
def test_scan_policy_requires_its_actual_strict_utc_cycle(change):
    data = deepcopy(snapshot("scan")["scan"])
    data.update(change)
    with pytest.raises(ValidationError):
        schemas.ScanEvidence.model_validate(data)


@pytest.mark.parametrize("fingerprint", [None, "a" * 64])
def test_scan_generation_proof_is_nullable_bounded_hash_in_canonical_shape(fingerprint):
    data = snapshot("scan")["scan"]
    data["record_fingerprint"] = fingerprint
    value = schemas.ScanEvidence.model_validate(data)
    assert value.record_fingerprint == fingerprint
    assert "record_fingerprint" in value.model_dump(mode="json")
    assert schemas.ScanEvidence.model_validate_json(value.model_dump_json()) == value
    assert schemas.ScanEvidence.model_validate(snapshot("scan")["scan"]).record_fingerprint is None


@pytest.mark.parametrize(
    "bad", ["", "A" * 64, "a" * 63, "a" * 65, "a" * 64 + "\n", PRIVATE, False, 1]
)
def test_scan_generation_proof_rejects_private_or_non_hash_values(bad):
    data = snapshot("scan")["scan"]
    data["record_fingerprint"] = bad
    with pytest.raises(ValidationError):
        schemas.ScanEvidence.model_validate(data)


@pytest.mark.parametrize(
    "change",
    [
        {"source_scope": "system"},
        {"source_type": "raw_log"},
        {"source_key": ""},
        {"source_key": "x" * 65},
        {"source_key": "private-url:password"},
        {"source_key": "market.research"},
        {"instrument_id": "private-password"},
    ],
)
def test_source_binding_is_bounded_and_does_not_accept_private_keys(change):
    data = binding()
    data.update(change)
    with pytest.raises(ValidationError):
        schemas.IncidentBinding.model_validate(data)


@pytest.mark.parametrize("bad", ["recovered", "acknowledged", "PRIVATE", None])
def test_ack_command_cannot_choose_recovery_close_or_other_state(bad):
    data = command()
    data["state"] = bad
    with pytest.raises(ValidationError):
        schemas.AcknowledgeCommand.model_validate(data)


@pytest.mark.parametrize("bad", ["PRIVATE", "INCIDENT_SOURCE_RAW_ERROR", ""])
def test_monitor_only_exposes_one_static_reason(bad):
    with pytest.raises(ValidationError):
        schemas.MonitorEvidence.model_validate({"reason_code": bad})


@pytest.mark.parametrize(
    "change",
    [
        {"history_complete": True},
        {"items": [row()] * 21},
        {"next_cursor": ""},
        {"next_cursor": "x" * 2049},
        {"watermark": True},
        {"watermark": -1},
        {"filtered_count": 1.0},
        {"scope": "shared"},
    ],
)
def test_page_cannot_claim_complete_history_or_unbounded_or_invalid_context(change):
    data = page()
    data.update(change)
    with pytest.raises(ValidationError):
        schemas.IncidentPage.model_validate(data)


def test_ack_receipt_is_only_a_review_receipt_without_business_success_fields():
    result = schemas.AcknowledgeReceipt.model_validate(receipt())
    assert result.acknowledged_event_id != result.event_id
    assert not {"state", "recovered", "order_id", "revision", "cash", "worker_online"} & set(
        result.model_dump()
    )
