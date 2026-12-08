"""Detached valuation source boundaries; no database, provider or process."""

import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from typing import get_args

import pytest
from pydantic import ValidationError

from laicai.platform.confirmation_source_contract import validate_confirmation_source_event
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.valuation_source_contract import (
    CONTRACT,
    STABLE_CONTEXT_FIELDS,
    VALUATION_ERROR_CODES,
    VALUATION_REASON_CODES,
    VALUATION_WAIT_CODES,
    ValuationContext,
    ValuationJobState,
    ValuationReason,
    source_fingerprint,
    stable_context,
    validate_valuation_source_event,
)

ACCOUNT = "22222222-2222-4222-8222-222222222222"
OWNER = "33333333-3333-4333-8333-333333333333"
AT = datetime(2026, 10, 21, 9, tzinfo=UTC)


def context(*, role="strategy", revision=2):
    return {
        "account_id": ACCOUNT,
        "visible_account_id": ACCOUNT if role == "strategy" else OWNER,
        "account_role": role,
        "binding_hash": "a" * 64,
        "pair_id": None if role == "strategy" else "b" * 64,
        "instrument_id": "TEST:VALUATION_SOURCE",
        "currency": "CNY",
        "data_mode": "fixture",
        "head_revision": revision,
        "head_state_hash": "c" * 64,
        "head_fact_id": "d" * 64 if revision else None,
    }


def row(*, initial=False, revision=2, status="ready"):
    return {
        "account_id": ACCOUNT,
        "status": "waiting" if initial else status,
        "reason_code": None,
        "last_seen_revision": None if initial else revision,
        "last_input_hash": None if initial else "e" * 64,
        "last_report_id": None if initial else "f" * 64,
        "last_checked_at": None if initial else AT,
        "next_check_at": AT + timedelta(minutes=15),
    }


def source(*, initial=False, role="strategy", revision=2, update=False):
    result = {
        "id": 1,
        "contract": CONTRACT,
        "source_relation": "valuation_jobs",
        "run_id": ACCOUNT,
        "captured_at": AT + timedelta(seconds=1),
        "operation": "insert",
        "before": None,
        "after": row(initial=initial, revision=revision),
        "context": context(role=role, revision=revision),
    }
    if update:
        result.update(operation="update", before=row(initial=True))
    return result


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
@pytest.mark.parametrize("revision", [0, 2])
@pytest.mark.parametrize("initial", [False, True])
def test_exact_cursor_and_context_shapes(role, revision, initial):
    raw = source(role=role, revision=revision, initial=initial)
    checked = validate_valuation_source_event(raw, capture_started_at=AT)
    assert checked.model_dump(mode="python") == raw
    assert len(ValuationContext.model_fields) == 11
    assert len(ValuationJobState.model_fields) == 8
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
    assert checked.run_id == checked.context.account_id == checked.after.account_id


def test_initial_waiting_has_no_fabricated_occurrence_or_report():
    checked = validate_valuation_source_event(source(initial=True))
    assert checked.after.last_checked_at is None
    assert checked.after.last_seen_revision is None
    assert checked.after.last_report_id is None
    assert checked.after.last_input_hash is None
    assert checked.after.next_check_at > checked.captured_at
    assert not {"occurred_at", "created_at", "updated_at"} & checked.after.model_dump().keys()


def test_capture_head_advances_without_changing_stable_identity_or_original_before():
    first = validate_valuation_source_event(source())
    raw = source(revision=3, update=True)
    raw["id"] = 2
    raw["before"] = first.after.model_dump(mode="python")
    raw["after"]["last_checked_at"] += timedelta(microseconds=1)
    raw["context"].update(head_state_hash="1" * 64, head_fact_id="2" * 64)
    second = validate_valuation_source_event(raw)
    assert second.before == first.after
    assert first.context != second.context
    assert stable_context(first.context) == stable_context(second.context)
    assert tuple(stable_context(second.context)) == STABLE_CONTEXT_FIELDS


def test_job_head_does_not_claim_the_original_report_revision():
    # This contract captures only the report ID/hash. The independent proof
    # validates its potentially older as-of prefix, never invents that revision.
    checked = validate_valuation_source_event(source(revision=9))
    assert checked.after.last_seen_revision == 9
    assert "report_revision" not in checked.after.model_dump()


