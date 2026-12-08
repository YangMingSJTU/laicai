"""New explicit clock authority never rewrites a legacy fact or its deadline."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from laicai.market import intraday_service as service
from laicai.market.intraday_contract import (
    IntradayRejected,
    RuleView,
    RuntimeEnvelope,
    SourceBatch,
    SourceQuote,
    is_fresh,
)
from laicai.market.intraday_models import IntradayQuote, IntradayRule
from laicai.market.intraday_time import (
    SKEW_CLOCK_POLICY,
    SKEW_POLICY,
    SNAPSHOT_POLICY,
    clock_admitted,
    source_deadline,
)
from laicai.market.intraday_views import activate, empty, snapshot_view

NOW = datetime(2026, 12, 8, 2, 0, tzinfo=UTC)


def quote_fact(price="10", *, receipt=0, skew=0, policy=SKEW_CLOCK_POLICY, status="trading"):
    received = NOW + timedelta(seconds=receipt)
    quote = SourceQuote(
        instrument_id="TEST:CLOCK",
        name="合成时间边界",
        price=price,
        previous_close="9",
        quote_at=received + timedelta(seconds=skew),
        market_status=status,
    )
    return IntradayQuote(
        id=service._quote_id("a" * 64, "test-clock", quote, policy),
        source_key="a" * 64,
        source_id="test-clock",
        instrument_id=quote.instrument_id,
        quote_at=quote.quote_at,
        received_at=received,
        payload=quote.model_dump(mode="json"),
        clock_policy=policy,
    )


def source_payload(version=2):
    quote = service._admit_quote(quote_fact())
    value = {
        "contract": f"intraday-quotes/v{version}",
        "source_id": "test-clock",
        "quotes": [quote.model_dump(mode="json")],
    }
    if version == 2:
        value["clock_policy"] = SKEW_CLOCK_POLICY
    return value


@pytest.mark.parametrize("skew,allowed", [(0, True), (60, True), (60.000001, False)])
def test_sixty_seconds_inclusive_but_no_microsecond_extension(skew, allowed):
    fact = quote_fact(skew=skew)
    assert clock_admitted(fact.quote_at, fact.received_at, fact.clock_policy) is allowed
    if allowed:
        assert service._admit_quote(fact).quote_at == fact.quote_at
    else:
        with pytest.raises(IntradayRejected, match="INTRADAY_SAVED_FACT_INVALID"):
            service._admit_quote(fact)


def test_source_policy_requires_new_closed_version_and_never_optional_authority():
    old, new = source_payload(1), source_payload(2)
    assert SourceBatch.model_validate(old).clock_policy is None
    assert SourceBatch.model_validate(new).clock_policy == SKEW_CLOCK_POLICY
    for bad in [
        dict(old, clock_policy=None),
        dict(old, clock_policy=SKEW_CLOCK_POLICY),
        {k: v for k, v in new.items() if k != "clock_policy"},
        dict(new, clock_policy=None),
        dict(new, clock_policy="unknown"),
    ]:
        with pytest.raises(ValidationError):
            SourceBatch.model_validate(bad)


def test_legacy_hash_and_future_rejection_are_unchanged():
    old = quote_fact(policy=None)
    quote = service._admit_quote(old)
    assert old.id == service.digest(
        {
            "source_key": old.source_key,
            "source_id": old.source_id,
            "quote": quote.model_dump(mode="json"),
        }
    )
    assert old.id != service._quote_id(old.source_key, old.source_id, quote, SKEW_CLOCK_POLICY)
    old.clock_policy = SKEW_CLOCK_POLICY
    with pytest.raises(IntradayRejected, match="INTRADAY_SAVED_FACT_INVALID"):
        service._admit_quote(old)  # Policy is part of a new fact's seal.
    with pytest.raises(IntradayRejected, match="INTRADAY_SAVED_FACT_INVALID"):
        service._admit_quote(quote_fact(policy=None, skew=0.000001))


def test_min_anchor_never_gives_a_future_quote_more_candidate_life():
    fact = quote_fact(skew=60)
    deadline = NOW + timedelta(seconds=180)
    assert source_deadline(fact.quote_at, fact.received_at, fact.clock_policy) == deadline
    assert is_fresh(fact.quote_at, fact.received_at, NOW, fact.clock_policy)
    assert is_fresh(
        fact.quote_at, fact.received_at, deadline - timedelta(microseconds=1), fact.clock_policy
    )
    assert not is_fresh(fact.quote_at, fact.received_at, deadline, fact.clock_policy)
    assert not is_fresh(fact.quote_at, fact.received_at, NOW)  # Frozen old semantics.
    assert source_deadline(NOW - timedelta(seconds=179), NOW, SKEW_CLOCK_POLICY) == NOW + timedelta(
        seconds=1
    )


@pytest.mark.parametrize(
    "error,retained",
    [
        ("INTRADAY_SOURCE_CLOCK_INVALID", True),
        ("INTRADAY_SOURCE_UNAVAILABLE", True),
        ("INTRADAY_SOURCE_RATE_LIMITED", True),
        ("INTRADAY_SOURCE_STALE", True),
        ("INTRADAY_SOURCE_DENIED", False),
        ("INTRADAY_SOURCE_INVALID", False),
    ],
)
def test_failed_read_withdraws_current_but_only_admits_allowed_last_known(error, retained):
    fact = quote_fact(skew=60)
    runtime = SimpleNamespace(status="unavailable", source_id="test-clock", last_error_code=error)
    envelope = RuntimeEnvelope(
        quote_ids=(fact.id,),
        last_success_at=NOW,
        next_expected_check_at=NOW + timedelta(seconds=300),
    )
    result = snapshot_view(
        empty(NOW + timedelta(seconds=500)),
        [fact],
        runtime,
        envelope,
        NOW + timedelta(seconds=500),
        service._admit_quote,
    )
    instrument = result["instruments"][0]
    assert result["contract"] == "intraday-monitor/v3"
    assert result["max_future_skew_seconds"] == 60
    assert instrument["last_price"] is None and instrument["previous_close"] is None
    history = instrument["last_known_quote"]
    assert (history is not None) is retained
    if history is not None:
        assert history["quote_at"] == fact.quote_at.isoformat()
        assert history["received_at"] == fact.received_at.isoformat()
        assert history["price"] == "10" and history["source_id"] == "test-clock"
        assert history["fresh_until"] == (NOW + timedelta(seconds=180)).isoformat()
        assert history["snapshot_expires_at"] == (NOW + timedelta(seconds=330)).isoformat()


def test_closed_last_known_is_reference_without_current_value_or_changed_clock():
    fact = quote_fact(skew=-3600, status="closed")
    runtime = SimpleNamespace(status="ready", source_id="test-clock", last_error_code=None)
    envelope = RuntimeEnvelope(
        quote_ids=(fact.id,),
        last_success_at=NOW,
        next_expected_check_at=NOW + timedelta(seconds=300),
    )
    result = snapshot_view(empty(NOW), [fact], runtime, envelope, NOW, service._admit_quote)
    item = result["instruments"][0]
    assert item["availability"] == "closed" and item["last_price"] is None
    assert item["last_known_quote"]["quote_at"] == fact.quote_at.isoformat()
    assert item["last_known_quote"]["price"] == "10"


def event_fixture(*, policy=SKEW_CLOCK_POLICY, skew=60):
    previous = quote_fact("9", policy=policy, skew=skew)
    current = quote_fact("11", receipt=300, policy=policy, skew=skew)
    rule = IntradayRule(
        id=str(uuid4()),
        version=1,
        instrument_id=previous.instrument_id,
        enabled=True,
        created_at=NOW - timedelta(seconds=1),
        updated_at=NOW - timedelta(seconds=1),
        payload={
            "instrument_id": previous.instrument_id,
            "side": "buy",
            "direction": "cross_above",
            "threshold": "10",
        },
        last_quote_id=previous.id,
    )
    event = service._event(
        rule, service._admit_quote(current), current, previous, current.received_at
    )
    quotes = {previous.id: previous, current.id: current}
    versions = {(rule.id, 1): RuleView.model_validate(service._rule_dto(rule))}
    return previous, current, rule, event, quotes, versions


def test_new_event_freezes_min_deadline_and_remains_unchanged_at_expiry():
    previous, current, rule, event, quotes, versions = event_fixture()
    admitted = service._admit_event(event, quotes, {rule.id: rule}, versions, current.received_at)
    assert admitted["time_policy"] == SKEW_POLICY
    assert admitted["valid_until"] == (NOW + timedelta(seconds=480)).isoformat()
    assert admitted["quote_at"] == (NOW + timedelta(seconds=360)).isoformat()
    event.payload["valid_until"] = (NOW + timedelta(seconds=540)).isoformat()
    with pytest.raises(IntradayRejected, match="INTRADAY_SAVED_EVENT_INVALID"):
        service._admit_event(event, quotes, {rule.id: rule}, versions, current.received_at)


def test_old_event_policy_deadline_remains_frozen_and_new_policy_cannot_backdate_rule():
    previous, current, rule, event, quotes, versions = event_fixture(policy=None, skew=0)
    assert event.payload["time_policy"] == SNAPSHOT_POLICY
    assert (
        service._admit_event(event, quotes, {rule.id: rule}, versions, current.received_at)[
            "valid_until"
        ]
        == (current.quote_at + timedelta(seconds=180)).isoformat()
    )
    event.payload["time_policy"] = SKEW_POLICY
    with pytest.raises(IntradayRejected, match="INTRADAY_SAVED_EVENT_INVALID"):
        service._admit_event(event, quotes, {rule.id: rule}, versions, current.received_at)
    previous, current, rule, event, quotes, versions = event_fixture()
    event.payload["time_policy"] = SNAPSHOT_POLICY
    with pytest.raises(IntradayRejected, match="INTRADAY_SAVED_EVENT_INVALID"):
        service._admit_event(event, quotes, {rule.id: rule}, versions, current.received_at)


def test_candidate_active_stops_at_min_deadline_even_when_quote_clock_is_ahead():
    previous, current, rule, event, quotes, versions = event_fixture()
    runtime = SimpleNamespace(
        status="ready",
        source_id=current.source_id,
        source_key=current.source_key,
        last_error_code=None,
    )
    for seconds, expected in [(479, True), (480, False)]:
        now = NOW + timedelta(seconds=seconds)
        envelope = RuntimeEnvelope(
            quote_ids=(current.id,),
            last_success_at=current.received_at,
            next_expected_check_at=current.received_at + timedelta(seconds=300),
        )
        result = snapshot_view(empty(now), [current], runtime, envelope, now, service._admit_quote)
        result["alerts"] = [
            dict(service._admit_event(event, quotes, {rule.id: rule}, versions, now), active=False)
        ]
        result = activate(
            result, [current], runtime, quotes, {rule.id: rule}, now, service._admit_quote
        )
        assert result["alerts"][0]["active"] is expected


def test_runtime_contract_does_not_reinterpret_old_envelope():
    old = RuntimeEnvelope(quote_ids=(), last_success_at=None, next_expected_check_at=NOW)
    assert old.contract == "intraday-runtime/v2" and old.time_policy == SNAPSHOT_POLICY
    with pytest.raises(ValidationError):
        RuntimeEnvelope(
            contract="intraday-runtime/v3",
            quote_ids=(),
            last_success_at=None,
            next_expected_check_at=NOW,
        )


def test_source_ahead_does_not_reclassify_a_pre_rule_receipt_as_a_baseline():
    previous, current, rule, _, quotes, _ = event_fixture()
    rule.updated_at = NOW + timedelta(seconds=30)  # receipt0 < rule30 < source60
    event = service._event(
        rule, service._admit_quote(current), current, previous, current.received_at
    )
    versions = {(rule.id, 1): RuleView.model_validate(service._rule_dto(rule))}
    with pytest.raises(IntradayRejected, match="INTRADAY_SAVED_EVENT_INVALID"):
        service._admit_event(event, quotes, {rule.id: rule}, versions, current.received_at)
