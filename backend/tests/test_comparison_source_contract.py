"""Detached comparison capture identities, witnesses and clocks; no resources."""

import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from typing import get_args

import pytest
from pydantic import ValidationError

from laicai.platform.comparison_source_contract import (
    COMPARISON_ERROR_CODES,
    COMPARISON_REASON_CODES,
    COMPARISON_WAIT_CODES,
    CONTRACT,
    STABLE_CONTEXT_FIELDS,
    VALUATION_ANCHOR_FIELDS,
    ComparisonContext,
    ComparisonJobState,
    ComparisonReason,
    ComparisonSideWitness,
    ComparisonSourceEvent,
    source_fingerprint,
    stable_context,
    validate_comparison_source_event,
)

PAIR = "a" * 64
STRATEGY = "22222222-2222-4222-8222-222222222222"
BENCHMARK = "33333333-3333-4333-8333-333333333333"
AT = datetime(2026, 10, 21, 10, tzinfo=UTC)


def witness(*, revision=3, watermark=9):
    result = dict(
        head_revision=revision,
        head_state_hash="b" * 64,
        head_fact_id="c" * 64 if revision else None,
        valuation_sequence=watermark,
        valuation_report_id="d" * 64,
        valuation_account_revision=min(2, revision),
        valuation_state_hash="b" * 64,
        valuation_input_hash="e" * 64,
        valuation_manifest_hash="f" * 64,
        valuation_payload_hash="1" * 64,
        valuation_as_of=AT - timedelta(minutes=2),
        valuation_known_at=AT - timedelta(minutes=1),
        valuation_recorded_at=AT - timedelta(seconds=30),
        valuation_block=None,
    )
    if not watermark:
        result.update({name: None for name in VALUATION_ANCHOR_FIELDS})
    return result


def context(*, revision=3, zero=False):
    return dict(
        pair_id=PAIR,
        strategy_account_id=STRATEGY,
        benchmark_account_id=BENCHMARK,
        strategy_binding_hash="2" * 64,
        benchmark_binding_hash="3" * 64,
        policy_hash="4" * 64,
        instrument_id="TEST:COMPARISON_SOURCE",
        currency="CNY",
        data_mode="fixture",
        created_at=AT - timedelta(days=1),
        venue="TEST",
        timezone="UTC",
        strategy=witness(revision=revision, watermark=0 if zero else 9),
        benchmark=witness(revision=revision, watermark=0 if zero else 14),
    )


def row(*, initial=False, revision=3, zero=False, status="ready", reason=None):
    return dict(
        pair_id=PAIR,
        last_strategy_revision=None if initial else revision,
        last_benchmark_revision=None if initial else revision,
        last_strategy_valuation_sequence=None if initial else 0 if zero else 9,
        last_benchmark_valuation_sequence=None if initial else 0 if zero else 14,
        last_input_hash=None if initial else "5" * 64,
        last_report_id=None if initial else "6" * 64,
        next_check_at=AT + timedelta(minutes=15),
        last_checked_at=None if initial else AT,
        status="waiting" if initial else status,
        reason_code=reason,
    )


def source(*, initial=False, revision=3, zero=False, update=False, status="ready", reason=None):
    return dict(
        id=1,
        contract=CONTRACT,
        source_relation="comparison_jobs",
        run_id=PAIR,
        captured_at=AT + timedelta(seconds=1),
        operation="update" if update else "insert",
        before=row(initial=True) if update else None,
        after=row(initial=initial, revision=revision, zero=zero, status=status, reason=reason),
        context=context(revision=revision, zero=zero),
    )


def block():
    return dict(
        status="blocked",
        reason_code="PRICE_MISSING",
        last_checked_at=AT - timedelta(seconds=2),
        last_seen_revision=2,
        last_report_id="d" * 64,
    )


@pytest.mark.parametrize("initial", (False, True))
@pytest.mark.parametrize("zero", (False, True))
@pytest.mark.parametrize("revision", (0, 3))
def test_exact_row_pair_and_side_shapes(initial, zero, revision):
    raw = source(initial=initial, zero=zero, revision=revision)
    checked = validate_comparison_source_event(raw, capture_started_at=AT - timedelta(seconds=1))
    assert checked.model_dump(mode="python") == raw
    assert len(ComparisonSourceEvent.model_fields) == 9
    assert len(ComparisonJobState.model_fields) == 11
    assert len(ComparisonContext.model_fields) == 14
    assert len(ComparisonSideWitness.model_fields) == 14
    assert len(STABLE_CONTEXT_FIELDS) == 12
    assert checked.run_id == checked.context.pair_id == checked.after.pair_id
    assert len(checked.run_id) == 64 and len(checked.context.strategy_account_id) == 36