def test_successful_recheck_can_retain_original_report_reference():
    raw = source(update=True)
    raw["before"] = row()
    raw["before"].update(last_checked_at=AT - timedelta(minutes=15), next_check_at=AT)
    checked = validate_valuation_source_event(raw)
    assert checked.before.last_report_id == checked.after.last_report_id
    assert checked.before.last_input_hash == checked.after.last_input_hash
    assert checked.after.last_checked_at > checked.before.last_checked_at


@pytest.mark.parametrize("reason", ["PRICE_MISSING", "VALUATION_PROVIDER_UNAVAILABLE", None])
def test_blocked_cursor_retains_but_does_not_certify_old_report(reason):
    raw = source(update=True)
    raw["after"].update(status="blocked", reason_code=reason)
    checked = validate_valuation_source_event(raw)
    assert checked.after.status == "blocked"
    assert checked.after.last_report_id == "f" * 64
    assert "verified" not in checked.after.model_dump()


def test_wait_and_transport_failures_are_independent_closed_vocabularies():
    from laicai.platform.account_job_alerts import VALUATION_WAIT_CODES as reviewed_waits

    assert len(VALUATION_WAIT_CODES) == len(VALUATION_ERROR_CODES) == 10
    assert VALUATION_WAIT_CODES == reviewed_waits
    assert VALUATION_WAIT_CODES.isdisjoint(VALUATION_ERROR_CODES)
    assert "VALUATION_PROVIDER_UNAVAILABLE" not in VALUATION_WAIT_CODES
    assert "VALUATION_PROVIDER_STORAGE_UNAVAILABLE" not in VALUATION_WAIT_CODES
    assert VALUATION_REASON_CODES == frozenset(get_args(ValuationReason))


@pytest.mark.parametrize("reason", sorted(VALUATION_REASON_CODES))
def test_all_closed_reasons_are_retained_without_raw_text(reason):
    raw = source()
    raw["after"].update(status="blocked", reason_code=reason)
    assert validate_valuation_source_event(raw).after.reason_code == reason


@pytest.mark.parametrize("reason", ["secret-connection-string", "VALUATION_NEW_ERROR", "", True, 3])
def test_unknown_diagnostics_must_be_normalized_in_sql(reason):
    raw = source()
    raw["after"].update(status="blocked", reason_code=reason)
    with pytest.raises(ValidationError) as error:
        validate_valuation_source_event(raw)
    assert "secret-connection-string" not in str(error.value)


@pytest.mark.parametrize(
    "path,value",
    [
        (("id",), True),
        (("id",), 0),
        (("id",), 9007199254740992),
        (("contract",), "platform-confirmation-source/v1"),
        (("source_relation",), "action_jobs"),
        (("run_id",), OWNER),
        (("after", "account_id"), OWNER),
        (("context", "account_id"), OWNER),
        (("context", "instrument_id"), "XSHG:600519"),
        (("context", "data_mode"), "real"),
        (("context", "currency"), "cny"),
        (("context", "head_revision"), True),
        (("context", "head_revision"), -1),
        (("context", "head_state_hash"), "A" * 64),
        (("context", "head_fact_id"), None),
        (("context", "head_revision"), 0),
        (("after", "last_seen_revision"), True),
        (("after", "last_seen_revision"), None),
        (("after", "last_seen_revision"), 1),
        (("after", "last_seen_revision"), 3),
        (("after", "last_report_id"), None),
        (("after", "last_input_hash"), None),
        (("after", "status"), "succeeded"),
        (("after", "reason_code"), "VALUATION_FAILED"),
    ],
)
def test_invalid_identity_references_and_head_fail_closed(path, value):
    raw = source()
    target = raw
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError):
        validate_valuation_source_event(raw)


@pytest.mark.parametrize(
    "field,value",
    [
        ("status", "blocked"),
        ("last_seen_revision", 0),
        ("last_input_hash", "a" * 64),
        ("last_report_id", "b" * 64),
        ("reason_code", "PRICE_MISSING"),
    ],
)
def test_initial_waiting_does_not_adopt_any_completed_progress(field, value):
    raw = source(initial=True)
    raw["after"][field] = value
    with pytest.raises(ValidationError):
        validate_valuation_source_event(raw)


@pytest.mark.parametrize(
    "role,owner,pair",
    [
        ("strategy", OWNER, None),
        ("strategy", ACCOUNT, "a" * 64),
        ("benchmark", ACCOUNT, "a" * 64),
        ("benchmark", OWNER, None),
    ],
)
def test_benchmark_visible_owner_mapping_is_not_guessed(role, owner, pair):
    raw = source(role=role)
    raw["context"].update(visible_account_id=owner, pair_id=pair)
    with pytest.raises(ValidationError):
        validate_valuation_source_event(raw)


