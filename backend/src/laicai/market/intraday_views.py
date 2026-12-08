"""Pure versioned views: sampled prices are never re-labelled as live quotes."""

from decimal import Decimal

from laicai.market.intraday_contract import ALERT_LIMIT, MAX_AGE, is_fresh
from laicai.market.intraday_time import (
    COLLECTION_INTERVAL_SECONDS,
    COMPARISON_MAX_GAP,
    POLL_INTERVAL_SECONDS,
    SKEW_POLICY,
    STRICT_CLOCK_LABEL,
    source_deadline,
)


def empty(now, *, legacy=False):
    result = {
        "contract": "intraday-monitor/v1" if legacy else "intraday-monitor/v3",
        "checked_at": now.isoformat(),
        "quote_status": "unconfigured",
        "fresh_until": None,
        "poll_interval_seconds": POLL_INTERVAL_SECONDS,
        "source_id": None,
        "last_error_code": None,
        "instruments": [],
        "rules": [],
        "alerts": [],
        "alert_limit": ALERT_LIMIT,
        "has_more_alerts": False,
    }
    if not legacy:
        result.update(
            collection_interval_seconds=COLLECTION_INTERVAL_SECONDS,
            time_policy=SKEW_POLICY,
            max_future_skew_seconds=60,
            last_success_at=None,
            next_expected_check_at=None,
            snapshot_expires_at=None,
            availability="unconfigured",
        )
    return result


def legacy_view(result, facts, runtime, now, admit):
    """The original 60/180 view, including its original price withdrawal rules."""
    expiries = []
    for fact in sorted(facts, key=lambda row: row.instrument_id):
        quote = admit(fact)
        expiry = min(fact.quote_at + MAX_AGE, runtime.checked_at + MAX_AGE)
        available = (
            "unavailable"
            if runtime.status != "ready"
            else "stale"
            if now >= runtime.checked_at + MAX_AGE
            else "closed"
            if quote.market_status == "closed"
            else "ready"
            if now < expiry
            else "stale"
        )
        result["instruments"].append(
            {
                "instrument_id": quote.instrument_id,
                "name": quote.name,
                "last_price": quote.price if available == "ready" else None,
                "previous_close": quote.previous_close if available == "ready" else None,
                "quote_at": quote.quote_at.isoformat(),
                "received_at": fact.received_at.isoformat(),
                "fresh_until": expiry.isoformat(),
                "availability": available,
                "reason": None if available == "ready" else "INTRADAY_" + available.upper(),
            }
        )
        if available == "ready":
            expiries.append(expiry)
    if runtime.status == "ready":
        result["quote_status"] = (
            "ready"
            if expiries
            or facts
            and all(item["availability"] == "closed" for item in result["instruments"])
            and now < runtime.checked_at + MAX_AGE
            else "stale"
        )
    result["fresh_until"] = min(expiries).isoformat() if expiries else None
    return result


def snapshot_view(result, facts, runtime, envelope, now, admit):
    result["last_success_at"] = (
        envelope.last_success_at.isoformat() if envelope.last_success_at is not None else None
    )
    result["next_expected_check_at"] = envelope.next_expected_check_at.isoformat()
    trading_deadlines = [
        min(fact.received_at + COMPARISON_MAX_GAP, envelope.last_success_at + COMPARISON_MAX_GAP)
        for fact in facts
        if admit(fact).market_status == "trading"
    ]
    deadline = min(trading_deadlines) if trading_deadlines else None
    result["snapshot_expires_at"] = deadline.isoformat() if deadline is not None else None
    overdue = envelope.last_success_at is not None and (
        now >= envelope.last_success_at + COMPARISON_MAX_GAP
        or deadline is not None
        and now >= deadline
    )
    result["availability"] = (
        "unavailable" if runtime.status != "ready" else "overdue" if overdue else "scheduled"
    )
    result["quote_status"] = (
        "unavailable" if runtime.status != "ready" else "stale" if overdue else "ready"
    )
    source_deadlines = []
    for fact in sorted(facts, key=lambda row: row.instrument_id):
        quote = admit(fact)
        snapshot_expiry = min(
            fact.received_at + COMPARISON_MAX_GAP, envelope.last_success_at + COMPARISON_MAX_GAP
        )
        available = (
            "unavailable"
            if runtime.status != "ready"
            else "stale"
            if overdue
            else "closed"
            if quote.market_status == "closed"
            else "snapshot"
        )
        source_expiry = source_deadline(quote.quote_at, fact.received_at, fact.clock_policy)
        clock_policy = fact.clock_policy or STRICT_CLOCK_LABEL
        historical = None
        if runtime.source_id == fact.source_id and runtime.last_error_code not in {
            "INTRADAY_SOURCE_DENIED",
            "INTRADAY_SOURCE_INVALID",
        }:
            historical = {
                "price": quote.price,
                "previous_close": quote.previous_close,
                "quote_at": quote.quote_at.isoformat(),
                "received_at": fact.received_at.isoformat(),
                "source_id": fact.source_id,
                "clock_policy": clock_policy,
                "fresh_until": source_expiry.isoformat(),
                "snapshot_expires_at": (fact.received_at + COMPARISON_MAX_GAP).isoformat(),
            }
        result["instruments"].append(
            {
                "instrument_id": quote.instrument_id,
                "name": quote.name,
                "last_price": quote.price if available == "snapshot" else None,
                "previous_close": quote.previous_close if available == "snapshot" else None,
                "quote_at": quote.quote_at.isoformat(),
                "received_at": fact.received_at.isoformat(),
                "fresh_until": source_expiry.isoformat(),
                "snapshot_expires_at": snapshot_expiry.isoformat(),
                "availability": available,
                "reason": None if available == "snapshot" else "INTRADAY_" + available.upper(),
                "clock_policy": clock_policy,
                "last_known_quote": historical,
            }
        )
        if available == "snapshot":
            source_deadlines.append(source_expiry)
    result["fresh_until"] = min(source_deadlines).isoformat() if source_deadlines else None
    return result


def activate(result, facts, runtime, event_quotes, rules, now, admit):
    current_quotes = {row.instrument_id: row for row in facts}
    available = {item["instrument_id"]: item["availability"] for item in result["instruments"]}
    seen_rules = set()
    legacy = result["contract"] == "intraday-monitor/v1"
    for item in result["alerts"]:
        latest = item["rule_id"] not in seen_rules
        seen_rules.add(item["rule_id"])
        rule, fact = rules[item["rule_id"]], event_quotes[item["quote_id"]]
        current = current_quotes.get(item["instrument_id"])
        if (
            latest
            and rule.enabled
            and rule.version == item["rule_version"]
            and fact.source_key == runtime.source_key
            and fact.source_id == runtime.source_id
            and current is not None
            and available[item["instrument_id"]] == ("ready" if legacy else "snapshot")
            and current.quote_at >= fact.quote_at
            and now < source_deadline(fact.quote_at, fact.received_at, fact.clock_policy)
            and (
                legacy or is_fresh(current.quote_at, current.received_at, now, current.clock_policy)
            )
        ):
            current_price = Decimal(admit(current).price)
            item["active"] = (
                current_price >= Decimal(item["threshold"])
                if item["direction"] == "cross_above"
                else current_price <= Decimal(item["threshold"])
            )
    return result
