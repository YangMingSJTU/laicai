"""Synthetic direction targets, not account returns or validated market forecasts."""

from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal, localcontext

import pytest
from pydantic import ValidationError

from laicai.research.pipeline import CalendarInput, CalendarSession
from laicai.research.predictions.engine import (
    CODE_HASH,
    SCHEMA_CODE_HASH,
    PredictionRejected,
    digest,
    evaluate_maturity,
    resolve_target,
)
from laicai.research.predictions.schemas import FrozenPrediction, PredictionTarget, PriceEvidence
from laicai.research.strategies.schemas import StrategyConfig

D = Decimal


def calendar():
    # Explicit fictional exchange sessions deliberately skip a weekend and holiday gap.
    dates = (date(2026, 9, 25), date(2026, 9, 28), date(2026, 10, 9), date(2026, 10, 12))
    return CalendarInput(
        calendar_id="fixture-calendar",
        evidence_hash="a" * 64,
        venue="TEST",
        timezone="Asia/Shanghai",
        covered_start=date(2026, 9, 1),
        covered_end=date(2026, 10, 31),
        as_of=datetime(2026, 9, 1, tzinfo=UTC),
        verified=True,
        sessions=tuple(
            CalendarSession(
                trading_date=day, close_at=datetime(day.year, day.month, day.day, 7, tzinfo=UTC)
            )
            for day in dates
        ),
        evidence_refs=("synthetic-calendar-only",),
    )


def target():
    return PredictionTarget(horizon_sessions=2, up_threshold="0.01", down_threshold="-0.01")


def prediction():
    schedule = calendar()
    start = schedule.sessions[0].close_at
    generated = start + timedelta(minutes=30)
    resolved = resolve_target(schedule, schedule.sessions[0].trading_date, generated, target())
    return FrozenPrediction(
        prediction_id="fixture-prediction",
        release_id="fixture-release",
        config_hash="b" * 64,
        strategy_code_hash="c" * 64,
        evaluation_code_hash=CODE_HASH,
        schema_code_hash=SCHEMA_CODE_HASH,
        instrument_id="TEST:TARGET",
        data_mode="fixture",
        kind="formal",
        use_review=None,
        snapshot_id="fixture-snapshot",
        calendar_id=schedule.calendar_id,
        data_as_of=start,
        info_available_at=start + timedelta(minutes=15),
        generated_at=generated,
        recorded_at=generated + timedelta(seconds=1),
        target=target(),
        resolved_target=resolved,
        start_close="100",
        valid_until=resolved.end_close_at,
        action_not_before=generated,
        direction="bullish",
        target_weight="0.9",
        cash_weight="0.1",
        input_hash="d" * 64,
        explanation="合成测试：明确的未复权收盘到收盘方向目标。",
        limitations=("SYNTHETIC_FIXTURE", "DIRECTION_NOT_PROBABILITY_OR_ACCOUNT_RETURN"),
    )


def test_fixture_prediction_freezes_explicit_null_use_review_without_legacy_default():
    """TEST engineering records must not acquire real-source review authority."""
    value = prediction().model_dump(mode="json")
    assert "use_review" in value and value["use_review"] is None


def test_missing_use_review_is_an_invalid_old_prediction_contract():
    value = prediction().model_dump(mode="json")
    value.pop("use_review", None)
    with pytest.raises(ValidationError):
        FrozenPrediction.model_validate(value)


def original_review_binding():
    """Fixed real-use receipt metadata only, never actual market issuance evidence."""
    from laicai.market.baostock_prediction_review import review_payload

    payload = review_payload()
    original_hash = "a578f1a17285842c2ef292c90b7c84da4386c3d682cd0e0cc87f9facf620cf9c"
    assert digest(payload) == original_hash
    return {"review_hash": original_hash, "payload": payload}


