"""Pure quote projection. Last-known/historical prices never authorize an entry."""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal

from laicai.market.intraday_contract import RuleView, SavedEvent, identity
from laicai.market.opportunities_contract import Candidate, Quote, instant, price

TOP = {
    "contract",
    "checked_at",
    "quote_status",
    "fresh_until",
    "poll_interval_seconds",
    "source_id",
    "last_error_code",
    "instruments",
    "rules",
    "alerts",
    "alert_limit",
    "has_more_alerts",
    "collection_interval_seconds",
    "time_policy",
    "max_future_skew_seconds",
    "last_success_at",
    "next_expected_check_at",
    "snapshot_expires_at",
    "availability",
}
ITEM = {
    "instrument_id",
    "name",
    "last_price",
    "previous_close",
    "quote_at",
    "received_at",
    "fresh_until",
    "snapshot_expires_at",
    "availability",
    "reason",
    "clock_policy",
    "last_known_quote",
}


def monitor_quotes(value, instrument_ids, *, now):
    """Admit relevant current prices from the independently read, complete monitor DTO."""
    at = instant(now)
    unavailable = {key: {"quote": None, "reason": "QUOTE_UNAVAILABLE"} for key in instrument_ids}
    if value is None:
        return unavailable
    try:
        if (
            type(value) is not dict
            or set(value) != TOP
            or value["contract"] != "intraday-monitor/v3"
            or value["time_policy"] != "five-minute-snapshot-skew60/v1"
            or type(value["max_future_skew_seconds"]) is not int
            or value["max_future_skew_seconds"] != 60
        ):
            raise ValueError
        checked = instant(value["checked_at"])
        if (
            not at - timedelta(seconds=60) <= checked <= at
            or type(value["collection_interval_seconds"]) is not int
            or type(value["poll_interval_seconds"]) is not int
            or value["collection_interval_seconds"] != 300
            or value["poll_interval_seconds"] != 60
            or type(value["instruments"]) is not list
            or len(value["instruments"]) > 32
        ):
            raise ValueError
        ids = [x["instrument_id"] for x in value["instruments"]]
        if len(set(ids)) != len(ids):
            raise ValueError
        if (
            type(value["rules"]) is not list
            or len(value["rules"]) > 100
            or type(value["alerts"]) is not list
            or len(value["alerts"]) > 50
            or type(value["alert_limit"]) is not int
            or value["alert_limit"] != 50
            or type(value["has_more_alerts"]) is not bool
        ):
            raise ValueError
        rules = [RuleView.model_validate(x) for x in value["rules"]]
        if len({x.id for x in rules}) != len(rules) or any(x.updated_at > checked for x in rules):
            raise ValueError
        event_ids = set()
        for item in value["alerts"]:
            if type(item) is not dict or type(item.get("active")) is not bool:
                raise ValueError
            event = SavedEvent.model_validate({k: v for k, v in item.items() if k != "active"})
            if event.id in event_ids or event.triggered_at > checked:
                raise ValueError
            event_ids.add(event.id)
        if (
            value["quote_status"] != "ready"
            or value["availability"] != "scheduled"
            or value["last_error_code"] is not None
            or value["source_id"] is None
            or value["last_success_at"] is None
        ):
            return unavailable
        success = instant(value["last_success_at"])
        next_check = instant(value["next_expected_check_at"])
        if (
            success > checked
            or not success + timedelta(seconds=300)
            <= next_check
            <= checked + timedelta(seconds=300)
            or at >= next_check + timedelta(seconds=30)
        ):
            raise ValueError
        out = deepcopy(unavailable)
        expiries, snapshots = [], []
        for item in value["instruments"]:
            if type(item) is not dict or set(item) != ITEM:
                raise ValueError
            identity(item["instrument_id"])
            if (
                type(item["name"]) is not str
                or not 1 <= len(item["name"]) <= 80
                or any(ord(c) < 32 or ord(c) == 127 for c in item["name"])
            ):
                raise ValueError
            if item["last_known_quote"] is not None:
                historical = item["last_known_quote"]
                if (
                    type(historical) is not dict
                    or set(historical)
                    != {
                        "price",
                        "previous_close",
                        "quote_at",
                        "received_at",
                        "source_id",
                        "clock_policy",
                        "fresh_until",
                        "snapshot_expires_at",
                    }
                    or historical["source_id"] != value["source_id"]
                ):
                    raise ValueError
                price(historical["previous_close"])
                Quote.model_validate({k: v for k, v in historical.items() if k != "previous_close"})
            if item["availability"] != "snapshot" or item["last_price"] is None:
                if (
                    item["availability"] not in {"closed", "unavailable", "stale", "waiting"}
                    or item["last_price"] is not None
                    or item["previous_close"] is not None
                ):
                    raise ValueError
                for name in ("quote_at", "received_at", "fresh_until", "snapshot_expires_at"):
                    if item[name] is not None:
                        instant(item[name])
                continue
            if item["reason"] is not None:
                raise ValueError
            price(item["previous_close"])
            quote = Quote(
                price=item["last_price"],
                quote_at=item["quote_at"],
                received_at=item["received_at"],
                fresh_until=item["fresh_until"],
                snapshot_expires_at=item["snapshot_expires_at"],
                source_id=value["source_id"],
                clock_policy=item["clock_policy"],
            )
            if quote.received_at > success or quote.received_at > checked:
                raise ValueError
            if quote.snapshot_expires_at != min(quote.received_at, success) + timedelta(
                seconds=330
            ):
                raise ValueError
            expiries.append(quote.fresh_until)
            snapshots.append(quote.snapshot_expires_at)
            if item["instrument_id"] in out:
                if at >= min(quote.fresh_until, quote.snapshot_expires_at):
                    out[item["instrument_id"]] = {"quote": None, "reason": "QUOTE_EXPIRED"}
                else:
                    out[item["instrument_id"]] = {
                        "quote": quote.model_dump(mode="json"),
                        "reason": None,
                    }
        if value["fresh_until"] != (min(expiries).isoformat() if expiries else None) and (
            not expiries or instant(value["fresh_until"]) != min(expiries)
        ):
            raise ValueError
        if snapshots and (
            instant(value["snapshot_expires_at"]) != min(snapshots) or at >= min(snapshots)
        ):
            raise ValueError
        if not snapshots and value["snapshot_expires_at"] is not None:
            raise ValueError
        return out
    except Exception:
        return unavailable  # Unknown or corrupt monitor withdraws every current qualification.


