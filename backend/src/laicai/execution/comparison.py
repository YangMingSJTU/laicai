"""Pure fixed-source paired returns; no latest-price reads or synthetic gap filling."""

import re
from copy import deepcopy
from datetime import datetime
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext

from laicai.execution import replay

_ROLES = ("strategy", "benchmark")
_PAIR = {
    "id",
    "strategy_account_id",
    "benchmark_account_id",
    "instrument_id",
    "currency",
    "initial_cash",
    "created_at",
    "strategy_binding_hash",
    "benchmark_binding_hash",
    "policy_hash",
}
_REFERENCE = {
    "report_id",
    "sequence",
    "account_id",
    "account_revision",
    "state_hash",
    "binding_hash",
    "last_fact_id",
    "as_of",
    "known_at",
    "recorded_at",
    "input_hash",
    "manifest_hash",
    "payload_hash",
    "valuation",
    "dividend_net_paid",
    "dividend_tax_paid",
    "invalid_reasons",
    "price_key",
}
_PRICE = {"instrument_id", "currency", "basis", "bar_id", "source_id", "price_as_of", "unit_price"}
_SOURCE = {
    "instrument_id",
    "source_id",
    "snapshot_id",
    "bar_id",
    "price_as_of",
    "available_at",
    "recorded_at",
    "input_hash",
}
_VALUATION = {
    "contract",
    "account_id",
    "instrument_id",
    "currency",
    "account_revision",
    "account_state_hash",
    "binding_hash",
    "as_of",
    "known_at",
    "status",
    "components",
    "positions",
    "sources",
    "reasons",
    "report_id",
    "data_mode",
    "published_at",
}
_COMPONENTS = {
    "cash",
    "frozen_cash",
    "available_cash",
    "fees",
    "held_market_value",
    "receivables",
    "payables",
    "equity",
}
_SIDE = {
    "status",
    "valuation_report_id",
    "account_revision",
    "equity",
    "nav",
    "cumulative_return",
    "fees",
    "dividend_net_paid",
    "dividend_tax_paid",
    "reasons",
}
_OUTPUT = {
    "contract",
    "pair_id",
    "currency",
    "data_mode",
    "start_at",
    "end_at",
    "status",
    "points",
    "summary",
    "reasons",
}
_CODE = re.compile(r"[A-Z][A-Z0-9_]{0,127}")


class ComparisonRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code="COMPARISON_INPUT_INVALID"):
    raise ComparisonRejected(code)


def _object(value, fields):
    if type(value) is not dict or set(value) != fields:
        _reject()
    return value


def _integer(value, *, minimum=0):
    if type(value) is not int or value < minimum:
        _reject()
    return value


def _text(value):
    if type(value) is not str or not value.strip() or len(value) > 256:
        _reject()
    return value


def _hash(value):
    if type(value) is not str or replay._HASH.fullmatch(value) is None:
        _reject("COMPARISON_HASH_INVALID")
    return value


def _number(value, *, nullable=False, positive=False):
    if value is None and nullable:
        return None
    result = replay._decimal(value)
    if not result.is_finite() or result < 0 or (positive and result == 0):
        _reject("COMPARISON_AMOUNT_INVALID")
    return result


def _codes(value):
    if type(value) is not list or any(
        type(code) is not str or _CODE.fullmatch(code) is None for code in value
    ):
        _reject()
    return list(dict.fromkeys(value))


def _stamp(value):
    return replay._timestamp(value)


