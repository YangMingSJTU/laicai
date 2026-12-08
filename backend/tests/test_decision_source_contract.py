"""Offline private decision-window source contracts; no database, clock patch or IO."""

import copy
import hashlib
import json
from datetime import UTC, datetime, timedelta, timezone
from typing import get_args

import pytest
from pydantic import ValidationError

from laicai.platform.decision_source_contract import (
    CONTRACT,
    DECISION_ERROR_CODES,
    DECISION_REASON_CODES,
    DECISION_WAIT_CODES,
    STABLE_CONTEXT_FIELDS,
    DecisionContext,
    DecisionNoTradeAnchor,
    DecisionReason,
    DecisionSourceEvent,
    DecisionWindowState,
    source_fingerprint,
    stable_context,
    validate_decision_source_event,
)

ACCOUNT = "22222222-2222-4222-8222-222222222222"
RELEASE = "33333333-3333-4333-8333-333333333333"
WINDOW = "a" * 64
RESUME = "b" * 64
AT = datetime(2026, 10, 21, 10, tzinfo=UTC)


def context(*, no_trade=False, resume_prefix=False):
    result = dict(
        window_id=WINDOW,
        account_id=ACCOUNT,
        release_id=RELEASE,
        resume_fact_id=RESUME,
        binding_hash="c" * 64,
        instrument_id="TEST:DECISION_SOURCE",
        currency="CNY",
        data_mode="fixture",
        calendar_hash="d" * 64,
        decision_close=AT - timedelta(hours=1),
        window_start=AT - timedelta(minutes=50),
        window_end=AT + timedelta(minutes=10),
        opens_at=AT + timedelta(minutes=20),
        execution_closes_at=AT + timedelta(hours=6),
        created_at=AT - timedelta(hours=2),
        venue="TEST",
        timezone="Asia/Shanghai",
        resume_revision=3,
        resume_processed_at=AT - timedelta(hours=2),
        prefix_revision=3 if resume_prefix else 5,
        prefix_state_hash="e" * 64,
        prefix_fact_id=RESUME if resume_prefix else "f" * 64,
        no_trade=None,
    )
    if no_trade:
        result["no_trade"] = dict(
            receipt_id="1" * 64,
            sequence=9,
            account_revision=result["prefix_revision"],
            head_fact_id=result["prefix_fact_id"],
            state_hash=result["prefix_state_hash"],
            consumed_at=AT - timedelta(minutes=1),
        )
    return result


def row(*, initial=False, status="blocked", reason="DECISION_FAILED"):
    return dict(
        id=WINDOW,
        status="waiting" if initial else status,
        reason_code=None if initial or status == "submitted" else reason,
        successor_reason_code=None,
        last_checked_at=None if initial else AT,
        next_check_at=AT - timedelta(minutes=50)
        if initial
        else (
            AT + timedelta(minutes=5) if status in {"waiting", "waiting_input", "blocked"} else None
        ),
        order_id="2" * 64 if status == "submitted" else None,
    )


def source(*, initial=False, status="blocked", reason="DECISION_FAILED", update=True):
    return dict(
        id=1,
        contract=CONTRACT,
        source_relation="decision_windows",
        run_id=WINDOW,
        captured_at=AT + timedelta(seconds=1),
        operation="update" if update else "insert",
        before=row(initial=True) if update else None,
        after=row(initial=initial, status=status, reason=reason),
        context=context(no_trade=status == "no_trade", resume_prefix=initial),
    )


def rejected(value):
    with pytest.raises((ValueError, ValidationError)):
        validate_decision_source_event(value)


@pytest.mark.parametrize("initial,update", ((True, False), (False, False), (False, True)))
def test_exact_private_shapes_and_initial_waiting_preserve_absence(initial, update):
    value = validate_decision_source_event(source(initial=initial, update=update))
    assert len(DecisionSourceEvent.model_fields) == 9
    assert len(DecisionWindowState.model_fields) == 7
    assert len(DecisionContext.model_fields) == 23
    assert len(DecisionNoTradeAnchor.model_fields) == 6
    assert len(STABLE_CONTEXT_FIELDS) == 19
    assert value.run_id == value.after.id == value.context.window_id == WINDOW
    if initial:
        assert value.after.last_checked_at is value.after.reason_code is None
        assert value.context.prefix_revision == value.context.resume_revision
        assert value.context.prefix_fact_id == RESUME


