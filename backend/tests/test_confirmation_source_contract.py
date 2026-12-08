"""Detached private confirmation capture contracts; no engine or external IO."""

import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from typing import get_args

import pytest
from pydantic import ValidationError

from laicai.platform.confirmation_source_contract import (
    CONTRACT,
    ConfirmationAttemptState,
    ConfirmationContext,
    ConfirmationReason,
    ConfirmationRunState,
    ConfirmationSourceEvent,
    source_fingerprint,
    validate_confirmation_source_event,
)
from laicai.platform.task_source_contract import Reason, validate_source_event

RUN = "11111111-1111-4111-8111-111111111111"
ACCOUNT = "22222222-2222-4222-8222-222222222222"
OWNER = "33333333-3333-4333-8333-333333333333"
AT = datetime(2026, 10, 21, 8, tzinfo=UTC)
DUE = AT - timedelta(minutes=1)


def context(*, role="strategy"):
    return {
        "account_id": ACCOUNT,
        "visible_account_id": ACCOUNT if role == "strategy" else OWNER,
        "account_role": role,
        "binding_hash": "a" * 64,
        "pair_id": None if role == "strategy" else "b" * 64,
        "instrument_id": "TEST:CONFIRMATION_SOURCE",
        "currency": "CNY",
        "data_mode": "fixture",
        "submit_fact_id": "c" * 64,
        "order_id": "d" * 64,
        "due_at": DUE,
    }


def row(*, attempt=False):
    if attempt:
        return {
            "run_id": RUN,
            "number": 1,
            "status": "queued",
            "reason_code": None,
            "queued_at": AT,
            "started_at": None,
            "finished_at": None,
            "evidence_id": None,
        }
    return {
        "id": RUN,
        "status": "waiting",
        "reason_code": None,
        "attempt": 0,
        "created_at": DUE - timedelta(minutes=1),
        "updated_at": DUE - timedelta(minutes=1),
        "next_attempt_at": DUE,
        "lease_until": None,
        "last_evidence_id": None,
    }


def source(*, attempt=False, role="strategy", update=False):
    result = {
        "id": 1,
        "contract": CONTRACT,
        "source_relation": "confirmation_attempts" if attempt else "confirmation_runs",
        "run_id": RUN,
        "captured_at": AT,
        "operation": "insert",
        "before": None,
        "after": row(attempt=attempt),
        "context": context(role=role),
    }
    if update:
        result["operation"] = "update"
        result["before"] = copy.deepcopy(result["after"])
        result["after"].update(status="running", reason_code=None)
        result["after"]["started_at" if attempt else "updated_at"] = AT
    return result


@pytest.mark.parametrize("attempt", [False, True])
@pytest.mark.parametrize("role", ["strategy", "benchmark"])
@pytest.mark.parametrize("update", [False, True])
def test_exact_private_captures(attempt, role, update):
    raw = source(attempt=attempt, role=role, update=update)
    checked = validate_confirmation_source_event(raw, capture_started_at=DUE)
    assert isinstance(checked, ConfirmationSourceEvent)
    assert isinstance(checked.context, ConfirmationContext)
    assert isinstance(checked.after, ConfirmationAttemptState if attempt else ConfirmationRunState)
    assert len(ConfirmationContext.model_fields) == 11
    assert set(checked.model_dump()) == {
        "id",
        "contract",
        "source_relation",
        "run_id",
        "captured_at",
        "operation",
        "before",
        "after",
        "context",
    }
    assert checked.model_dump(mode="python") == raw


@pytest.mark.parametrize("attempt", [False, True])
def test_private_evidence_is_retained_but_not_an_order_outcome(attempt):
    raw = source(attempt=attempt)
    key = "evidence_id" if attempt else "last_evidence_id"
    raw["after"][key] = "e" * 64
    checked = validate_confirmation_source_event(raw)
    assert checked.after.model_dump()[key] == "e" * 64
    assert checked.after.status != "succeeded"
    assert not {"filled_quantity", "cash", "balance", "token"} & checked.model_dump().keys()


def test_reason_vocabulary_is_legacy_plus_exact_two_canonical_reasons():
    assert set(get_args(ConfirmationReason)) == set(get_args(Reason)) | {
        "OPEN_EVIDENCE_MISSING",
        "CORPORATE_EVIDENCE_WAIT",
    }


@pytest.mark.parametrize("reason", get_args(ConfirmationReason))
def test_every_closed_reason_is_accepted(reason):
    raw = source()
    raw["after"]["reason_code"] = reason
    assert validate_confirmation_source_event(raw).after.reason_code == reason


@pytest.mark.parametrize("reason", ["CONFIRMATION_TRANSIENT_FAILURE", "secret vendor text", "", 1])
def test_sql_must_normalize_raw_reasons_before_read(reason):
    raw = source()
    raw["after"]["reason_code"] = reason
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


@pytest.mark.parametrize(
    "path,value",
    [
        (("id",), True),
        (("id",), 0),
        (("id",), 9007199254740992),
        (("id",), "1"),
        (("run_id",), "not-a-uuid"),
        (("contract",), "platform-task-source/v1"),
        (("source_relation",), "research_runs"),
        (("context",), None),
        (("context", "data_mode"), "real"),
        (("context", "instrument_id"), "XSHG:600519"),
        (("context", "account_role"), "unknown"),
        (("context", "currency"), "cny"),
        (("context", "currency"), "CNY\n"),
        (("context", "account_id"), "a" * 64),
        (("context", "submit_fact_id"), "A" * 64),
        (("context", "order_id"), "e" * 63),
        (("after", "attempt"), True),
        (("after", "attempt"), -1),
        (("after", "last_evidence_id"), "not-a-hash"),
        (("after", "status"), "filled"),
        (("after", "id"), ACCOUNT),
    ],
)
def test_invalid_private_shapes_fail_closed(path, value):
    raw = source()
    target = raw
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