@pytest.mark.parametrize("where", ["outer", "before", "after", "context"])
def test_tokens_and_extra_private_fields_are_rejected(where):
    raw = source(update=True)
    target = raw if where == "outer" else raw[where]
    target["token"] = "private-lease-token"
    with pytest.raises(ValidationError) as error:
        validate_valuation_source_event(raw)
    assert "private-lease-token" not in str(error.value)


@pytest.mark.parametrize("change", ["noop", "missing-old", "extra-old", "old-account", "old-head"])
def test_source_edges_preserve_own_row_not_a_mutable_reconstruction(change):
    raw = source(update=True)
    if change == "noop":
        raw["before"] = copy.deepcopy(raw["after"])
    elif change == "missing-old":
        raw["before"] = None
    elif change == "extra-old":
        raw["operation"] = "insert"
    elif change == "old-account":
        raw["before"]["account_id"] = OWNER
    else:
        raw["before"] = row(revision=3)
    with pytest.raises(ValidationError):
        validate_valuation_source_event(raw)


@pytest.mark.parametrize("change", ["future", "old-future", "next-equal", "backwards", "naive"])
def test_check_clock_boundaries_are_not_plan_or_capture_clocks(change):
    raw = source(update=True)
    if change == "future":
        raw["after"]["last_checked_at"] = raw["captured_at"] + timedelta(microseconds=1)
    elif change == "old-future":
        raw["before"] = row()
        raw["before"]["last_checked_at"] = raw["captured_at"] + timedelta(microseconds=1)
    elif change == "next-equal":
        raw["after"]["next_check_at"] = AT
    elif change == "backwards":
        raw["before"] = row()
        raw["before"]["last_checked_at"] = AT + timedelta(microseconds=1)
    else:
        raw["after"]["last_checked_at"] = AT.replace(tzinfo=None)
    with pytest.raises(ValidationError):
        validate_valuation_source_event(raw)


@pytest.mark.parametrize("value", [True, 0, 1790000000.5])
def test_epoch_and_boolean_timestamps_are_not_source_strings(value):
    raw = source()
    raw["after"]["last_checked_at"] = value
    with pytest.raises(ValidationError):
        validate_valuation_source_event(raw)


def test_only_detached_outer_pg_clock_is_normalized():
    raw = source()
    zone = timezone(timedelta(hours=8))
    raw["captured_at"] = raw["captured_at"].astimezone(zone)
    assert validate_valuation_source_event(raw).captured_at.tzinfo is UTC
    raw["after"]["last_checked_at"] = AT.astimezone(zone)
    with pytest.raises(ValidationError):
        validate_valuation_source_event(raw)


@pytest.mark.parametrize("marker", [AT + timedelta(seconds=2), AT.replace(tzinfo=None), "bad"])
def test_independent_installation_is_not_replaced_by_task_marker(marker):
    with pytest.raises(ValueError):
        validate_valuation_source_event(source(), capture_started_at=marker)


def test_old_families_do_not_accept_new_valuation_sources():
    for validator in (validate_source_event, validate_confirmation_source_event):
        with pytest.raises(ValidationError):
            validator(source())


def test_fingerprint_includes_head_and_rebuilds_constructed_nested_models():
    checked = validate_valuation_source_event(source(role="benchmark"))
    canonical = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    assert source_fingerprint(checked) == hashlib.sha256(canonical.encode()).hexdigest()
    changed = source(role="benchmark")
    changed["context"]["head_state_hash"] = "1" * 64
    assert source_fingerprint(validate_valuation_source_event(changed)) != source_fingerprint(
        checked
    )
    forged = checked.model_copy(
        update={"context": checked.context.model_copy(update={"data_mode": "real"})}
    )
    with pytest.raises(ValidationError):
        source_fingerprint(forged)
    with pytest.raises(ValueError):
        source_fingerprint(checked.model_dump())


def test_frozen_models_have_no_mutable_nested_payloads():
    checked = validate_valuation_source_event(source())
    with pytest.raises(ValidationError):
        checked.context.head_revision = 3
    with pytest.raises(ValidationError):
        checked.after.last_report_id = "a" * 64