@pytest.mark.parametrize("reason", sorted(DECISION_REASON_CODES))
def test_every_closed_reason_is_supported_without_admitting_arbitrary_text(reason):
    value = source(reason=reason)
    assert validate_decision_source_event(value).after.reason_code == reason


def test_reason_sets_are_closed_and_do_not_make_terminal_outcomes_or_unknown_faults():
    assert DECISION_REASON_CODES == frozenset(get_args(DecisionReason))
    assert len(DECISION_WAIT_CODES) == 6
    assert not DECISION_WAIT_CODES & DECISION_ERROR_CODES
    assert (
        not {
            "TARGET_ALREADY_MET",
            "WINDOW_EXPIRED",
            "REGISTERED_VALIDITY_EXPIRED",
            "RESUME_EPOCH_INACTIVE",
            "DECISION_REASON_UNRECOGNIZED",
        }
        & DECISION_ERROR_CODES
    )
    rejected(source(reason="SERVER_SECRET_UNKNOWN"))
    rejected(source(reason="DECISION_FAKE_PREFIX"))


@pytest.mark.parametrize(
    "status,reason",
    (
        ("submitted", None),
        ("no_trade", "TARGET_ALREADY_MET"),
        ("no_trade", "CASH_RESERVE_LIMIT"),
        ("no_trade", "BELOW_LOT_SIZE"),
        ("superseded", "RESUME_EPOCH_INACTIVE"),
        ("superseded", "SIGNAL_BEFORE_RESUME_BOUNDARY"),
        ("missed", "REGISTERED_VALIDITY_EXPIRED"),
        ("unknown", "DECISION_REASON_UNRECOGNIZED"),
    ),
)
def test_normal_outcomes_preserve_their_own_semantics(status, reason):
    value = validate_decision_source_event(source(status=status, reason=reason))
    assert value.after.status == status


@pytest.mark.parametrize(
    "status,reason",
    (
        ("submitted", None),
        ("no_trade", "TARGET_ALREADY_MET"),
    ),
)
def test_later_deduplication_repair_retains_original_consumption(status, reason):
    raw = source(status=status, reason=reason)
    raw["after"]["last_checked_at"] = AT + timedelta(hours=1)
    raw["captured_at"] = AT + timedelta(hours=1, seconds=1)
    checked = validate_decision_source_event(raw)
    assert checked.after.last_checked_at > checked.context.window_end
    if status == "no_trade":
        assert checked.context.no_trade.consumed_at == AT - timedelta(minutes=1)


def test_superseded_can_precede_start_and_validity_miss_can_precede_end():
    raw = source(status="superseded", reason="RESUME_EPOCH_INACTIVE")
    raw["after"]["last_checked_at"] = AT - timedelta(minutes=90)
    assert (
        validate_decision_source_event(raw).after.last_checked_at < raw["context"]["window_start"]
    )
    raw = source(status="missed", reason="REGISTERED_VALIDITY_EXPIRED")
    assert validate_decision_source_event(raw).after.last_checked_at < raw["context"]["window_end"]


@pytest.mark.parametrize(
    "status,reason",
    (
        ("submitted", None),
        ("no_trade", "TARGET_ALREADY_MET"),
        ("missed", "REGISTERED_VALIDITY_EXPIRED"),
    ),
)
def test_successor_gap_is_second_edge_with_same_original_check(status, reason):
    raw = source(status=status, reason=reason)
    raw["before"] = copy.deepcopy(raw["after"])
    raw["after"]["successor_reason_code"] = "NEXT_COVERAGE_MISSING"
    checked = validate_decision_source_event(raw)
    assert checked.before.last_checked_at == checked.after.last_checked_at
    assert checked.after.reason_code == reason
    assert checked.before.successor_reason_code is None