def reviewed_prediction():
    """Pure synthetic DTO after the original review; no source, DB or formal proof."""
    original = prediction()
    start = datetime(2026, 10, 26, 7, tzinfo=UTC)
    end = datetime(2026, 10, 28, 7, tzinfo=UTC)
    generated = start + timedelta(hours=1)
    resolved = {
        **original.resolved_target.model_dump(),
        "venue": "XSHG",
        "calendar_as_of": datetime(2026, 10, 1, tzinfo=UTC),
        "cutoff": start + timedelta(minutes=30),
        "start_date": start.date(),
        "end_date": end.date(),
        "start_close_at": start,
        "end_close_at": end,
    }
    return FrozenPrediction.model_validate(
        {
            **original.model_dump(),
            "instrument_id": "XSHG:510300",
            "data_mode": "real",
            "use_review": original_review_binding(),
            "data_as_of": start,
            "info_available_at": start + timedelta(minutes=15),
            "generated_at": generated,
            "recorded_at": generated + timedelta(seconds=1),
            "resolved_target": resolved,
            "valid_until": end,
            "action_not_before": generated,
        }
    )


def test_maturity_commits_the_complete_frozen_original_use_review(monkeypatch):
    from laicai.market import baostock_prediction_review, source_policy

    frozen = reviewed_prediction()
    original = frozen.model_dump(mode="json")
    monkeypatch.setattr(source_policy, "REAL_PREDICTION_APPROVALS", {})
    monkeypatch.setattr(baostock_prediction_review, "REVIEW_EVIDENCE_HASH", "f" * 64)
    monkeypatch.setattr(
        baostock_prediction_review,
        "review_payload",
        lambda: pytest.fail("Historical validation must not load today's review"),
    )
    parsed = FrozenPrediction.model_validate(original)
    result = evaluate_maturity(
        parsed,
        None,
        evaluated_at=parsed.generated_at + timedelta(seconds=2),
        evaluation_id="synthetic-original-use-review-evaluation",
    )
    assert result.prediction_hash == digest(original)
    assert parsed.model_dump(mode="json")["use_review"] == original["use_review"]
    changed = {**original, "use_review": None}
    assert digest(changed) != result.prediction_hash
    with pytest.raises((ValidationError, ValueError)):
        FrozenPrediction.model_validate(changed)


@pytest.mark.parametrize("level", ["envelope", "payload", "scope", "document"])
def test_hidden_review_permission_cannot_be_dropped_during_maturity_validation(level):
    frozen = reviewed_prediction()
    original = frozen.use_review
    if level == "envelope":
        review = original.model_copy(update={"unreviewed_permission": True})
    elif level == "payload":
        payload = original.payload.model_copy(update={"unreviewed_permission": True})
        review = original.model_copy(update={"payload": payload})
    elif level == "scope":
        scope = original.payload.scope.model_copy(update={"unreviewed_permission": True})
        review = original.model_copy(
            update={"payload": original.payload.model_copy(update={"scope": scope})}
        )
    else:
        documents = list(original.payload.documents)
        documents[0] = documents[0].model_copy(update={"unreviewed_permission": True})
        review = original.model_copy(
            update={"payload": original.payload.model_copy(update={"documents": tuple(documents)})}
        )
    corrupted = frozen.model_copy(update={"use_review": review})
    with pytest.raises(PredictionRejected, match="INVALID_INPUT_CONTRACT"):
        evaluate_maturity(
            corrupted,
            None,
            evaluated_at=frozen.generated_at + timedelta(seconds=2),
            evaluation_id="synthetic-hidden-review-permission",
        )


def price(close="101", **updates):
    frozen = prediction()
    end = frozen.valid_until
    values = {
        "evidence_id": "fixture-end-price",
        "instrument_id": frozen.instrument_id,
        "trading_date": frozen.resolved_target.end_date,
        "close_at": end,
        "completed_at": end,
        "available_at": end + timedelta(minutes=20),
        "recorded_at": end + timedelta(minutes=30),
        "close": close,
        "source_hash": "e" * 64,
    }
    values.update(updates)
    return PriceEvidence(**values)


def evaluate(frozen=None, evidence=None, **updates):
    frozen = frozen or prediction()
    arguments = {
        "evaluated_at": frozen.valid_until + timedelta(hours=1),
        "evaluation_id": "evaluation-1",
    }
    arguments.update(updates)
    return evaluate_maturity(frozen, evidence, **arguments)