def _price(reference, valuation, pair, at, seen):
    positions = valuation["positions"]
    if type(positions) is not list or type(valuation["sources"]) is not list:
        _reject("COMPARISON_REFERENCE_INVALID")
    sources = valuation["sources"]
    if len(sources) > 1:
        _reject("COMPARISON_REFERENCE_INVALID")
    for source in sources:
        _object(source, _SOURCE)
        if source["instrument_id"] != pair["instrument_id"]:
            _reject("COMPARISON_REFERENCE_INVALID")
        for name in ("source_id", "snapshot_id", "bar_id"):
            _text(source[name])
        _hash(source["input_hash"])
        if not (
            _stamp(source["price_as_of"]) <= at
            and _stamp(source["price_as_of"])
            <= _stamp(source["available_at"])
            <= _stamp(source["recorded_at"])
            <= _stamp(reference["known_at"])
        ):
            _reject("COMPARISON_REFERENCE_TIME_INVALID")
    positive = []
    for position in positions:
        _object(
            position,
            {"instrument_id", "quantity", "cost", "unit_price", "market_value", "source_ref"},
        )
        if position["instrument_id"] != pair["instrument_id"]:
            _reject("COMPARISON_REFERENCE_INVALID")
        quantity = _number(position["quantity"], positive=True)
        _number(position["cost"])
        unit = _number(position["unit_price"], nullable=True, positive=True)
        market = _number(position["market_value"], nullable=True)
        if position["source_ref"] is not None:
            _text(position["source_ref"])
        if quantity:
            positive.append(position)
            if valuation["status"] == "complete" and (unit is None or market != quantity * unit):
                _reject("COMPARISON_REFERENCE_INVALID")
    if len(positive) > 1:
        _reject("COMPARISON_REFERENCE_INVALID")
    key = reference["price_key"]
    if key is None:
        if positive and valuation["status"] == "complete":
            _reject("COMPARISON_PRICE_REQUIRED")
        return None
    _object(key, _PRICE)
    _text(key["bar_id"])
    _text(key["source_id"])
    price_at = _stamp(key["price_as_of"])
    amount = _number(key["unit_price"], positive=True)
    canonical = {**key, "price_as_of": replay.encode(price_at), "unit_price": replay.encode(amount)}
    # A bar revision is an immutable identity, including across valuation dates.
    if key["bar_id"] in seen and seen[key["bar_id"]] != canonical:
        _reject("COMPARISON_PRICE_CORRUPT")
    seen[key["bar_id"]] = canonical
    if (
        not positive
        or key["instrument_id"] != pair["instrument_id"]
        or key["currency"] != pair["currency"]
        or key["basis"] != "raw"
    ):
        _reject("COMPARISON_REFERENCE_INVALID")
    if (
        price_at > at
        or positive[0]["source_ref"] != key["bar_id"]
        or (
            positive[0]["unit_price"] is not None
            and _number(positive[0]["unit_price"], positive=True) != amount
        )
        or (valuation["status"] == "complete" and price_at != at)
    ):
        _reject("COMPARISON_REFERENCE_INVALID")
    matches = [source for source in valuation["sources"] if source.get("bar_id") == key["bar_id"]]
    if len(matches) != 1 or (
        matches[0].get("instrument_id") != key["instrument_id"]
        or matches[0].get("source_id") != key["source_id"]
        or _stamp(matches[0].get("price_as_of")) != price_at
    ):
        _reject("COMPARISON_REFERENCE_INVALID")
    return canonical


def _empty(status, reasons, *, principal=None):
    return {
        "status": status,
        "valuation_report_id": None,
        "account_revision": 0 if principal is not None else None,
        "equity": principal,
        "nav": Decimal(1) if principal is not None else None,
        "cumulative_return": Decimal(0) if principal is not None else None,
        "fees": Decimal(0) if principal is not None else None,
        "dividend_net_paid": Decimal(0) if principal is not None else None,
        "dividend_tax_paid": Decimal(0) if principal is not None else None,
        "reasons": reasons,
    }