def test_initial_waiting_preserves_absence_not_capture_as_a_check():
    value = validate_comparison_source_event(source(initial=True))
    assert value.after.last_checked_at is None
    assert all(
        getattr(value.after, name) is None
        for name in (
            "last_strategy_revision",
            "last_benchmark_revision",
            "last_strategy_valuation_sequence",
            "last_benchmark_valuation_sequence",
            "last_input_hash",
            "last_report_id",
            "reason_code",
        )
    )


@pytest.mark.parametrize(
    "status,reason",
    (
        ("incomplete", "COMPARISON_INCOMPLETE"),
        ("blocked", "COMPARISON_CALENDAR_UNAPPROVED"),
        ("blocked", "COMPARISON_PROVIDER_UNAVAILABLE"),
    ),
)
def test_checked_incomplete_wait_and_error_preserve_the_same_old_references(status, reason):
    raw = source(update=True, status=status, reason=reason)
    raw["before"] = row()
    raw["before"]["last_checked_at"] -= timedelta(minutes=15)
    value = validate_comparison_source_event(raw)
    assert value.before.last_report_id == value.after.last_report_id
    assert value.before.last_input_hash == value.after.last_input_hash
    assert value.after.last_checked_at > value.before.last_checked_at
    assert "COMPARISON_INCOMPLETE" not in COMPARISON_ERROR_CODES | COMPARISON_WAIT_CODES


def test_stable_identity_excludes_heads_global_sequences_and_dynamic_blockers():
    first = ComparisonContext.model_validate(context())
    raw = context(revision=4)
    raw["strategy"].update(valuation_sequence=21, valuation_block=block())
    other = ComparisonContext.model_validate(raw)
    assert first != other and stable_context(first) == stable_context(other)
    assert set(stable_context(first)) == set(STABLE_CONTEXT_FIELDS)
    assert set(stable_context(first)).isdisjoint({"strategy", "benchmark", "valuation_block"})


@pytest.mark.parametrize("field", VALUATION_ANCHOR_FIELDS)
def test_zero_watermark_has_no_invented_report_fields(field):
    raw = source(zero=True)
    raw["context"]["strategy"][field] = witness()[field]
    with pytest.raises(ValidationError):
        validate_comparison_source_event(raw)


@pytest.mark.parametrize("field", VALUATION_ANCHOR_FIELDS)
def test_positive_watermark_requires_every_original_anchor_field(field):
    raw = source()
    raw["context"]["benchmark"][field] = None
    with pytest.raises(ValidationError):
        validate_comparison_source_event(raw)


@pytest.mark.parametrize(
    "change",
    (
        "pair_uuid",
        "other_pair",
        "same_accounts",
        "non_test",
        "real",
        "venue",
        "timezone",
        "zero_fact",
        "missing_fact",
        "revision_ahead",
        "same_head_wrong_hash",
        "known_order",
        "recorded_order",
        "future_report",
        "future_block",
        "block_head",
        "block_status",
        "after_head",
        "after_watermark",
        "before_head",
        "before_watermark",
        "source_future_check",
        "before_initial_reset",
        "created_future",
        "check_before_created",
        "equal_plan",
        "unknown_reason",
        "secret_reason",
        "unknown_relation",
        "before_equal",
        "missing_ready_report",
    ),
)
def test_rejects_wrong_identity_witness_and_chronology(change):
    raw = source(update=True)
    side = raw["context"]["strategy"]
    if change == "pair_uuid":
        raw["run_id"] = STRATEGY
    elif change == "other_pair":
        raw["after"]["pair_id"] = "7" * 64
    elif change == "same_accounts":
        raw["context"]["benchmark_account_id"] = STRATEGY
    elif change == "non_test":
        raw["context"]["instrument_id"] = "XSHG:600519"
    elif change == "real":
        raw["context"]["data_mode"] = "real"
    elif change == "venue":
        raw["context"]["venue"] = "XSHG"
    elif change == "timezone":
        raw["context"]["timezone"] = "Invalid/Zone"
    elif change == "zero_fact":
        side.update(head_revision=0, valuation_account_revision=0)
    elif change == "missing_fact":
        side["head_fact_id"] = None
    elif change == "revision_ahead":
        side["valuation_account_revision"] = 4
    elif change == "same_head_wrong_hash":
        side.update(valuation_account_revision=3, valuation_state_hash="7" * 64)
    elif change == "known_order":
        side["valuation_known_at"] = AT - timedelta(minutes=3)
    elif change == "recorded_order":
        side["valuation_recorded_at"] = AT - timedelta(minutes=3)
    elif change == "future_report":
        side["valuation_recorded_at"] = AT + timedelta(seconds=2)
    elif change == "future_block":
        side["valuation_block"] = {**block(), "last_checked_at": AT + timedelta(seconds=2)}
    elif change == "block_head":
        side["valuation_block"] = {**block(), "last_seen_revision": 4}
    elif change == "block_status":
        side["valuation_block"] = {**block(), "status": "ready"}
    elif change == "after_head":
        raw["after"]["last_strategy_revision"] = 2
    elif change == "after_watermark":
        raw["after"]["last_benchmark_valuation_sequence"] = 13
    elif change == "before_head":
        raw["before"] = {**row(), "last_strategy_revision": 4}
    elif change == "before_watermark":
        raw["before"] = {**row(), "last_strategy_valuation_sequence": 10}
    elif change == "source_future_check":
        raw["after"]["last_checked_at"] = AT + timedelta(seconds=2)
    elif change == "before_initial_reset":
        raw.update(before=row(), after=row(initial=True))
    elif change == "created_future":
        raw["context"]["created_at"] = AT + timedelta(minutes=1)
    elif change == "check_before_created":
        raw["after"]["last_checked_at"] = AT - timedelta(days=2)
    elif change == "equal_plan":
        raw["after"]["next_check_at"] = AT
    elif change in {"unknown_reason", "secret_reason"}:
        raw["after"]["reason_code"] = "SECRET_UNKNOWN_REASON"
    elif change == "unknown_relation":
        raw["source_relation"] = "valuation_jobs"
    elif change == "before_equal":
        raw["before"] = copy.deepcopy(raw["after"])
    else:
        raw["after"]["last_report_id"] = None
    with pytest.raises(ValidationError) as error:
        validate_comparison_source_event(raw)
    assert "SECRET_UNKNOWN_REASON" not in str(error.value)


