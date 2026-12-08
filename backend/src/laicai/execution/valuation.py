"""Pure, revision-bound valuation reports without changing frozen v3 execution.

Source authorization and immutable receipt lookup belong to the service. This
module checks supplied identities, timing, and completeness; it never discovers
prices, creates corporate-action entries, or rewrites account history.
"""

import re
from dataclasses import asdict, dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Context, Decimal, localcontext

from laicai.execution import corporate_actions, kernel, readiness, replay

_HASH = re.compile(r"[0-9a-f]{64}")
_FINANCIAL = (
    "cash",
    "frozen",
    "quantity",
    "cost",
    "receivable",
    "payable",
    "commission",
    "tax",
    "realized_pnl",
)


class ValuationRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class PriceReceipt:
    source_id: str
    snapshot_id: str
    bar_id: str
    input_hash: str
    price: kernel.Price
    recorded_at: datetime


@dataclass(frozen=True)
class ActionCoverage:
    source_id: str
    input_hash: str
    instrument_id: str
    currency: str
    covered_from: datetime
    covered_through: datetime
    available_at: datetime
    recorded_at: datetime
    complete: bool
    events: tuple[kernel.Dividend | readiness.SplitEvent | readiness.UnsupportedAction, ...]


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValuationRejected("VALUATION_TIME_INVALID")
    return value


def _text(value):
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise ValuationRejected("VALUATION_INPUT_INVALID")
    return value


def _hash(value):
    if not isinstance(value, str) or not _HASH.fullmatch(value):
        raise ValuationRejected("VALUATION_HASH_INVALID")


def _financial(event):
    return any(getattr(event, field) for field in _FINANCIAL)


def _financial_times(fact):
    return [
        replay._timestamp(event["effective_at"])
        for event in fact["events"]
        if any(Decimal(event[field]) for field in _FINANCIAL)
    ]


