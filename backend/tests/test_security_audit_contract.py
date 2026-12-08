"""Synthetic security-ledger contracts; no database, process or source IO."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from laicai.platform import security_audit_contract as contract

NOW = datetime(2026, 10, 24, 2, 3, 4, 123456, tzinfo=UTC)


def event_payload(**changes):
    return {
        "contract": "platform-security-audit-event/v1",
        "occurrence_id": "1" * 32,
        "actor": "unidentified_request",
        "action": "write_rejected",
        "object_kind": "local_write_boundary",
        "object_id": None,
        "before_version": None,
        "after_version": None,
        "reason": "WRITE_HOST_REJECTED",
        "occurred_at": NOW,
        **changes,
    }


def test_event_contains_only_the_exact_closed_fields():
    event = contract.Event.model_validate(event_payload())
    assert event.model_dump() == event_payload()
    assert event.model_dump(mode="json")["occurred_at"] == NOW.isoformat()


def test_event_rejects_unknown_content_and_non_string_literal():
    with pytest.raises(ValidationError):
        contract.Event.model_validate(event_payload(body="PRIVATE"))
    with pytest.raises(ValidationError):
        contract.Event.model_validate(event_payload(actor=True))


def test_null_object_and_versions_are_required_not_defaulted():
    for field in ("object_id", "before_version", "after_version"):
        payload = event_payload()
        del payload[field]
        with pytest.raises(ValidationError):
            contract.Event.model_validate(payload)


def test_utc_spellings_admit_the_same_application_clock():
    first = contract.Event.model_validate(event_payload(occurred_at=NOW.isoformat()))
    second = contract.Event.model_validate(
        event_payload(occurred_at=NOW.isoformat().replace("+00:00", "Z"))
    )
    assert first == second
    assert first.occurred_at == NOW and first.occurred_at.tzinfo is UTC


def test_record_identity_is_independently_recomputed():
    event = contract.Event.model_validate(event_payload())
    expected = {
        "contract": "platform-security-audit-record/v1",
        "ordinal": 1,
        "previous_id": None,
        "event": {**event_payload(), "occurred_at": NOW.isoformat()},
        "recorded_at": NOW.isoformat(),
    }
    independent = hashlib.sha256(
        json.dumps(expected, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    assert independent == "c2cc32aee63a051ac82b3eae3bba12d529561418f7d91ae6c0d7802aa2443389"
    assert contract.record_id(1, None, event, NOW) == independent
    record = contract.Record.model_validate({**expected, "id": independent})
    assert record.id == independent and record.event == event


def test_canonical_json_and_digest_have_fixed_bytes():
    value = {"z": None, "a": "中文"}
    assert contract.canonical(value) == '{"a":"中文","z":null}'
    assert contract.digest(value) == hashlib.sha256('{"a":"中文","z":null}'.encode()).hexdigest()


def test_naive_clock_does_not_become_utc():
    with pytest.raises(ValidationError):
        contract.Event.model_validate(event_payload(occurred_at=NOW.replace(tzinfo=None)))
    with pytest.raises(ValidationError):
        contract.Event.model_validate(
            event_payload(occurred_at=NOW.astimezone(timezone(timedelta(hours=8))))
        )


def record_payload(*, ordinal=1, previous_id=None, event=None, recorded_at=NOW):
    event = event_payload() if event is None else event
    value = {
        "contract": "platform-security-audit-record/v1",
        "ordinal": ordinal,
        "previous_id": previous_id,
        "event": {**event, "occurred_at": event["occurred_at"].isoformat()},
        "recorded_at": recorded_at.isoformat(),
    }
    identity = hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return {**value, "id": identity}


@pytest.mark.parametrize("field", tuple(event_payload()))
def test_all_event_fields_are_explicitly_required(field):
    value = event_payload()
    del value[field]
    with pytest.raises(ValidationError):
        contract.Event.model_validate(value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "platform-security-audit-event/v2"),
        ("contract", True),
        ("occurrence_id", "A" * 32),
        ("occurrence_id", "a" * 31),
        ("occurrence_id", "a" * 33),
        ("occurrence_id", "a" * 31 + "\n"),
        ("occurrence_id", 1),
        ("actor", "authenticated_user"),
        ("actor", False),
        ("action", "attack_detected"),
        ("object_kind", "account"),
        ("object_id", "a" * 64),
        ("before_version", 0),
        ("before_version", False),
        ("after_version", 1),
        ("after_version", "none"),
        ("reason", "REQUEST_VALIDATION_FAILED"),
        ("reason", "ORIGIN_NOT_ALLOWED"),
        ("reason", True),
    ],
)
def test_event_rejects_coercions_and_other_meanings(field, value):
    with pytest.raises(ValidationError):
        contract.Event.model_validate(event_payload(**{field: value}))


@pytest.mark.parametrize(
    "reason", ["WRITE_HOST_REJECTED", "CROSS_SITE_WRITE_REJECTED", "WRITE_ORIGIN_REJECTED"]
)
def test_only_three_explicit_guard_reasons_are_admitted(reason):
    assert contract.Event.model_validate(event_payload(reason=reason)).reason == reason


@pytest.mark.parametrize("field", ["body", "ip", "headers", "url", "exception", "request_id"])
def test_event_never_accepts_private_request_or_exception_fields(field):
    with pytest.raises(ValidationError) as raised:
        contract.Event.model_validate(event_payload(**{field: "PRIVATE source input"}))
    assert "PRIVATE source input" not in str(raised.value)


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        1792800000,
        1.25,
        date(2026, 10, 24),
        NOW.replace(tzinfo=None),
        NOW.astimezone(timezone(timedelta(hours=8))),
        "2026-10-24",
        "2026-10-24 02:03:04Z",
        "2026-10-24T02:03:04",
        "2026-10-24T02:03:04-00:00",
        "2026-10-24T02:03:04+08:00",
        "2026-10-24T02:03:04.1234567Z",
        "2026-02-29T02:03:04Z",
        "2026-10-24T24:00:00Z",
        "2026-10-24T02:03:60Z",
        " 2026-10-24T02:03:04Z",
        "2026-10-24T02:03:04Z\n",
    ],
)
def test_clock_never_guesses_or_loses_precision(value):
    with pytest.raises(contract.SecurityAuditRejected, match="^SECURITY_AUDIT_INVALID$"):
        contract.utc_clock(value)
    with pytest.raises(ValidationError):
        contract.Event.model_validate(event_payload(occurred_at=value))


@pytest.mark.parametrize("fraction", ["", ".1", ".123", ".123456"])
@pytest.mark.parametrize("suffix", ["Z", "+00:00"])
def test_explicit_utc_text_has_one_canonical_application_spelling(fraction, suffix):
    original = "2026-10-24T02:03:04" + fraction + suffix
    admitted = contract.utc_clock(original)
    assert admitted == datetime.fromisoformat(original) and admitted.tzinfo is UTC
    expected = admitted.isoformat()
    assert expected.endswith("+00:00")
    assert contract.utc_text(original) == expected
    event = contract.Event.model_validate_json(json.dumps(event_payload(occurred_at=original)))
    assert event.model_dump(mode="json")["occurred_at"] == expected


@pytest.mark.parametrize("field", tuple(record_payload()))
def test_all_record_fields_are_explicitly_required(field):
    value = record_payload()
    del value[field]
    with pytest.raises(ValidationError):
        contract.Record.model_validate(value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "platform-security-audit-record/v2"),
        ("id", "f" * 64),
        ("id", "A" * 64),
        ("id", "a" * 63),
        ("ordinal", True),
        ("ordinal", 1.0),
        ("ordinal", "1"),
        ("ordinal", 0),
        ("ordinal", contract.MAX_SAFE + 1),
        ("previous_id", "a" * 64),
        ("previous_id", True),
        ("recorded_at", NOW - timedelta(microseconds=1)),
        ("recorded_at", NOW.replace(tzinfo=None)),
        ("body", "PRIVATE"),
    ],
)
def test_record_rejects_forged_identity_sequence_clock_and_extras(field, value):
    with pytest.raises(ValidationError):
        contract.Record.model_validate({**record_payload(), field: value})


@pytest.mark.parametrize("ordinal", [2, contract.MAX_SAFE])
def test_later_records_require_a_predecessor_but_do_not_invent_its_existence(ordinal):
    value = record_payload(ordinal=ordinal, previous_id="a" * 64)
    record = contract.Record.model_validate(value)
    assert record.ordinal == ordinal and record.previous_id == "a" * 64
    with pytest.raises(ValidationError):
        contract.Record.model_validate({**value, "previous_id": None})


def test_record_json_normalizes_both_nested_and_registration_utc_spelling():
    value = record_payload()
    record = contract.Record.model_validate(value)
    encoded = json.dumps(value).replace("+00:00", "Z")
    admitted = contract.Record.model_validate_json(encoded)
    assert admitted == record
    assert admitted.model_dump(mode="json") == value
    assert contract.canonical(admitted) == contract.canonical(value)


@pytest.mark.parametrize("field", ["occurred_at", "reason", "object_id", "body"])
def test_nested_forged_event_instances_are_readmitted(field):
    event = contract.Event.model_validate(event_payload())
    bad = event.model_copy(update={field: "PRIVATE unadmitted"})
    with pytest.raises(ValidationError):
        contract.Event.model_validate(bad)
    with pytest.raises(ValidationError):
        contract.Record.model_validate({**record_payload(), "event": bad})
    with pytest.raises(ValueError):
        contract.canonical(bad)


def test_forged_record_instances_and_constructed_nested_models_are_readmitted():
    record = contract.Record.model_validate(record_payload())
    for bad in (
        record.model_copy(update={"id": "f" * 64}),
        record.model_copy(update={"body": "PRIVATE"}),
        record.model_copy(update={"ordinal": True}),
    ):
        with pytest.raises(ValidationError):
            contract.Record.model_validate(bad)
        with pytest.raises(ValueError):
            contract.canonical(bad)
    forged = contract.Event.model_construct(**event_payload(actor="attacker"))
    with pytest.raises(ValidationError):
        contract.Event.model_validate(forged)


def test_models_are_frozen_and_always_revalidated():
    for model in (contract.Event, contract.Record):
        assert model.model_config["strict"] is True
        assert model.model_config["frozen"] is True
        assert model.model_config["extra"] == "forbid"
        assert model.model_config["revalidate_instances"] == "always"
    event = contract.Event.model_validate(event_payload())
    with pytest.raises(ValidationError):
        event.reason = "WRITE_ORIGIN_REJECTED"
    record = contract.Record.model_validate(record_payload())
    with pytest.raises(ValidationError):
        record.ordinal = 2


@pytest.mark.parametrize(
    "ordinal,previous",
    [
        (True, None),
        (1.0, None),
        (0, None),
        (contract.MAX_SAFE + 1, "a" * 64),
        (1, "a" * 64),
        (2, None),
        (2, "A" * 64),
        (2, "a" * 63),
    ],
)
def test_record_id_helper_also_refuses_invalid_chain_headers(ordinal, previous):
    with pytest.raises(ValueError):
        contract.record_id(ordinal, previous, event_payload(), NOW)


def test_record_id_binds_every_component_and_accepts_equal_registration_time():
    event = contract.Event.model_validate(event_payload())
    identity = contract.record_id(1, None, event, NOW)
    assert identity == record_payload()["id"]
    identities = {
        identity,
        contract.record_id(2, "a" * 64, event, NOW),
        contract.record_id(2, "b" * 64, event, NOW),
        contract.record_id(1, None, event_payload(reason="WRITE_ORIGIN_REJECTED"), NOW),
        contract.record_id(1, None, event, NOW + timedelta(microseconds=1)),
    }
    assert len(identities) == 5
    with pytest.raises(ValueError):
        contract.record_id(1, None, event, NOW - timedelta(microseconds=1))


@pytest.mark.parametrize(
    "value",
    [
        float("nan"),
        float("inf"),
        1.5,
        b"PRIVATE",
        {1: "value"},
        date(2026, 1, 1),
        contract.MAX_SAFE + 1,
        {"nested": [float("nan")]},
        "\ud800",
    ],
)
def test_canonical_rejects_non_contract_json_values_without_echo(value):
    with pytest.raises(contract.SecurityAuditRejected) as raised:
        contract.canonical(value)
    assert str(raised.value) == "SECURITY_AUDIT_INVALID"


def test_canonical_does_not_guess_clock_like_strings_or_repr_unknown_objects():
    assert contract.canonical({"text": "2026-10-24T02:03:04Z"}) == (
        '{"text":"2026-10-24T02:03:04Z"}'
    )
    assert contract.canonical({"clock": NOW}) == '{"clock":"' + NOW.isoformat() + '"}'

    class Private:
        def __repr__(self):
            raise AssertionError("Do not inspect private representations")

    with pytest.raises(contract.SecurityAuditRejected):
        contract.canonical(Private())
    cycle = []
    cycle.append(cycle)
    with pytest.raises(contract.SecurityAuditRejected):
        contract.canonical(cycle)