def _side(reference, *, role, at, pair, head, watermark, previous, anchors, prices, expected_mode):
    if reference is None:
        return _empty("missing", ["VALUATION_MISSING"]), None
    _object(reference, _REFERENCE)
    for field in (
        "report_id",
        "state_hash",
        "binding_hash",
        "input_hash",
        "manifest_hash",
        "payload_hash",
    ):
        _hash(reference[field])
    revision = _integer(reference["account_revision"])
    sequence = _integer(reference["sequence"], minimum=1)
    if sequence > watermark or revision > head["revision"]:
        _reject("COMPARISON_WATERMARK_EXCEEDED")
    if (
        reference["account_id"] != pair[role + "_account_id"]
        or reference["binding_hash"] != pair[role + "_binding_hash"]
    ):
        _reject("COMPARISON_REFERENCE_INVALID")
    if revision == head["revision"] and reference["state_hash"] != head["state_hash"]:
        _reject("COMPARISON_PREFIX_CONFLICT")
    if revision == 0:
        if reference["last_fact_id"] is not None:
            _reject("COMPARISON_PREFIX_CONFLICT")
    else:
        _hash(reference["last_fact_id"])
    anchor = (reference["state_hash"], reference["last_fact_id"])
    if revision < previous[role]:
        _reject("COMPARISON_PREFIX_REGRESSED")
    if revision in anchors[role] and anchors[role][revision] != anchor:
        _reject("COMPARISON_PREFIX_CONFLICT")
    previous[role], anchors[role][revision] = revision, anchor
    if _stamp(reference["as_of"]) != at or not at <= _stamp(reference["known_at"]) <= _stamp(
        reference["recorded_at"]
    ):
        _reject("COMPARISON_REFERENCE_TIME_INVALID")
    valuation = _object(reference["valuation"], _VALUATION)
    if replay.digest(valuation) != reference["payload_hash"]:
        _reject("COMPARISON_PAYLOAD_HASH_INVALID")
    _integer(valuation["account_revision"])
    expected = {
        "contract": "account-valuation/v1",
        "report_id": reference["report_id"],
        "account_id": reference["account_id"],
        "instrument_id": pair["instrument_id"],
        "currency": pair["currency"],
        "data_mode": expected_mode,
        "account_revision": revision,
        "account_state_hash": reference["state_hash"],
        "binding_hash": reference["binding_hash"],
    }
    if (
        any(valuation.get(name) != value for name, value in expected.items())
        or any(
            _stamp(valuation[name]) != _stamp(reference[other])
            for name, other in (
                ("as_of", "as_of"),
                ("known_at", "known_at"),
                ("published_at", "recorded_at"),
            )
        )
        or valuation["status"] not in ("complete", "incomplete")
    ):
        _reject("COMPARISON_REFERENCE_INVALID")
    components = _object(valuation["components"], _COMPONENTS)
    amounts = {
        name: _number(value, nullable=name in ("held_market_value", "equity"))
        for name, value in components.items()
    }
    if amounts["cash"] - amounts["frozen_cash"] != amounts["available_cash"]:
        _reject("COMPARISON_REFERENCE_INVALID")
    if type(valuation["reasons"]) is not list:
        _reject("COMPARISON_REFERENCE_INVALID")
    reasons = []
    for reason in valuation["reasons"]:
        _object(reason, {"code", "message", "instrument_id"})
        reasons.extend(_codes([reason["code"]]))
        _text(reason["message"])
        if reason["instrument_id"] not in (None, pair["instrument_id"]):
            _reject("COMPARISON_REFERENCE_INVALID")
    complete = valuation["status"] == "complete"
    if complete and (
        reasons
        or amounts["held_market_value"] is None
        or amounts["equity"] is None
        or amounts["equity"]
        != amounts["cash"]
        + amounts["held_market_value"]
        + amounts["receivables"]
        - amounts["payables"]
    ):
        _reject("COMPARISON_REFERENCE_INVALID")
    if not complete and (amounts["held_market_value"] is not None or amounts["equity"] is not None):
        _reject("COMPARISON_REFERENCE_INVALID")
    key = _price(reference, valuation, pair, at, prices)
    if (
        complete
        and sum(
            (_number(position["market_value"]) for position in valuation["positions"]), Decimal(0)
        )
        != amounts["held_market_value"]
    ):
        _reject("COMPARISON_REFERENCE_INVALID")
    invalid = _codes(reference["invalid_reasons"])
    status = "invalid" if invalid else "complete" if complete else "incomplete"
    reasons = list(
        dict.fromkeys([*reasons, *invalid, *([] if complete else ["VALUATION_INCOMPLETE"])])
    )
    equity = amounts["equity"]
    nav = equity / _number(pair["initial_cash"], positive=True) if status == "complete" else None
    return {
        "status": status,
        "valuation_report_id": reference["report_id"],
        "account_revision": revision,
        "equity": equity,
        "nav": nav,
        "cumulative_return": nav - 1 if nav is not None else None,
        "fees": amounts["fees"],
        "dividend_net_paid": _number(reference["dividend_net_paid"]),
        "dividend_tax_paid": _number(reference["dividend_tax_paid"]),
        "reasons": reasons,
    }, key