@pytest.mark.parametrize(
    "path",
    (
        ("id",),
        ("after", "last_strategy_revision"),
        ("after", "last_benchmark_valuation_sequence"),
        ("context", "strategy", "head_revision"),
        ("context", "strategy", "valuation_sequence"),
        ("context", "strategy", "valuation_account_revision"),
    ),
)
@pytest.mark.parametrize("value", (True, 1.0, "1", -1, 9007199254740992))
def test_all_counters_are_exact_bounded_integers(path, value):
    raw = source()
    target = raw
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    with pytest.raises(ValidationError):
        validate_comparison_source_event(raw)


@pytest.mark.parametrize(
    "value", (0, 1.5, True, AT.replace(tzinfo=None), AT.astimezone(timezone(timedelta(hours=8))))
)
def test_nested_clock_is_explicit_utc_without_epoch_coercion(value):
    raw = source()
    raw["context"]["strategy"]["valuation_recorded_at"] = value
    with pytest.raises(ValidationError):
        validate_comparison_source_event(raw)


def test_only_outer_db_presentation_is_normalized_without_mutating_raw():
    raw = source()
    raw["captured_at"] = raw["captured_at"].astimezone(timezone(timedelta(hours=8)))
    original = copy.deepcopy(raw)
    result = validate_comparison_source_event(raw)
    assert result.captured_at.utcoffset() == timedelta(0)
    assert raw == original and raw["captured_at"].utcoffset() == timedelta(hours=8)
    with pytest.raises(ValueError):
        validate_comparison_source_event(raw, capture_started_at=AT + timedelta(minutes=1))


def test_reason_sets_are_closed_and_normal_incomplete_is_not_a_source_fault():
    from laicai.platform.comparison_alerts import WAIT_CODES

    assert COMPARISON_WAIT_CODES == WAIT_CODES
    assert COMPARISON_REASON_CODES == frozenset(get_args(ComparisonReason))
    assert COMPARISON_ERROR_CODES.isdisjoint(COMPARISON_WAIT_CODES)
    assert "COMPARISON_INCOMPLETE" not in COMPARISON_WAIT_CODES | COMPARISON_ERROR_CODES
    assert "COMPARISON_PROVIDER_UNAVAILABLE" in COMPARISON_ERROR_CODES
    raw = source(status="unknown", reason="COMPARISON_REASON_UNRECOGNIZED")
    assert validate_comparison_source_event(raw).after.status == "unknown"


@pytest.mark.parametrize("path", ((), ("context",), ("context", "strategy"), ("after",)))
def test_every_level_rejects_additional_fields(path):
    raw = source()
    target = raw
    for key in path:
        target = target[key]
    target["private_unreviewed"] = "SECRET"
    with pytest.raises(ValidationError):
        validate_comparison_source_event(raw)


def test_fingerprint_rebuilds_all_models_and_commits_both_side_witnesses():
    checked = validate_comparison_source_event(source())
    canonical = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    assert source_fingerprint(checked) == hashlib.sha256(canonical.encode()).hexdigest()
    raw = checked.model_dump(mode="python")
    raw["context"]["strategy"]["valuation_block"] = block()
    assert source_fingerprint(validate_comparison_source_event(raw)) != source_fingerprint(checked)
    broken_side = checked.context.strategy.model_copy(update={"head_revision": True})
    forged = checked.model_copy(
        update={"context": checked.context.model_copy(update={"strategy": broken_side})}
    )
    with pytest.raises(ValidationError):
        source_fingerprint(forged)
    with pytest.raises(ValidationError):
        stable_context(forged.context)
    with pytest.raises(ValidationError):
        checked.context.strategy.head_revision = 4
