"""Closed synthetic operation receipts; no database, HTTP or process resources."""

import hashlib
import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta

import pytest
from pydantic import ValidationError

from laicai.platform import operation_audit_contract as audit

NOW = datetime(2026, 10, 27, 1, 2, 3, 123456, tzinfo=UTC)
ID = "00000000-0000-0000-0000-000000000001"
RELEASE = "00000000-0000-0000-0000-000000000002"


def payload(**changes):
    return {
        "contract": "operation-audit-record/v1",
        "ordinal": 5,
        "scope": "fixture",
        "actor": {"kind": "local_program", "channel": "local_program"},
        "action": "strategy.create",
        "object": {"kind": "draft", "id": ID},
        "before_version": None,
        "after_version": {"kind": "draft_revision", "object_id": ID, "value": 1},
        "reason": "command_recorded",
        "occurred_at": audit.utc_text(NOW),
        "recorded_at": audit.utc_text(NOW),
        "result": "recorded",
        "source_ref": "a" * 64,
        **changes,
    }


def record(value):
    return audit.Record.model_validate({"id": audit.record_id(value), **value})


def test_fixed_digest_and_complete_payload_are_independently_recomputed():
    value = payload()
    expected = hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    result = record(value)
    assert result.id == expected
    assert result.model_dump(mode="json", exclude={"id"}) == value
    assert set(type(result).model_fields) == set(value) | {"id"}
    assert result.ordinal == 5  # no fabricated four-record prefix or global chain


@pytest.mark.parametrize("field", tuple(payload()) + ("id",))
def test_each_field_required(field):
    value = {"id": audit.record_id(payload()), **payload()}
    del value[field]
    with pytest.raises((ValidationError, audit.OperationAuditRejected)):
        audit.Record.model_validate(value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("ordinal", True),
        ("ordinal", 0),
        ("ordinal", 2**53),
        ("ordinal", 1.0),
        ("scope", "demo"),
        ("result", "http_delivered"),
        ("source_ref", "secret-command-key"),
        ("reason", "validation_passed"),
        ("occurred_at", NOW.replace(tzinfo=None)),
        ("occurred_at", NOW.astimezone(__import__("datetime").timezone(timedelta(hours=8)))),
        ("occurred_at", NOW.timestamp()),
    ],
)
def test_rejects_coercion_and_unproved_semantics(field, value):
    changed = payload(**{field: value})
    with pytest.raises((ValidationError, audit.OperationAuditRejected)):
        record(changed)


@pytest.mark.parametrize("extra", ["command_key", "request_hash", "password", "response", "ip"])
def test_public_payload_cannot_expose_private_source_or_request(extra):
    with pytest.raises((ValidationError, audit.OperationAuditRejected)):
        record(payload(**{extra: "PRIVATE"}))


@pytest.mark.parametrize(
    "kind,channel",
    [
        ("authenticated_single_user", "http"),
        ("unauthenticated_request", "http"),
        ("local_program", "local_program"),
    ],
)
def test_actor_is_explicit_and_does_not_name_or_authenticate_a_person(kind, channel):
    assert record(payload(actor={"kind": kind, "channel": channel})).actor.kind == kind


@pytest.mark.parametrize(
    "actor",
    [
        {"kind": "authenticated_single_user", "channel": "local_program"},
        {"kind": "local_program", "channel": "http"},
        {"kind": "unauthenticated_request", "channel": "http", "name": "PRIVATE"},
    ],
)
def test_bad_actor_pairs_or_arbitrary_context_rejected(actor):
    with pytest.raises((ValidationError, audit.OperationAuditRejected)):
        record(payload(actor=actor))


def test_independent_clocks_are_not_relabelled_or_ordered_as_one_clock():
    result = record(payload(recorded_at=audit.utc_text(NOW - timedelta(milliseconds=1))))
    assert result.recorded_at < result.occurred_at
    assert audit.utc_text(datetime(2026, 1, 1, tzinfo=UTC)).endswith(".000000+00:00")


@pytest.mark.parametrize(
    "action,kind,version",
    [
        ("strategy.update", "draft", "draft_revision"),
        ("strategy.validate", "draft", "draft_revision"),
        ("strategy.instance", "instance", "instance_revision"),
        ("strategy.visibility", "release_visibility", "visibility_revision"),
        ("account.state", "account", "account_revision"),
        ("account.confirm", "benchmark", "benchmark_revision"),
    ],
)
def test_result_revision_does_not_invent_previous_version(action, kind, version):
    value = payload(
        action=action,
        object={"kind": kind, "id": ID},
        after_version={"kind": version, "object_id": ID, "value": 9},
        reason="validation_result_saved" if action == "strategy.validate" else "command_recorded",
    )
    assert record(value).before_version is None
    value["before_version"] = {"kind": version, "object_id": ID, "value": 8}
    with pytest.raises((ValidationError, audit.OperationAuditRejected)):
        record(value)


def test_publication_retains_two_distinct_original_object_version_namespaces():
    value = payload(
        action="strategy.publish",
        object={"kind": "release", "id": RELEASE},
        before_version={"kind": "draft_revision", "object_id": ID, "value": 7},
        after_version={"kind": "release_version", "object_id": RELEASE, "value": 2},
    )
    assert record(value).before_version.value == 7
    value["before_version"]["kind"] = "release_version"
    with pytest.raises((ValidationError, audit.OperationAuditRejected)):
        record(value)


def test_typed_resealed_version_alias_and_extra_nested_field_are_rejected():
    for field, bad in (("value", True), ("object_id", ID + "\n"), ("unreviewed", "PRIVATE")):
        value = deepcopy(payload())
        value["after_version"][field] = bad
        with pytest.raises((ValidationError, audit.OperationAuditRejected)):
            record(value)
    with pytest.raises((ValidationError, audit.OperationAuditRejected)):
        audit.Record.model_validate(record(payload()).model_copy(update={"ordinal": True}))


def test_modified_payload_never_keeps_original_identity():
    value = record(payload()).model_dump(mode="json")
    value["source_ref"] = "b" * 64
    with pytest.raises((ValidationError, audit.OperationAuditRejected)):
        audit.Record.model_validate(value)