def _summary(points):
    start, end = points[0], points[-1]
    reasons = list(dict.fromkeys(code for point in points for code in point["reasons"]))
    result = {
        "start_at": start["as_of"],
        "end_at": end["as_of"],
        "status": "complete" if all(point["comparable"] for point in points) else "incomplete",
        "point_count": len(points),
        "comparable_points": sum(point["comparable"] for point in points),
    }
    for role in _ROLES:
        first, last = start[role], end[role]
        opening = _number(first["nav"], nullable=True)
        closing = _number(last["nav"], nullable=True)
        period = (
            closing / opening - 1
            if opening is not None and opening > 0 and closing is not None
            else None
        )
        side_reasons = list(dict.fromkeys([*first["reasons"], *last["reasons"]]))
        if opening == 0:
            side_reasons.append("RANGE_START_NAV_ZERO")
            reasons.append("RANGE_START_NAV_ZERO")
        side = {
            "start_equity": first["equity"],
            "end_equity": last["equity"],
            "start_nav": first["nav"],
            "end_nav": last["nav"],
            "cumulative_return": last["cumulative_return"],
            "period_return": replay.encode(period),
            "reasons": list(dict.fromkeys(side_reasons)),
        }
        for name in ("fees", "dividend_net_paid", "dividend_tax_paid"):
            first_amount = _number(first[name], nullable=True)
            last_amount = _number(last[name], nullable=True)
            side["cumulative_" + name] = last[name]
            side["period_" + name] = (
                replay.encode(last_amount - first_amount)
                if first_amount is not None and last_amount is not None
                else None
            )
        result[role] = side
    left, right = (result[role]["period_return"] for role in _ROLES)
    result["excess_return"] = (
        replay.encode(replay._decimal(left) - replay._decimal(right))
        if left is not None and right is not None
        else None
    )
    result["reasons"] = list(dict.fromkeys(reasons))
    return result


def evaluate(inputs, *, expected_mode="fixture", expected_instrument_id=None):
    """No lookup/fallback: every requested close is retained, including gaps."""
    try:
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            _object(
                inputs,
                {
                    "contract",
                    "pair",
                    "heads",
                    "watermarks",
                    "valuation_blocks",
                    "calendar",
                    "points",
                },
            )
            replay.encode(inputs)  # Reject floats and non-JSON evidence before calculating.
            if inputs["contract"] != "comparison-input/v1" or type(inputs["calendar"]) is not dict:
                _reject()
            pair = _object(inputs["pair"], _PAIR)
            for name in ("id", "strategy_binding_hash", "benchmark_binding_hash", "policy_hash"):
                _hash(pair[name])
            for name in (
                "strategy_account_id",
                "benchmark_account_id",
                "instrument_id",
                "currency",
            ):
                _text(pair[name])
            from laicai.execution import subjects

            subjects.require_mode(pair["instrument_id"], expected_mode)
            if (
                pair["strategy_account_id"] == pair["benchmark_account_id"]
                or (expected_mode == "real" and expected_instrument_id is None)
                or (
                    expected_instrument_id is not None
                    and pair["instrument_id"] != expected_instrument_id
                )
            ):
                _reject("COMPARISON_IDENTITY_INVALID")
            principal, created = (
                _number(pair["initial_cash"], positive=True),
                _stamp(pair["created_at"]),
            )
            heads = _object(inputs["heads"], set(_ROLES))
            watermarks = _object(inputs["watermarks"], set(_ROLES))
            blocks = _object(inputs["valuation_blocks"], set(_ROLES))
            for role in _ROLES:
                _object(heads[role], {"revision", "state_hash"})
                _integer(heads[role]["revision"])
                _hash(heads[role]["state_hash"])
                _integer(watermarks[role])
                block = blocks[role]
                if block is not None:
                    _object(
                        block,
                        {
                            "status",
                            "reason_code",
                            "last_checked_at",
                            "last_seen_revision",
                            "last_report_id",
                        },
                    )
                    if block["status"] != "blocked":
                        _reject()
                    if block["reason_code"] is not None:
                        _codes([block["reason_code"]])
                    _stamp(block["last_checked_at"])
                    _integer(block["last_seen_revision"])
                    if block["last_report_id"] is not None:
                        _hash(block["last_report_id"])
            if type(inputs["points"]) is not list:
                _reject()
            points = [
                {
                    "kind": "inception",
                    "as_of": replay.encode(created),
                    **{role: _empty("complete", [], principal=principal) for role in _ROLES},
                    "comparable": True,
                    "reasons": [],
                }
            ]
            last_at, previous, anchors, prices = (
                created,
                dict.fromkeys(_ROLES, 0),
                {role: {} for role in _ROLES},
                {},
            )
            for supplied in inputs["points"]:
                _object(supplied, {"as_of", *_ROLES})
                at = _stamp(supplied["as_of"])
                if at <= last_at:
                    _reject("COMPARISON_POINT_ORDER_INVALID")
                last_at = at
                sides, keys, reasons = {}, {}, []
                for role in _ROLES:
                    sides[role], keys[role] = _side(
                        supplied[role],
                        role=role,
                        at=at,
                        pair=pair,
                        head=heads[role],
                        watermark=watermarks[role],
                        previous=previous,
                        anchors=anchors,
                        prices=prices,
                        expected_mode=expected_mode,
                    )
                    if sides[role]["status"] != "complete":
                        reasons.append(
                            "COMPARISON_" + role.upper() + "_" + sides[role]["status"].upper()
                        )
                        reasons.extend(sides[role]["reasons"])
                if all(keys.values()) and keys["strategy"] != keys["benchmark"]:
                    reasons.append("COMPARISON_PRICE_MISMATCH")
                comparable = not reasons
                if not comparable:
                    for side in sides.values():
                        side["nav"] = side["cumulative_return"] = None
                points.append(
                    {
                        "kind": "valuation",
                        "as_of": replay.encode(at),
                        **sides,
                        "comparable": comparable,
                        "reasons": list(dict.fromkeys(reasons)),
                    }
                )
            points = replay.encode(points)
            summary = _summary(points)
            return {
                "contract": "account-comparison/v1",
                "pair_id": pair["id"],
                "currency": pair["currency"],
                "data_mode": expected_mode,
                "start_at": points[0]["as_of"],
                "end_at": points[-1]["as_of"],
                "status": summary["status"],
                "points": points,
                "summary": summary,
                "reasons": summary["reasons"],
            }
    except ComparisonRejected:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        raise ComparisonRejected("COMPARISON_INPUT_INVALID") from None