def test_target_counts_calendar_sessions_across_weekends_and_explicit_holiday_gap():
    schedule = calendar()
    result = resolve_target(schedule, date(2026, 9, 25), prediction().generated_at, target())
    assert result.start_date == date(2026, 9, 25)
    assert result.end_date == date(2026, 10, 9)
    assert result.start_close_at == schedule.sessions[0].close_at
    assert result.end_close_at == schedule.sessions[2].close_at
    assert result.calendar_hash == digest(schedule)
    assert result.calendar_evidence_hash == schedule.evidence_hash


@pytest.mark.parametrize("value", [True, 1.0, "2", 0, 61])
def test_horizon_is_a_bounded_strict_integer(value):
    with pytest.raises(ValidationError):
        PredictionTarget(horizon_sessions=value, up_threshold="0.01", down_threshold="-0.01")


@pytest.mark.parametrize(
    "field,value",
    [
        ("up_threshold", True),
        ("up_threshold", 0.01),
        ("up_threshold", "NaN"),
        ("up_threshold", "Infinity"),
        ("up_threshold", "0"),
        ("up_threshold", "1.01"),
        ("up_threshold", "0.00000000001"),
        ("down_threshold", "0"),
        ("down_threshold", "-1.01"),
        ("down_threshold", "0.01"),
        ("price_basis", "adjusted"),
        ("return_basis", "account_nav"),
    ],
)
def test_target_rejects_invalid_values_and_non_price_target_bases(field, value):
    data = target().model_dump()
    data[field] = value
    with pytest.raises(ValidationError):
        PredictionTarget.model_validate(data)


@pytest.mark.parametrize(
    "change,code",
    [
        ({"verified": False}, "CALENDAR_UNVERIFIED"),
        ({"as_of": datetime(2026, 10, 1, tzinfo=UTC)}, "CALENDAR_NOT_YET_KNOWN"),
        ({"covered_start": date(2026, 9, 26)}, "CALENDAR_COVERAGE_INCOMPLETE"),
        ({"covered_end": date(2026, 9, 30)}, "SESSION_OUTSIDE_COVERAGE"),
        ({"timezone": "Unknown/Market"}, "CALENDAR_TIMEZONE_INVALID"),
    ],
)
def test_calendar_evidence_and_coverage_are_required(change, code):
    with pytest.raises(PredictionRejected, match=code):
        resolve_target(
            calendar().model_copy(update=change),
            date(2026, 9, 25),
            prediction().generated_at,
            target(),
        )


def test_all_calendar_entries_are_checked_not_only_the_target_window():
    schedule = calendar()
    for sessions in (
        tuple(reversed(schedule.sessions)),
        (*schedule.sessions, schedule.sessions[-1]),
    ):
        with pytest.raises(PredictionRejected, match="CALENDAR_ORDER_INVALID"):
            resolve_target(
                schedule.model_copy(update={"sessions": sessions}),
                date(2026, 9, 25),
                prediction().generated_at,
                target(),
            )
    wrong = schedule.sessions[-1].model_copy(
        update={"close_at": schedule.sessions[-1].close_at + timedelta(days=1)}
    )
    with pytest.raises(PredictionRejected, match="CALENDAR_SESSION_DATE_MISMATCH"):
        resolve_target(
            schedule.model_copy(update={"sessions": (*schedule.sessions[:-1], wrong)}),
            date(2026, 9, 25),
            prediction().generated_at,
            target(),
        )


def test_calendar_does_not_invent_future_sessions_or_use_incomplete_start_close():
    schedule = calendar()
    with pytest.raises(PredictionRejected, match="FUTURE_CALENDAR_INCOMPLETE"):
        resolve_target(schedule, date(2026, 10, 9), schedule.sessions[2].close_at, target())
    with pytest.raises(PredictionRejected, match="START_CLOSE_NOT_YET_COMPLETE"):
        resolve_target(
            schedule,
            date(2026, 9, 25),
            schedule.sessions[0].close_at - timedelta(seconds=1),
            target(),
        )
    with pytest.raises(PredictionRejected, match="DECISION_NOT_TRADING_DAY"):
        resolve_target(
            schedule, date(2026, 9, 26), prediction().generated_at + timedelta(days=1), target()
        )


