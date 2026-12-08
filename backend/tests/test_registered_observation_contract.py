"""Pure, synthetic sealed-value boundaries; no live source or database writes."""

from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch
from uuid import uuid4

import pytest
from test_snapshot_pipeline import make_batch

from laicai.market import source_policy
from laicai.market.models import BarRevision, CalendarSnapshot, DataSnapshot, Observation
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    digest,
    prepare_batch,
    utc_string,
)
from laicai.research.strategies import registry
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.observation_contract import (
    CONTRACT_HASH,
    ObservationRejected,
    prepare_observation,
)
from laicai.research.strategies.schemas import StrategyConfig


def sealed_values(*, algorithm="dual-ma", minimum_history=20, decreasing=False, real=False):
    batch = make_batch()
    if decreasing:
        batch = batch.model_copy(
            update={
                "bars": tuple(
                    bar.model_copy(
                        update={
                            "open": Decimal(1000 - index),
                            "close": Decimal(1000 - index),
                            "low": Decimal(999 - index),
                            "high": Decimal(1001 - index),
                        }
                    )
                    for index, bar in enumerate(batch.bars)
                )
            }
        )
    if real:
        batch = batch.model_copy(
            update={
                "instrument_id": "XSHG:510300",
                "data_mode": "real",
                "source": batch.source.model_copy(
                    update=dict.fromkeys(
                        (
                            "identity_verified",
                            "usage_verified",
                            "units_verified",
                            "completion_verified",
                        ),
                        True,
                    )
                ),
                "calendar": batch.calendar.model_copy(update={"venue": "XSHG"}),
            }
        )
    # Synthetic real-mode metadata is explicitly approved only while constructing
    # the sealed values. Tests must separately approve consumption below.
    with (
        patch.object(
            source_policy,
            "REAL_SOURCE_APPROVALS",
            {batch.source.source_id: batch.source.evidence_hash},
        ),
        patch.object(
            source_policy,
            "REAL_CALENDAR_APPROVALS",
            {batch.calendar.calendar_id: batch.calendar.evidence_hash},
        ),
    ):
        prepared = prepare_batch(batch)
    calendar = batch.calendar
    calendar_row = CalendarSnapshot(
        id=prepared.calendar_hash,
        venue=calendar.venue,
        timezone=calendar.timezone,
        data_mode=batch.data_mode,
        covered_start=calendar.covered_start,
        covered_end=calendar.covered_end,
        as_of=calendar.as_of,
        verified=calendar.verified,
        sessions=[item.model_dump(mode="json") for item in calendar.sessions],
        evidence=calendar.model_dump(mode="json", exclude={"sessions"}),
    )
    bars = [
        BarRevision(
            id=digest({"instrument": batch.instrument_id, "bar": content_hash}),
            instrument_id=batch.instrument_id,
            data_mode=batch.data_mode,
            **bar.model_dump(exclude={"is_complete"}),
            content_hash=content_hash,
            source_id=batch.source.source_id,
            source_evidence=batch.source.model_dump(mode="json"),
            normalization_version=batch.source.normalization_version,
            price_basis=batch.source.price_basis,
            currency=batch.source.currency,
            volume_unit=batch.source.volume_unit,
        )
        for bar, content_hash in zip(batch.bars, prepared.bar_hashes, strict=True)
    ]
    input_hash = digest(
        {
            "bars": [bar.id for bar in bars],
            "calendar": calendar_row.id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    snapshot = DataSnapshot(
        id=digest({"input_hash": input_hash, "cutoff": utc_string(batch.cutoff)}),
        instrument_id=batch.instrument_id,
        calendar_id=calendar_row.id,
        data_mode=batch.data_mode,
        decision_date=batch.decision_date,
        cutoff=batch.cutoff,
        input_hash=input_hash,
        quality={"status": "valid", "sample_count": len(bars), "price_basis": "unadjusted"},
    )
    original = Observation(
        id=digest({"input_hash": input_hash, "instrument": batch.instrument_id, "kind": "formal"}),
        instrument_id=batch.instrument_id,
        strategy_version_id=STRATEGY_ID,
        snapshot_id=snapshot.id,
        input_hash=input_hash,
        decision_date=batch.decision_date,
        observed_at=batch.cutoff + timedelta(seconds=1),
        kind="formal",
        status="bullish",
        run_id=str(uuid4()),
        attempt=1,
    )
    config = StrategyConfig(
        name="合成观察",
        hypothesis="合成值只验证契约边界",
        algorithm_id=algorithm,
        instrument_ids=(batch.instrument_id,),
        minimum_history=minimum_history,
        parameters={"fast_period": 5, "slow_period": 20}
        if algorithm == "dual-ma"
        else {"lookback": 19, "threshold_ratio": "0.01"},
    )
    release = StrategyRelease(
        id=str(uuid4()),
        draft_id=str(uuid4()),
        draft_revision=1,
        version=1,
        strategy_version_id="strategy:" + str(uuid4()) + ":v1",
        config=config.model_dump(mode="json"),
        config_hash=digest(config.model_dump(mode="json")),
        code_hash=registry.CODE_HASH,
        published_at=batch.cutoff - timedelta(days=1),
    )
    return release, snapshot, original, calendar_row, bars


def calculate(values, *, kind="formal", generated_at=None):
    return prepare_observation(
        *values, kind=kind, generated_at=generated_at or values[1].cutoff + timedelta(seconds=2)
    ).values()


def test_parameterized_ma_has_exact_metrics_weights_and_frozen_input_references():
    values = sealed_values()
    result = calculate(values)
    assert result["status"] == "valid" and result["direction"] == "bullish"
    assert result["target_weight"] == Decimal("0.9") and result["cash_weight"] == Decimal("0.1")
    assert [metric["value"] for metric in result["metrics"]] == ["128", "120.5"]
    assert (
        result["config_hash"] == values[0].config_hash and result["contract_hash"] == CONTRACT_HASH
    )
    assert result["input_refs"]["bar_ids"] == [bar.id for bar in values[-1]]
    assert result["input_refs"]["cutoff"] == utc_string(values[1].cutoff)
    assert result["generated_at"] > values[1].cutoff
    assert result["valid_until"] == values[1].cutoff + timedelta(hours=23)
    assert "recorded_at" not in result and "run_id" not in result


def test_momentum_can_be_bearish_without_changing_market_ma_contract():
    result = calculate(sealed_values(algorithm="price-momentum", decreasing=True))
    assert result["direction"] == "bearish"
    assert result["target_weight"] == 0 and result["cash_weight"] == 1
    assert Decimal(result["metrics"][0]["value"]) < 0
    assert result["metrics"][0]["unit"] == "ratio"


def test_insufficient_history_is_not_neutral_and_has_no_synthetic_cash_allocation():
    result = calculate(sealed_values(minimum_history=5000))
    assert result["status"] == "insufficient" and result["reason_code"] == "INSUFFICIENT_SAMPLES"
    assert result["direction"] is result["target_weight"] is result["cash_weight"] is None
    assert result["metrics"] == []


@pytest.mark.parametrize("delta", [timedelta(minutes=90), timedelta(hours=5)])
def test_initialization_cannot_preempt_today_formal_window(delta):
    values = sealed_values()
    with pytest.raises(ObservationRejected, match="FORMAL_WINDOW_REQUIRES_FORMAL"):
        calculate(values, kind="initialization", generated_at=values[1].cutoff + delta)


def test_late_initialization_uses_actual_time_and_never_becomes_formal():
    values = sealed_values()
    generated_at = values[1].cutoff + timedelta(hours=6)
    result = calculate(values, kind="initialization", generated_at=generated_at)
    assert result["kind"] == "initialization" and result["generated_at"] == generated_at
    with pytest.raises(ObservationRejected, match="OUTSIDE_FORMAL_WINDOW"):
        calculate(values, generated_at=generated_at)


@pytest.mark.parametrize("kind", ["backfill", "revision", "", None])
def test_registered_live_path_does_not_promote_research_kinds(kind):
    with pytest.raises(ObservationRejected, match="OBSERVATION_KIND_INVALID"):
        calculate(sealed_values(), kind=kind)


@pytest.mark.parametrize("kind", ["initialization", "backfill", "revision"])
def test_nonformal_source_cannot_authorize_formal_registered_output(kind):
    values = sealed_values()
    values[2].kind = kind
    with pytest.raises(ObservationRejected):
        calculate(values)


@pytest.mark.parametrize(
    "object_index,field,value,code",
    [
        (0, "config_hash", "f" * 64, "RELEASE_CONFIG_HASH_MISMATCH"),
        (0, "code_hash", "f" * 64, "RELEASE_CODE_HASH_MISMATCH"),
        (1, "calendar_id", "f" * 64, "SEALED_INPUT_MISMATCH"),
        (1, "instrument_id", "TEST:OTHER", "INSTRUMENT_MISMATCH"),
        (1, "data_mode", "real", "INPUT_MODE_MISMATCH"),
        (2, "status", "unavailable", "SEALED_INPUT_MISMATCH"),
        (2, "strategy_version_id", "strategy:another:v1", "SEALED_INPUT_MISMATCH"),
        (2, "input_hash", "f" * 64, "SEALED_INPUT_MISMATCH"),
        (3, "verified", False, "CALENDAR_BINDING_MISMATCH"),
        (3, "id", "f" * 64, "SEALED_INPUT_MISMATCH"),
    ],
)
def test_frozen_identity_and_approval_bindings_are_not_inferred(object_index, field, value, code):
    values = sealed_values()
    setattr(values[object_index], field, value)
    with pytest.raises(ObservationRejected, match=code):
        calculate(values)


def test_naive_future_and_old_snapshot_clocks_are_rejected():
    values = sealed_values()
    with pytest.raises(ObservationRejected, match="NAIVE_TIME"):
        calculate(values, generated_at=values[1].cutoff.replace(tzinfo=None))
    with pytest.raises(ObservationRejected, match="FUTURE_INPUT"):
        calculate(values, generated_at=values[1].cutoff)
    with pytest.raises(ObservationRejected, match="HISTORICAL_INPUT_NOT_CURRENT"):
        calculate(values, kind="initialization", generated_at=values[1].cutoff + timedelta(days=1))


@pytest.mark.parametrize(
    "mutation,code",
    [
        ("count", "SNAPSHOT_MEMBERSHIP_INVALID"),
        ("gap", "TRADING_DAY_GAP"),
        ("order", "TRADING_DAY_GAP"),
        ("future", "FUTURE_OR_INCOMPLETE_INPUT"),
        ("close", "BAR_HASH_MISMATCH"),
        ("id", "BAR_HASH_MISMATCH"),
        ("source", "SOURCE_BINDING_MISMATCH"),
        ("mode", "INPUT_MODE_MISMATCH"),
    ],
)
def test_exact_sealed_members_and_receipts_are_required(mutation, code):
    values = sealed_values()
    bars = values[-1]
    if mutation == "count":
        bars.pop()
    elif mutation == "gap":
        bars[0].trading_date += timedelta(days=1)
    elif mutation == "order":
        bars.reverse()
    elif mutation == "future":
        bars[0].received_at = values[1].cutoff + timedelta(seconds=1)
    elif mutation == "close":
        bars[0].close += Decimal("0.1")
    elif mutation == "id":
        bars[0].id = "f" * 64
    elif mutation == "source":
        bars[0].source_id = "unreviewed-source"
    elif mutation == "mode":
        bars[0].data_mode = "real"
    with pytest.raises(ObservationRejected, match=code):
        calculate(values)


def test_source_and_calendar_allowlists_remain_required_for_real_mode(monkeypatch):
    # No self-reported flag can grant live permission; no network or real DB is involved.
    values = sealed_values()
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {})
    monkeypatch.setattr(source_policy, "REAL_CALENDAR_APPROVALS", {})
    result = calculate(values)
    assert result["data_mode"] == "fixture"
    # Mixed-mode identity is rejected before any algorithm runs.
    values[1].data_mode = "real"
    with pytest.raises(ObservationRejected, match="INPUT_MODE_MISMATCH"):
        calculate(values)


@pytest.mark.parametrize("approval", [None, True, "wrong-hash", "f" * 64])
def test_real_sources_need_exact_independent_research_approval(monkeypatch, approval):
    values = sealed_values(real=True)
    monkeypatch.setattr(source_policy, "REAL_CALENDAR_APPROVALS", {"synthetic-calendar": "b" * 64})
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {"synthetic-unit-source": approval})
    with pytest.raises(ObservationRejected, match="SOURCE_NOT_VERIFIED"):
        calculate(values)


def test_real_calendar_permission_does_not_follow_source_permission(monkeypatch):
    values = sealed_values(real=True)
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {"synthetic-unit-source": "a" * 64})
    monkeypatch.setattr(source_policy, "REAL_CALENDAR_APPROVALS", {})
    with pytest.raises(ObservationRejected, match="CALENDAR_NOT_APPROVED"):
        calculate(values)
    monkeypatch.setattr(source_policy, "REAL_CALENDAR_APPROVALS", {"synthetic-calendar": "b" * 64})
    assert calculate(values)["data_mode"] == "real"