@pytest.mark.parametrize("where", ["outer", "context", "after", "before"])
def test_token_and_unknown_fields_are_never_captured(where):
    raw = source(update=True)
    target = raw if where == "outer" else raw[where]
    target["token"] = "private-lease-secret"
    with pytest.raises(ValidationError) as failure:
        validate_confirmation_source_event(raw)
    assert "private-lease-secret" not in str(failure.value)


@pytest.mark.parametrize(
    "role,visible,pair",
    [
        ("strategy", OWNER, None),
        ("strategy", ACCOUNT, "b" * 64),
        ("benchmark", ACCOUNT, "b" * 64),
        ("benchmark", OWNER, None),
    ],
)
def test_visible_ownership_cannot_change_roles(role, visible, pair):
    raw = source(role=role)
    raw["context"].update(visible_account_id=visible, pair_id=pair)
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


@pytest.mark.parametrize("attempt", [False, True])
def test_noop_update_and_wrong_own_row_are_rejected(attempt):
    raw = source(attempt=attempt, update=True)
    raw["after"] = copy.deepcopy(raw["before"])
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)
    raw = source(attempt=attempt)
    raw["after"] = row(attempt=not attempt)
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


@pytest.mark.parametrize("attempt", [False, True])
def test_edge_shape_requires_insert_without_old_and_update_with_old(attempt):
    raw = source(attempt=attempt)
    raw["operation"] = "update"
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)
    raw = source(attempt=attempt, update=True)
    raw["operation"] = "insert"
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


@pytest.mark.parametrize(
    "attempt,changes",
    [
        (False, {"created_at": DUE + timedelta(seconds=1)}),
        (False, {"updated_at": DUE - timedelta(days=1)}),
        (False, {"updated_at": AT + timedelta(microseconds=1)}),
        (True, {"queued_at": DUE - timedelta(microseconds=1)}),
        (True, {"started_at": AT - timedelta(microseconds=1)}),
        (True, {"finished_at": AT - timedelta(microseconds=1)}),
        (True, {"finished_at": AT + timedelta(microseconds=1)}),
    ],
)
def test_original_close_and_chronology_are_not_capture_time(attempt, changes):
    raw = source(attempt=attempt)
    raw["after"].update(changes)
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


@pytest.mark.parametrize("attempt", [False, True])
def test_update_cannot_change_run_creation_or_attempt_number(attempt):
    raw = source(attempt=attempt, update=True)
    raw["after"]["number" if attempt else "created_at"] = (
        2 if attempt else DUE - timedelta(seconds=1)
    )
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


def test_attempt_original_queue_time_and_old_occurrence_are_validated():
    raw = source(attempt=True, update=True)
    raw["after"]["queued_at"] -= timedelta(microseconds=1)
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)
    raw = source(update=True)
    raw["before"]["updated_at"] = AT + timedelta(microseconds=1)
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


@pytest.mark.parametrize("clock", [True, 0, 1790000000, 1790000000.5])
@pytest.mark.parametrize(
    "target,key", [(None, "captured_at"), ("context", "due_at"), ("after", "created_at")]
)
def test_epoch_numbers_and_booleans_are_not_source_timestamp_strings(clock, target, key):
    raw = source()
    (raw if target is None else raw[target])[key] = clock
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)


@pytest.mark.parametrize("field", ["captured_at", "due_at", "created_at", "next_attempt_at"])
def test_nested_clocks_must_be_utc(field):
    raw = source()
    target = raw if field == "captured_at" else raw["context" if field == "due_at" else "after"]
    target[field] = target[field].astimezone(timezone(timedelta(hours=8)))
    if field == "captured_at":
        assert validate_confirmation_source_event(raw).captured_at == AT
    else:
        with pytest.raises(ValidationError):
            validate_confirmation_source_event(raw)


@pytest.mark.parametrize("marker", [AT + timedelta(microseconds=1), AT.replace(tzinfo=None), "bad"])
def test_capture_installation_marker_is_independent(marker):
    with pytest.raises(ValueError):
        validate_confirmation_source_event(source(), capture_started_at=marker)


def test_outer_naive_and_nonobject_are_rejected():
    raw = source()
    raw["captured_at"] = AT.replace(tzinfo=None)
    with pytest.raises(ValidationError):
        validate_confirmation_source_event(raw)
    for value in ([], (), None, "private"):
        with pytest.raises(ValueError):
            validate_confirmation_source_event(value)


def test_legacy_reader_does_not_accept_confirmation_or_its_context():
    with pytest.raises(ValidationError):
        validate_source_event(source())


def test_fingerprint_covers_full_private_evidence_and_revalidates_construct_bypass():
    checked = validate_confirmation_source_event(source(role="benchmark", update=True))
    canonical = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    assert source_fingerprint(checked) == hashlib.sha256(canonical.encode()).hexdigest()
    changed = source(role="benchmark", update=True)
    changed["after"]["last_evidence_id"] = "f" * 64
    assert source_fingerprint(validate_confirmation_source_event(changed)) != source_fingerprint(
        checked
    )
    malformed = checked.model_copy(
        update={"context": checked.context.model_copy(update={"data_mode": "real"})}
    )
    with pytest.raises(ValidationError):
        source_fingerprint(malformed)
    with pytest.raises(ValueError):
        source_fingerprint(checked.model_dump())


def test_frozen_models_do_not_allow_accidental_mutation():
    checked = validate_confirmation_source_event(source())
    with pytest.raises(ValidationError):
        checked.context.account_role = "benchmark"
    with pytest.raises(ValidationError):
        checked.after.attempt = 99