def select_state(
    initial: kernel.Account,
    facts: list[dict],
    *,
    as_of: datetime,
    known_at: datetime,
    expected_mode="fixture",
    expected_instrument_id=None,
) -> tuple[kernel.Account, int, str | None, datetime]:
    """Select a complete replay prefix, never an event-filtered synthetic ledger.

    Once a fact affects money or positions after the valuation time, no later fact
    can be included. If such a later known fact affects the earlier valuation time,
    there is no representable complete prefix: the caller must report unavailable.
    """
    _time(as_of)
    _time(known_at)
    if not isinstance(initial, kernel.Account) or not isinstance(facts, list):
        raise ValuationRejected("VALUATION_INPUT_INVALID")
    if not initial.created_at <= as_of <= known_at:
        raise ValuationRejected("VALUATION_TIME_INVALID")
    try:
        normalized, identifiers = [], []
        for value in facts:
            if type(value) is not dict:
                raise ValuationRejected("VALUATION_HISTORY_INVALID")
            fact = {key: item for key, item in value.items() if key != "id"}
            identifier = replay.digest({"account_id": initial.account_id, **fact})
            if "id" in value and value["id"] != identifier:
                raise ValuationRejected("VALUATION_HISTORY_INVALID")
            normalized.append(fact)
            identifiers.append(identifier)
        # Defense in depth; service callers independently verify the full chain
        # plus commands, projection and frozen environment before calling here.
        replay.replay(
            initial,
            normalized,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
        if any(
            event.booked_at > known_at or (_financial(event) and event.effective_at > as_of)
            for event in initial.events
        ):
            raise ValuationRejected("HISTORICAL_STATE_UNAVAILABLE")
        selected, truncated = [], False
        for fact in normalized:
            if replay._timestamp(fact["processed_at"]) > known_at:
                break
            effects = _financial_times(fact)
            if any(at > as_of for at in effects):
                truncated = True
            if truncated:
                if any(at <= as_of for at in effects):
                    raise ValuationRejected("HISTORICAL_STATE_UNAVAILABLE")
                continue
            selected.append(fact)
        result = replay.replay(
            initial,
            selected,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
        revision = len(selected)
        return (
            result,
            revision,
            identifiers[revision - 1] if revision else None,
            replay._timestamp(selected[-1]["processed_at"]) if selected else initial.created_at,
        )
    except ValuationRejected:
        raise
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        raise ValuationRejected("VALUATION_HISTORY_INVALID") from None


_MESSAGES = {
    "ACCOUNT_INTEGRITY_ISSUE": "账户存在未解决的核算问题，不能确定资产总值。",
    "EXECUTION_UNRESOLVED": "原执行机会尚未确认，已记账现金和持仓不代表完整资产。",
    "PRICE_MISSING": "持仓缺少该估值时点的原始价格。",
    "PRICE_STALE": "已有价格早于估值时点，不能沿用为当前价格。",
    "ACTION_COVERAGE_MISSING": "曾持有的品种缺少公司行动覆盖证明。",
    "ACTION_COVERAGE_INCOMPLETE": "公司行动覆盖未贯穿账户存续期和估值时点。",
    "CORPORATE_ACTION_UNACCOUNTED": "相关公司行动尚未核算，不能确定资产总值。",
}


def _reason(code, instrument_id=None):
    return {
        "code": code,
        "message": _MESSAGES.get(code, "估值依据尚不完整，暂不能确定资产总值。"),
        "instrument_id": instrument_id,
    }


def _prices(values, instrument_id, currency, as_of, known_at):
    if not isinstance(values, tuple):
        raise ValuationRejected("VALUATION_INPUT_INVALID")
    validated = []
    seen = set()
    for receipt in values:
        if not isinstance(receipt, PriceReceipt) or not isinstance(receipt.price, kernel.Price):
            raise ValuationRejected("VALUATION_INPUT_INVALID")
        for value in (receipt.source_id, receipt.snapshot_id, receipt.bar_id):
            _text(value)
        _hash(receipt.input_hash)
        _time(receipt.recorded_at)
        price = kernel.Price(**asdict(receipt.price))
        if price.instrument_id != instrument_id or price.currency != currency:
            raise ValuationRejected("VALUATION_PRICE_IDENTITY_MISMATCH")
        if price.instrument_id in seen:
            raise ValuationRejected("VALUATION_DUPLICATE_PRICE")
        seen.add(price.instrument_id)
        if not price.as_of <= as_of or not price.available_at <= receipt.recorded_at <= known_at:
            raise ValuationRejected("VALUATION_PRICE_FROM_FUTURE")
        validated.append(price)
    return tuple(validated)


def _actions(coverage, instrument_id, currency, created_at, as_of, known_at, exposed, account):
    if coverage is None:
        return [_reason("ACTION_COVERAGE_MISSING", instrument_id)] if exposed else []
    if not isinstance(coverage, ActionCoverage):
        raise ValuationRejected("VALUATION_INPUT_INVALID")
    _text(coverage.source_id)
    _hash(coverage.input_hash)
    for value in (
        coverage.covered_from,
        coverage.covered_through,
        coverage.available_at,
        coverage.recorded_at,
    ):
        _time(value)
    if coverage.instrument_id != instrument_id or coverage.currency != currency:
        raise ValuationRejected("VALUATION_ACTION_IDENTITY_MISMATCH")
    if (
        coverage.covered_from > coverage.covered_through
        or type(coverage.complete) is not bool
        or not isinstance(coverage.events, tuple)
    ):
        raise ValuationRejected("VALUATION_INPUT_INVALID")
    if not coverage.available_at <= coverage.recorded_at <= known_at:
        raise ValuationRejected("VALUATION_ACTION_FROM_FUTURE")
    reasons = []
    bound = {item.dividend.action_id for item in account.entitlements}
    bound.update(
        event.event_id.removeprefix("split:") for event in account.events if event.kind == "split"
    )
    bound_scope = tuple(
        event
        for event in coverage.events
        if not isinstance(event, readiness.UnsupportedAction) or event.action_id in bound
    )
    if corporate_actions.coverage_status(account, bound_scope):
        reasons.append(_reason("CORPORATE_ACTION_UNACCOUNTED", instrument_id))
    if exposed and (
        not coverage.complete
        or not coverage.covered_from <= created_at <= as_of <= coverage.covered_through
    ):
        reasons.append(_reason("ACTION_COVERAGE_INCOMPLETE", instrument_id))
    seen = set()
    for event in coverage.events:
        if not isinstance(
            event, (kernel.Dividend, readiness.SplitEvent, readiness.UnsupportedAction)
        ):
            raise ValuationRejected("VALUATION_ACTION_INPUT_INVALID")
        _text(event.action_id)
        if event.action_id in seen:
            raise ValuationRejected("VALUATION_DUPLICATE_ACTION")
        seen.add(event.action_id)
        if event.instrument_id != instrument_id or event.currency != currency:
            raise ValuationRejected("VALUATION_ACTION_IDENTITY_MISMATCH")
        _time(event.available_at)
        if event.available_at > coverage.available_at:
            raise ValuationRejected("VALUATION_ACTION_FROM_FUTURE")
        if isinstance(event, kernel.Dividend):
            kernel.Dividend(**asdict(event))
            effective = event.record_at
        else:
            effective = _time(event.effective_at)
            if isinstance(event, readiness.SplitEvent):
                kernel._decimal(event.ratio, "split ratio", positive=True)
            else:
                _text(event.kind)
        if exposed and created_at <= effective <= as_of:
            if (
                isinstance(event, readiness.UnsupportedAction)
                or not corporate_actions.phase_status(account, event, as_of)["complete"]
            ):
                reasons.append(_reason("CORPORATE_ACTION_UNACCOUNTED", instrument_id))
    if not bound <= seen:
        reasons.append(_reason("ACTION_COVERAGE_INCOMPLETE", instrument_id))
    return reasons


def evaluate(
    account: kernel.Account,
    *,
    instrument_id: str,
    revision: int,
    state_hash: str,
    binding_hash: str,
    last_fact_at: datetime,
    as_of: datetime,
    known_at: datetime,
    prices: tuple[PriceReceipt, ...],
    actions: ActionCoverage | None,
    extra_reasons: tuple[str, ...] = (),
) -> dict:
    """Report only bookkept facts plus fully evidenced point-in-time asset value."""
    try:
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            return _evaluate(
                account,
                instrument_id,
                revision,
                state_hash,
                binding_hash,
                last_fact_at,
                as_of,
                known_at,
                prices,
                actions,
                extra_reasons,
            )
    except ValuationRejected:
        raise
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        raise ValuationRejected("VALUATION_INPUT_INVALID") from None


def _evaluate(
    account,
    instrument_id,
    revision,
    state_hash,
    binding_hash,
    last_fact_at,
    as_of,
    known_at,
    prices,
    actions,
    extra_reasons,
):
    _text(instrument_id)
    _hash(state_hash)
    _hash(binding_hash)
    for value in (last_fact_at, as_of, known_at):
        _time(value)
    if not isinstance(account, kernel.Account) or type(revision) is not int or revision < 0:
        raise ValuationRejected("VALUATION_INPUT_INVALID")
    if state_hash != replay.account_hash(account):
        raise ValuationRejected("VALUATION_STATE_HASH_MISMATCH")
    if (
        not account.created_at <= as_of <= known_at
        or not account.created_at <= last_fact_at <= known_at
    ):
        raise ValuationRejected("VALUATION_TIME_INVALID")
    if any(
        event.booked_at > last_fact_at or (_financial(event) and event.effective_at > as_of)
        for event in account.events
    ):
        raise ValuationRejected("HISTORICAL_STATE_UNAVAILABLE")
    if any(
        event.instrument_id and event.instrument_id != instrument_id for event in account.events
    ) or any(order.request.instrument_id != instrument_id for order in account.orders):
        raise ValuationRejected("VALUATION_ACCOUNT_IDENTITY_MISMATCH")
    if not isinstance(extra_reasons, tuple) or any(
        not isinstance(code, str) or re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", code) is None
        for code in extra_reasons
    ):
        raise ValuationRejected("VALUATION_INPUT_INVALID")
    normalized = _prices(prices, instrument_id, account.currency, as_of, known_at)
    balances = kernel.project(account)
    valued = kernel.value_account(account, normalized, price_at=as_of, known_at=known_at)
    reasons = [_reason(code, instrument_id) for code in extra_reasons]
    if account.issues:
        reasons.append(_reason("ACCOUNT_INTEGRITY_ISSUE", instrument_id))
    if any(
        order.status == "pending"
        or (order.status == "accepted" and order.session.opens_at <= as_of)
        for order in account.orders
    ):
        reasons.append(_reason("EXECUTION_UNRESOLVED", instrument_id))
    exposed = any(
        event.instrument_id == instrument_id and event.quantity > 0 for event in account.events
    )
    if account.entitlements:
        exposed = True
    reasons.extend(
        _actions(
            actions,
            instrument_id,
            account.currency,
            account.created_at,
            as_of,
            known_at,
            exposed,
            account,
        )
    )
    by_id = {item.price.instrument_id: item for item in prices}
    positions = []
    for position in balances.positions:
        if not position.quantity:
            continue
        receipt = by_id.get(position.instrument_id)
        current = receipt is not None and receipt.price.as_of == as_of
        if not current:
            reasons.append(
                _reason(
                    "PRICE_MISSING" if receipt is None else "PRICE_STALE", position.instrument_id
                )
            )
        positions.append(
            {
                "instrument_id": position.instrument_id,
                "quantity": position.quantity,
                "cost": position.cost,
                "unit_price": receipt.price.amount if current else None,
                "market_value": position.quantity * receipt.price.amount if current else None,
                "source_ref": receipt.bar_id if receipt is not None else None,
            }
        )
    reasons = list({(item["code"], item["instrument_id"]): item for item in reasons}.values())
    complete = not reasons and valued.complete
    if not complete:
        for position in positions:
            position["market_value"] = None
    return replay.encode(
        {
            "contract": "account-valuation/v1",
            "account_id": account.account_id,
            "instrument_id": instrument_id,
            "currency": account.currency,
            "account_revision": revision,
            "account_state_hash": state_hash,
            "binding_hash": binding_hash,
            "as_of": as_of,
            "known_at": known_at,
            "status": "complete" if complete else "incomplete",
            "components": {
                "cash": balances.cash,
                "frozen_cash": balances.frozen,
                "available_cash": balances.available_cash,
                "fees": balances.fees,
                "held_market_value": valued.market_value if complete else None,
                "receivables": valued.receivables,
                "payables": valued.payables,
                "equity": valued.equity if complete else None,
            },
            "positions": positions,
            "sources": [
                {
                    "instrument_id": item.price.instrument_id,
                    "source_id": item.source_id,
                    "snapshot_id": item.snapshot_id,
                    "bar_id": item.bar_id,
                    "price_as_of": item.price.as_of,
                    "available_at": item.price.available_at,
                    "recorded_at": item.recorded_at,
                    "input_hash": item.input_hash,
                }
                for item in prices
            ],
            "reasons": reasons,
        }
    )
