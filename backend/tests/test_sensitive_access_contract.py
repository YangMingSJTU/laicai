"""Closed decision/clock/digest boundaries; no credentials, database or listener."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import ValidationError

from laicai.platform import sensitive_access_contract as contract

NOW = datetime(2026, 10, 27, 2, 3, 4, 123456, tzinfo=UTC)
INSTANCE = "00000000-0000-0000-0000-000000000001"


def event_payload(**changes):
    value = {
        "contract": "sensitive-access-event/v1",
        "occurrence_id": "1" * 32,
        "source_kind": "server_access_decision",
        "actor": {"kind": "authenticated_single_user", "channel": "http"},
        "action": "access.login",
        "object": {"kind": "api_instance", "id": INSTANCE},
        "before_version": None,
        "after_version": None,
        "outcome": "session_created",
        "reason": "ACCESS_SESSION_CREATED",
        "occurred_at": NOW,
        "context": {
            "schema_revision": "0050_sensitive_access",
            "source_fingerprint": "a" * 64,
            "access_policy_fingerprint": "b" * 64,
        },
    }
    return {**value, **changes}


def event(**changes):
    return contract.Event.model_validate(event_payload(**changes))


def record(*, ordinal=1, value=None, recorded_at=NOW):
    value = event() if value is None else value
    return contract.Record(
        contract="sensitive-access-record/v1",
        id=contract.record_id(ordinal, value, recorded_at),
        ordinal=ordinal,
        event=value,
        recorded_at=recorded_at,
    )


def test_closed_fields_explicit_null_versions_and_independent_SQL_clock():
    assert len(contract.Event.model_fields) == 12 and len(contract.Record.model_fields) == 5
    value = record(ordinal=17, recorded_at=NOW - timedelta(seconds=3))
    assert value.event.occurred_at > value.recorded_at  # app and PG are separate clocks
    assert value.model_dump(mode="json")["recorded_at"].endswith(".123456+00:00")
    assert value.event.before_version is value.event.after_version is None


@pytest.mark.parametrize("action", ["access.login", "access.logout"])
@pytest.mark.parametrize("reason", sorted(contract.COMMON_REJECTED))
def test_common_actual_rejections_are_distinct_from_success(action, reason):
    value = event(
        action=action,
        outcome="rejected",
        reason=reason,
        actor={"kind": "unauthenticated_request", "channel": "http"},
    )
    assert value.reason == reason


@pytest.mark.parametrize(
    "action,outcome,reason",
    [
        ("access.logout", "logout_processed", "ACCESS_LOGOUT_PROCESSED"),
        ("access.login", "unavailable", "ACCESS_LOGIN_UNAVAILABLE"),
        ("access.login", "unavailable", "ACCESS_RUNTIME_UNAVAILABLE"),
        ("access.logout", "unavailable", "ACCESS_RUNTIME_UNAVAILABLE"),
        ("access.login", "rejected", "ACCESS_LOGIN_REJECTED"),
        ("access.login", "rejected", "ACCESS_LOGIN_THROTTLED"),
        ("access.logout", "rejected", "ACCESS_CSRF_REJECTED"),
    ],
)
def test_exact_action_result_reason_matrix(action, outcome, reason):
    actor = (
        "authenticated_single_user" if outcome == "logout_processed" else "unauthenticated_request"
    )
    assert (
        event(
            action=action, outcome=outcome, reason=reason, actor={"kind": actor, "channel": "http"}
        ).reason
        == reason
    )


@pytest.mark.parametrize(
    "change",
    [
        {"action": "access.logout"},
        {"outcome": "rejected"},
        {"reason": "ACCESS_LOGIN_REJECTED"},
        {"actor": {"kind": "local_program", "channel": "local_program"}},
        {"actor": {"kind": "unauthenticated_request", "channel": "http"}},
        {"object": {"kind": "account", "id": INSTANCE}},
        {"before_version": 0},
        {"after_version": {"value": 1}},
        {"source_kind": "original_command"},
        {"occurrence_id": "1" * 64},
        {"occurred_at": True},
        {"occurred_at": NOW.replace(tzinfo=None)},
        {"object": {"kind": "api_instance", "id": INSTANCE.upper().replace("1", "A")}},
    ],
)
def test_forged_decisions_identities_and_versions_are_rejected(change):
    with pytest.raises((ValidationError, contract.SensitiveAccessRejected)):
        event(**change)


@pytest.mark.parametrize(
    "reason", ["ACCESS_LOGIN_REJECTED", "ACCESS_LOGIN_THROTTLED", "ACCESS_LOGIN_UNAVAILABLE"]
)
def test_logout_cannot_claim_login_only_reason(reason):
    with pytest.raises((ValidationError, contract.SensitiveAccessRejected)):
        event(
            action="access.logout",
            outcome="unavailable" if "UNAVAILABLE" in reason else "rejected",
            reason=reason,
            actor={"kind": "unauthenticated_request", "channel": "http"},
        )


@pytest.mark.parametrize("field", ["password", "cookie", "csrf_token", "client_ip", "raw_body"])
def test_unrecognised_private_material_never_becomes_event_fields(field):
    with pytest.raises(ValidationError):
        event(**{field: "closed-controlled-private"})
    data = event_payload()
    data["context"][field] = "closed-controlled-private"
    with pytest.raises(ValidationError):
        contract.Event.model_validate(data)


def test_verifier_related_configuration_fingerprint_is_not_policy_context():
    data = event_payload()
    data["context"]["access_configuration_fingerprint"] = data["context"].pop(
        "access_policy_fingerprint"
    )
    with pytest.raises(ValidationError):
        contract.Event.model_validate(data)


@pytest.mark.parametrize("number", [True, 0, -1, 2**53, 1.0, "1"])
def test_ordinal_is_bounded_integer_with_gaps_not_a_boolean_or_count(number):
    with pytest.raises((ValidationError, contract.SensitiveAccessRejected)):
        record(ordinal=number)
    assert record(ordinal=400).ordinal == 400


def test_hash_covers_all_public_fields_and_record_clocks():
    value = record()
    raw = value.model_dump(mode="json")
    assert value.id == contract.digest({k: v for k, v in raw.items() if k != "id"})
    raw["event"]["occurrence_id"] = "2" * 32
    with pytest.raises((ValidationError, contract.SensitiveAccessRejected)):
        contract.Record.model_validate(raw)
    assert record(recorded_at=NOW + timedelta(microseconds=1)).id != value.id


@pytest.mark.parametrize("value", [Decimal("1.1"), 1.1, float("nan"), object(), {1: "bad"}])
def test_canonical_never_coerces_lossy_or_arbitrary_values(value):
    with pytest.raises(contract.SensitiveAccessRejected):
        contract.canonical(value)


def test_shallow_frozen_model_and_constructed_models_are_fully_readmitted():
    value = event()
    corrupted = value.model_copy(
        update={"actor": {"kind": "local_program", "channel": "local_program"}}
    )
    with pytest.raises((ValidationError, contract.SensitiveAccessRejected)):
        contract.Event.model_validate(corrupted)
    corrupted = deepcopy(value)
    corrupted.context.__dict__["source_fingerprint"] = "bad"
    with pytest.raises((ValidationError, contract.SensitiveAccessRejected)):
        record(value=corrupted)