@pytest.mark.parametrize(
    "close,direction,matched,change",
    [
        ("101", "bullish", True, "0.01"),
        ("99", "bearish", False, "-0.01"),
        ("100", "neutral", False, "0"),
        ("100.9999999999", "neutral", False, "0.009999999999"),
        ("99.0000000001", "neutral", False, "-0.009999999999"),
    ],
)
def test_inclusive_thresholds_classify_price_returns_not_account_weights(
    close, direction, matched, change
):
    result = evaluate(evidence=price(close))
    assert result.status == "evaluated"
    assert result.actual_direction == direction
    assert result.matched is matched
    assert result.price_return == D(change)
    assert result.start_close == 100
    assert result.end_close == D(close)


def test_pending_and_missing_are_separate_and_never_count_as_zero_return_or_failure():
    frozen = prediction()
    before = evaluate(frozen, evaluated_at=frozen.valid_until - timedelta(seconds=1))
    missing = evaluate(frozen, evaluated_at=frozen.valid_until)
    explicit_missing = evaluate(evidence=price(None, status="missing"))
    assert before.status == "pending" and before.reason_code == "TARGET_NOT_MATURED"
    assert missing.status == explicit_missing.status == "missing"
    for result in (before, missing, explicit_missing):
        assert result.price_return is result.actual_direction is result.matched is None


@pytest.mark.parametrize(
    "changes,reason",
    [
        ({"instrument_id": "TEST:OTHER"}, "EVIDENCE_INSTRUMENT_MISMATCH"),
        ({"trading_date": date(2026, 10, 12)}, "EVIDENCE_TARGET_MISMATCH"),
        ({"close_at": datetime(2026, 10, 9, 6, 59, tzinfo=UTC)}, "EVIDENCE_TARGET_MISMATCH"),
        ({"completed_at": datetime(2026, 10, 9, 6, 59, tzinfo=UTC)}, "EVIDENCE_TIME_ORDER_INVALID"),
        ({"available_at": datetime(2026, 10, 9, 6, 59, tzinfo=UTC)}, "EVIDENCE_TIME_ORDER_INVALID"),
        ({"recorded_at": datetime(2026, 10, 9, 7, 10, tzinfo=UTC)}, "EVIDENCE_TIME_ORDER_INVALID"),
        ({"price_basis": "adjusted"}, "EVIDENCE_PRICE_BASIS_MISMATCH"),
        ({"price_basis": "unknown"}, "EVIDENCE_PRICE_BASIS_MISMATCH"),
        ({"status": "anomalous"}, "EVIDENCE_REPORTED_ANOMALOUS"),
        ({"status": "missing"}, "EVIDENCE_STATUS_MISMATCH"),
        ({"close": "0"}, "END_PRICE_NOT_POSITIVE"),
        ({"close": "-1"}, "END_PRICE_NOT_POSITIVE"),
    ],
)
def test_anomalous_evidence_is_retained_by_hash_but_not_scored(changes, reason):
    result = evaluate(evidence=price(**changes))
    assert result.status == "anomalous" and result.reason_code == reason
    assert (
        result.price_return is result.actual_direction is result.matched is result.end_close is None
    )
    assert result.end_price_evidence_hash == digest(price(**changes))


@pytest.mark.parametrize("field", ["completed_at", "available_at", "recorded_at"])
def test_future_evidence_cannot_be_read_even_by_an_unmatured_evaluation(field):
    frozen = prediction()
    evidence = price(**{field: frozen.valid_until + timedelta(hours=2)})
    with pytest.raises(PredictionRejected, match="EVIDENCE_NOT_YET_AVAILABLE"):
        evaluate(frozen, evidence=evidence)
    with pytest.raises(PredictionRejected, match="EVIDENCE_NOT_YET_AVAILABLE"):
        evaluate(frozen, evidence=price(), evaluated_at=frozen.valid_until - timedelta(seconds=1))


