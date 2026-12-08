"""Version boundaries, sampled-price display and immutable event reconstruction."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from laicai.market import intraday_service as service
from laicai.market.intraday_contract import RuleView, RuntimeEnvelope, SourceQuote
from laicai.market.intraday_models import IntradayQuote, IntradayRule
from laicai.market.intraday_time import (
    LEGACY_POLICY,
    SNAPSHOT_POLICY,
    admitted_at_receipt,
    comparable,
)
from laicai.market.intraday_views import empty, legacy_view, snapshot_view

NOW = datetime(2026, 11, 24, 2, 0, tzinfo=UTC)


def fact(price, seconds):
    at = NOW + timedelta(seconds=seconds)
    quote = SourceQuote(
        instrument_id="TEST:POLICY",
        name="合成快照",
        price=price,
        previous_close=None,
        quote_at=at,
        market_status="trading",
    )
    return IntradayQuote(
        id=service._quote_id("a" * 64, "test-source", quote),
        source_key="a" * 64,
        source_id="test-source",
        instrument_id=quote.instrument_id,
        quote_at=at,
        received_at=at,
        payload=quote.model_dump(mode="json"),
    )


@pytest.mark.parametrize("seconds,expected", [(300, True), (330, True), (331, False)])
def test_new_receipt_gap_is_independent_of_source_age(seconds, expected):
    at = NOW + timedelta(seconds=seconds)
    assert comparable(NOW, NOW, at, at, SNAPSHOT_POLICY) is expected
    assert comparable(NOW, NOW, at, at, LEGACY_POLICY) is False
    assert admitted_at_receipt(NOW, NOW + timedelta(seconds=179))
    assert not admitted_at_receipt(NOW, NOW + timedelta(seconds=180))


def test_five_minute_display_does_not_extend_source_freshness():
    quote = fact("10", 0)
    runtime = SimpleNamespace(
        checked_at=NOW, status="ready", source_id="test-source", last_error_code=None
    )
    envelope = RuntimeEnvelope(
        quote_ids=(quote.id,),
        last_success_at=NOW,
        next_expected_check_at=NOW + timedelta(seconds=300),
    )
    checked = NOW + timedelta(seconds=240)
    result = snapshot_view(
        empty(checked), [quote], runtime, envelope, checked, service._admit_quote
    )
    assert result["instruments"][0]["availability"] == "snapshot"
    assert result["instruments"][0]["last_price"] == "10"
    assert result["fresh_until"] == (NOW + timedelta(seconds=180)).isoformat()
    assert result["snapshot_expires_at"] == (NOW + timedelta(seconds=330)).isoformat()
    legacy = legacy_view(
        empty(checked, legacy=True), [quote], runtime, checked, service._admit_quote
    )
    assert legacy["instruments"][0]["last_price"] is None
    assert legacy["quote_status"] == "stale"


def test_new_policy_is_explicit_in_runtime_envelope():
    with pytest.raises(ValidationError):
        RuntimeEnvelope(
            time_policy="unknown",
            quote_ids=(),
            last_success_at=None,
            next_expected_check_at=NOW,
        )
    with pytest.raises(ValidationError):
        RuntimeEnvelope(
            quote_ids=("a" * 64, "a" * 64),
            last_success_at=NOW,
            next_expected_check_at=NOW + timedelta(seconds=300),
        )


@pytest.mark.parametrize("gap", [60, 300])
def test_old_event_never_inherits_new_comparison_policy(gap):
    previous, current = fact("9", 0), fact("11", gap)
    rule = IntradayRule(
        id=str(uuid4()),
        version=1,
        instrument_id="TEST:POLICY",
        enabled=True,
        created_at=NOW - timedelta(seconds=1),
        updated_at=NOW - timedelta(seconds=1),
        payload={
            "instrument_id": "TEST:POLICY",
            "side": "buy",
            "direction": "cross_above",
            "threshold": "10",
        },
        last_quote_id=previous.id,
    )
    event = service._event(
        rule, service._admit_quote(current), current, previous, current.received_at
    )
    quotes, rules = {previous.id: previous, current.id: current}, {rule.id: rule}
    versions = {(rule.id, 1): RuleView.model_validate(service._rule_dto(rule))}
    result = service._admit_event(event, quotes, rules, versions, current.received_at)
    assert result["time_policy"] == SNAPSHOT_POLICY
    event.payload = {key: value for key, value in event.payload.items() if key != "time_policy"}
    if gap == 60:
        legacy = service._admit_event(event, quotes, rules, versions, current.received_at)
        assert "time_policy" not in legacy
    else:
        with pytest.raises(service.IntradayRejected, match="INTRADAY_SAVED_EVENT_INVALID"):
            service._admit_event(event, quotes, rules, versions, current.received_at)