@pytest.mark.parametrize(
    "path,value",
    (
        (("run_id",), "3" * 64),
        (("after", "id"), "3" * 64),
        (("contract",), "platform-comparison-source/v1"),
        (("source_relation",), "comparison_jobs"),
        (("operation",), "insert"),
        (("id",), True),
        (("id",), 0),
        (("context", "account_id"), "3" * 64),
        (("context", "release_id"), "3" * 64),
        (("context", "window_id"), ACCOUNT),
        (("context", "data_mode"), "real"),
        (("context", "venue"), "XSHG"),
        (("context", "instrument_id"), "XSHG:600519"),
        (("context", "instrument_id"), "TEST:bad/token"),
        (("context", "timezone"), "No/Zone"),
        (("context", "resume_revision"), True),
        (("context", "prefix_revision"), 2),
        (("context", "prefix_revision"), 0),
        (("context", "resume_revision"), 0),
        (("context", "resume_processed_at"), AT),
        (("context", "created_at"), AT),
        (("context", "window_end"), AT - timedelta(hours=2)),
        (("context", "execution_closes_at"), AT),
        (("after", "last_checked_at"), AT + timedelta(seconds=2)),
        (("after", "last_checked_at"), AT - timedelta(hours=3)),
        (("after", "next_check_at"), AT),
        (("after", "next_check_at"), AT + timedelta(hours=1)),
        (("after", "status"), "coverage_missing"),
        (("after", "status"), "running"),
        (("after", "order_id"), "4" * 64),
        (("after", "successor_reason_code"), "NEXT_COVERAGE_MISSING"),
        (("after", "reason_code"), True),
        (("after", "next_check_at"), 123456789),
    ),
)
def test_strict_identity_clock_counter_and_row_mutations_reject(path, value):
    raw = source()
    target = raw
    for key in path[:-1]:
        target = target[key]
    target[path[-1]] = value
    rejected(raw)


@pytest.mark.parametrize("reason", ("WINDOW_EXPIRED", "DECISION_WINDOW_EXPIRED"))
def test_only_actual_deadline_expiry_requires_deadline_passed(reason):
    rejected(source(status="missed", reason=reason))
    raw = source(status="missed", reason=reason)
    raw["after"]["last_checked_at"] = raw["context"]["window_end"]
    raw["captured_at"] = raw["context"]["window_end"] + timedelta(seconds=1)
    assert validate_decision_source_event(raw).after.status == "missed"


@pytest.mark.parametrize(
    "key",
    ("receipt_id", "sequence", "account_revision", "head_fact_id", "state_hash", "consumed_at"),
)
def test_no_trade_anchor_has_all_exact_original_fields(key):
    raw = source(status="no_trade", reason="TARGET_ALREADY_MET")
    raw["context"]["no_trade"].pop(key)
    rejected(raw)


@pytest.mark.parametrize(
    "key,value",
    (
        ("sequence", True),
        ("account_revision", 2),
        ("account_revision", 6),
        ("head_fact_id", "8" * 64),
        ("state_hash", "8" * 64),
        ("consumed_at", AT + timedelta(minutes=1)),
        ("consumed_at", AT + timedelta(minutes=10)),
        ("consumed_at", AT - timedelta(hours=2)),
    ),
)
def test_no_trade_cannot_borrow_other_prefix_or_later_receipt(key, value):
    raw = source(status="no_trade", reason="TARGET_ALREADY_MET")
    raw["context"]["no_trade"][key] = value
    rejected(raw)


def test_no_trade_anchor_is_required_only_for_current_after_and_not_normal_wait():
    raw = source(status="no_trade", reason="TARGET_ALREADY_MET")
    raw["context"]["no_trade"] = None
    rejected(raw)
    raw = source()
    raw["context"]["no_trade"] = context(no_trade=True)["no_trade"]
    rejected(raw)