@pytest.mark.parametrize(
    "changes",
    [
        {"data_mode": "real"},
        {"calendar_id": "another"},
        {"target_weight": D("0.8")},
        {"direction": "neutral"},
        {"start_close": D("0")},
        {"generated_at": datetime(2026, 9, 25, 7, 10, tzinfo=UTC)},
        {"recorded_at": datetime(2026, 9, 25, 7, 29, tzinfo=UTC)},
        {"action_not_before": datetime(2026, 9, 25, 7, 29, tzinfo=UTC)},
        {"valid_until": datetime(2026, 10, 12, 7, tzinfo=UTC)},
    ],
)
def test_prediction_time_context_and_long_only_weights_revalidated(changes):
    forged = prediction().model_copy(update=changes)
    with pytest.raises(PredictionRejected, match="INVALID_INPUT_CONTRACT"):
        evaluate(forged)


def test_formal_cannot_be_generated_after_maturity_but_backfill_keeps_actual_time():
    frozen = prediction()
    later = frozen.valid_until + timedelta(days=10)
    updates = {"generated_at": later, "recorded_at": later, "action_not_before": later}
    with pytest.raises(PredictionRejected, match="INVALID_INPUT_CONTRACT"):
        evaluate(frozen.model_copy(update=updates), evidence=price(), evaluated_at=later)
    backfill = frozen.model_copy(update={**updates, "kind": "backfill"})
    result = evaluate(backfill, evidence=price(), evaluated_at=later)
    assert result.status == "evaluated"
    assert backfill.generated_at == later
    with pytest.raises(PredictionRejected, match="EVALUATION_BEFORE_PREDICTION"):
        evaluate(frozen, evaluated_at=frozen.generated_at)


def test_model_copy_cannot_bypass_nested_threshold_precision_or_date_validation():
    frozen = prediction()
    target_copy = frozen.target.model_copy(update={"up_threshold": D("0.00000000001")})
    with pytest.raises(PredictionRejected, match="INVALID_INPUT_CONTRACT"):
        evaluate(frozen.model_copy(update={"target": target_copy}))
    wrong_venue = frozen.resolved_target.model_copy(update={"venue": "XSHG"})
    with pytest.raises(PredictionRejected, match="INVALID_INPUT_CONTRACT"):
        evaluate(frozen.model_copy(update={"resolved_target": wrong_venue}))
    with pytest.raises(PredictionRejected, match="AWARE_TIMESTAMP_REQUIRED"):
        evaluate(evaluated_at=datetime(2026, 10, 9))
    with pytest.raises(PredictionRejected, match="TRADING_DATE_REQUIRED"):
        resolve_target(calendar(), datetime(2026, 9, 25), frozen.generated_at, target())


def test_evaluation_versions_and_revisions_are_immutable_deterministic_and_traceable():
    frozen = prediction()
    original = frozen.model_dump(mode="json")
    first = evaluate(frozen, price("101"))
    revised_price = price("99", evidence_id="corrected-price", source_hash="f" * 64)
    revised = evaluate(
        frozen,
        revised_price,
        evaluation_id="evaluation-2",
        replaces_evaluation_id=first.evaluation_id,
        revision_reason="来源追加修订；原预测不变。",
    )
    assert first.matched is True and revised.matched is False
    assert first.prediction_hash == revised.prediction_hash == digest(frozen)
    assert first.report_hash != revised.report_hash
    assert frozen.model_dump(mode="json") == original
    assert evaluate(frozen, price("101")) == first
    with pytest.raises(ValidationError):
        first.status = "missing"
    for field in ("evaluation_code_hash", "schema_code_hash"):
        with pytest.raises(PredictionRejected, match="EVALUATION_VERSION_UNAVAILABLE"):
            evaluate(frozen.model_copy(update={field: "0" * 64}))
    for revision in (
        {"replaces_evaluation_id": "old"},
        {"revision_reason": "why"},
        {"replaces_evaluation_id": "evaluation-1", "revision_reason": "why"},
        {"replaces_evaluation_id": "old", "revision_reason": " "},
    ):
        with pytest.raises(PredictionRejected, match="REVISION_CONTEXT_REQUIRED"):
            evaluate(**revision)