def project(candidates, analysis, quotes, *, now, invalidated=()):
    at = instant(now)
    expiry = instant(analysis["valid_until"])
    out = []
    for original in candidates:
        value = deepcopy(original)
        item = quotes.get(value["instrument_id"], {"quote": None, "reason": "QUOTE_NOT_CONFIGURED"})
        quote = Quote.model_validate(item["quote"]) if item["quote"] is not None else None
        value.update(quote=None, state_valid_until=None)
        if value["instrument_id"] in invalidated:
            value.update(state="invalidated", state_reason="PREVIOUS_INVALIDATION")
        elif at >= expiry:
            value.update(state="expired", state_reason="ANALYSIS_EXPIRED")
        elif quote is None:
            value.update(state="waiting_quote", state_reason=item["reason"] or "QUOTE_UNAVAILABLE")
        elif (
            not quote.received_at <= at < min(expiry, quote.fresh_until, quote.snapshot_expires_at)
        ):
            value.update(state="waiting_quote", state_reason="QUOTE_EXPIRED")
        elif Decimal(quote.price) < Decimal(value["invalidation_below"]):
            value.update(state="invalidated", state_reason="INVALIDATION_PRICE_REACHED")
        else:
            eligible = (
                Decimal(value["entry_low"]) <= Decimal(quote.price) <= Decimal(value["entry_high"])
            )
            value.update(
                state="entry_condition_met" if eligible else "watch",
                state_reason="ENTRY_BAND_REACHED" if eligible else "ENTRY_BAND_NOT_REACHED",
                quote=quote.model_dump(mode="json"),
                state_valid_until=min(
                    expiry, quote.fresh_until, quote.snapshot_expires_at
                ).isoformat(),
            )
        out.append(Candidate.model_validate(value).model_dump(mode="json"))
    return out