@pytest.mark.parametrize("mutation", ("status", "reason", "order", "checked", "successor_erase"))
def test_terminal_outcome_cannot_recover_or_change_after_ack_or_successor(mutation):
    raw = source(status="submitted", reason=None)
    raw["before"] = copy.deepcopy(raw["after"])
    raw["after"]["successor_reason_code"] = "NEXT_COVERAGE_MISSING"
    if mutation == "status":
        raw["after"].update(status="no_trade", order_id=None, reason_code="TARGET_ALREADY_MET")
        raw["context"] = context(no_trade=True)
    elif mutation == "reason":
        raw["before"].update(
            status="missed", reason_code="REGISTERED_VALIDITY_EXPIRED", order_id=None
        )
        raw["after"].update(status="missed", reason_code="DECISION_FAILED", order_id=None)
    elif mutation == "order":
        raw["after"]["order_id"] = "8" * 64
    elif mutation == "checked":
        raw["after"]["last_checked_at"] = AT - timedelta(seconds=1)
    else:
        raw["before"]["successor_reason_code"] = "NEXT_COVERAGE_MISSING"
        raw["after"]["successor_reason_code"] = None
    rejected(raw)


def test_stable_binding_excludes_growing_prefix_and_receipt_anchors():
    first = DecisionContext.model_validate(context())
    raw = context()
    raw.update(prefix_revision=6, prefix_state_hash="3" * 64, prefix_fact_id="4" * 64)
    second = DecisionContext.model_validate(raw)
    assert stable_context(first) == stable_context(second)
    for key in ("prefix_revision", "prefix_state_hash", "prefix_fact_id", "no_trade"):
        assert key not in stable_context(first)


def test_prefix_counter_does_not_confuse_safe_integer_with_prover_work_bound():
    raw = source()
    raw["context"]["prefix_revision"] = 10001
    assert validate_decision_source_event(raw).context.prefix_revision == 10001


def test_larger_prefix_cannot_reuse_original_resume_fact_id():
    raw = source()
    raw["context"]["prefix_fact_id"] = RESUME
    rejected(raw)


def test_registered_validity_expiry_still_cannot_precede_window_start():
    raw = source(status="missed", reason="REGISTERED_VALIDITY_EXPIRED")
    raw["after"]["last_checked_at"] = AT - timedelta(minutes=60)
    rejected(raw)


def test_fingerprint_rebuilds_models_and_uses_detached_strict_canonical_json():
    raw = source()
    checked = validate_decision_source_event(raw)
    encoded = json.dumps(
        checked.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    assert source_fingerprint(checked) == hashlib.sha256(encoded.encode()).hexdigest()
    raw["after"]["reason_code"] = "SECRET_VALUE"
    assert checked.after.reason_code == "DECISION_FAILED"
    bad = checked.model_copy(update={"run_id": "8" * 64})
    with pytest.raises(ValueError):
        source_fingerprint(bad)
    with pytest.raises(ValueError):
        stable_context(checked.context.model_copy(update={"prefix_revision": True}))
    with pytest.raises(ValidationError):
        checked.after.status = "waiting"


@pytest.mark.parametrize("layer", ("outer", "after", "context", "anchor"))
def test_unknown_fields_reject_at_every_layer(layer):
    raw = source(status="no_trade", reason="TARGET_ALREADY_MET")
    target = {
        "outer": raw,
        "after": raw["after"],
        "context": raw["context"],
        "anchor": raw["context"]["no_trade"],
    }[layer]
    target["token"] = "never transported"
    rejected(raw)


def test_capture_boundary_normalizes_only_db_outer_offset_and_enforces_installation():
    raw = source()
    raw["captured_at"] = raw["captured_at"].astimezone(timezone(timedelta(hours=8)))
    value = validate_decision_source_event(raw, capture_started_at=AT)
    assert value.captured_at.utcoffset() == timedelta(0)
    for boundary in (AT + timedelta(seconds=2), AT.replace(tzinfo=None), 123):
        with pytest.raises(ValueError):
            validate_decision_source_event(raw, capture_started_at=boundary)
    raw = source()
    raw["after"]["last_checked_at"] = AT.astimezone(timezone(timedelta(hours=8)))
    rejected(raw)