def test_decimal_context_does_not_change_evaluation_and_json_uses_decimal_strings():
    frozen, evidence = prediction(), price("101")
    normal = evaluate(frozen, evidence)
    with localcontext() as context:
        context.prec = 2
        context.rounding = ROUND_DOWN
        changed = evaluate(frozen, evidence)
    assert normal == changed
    assert changed.model_dump(mode="json")["price_return"] == "0.01"
    assert PredictionTarget.model_validate_json(target().model_dump_json()) == target()


def test_observation_configuration_has_no_implicit_prediction_target():
    config = StrategyConfig(
        name="observation",
        hypothesis="An observation is not implicitly a forecast.",
        algorithm_id="dual-ma",
        instrument_ids=("TEST:TARGET",),
        parameters={"fast_period": 5, "slow_period": 20},
        minimum_history=20,
    )
    assert config.prediction_target is None
    declared = StrategyConfig.model_validate(
        {**config.model_dump(), "prediction_target": target().model_dump()}
    )
    assert declared.prediction_target == target()


@pytest.mark.parametrize(
    "value", [True, 1.1, "NaN", "Infinity", "1000000000000000000", "0.00000000001"]
)
def test_price_evidence_rejects_unsafe_decimal_values(value):
    with pytest.raises(ValidationError):
        price(value)


@pytest.mark.parametrize("direction,close", [("bearish", "99"), ("neutral", "100")])
def test_cash_only_direction_can_match_without_claiming_an_account_return(direction, close):
    frozen = prediction().model_copy(
        update={"direction": direction, "target_weight": D("0"), "cash_weight": D("1")}
    )
    result = evaluate(frozen, price(close))
    assert result.matched is True
    assert result.actual_direction == direction
    assert "account_return" not in result.model_dump()


def test_information_arriving_after_frozen_cutoff_cannot_enter_the_prediction():
    frozen = prediction()
    later = frozen.generated_at + timedelta(minutes=10)
    changed = frozen.model_copy(
        update={
            "info_available_at": later,
            "generated_at": later,
            "recorded_at": later,
            "action_not_before": later,
        }
    )
    with pytest.raises(PredictionRejected, match="INVALID_INPUT_CONTRACT"):
        evaluate(changed)
    with pytest.raises(PredictionRejected, match="REVISION_CONTEXT_REQUIRED"):
        evaluate(replaces_evaluation_id="old", revision_reason=3)


def test_public_decimal_serialization_never_uses_scientific_notation():
    tiny = PredictionTarget(
        horizon_sessions=2, up_threshold="0.0000000001", down_threshold="-0.0000000001"
    )
    assert tiny.model_dump(mode="json")["up_threshold"] == "0.0000000001"
    assert tiny.model_dump(mode="json")["down_threshold"] == "-0.0000000001"
    assert isinstance(tiny.model_dump(mode="python")["up_threshold"], Decimal)
    frozen = prediction().model_copy(
        update={
            "target": tiny,
            "start_close": D("0.0000000001"),
            "target_weight": D("0.0000000001"),
            "cash_weight": D("0.9999999999"),
        }
    )
    wire = frozen.model_dump(mode="json")
    assert wire["start_close"] == wire["target_weight"] == "0.0000000001"
    assert wire["cash_weight"] == "0.9999999999"
    assert FrozenPrediction.model_validate_json(frozen.model_dump_json()) == frozen
    large_start = prediction().model_copy(update={"start_close": D("1000000000")})
    measured = evaluate(large_start, price("1000000000.0000000001"))
    result = measured.model_dump(mode="json")
    assert result["start_close"] == "1000000000"
    assert result["end_close"] == "1000000000.0000000001"
    assert result["price_return"] == "0.0000000000000000001"
    pending = evaluate(evaluated_at=prediction().valid_until - timedelta(seconds=1)).model_dump(
        mode="json"
    )
    assert pending["end_close"] is pending["price_return"] is None
