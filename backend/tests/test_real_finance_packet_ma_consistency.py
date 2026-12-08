"""Synthetic fixed-rule counterexamples only; no DB, source IO or finance approval."""

import copy
from decimal import ROUND_DOWN, ROUND_UP, Decimal, localcontext

import pytest
from real_finance_packet_test_inputs import synthetic_closed_inputs
from test_real_finance_packet_contract import inputs as inputs
from test_real_finance_packet_read import SyntheticSession, _fixed

from laicai.execution import real_finance_packet_contract as packet
from laicai.execution import real_session_close_projection as close
from laicai.research.pipeline import digest, utc_string


def equal_price_inputs(inputs):
    """Reseal synthetic original inputs, never alter an original DB publication."""
    originals = synthetic_closed_inputs()
    for _, bar in originals["ordered_bars"]:
        bar.update(open="100", high="101", low="99", close="100", turnover="10000000")
        admitted = close.OriginalBar.model_validate_json(close._bytes(bar))
        bar["content_hash"] = close.original_bar_content_hash(admitted)
        bar["id"] = digest({"instrument": "XSHG:510300", "bar": bar["content_hash"]})
    snapshot = originals["snapshot"]
    snapshot["input_hash"] = digest(
        {
            "bars": [bar["id"] for _, bar in originals["ordered_bars"]],
            "calendar": originals["sealed_calendar"]["id"],
            "strategy": originals["source_strategy"]["id"],
            "strategy_code": originals["source_strategy"]["code_hash"],
            "decision_date": snapshot["decision_date"],
        }
    )
    snapshot["id"] = digest(
        {
            "input_hash": snapshot["input_hash"],
            "cutoff": utc_string(inputs["projection"].snapshot.cutoff),
        }
    )
    result = copy.deepcopy(inputs)
    result["projection"] = close.build_projection(**originals)
    result["view_context"] = f"v1:{snapshot['id']}:none:41"
    publication = result["publication"]
    publication.update(
        snapshot_id=snapshot["id"],
        input_hash=snapshot["input_hash"],
        ma5="100.00000000000000000000",
        ma20="100.00000000000000000000",
        status="neutral",
    )
    publication["id"] = digest(
        {
            "input_hash": snapshot["input_hash"],
            "instrument": "XSHG:510300",
            "kind": publication["kind"],
        }
    )
    return result


def test_complete_21_row_input_uses_existing_last_5_and_20_rule(inputs, monkeypatch):
    calls = []
    original = packet.observe_trend

    def witnessed(bars, **kwargs):
        calls.append((bars, kwargs))
        return original(bars, **kwargs)

    monkeypatch.setattr(packet, "observe_trend", witnessed)
    value = packet.build_candidate(**inputs)
    assert len(calls) == 1
    bars, arguments = calls[0]
    assert len(bars) == len(arguments["expected_trading_dates"]) == 21
    assert bars[0].trading_date == inputs["projection"].rows[0].bar.trading_date
    assert value.source_publication.ma5 == Decimal("119")
    assert value.source_publication.ma20 == Decimal("111.5")
    assert value.source_publication.status == "bullish"
    assert value.source_publication.id == inputs["publication"]["id"]
    assert value.source_publication.kind == inputs["publication"]["kind"]
    assert value.source_strategy.code_hash == inputs["source_strategy"]["code_hash"]
    assert value.use_limits.financial_use == "not_approved_by_packet"


@pytest.mark.parametrize(
    "field,value",
    [
        ("ma5", "1"),
        ("ma20", "1"),
        ("ma20", "111.50000000000000000001"),
        ("status", "neutral"),
        ("reason_code", "UNVERIFIED_RESULT"),
    ],
)
def test_original_result_must_equal_declared_fixed_rule(inputs, field, value):
    unchanged_id = inputs["publication"]["id"]
    inputs["publication"][field] = value
    with pytest.raises(packet.PacketRejected):
        packet.build_candidate(**inputs)
    assert inputs["publication"]["id"] == unchanged_id


@pytest.mark.parametrize(
    "field,value", [("ma5", Decimal("1")), ("ma20", Decimal("1")), ("status", "neutral")]
)
def test_reader_rejects_bad_newest_ma_without_fallback(inputs, field, value):
    session = SyntheticSession(inputs)
    setattr(session.publisher, field, value)
    with pytest.raises(ValueError):
        _fixed(session, inputs)
    assert session.publication_reads == 1


def test_equal_ma_is_neutral_and_never_bullish(inputs):
    flat = equal_price_inputs(inputs)
    value = packet.build_candidate(**flat)
    assert value.source_publication.ma5 == value.source_publication.ma20 == Decimal("100")
    assert value.source_publication.status == "neutral"
    flat["publication"]["status"] = "bullish"
    with pytest.raises(packet.PacketRejected):
        packet.build_candidate(**flat)


def test_shallow_publication_copy_is_revalidated_at_each_public_boundary(inputs):
    value = packet.build_candidate(**inputs)
    changed = value.model_copy(
        update={
            "source_publication": value.source_publication.model_copy(update={"ma5": Decimal("1")})
        }
    )
    for admit in (packet.admit_candidate, packet.candidate_bytes, packet.candidate_id):
        with pytest.raises(packet.PacketRejected):
            admit(changed)


def test_bad_oldest_member_outside_ma_window_still_rejects(inputs):
    value = packet.build_candidate(**inputs)
    first = value.close_projection.rows[0]
    bad_bar = first.bar.model_copy(update={"content_hash": "a" * 64})
    changed_projection = value.close_projection.model_copy(
        update={
            "rows": (first.model_copy(update={"bar": bad_bar}), *value.close_projection.rows[1:])
        }
    )
    with pytest.raises(packet.PacketRejected):
        packet.admit_candidate(value.model_copy(update={"close_projection": changed_projection}))


@pytest.mark.parametrize("precision", [1, 2, 7])
@pytest.mark.parametrize("rounding", [ROUND_DOWN, ROUND_UP])
def test_existing_exact_decimal_rule_ignores_ambient_context(inputs, precision, rounding):
    expected = packet.build_candidate(**inputs)
    expected_id = packet.candidate_id(expected)
    with localcontext() as context:
        context.prec = precision
        context.rounding = rounding
        actual = packet.build_candidate(**inputs)
        assert actual.source_publication.ma5 == Decimal("119")
        assert actual.source_publication.ma20 == Decimal("111.5")
        assert packet.candidate_id(actual) == expected_id
        inputs["publication"]["ma5"] = "1"
        with pytest.raises(packet.PacketRejected):
            packet.build_candidate(**inputs)