def select_range(payload, *, start_at=None, end_at=None):
    """Select exact existing endpoints without rebasing cumulative NAV or reading newer data."""
    try:
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            replay.encode(payload)
            if (
                type(payload) is not dict
                or not _OUTPUT <= set(payload)
                or set(payload) - _OUTPUT - {"report_id", "known_at", "published_at"}
            ):
                _reject("COMPARISON_REPORT_INVALID")
            if (
                payload["contract"] != "account-comparison/v1"
                or type(payload["points"]) is not list
                or not payload["points"]
            ):
                _reject("COMPARISON_REPORT_INVALID")
            points = payload["points"]
            times = [_stamp(point["as_of"]) for point in points]
            if times != sorted(set(times)):
                _reject("COMPARISON_POINT_ORDER_INVALID")
            start = (
                times[0]
                if start_at is None
                else (
                    _stamp(replay.encode(start_at))
                    if isinstance(start_at, datetime)
                    else _stamp(start_at)
                )
            )
            end = (
                times[-1]
                if end_at is None
                else (
                    _stamp(replay.encode(end_at))
                    if isinstance(end_at, datetime)
                    else _stamp(end_at)
                )
            )
            if start > end or start not in times or end not in times:
                _reject("COMPARISON_RANGE_ENDPOINT_INVALID")
            selected = deepcopy(points[times.index(start) : times.index(end) + 1])
            for point in selected:
                _object(point, {"kind", "as_of", *_ROLES, "comparable", "reasons"})
                if (
                    point["kind"] not in ("inception", "valuation")
                    or type(point["comparable"]) is not bool
                ):
                    _reject("COMPARISON_REPORT_INVALID")
                _codes(point["reasons"])
                for role in _ROLES:
                    side = _object(point[role], _SIDE)
                    if side["status"] not in ("complete", "incomplete", "missing", "invalid"):
                        _reject("COMPARISON_REPORT_INVALID")
                    _codes(side["reasons"])
                    for name in ("equity", "nav", "fees", "dividend_net_paid", "dividend_tax_paid"):
                        _number(side[name], nullable=True)
                    nav = _number(side["nav"], nullable=True)
                    cumulative = (
                        replay._decimal(side["cumulative_return"])
                        if side["cumulative_return"] is not None
                        else None
                    )
                    if (
                        (nav is None) != (cumulative is None)
                        or (nav is not None and cumulative != nav - 1)
                        or (not point["comparable"] and nav is not None)
                        or (point["comparable"] and (side["status"] != "complete" or nav is None))
                    ):
                        _reject("COMPARISON_REPORT_INVALID")
            summary = _summary(selected)
            return {
                **deepcopy(payload),
                "start_at": selected[0]["as_of"],
                "end_at": selected[-1]["as_of"],
                "points": selected,
                "summary": summary,
                "status": summary["status"],
                "reasons": summary["reasons"],
            }
    except ComparisonRejected:
        raise
    except (ValueError, KeyError, TypeError, AttributeError, ArithmeticError):
        raise ComparisonRejected("COMPARISON_REPORT_INVALID") from None
