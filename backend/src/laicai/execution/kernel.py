"""Deterministic, long-only, single-currency mechanism tests, never a live broker.

All state is immutable. Persisting events, source coverage and prospective-clock
attestation belong to the service layer and are deliberately absent here.
"""

from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal, localcontext
from functools import wraps
from typing import Literal

D = Decimal
ZERO = D("0")


def _decimal(value: Decimal, name: str, *, positive: bool = False) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise ValueError(f"{name} must be a finite Decimal")
    if value < 0 or (positive and value == 0):
        raise ValueError(f"{name} must be {'positive' if positive else 'nonnegative'}")
    if value > D("1e18") or value.as_tuple().exponent < -12:
        raise ValueError(f"{name} exceeds supported precision or magnitude")


def _time(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timestamps must be timezone-aware")


def _id(value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("identifiers must be nonempty strings")


def _exact(function):
    """Do not inherit a caller's Decimal precision or rounding mode."""

    @wraps(function)
    def wrapped(*args, **kwargs):
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            return function(*args, **kwargs)

    return wrapped


@dataclass(frozen=True)
class Rules:
    currency: str
    lot_size: Decimal
    tick_size: Decimal
    buy_fee_rate: Decimal
    sell_fee_rate: Decimal
    minimum_fee: Decimal
    buy_tax_rate: Decimal
    sell_tax_rate: Decimal
    slippage_bps: Decimal
    money_quantum: Decimal
    participation: Decimal
    cash_buffer: Decimal
    # This is a frozen experiment assumption, not an exchange's actual deadline.
    cutoff_minutes: int = 15
    # None leaves this generic mechanism unbounded; it does not approve market rules.
    max_order_quantity: Decimal | None = None

    def __post_init__(self):
        _id(self.currency)
        for name in ("lot_size", "tick_size", "money_quantum"):
            _decimal(getattr(self, name), name, positive=True)
        if self.money_quantum.normalize().as_tuple().digits != (1,):
            raise ValueError("money_quantum must be a power of ten")
        for name in ("buy_fee_rate", "sell_fee_rate", "buy_tax_rate", "sell_tax_rate"):
            _decimal(getattr(self, name), name)
            if getattr(self, name) > 1:
                raise ValueError("rates must be <= 1")
        for name in ("minimum_fee", "slippage_bps", "cash_buffer"):
            _decimal(getattr(self, name), name)
        _decimal(self.participation, "participation", positive=True)
        if self.participation > 1 or self.slippage_bps >= 10000:
            raise ValueError("invalid participation or slippage")
        if type(self.cutoff_minutes) is not int or self.cutoff_minutes <= 0:
            raise ValueError("cutoff_minutes must be a positive integer")
        if self.max_order_quantity is not None:
            _decimal(self.max_order_quantity, "max_order_quantity", positive=True)
            with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
                if self.max_order_quantity % self.lot_size:
                    raise ValueError("max_order_quantity must be a whole number of lots")


@dataclass(frozen=True)
class Session:
    opens_at: datetime
    closes_at: datetime

    def __post_init__(self):
        _time(self.opens_at)
        _time(self.closes_at)
        if self.closes_at <= self.opens_at:
            raise ValueError("session close must follow open")


@dataclass(frozen=True)
class Calendar:
    sessions: tuple[Session, ...]
    covers_from: datetime
    covers_through: datetime
    available_at: datetime

    def __post_init__(self):
        for stamp in (self.covers_from, self.covers_through, self.available_at):
            _time(stamp)
        if not isinstance(self.sessions, tuple) or self.covers_from >= self.covers_through:
            raise ValueError("calendar requires immutable sessions and a coverage interval")
        previous = self.covers_from
        for session in self.sessions:
            if session.opens_at < previous or session.closes_at > self.covers_through:
                raise ValueError("sessions overlap, are unsorted, or exceed calendar coverage")
            previous = session.closes_at


@dataclass(frozen=True)
class Request:
    order_id: str
    intent_id: str
    instrument_id: str
    side: Literal["buy", "sell"]
    quantity: Decimal
    cash_budget: Decimal
    decision_at: datetime
    data_available_at: datetime
    submitted_at: datetime
    historical_volume: Decimal
    historical_volume_at: datetime
    historical_volume_available_at: datetime

    def __post_init__(self):
        for value in (self.order_id, self.intent_id, self.instrument_id):
            _id(value)
        if self.side not in ("buy", "sell"):
            raise ValueError("only long-only buy/sell is supported")
        _decimal(self.quantity, "quantity", positive=True)
        _decimal(self.cash_budget, "cash_budget")
        _decimal(self.historical_volume, "historical_volume")
        for stamp in (
            self.decision_at,
            self.data_available_at,
            self.submitted_at,
            self.historical_volume_at,
            self.historical_volume_available_at,
        ):
            _time(stamp)
        if not self.data_available_at <= self.decision_at <= self.submitted_at:
            raise ValueError("decision inputs must be available before decision and submission")
        if not (
            self.historical_volume_at <= self.historical_volume_available_at <= self.submitted_at
        ):
            raise ValueError("liquidity budget cannot use future or not-yet-available volume")
        if self.side == "sell" and self.cash_budget != 0:
            raise ValueError("sell orders have no cash budget")


@dataclass(frozen=True)
class OpenEvidence:
    evidence_id: str
    instrument_id: str
    opens_at: datetime
    available_at: datetime
    state: Literal["tradable", "missing", "suspended", "zero_volume", "price_limit_blocked"]
    open_price: Decimal | None

    def __post_init__(self):
        _id(self.evidence_id)
        _id(self.instrument_id)
        _time(self.opens_at)
        _time(self.available_at)
        if self.available_at < self.opens_at:
            raise ValueError("execution evidence cannot precede its opening")
        if self.state not in (
            "tradable",
            "missing",
            "suspended",
            "zero_volume",
            "price_limit_blocked",
        ):
            raise ValueError("unknown opening evidence state")
        if self.open_price is not None:
            _decimal(self.open_price, "open_price", positive=True)
        if self.state != "tradable" and self.open_price is not None:
            raise ValueError("non-tradable evidence must not carry an execution price")


@dataclass(frozen=True)
class Order:
    request: Request
    rules: Rules
    session: Session
    liquidity_cap: Decimal
    status: str = "accepted"
    filled_quantity: Decimal = ZERO
    cancelled_quantity: Decimal = ZERO
    reason: str | None = None
    execution_price: Decimal | None = None
    confirmed_at: datetime | None = None
    evidence: OpenEvidence | None = None

    @property
    def cutoff_at(self) -> datetime:
        return self.session.opens_at - timedelta(minutes=self.rules.cutoff_minutes)


@dataclass(frozen=True)
class Event:
    event_id: str
    kind: str
    effective_at: datetime
    booked_at: datetime
    instrument_id: str = ""
    claim_id: str = ""
    cash: Decimal = ZERO
    frozen: Decimal = ZERO
    quantity: Decimal = ZERO
    cost: Decimal = ZERO
    receivable: Decimal = ZERO
    payable: Decimal = ZERO
    commission: Decimal = ZERO
    tax: Decimal = ZERO
    realized_pnl: Decimal = ZERO
    reason: str = ""


@dataclass(frozen=True)
class Dividend:
    action_id: str
    instrument_id: str
    currency: str
    record_at: datetime
    ex_at: datetime
    pay_at: datetime
    available_at: datetime
    gross_per_share: Decimal
    withholding_rate: Decimal
    money_quantum: Decimal

    def __post_init__(self):
        for value in (self.action_id, self.instrument_id, self.currency):
            _id(value)
        for stamp in (self.record_at, self.ex_at, self.pay_at, self.available_at):
            _time(stamp)
        if not self.record_at < self.ex_at <= self.pay_at:
            raise ValueError("dividend requires record < ex <= payment")
        _decimal(self.gross_per_share, "gross_per_share")
        _decimal(self.withholding_rate, "withholding_rate")
        _decimal(self.money_quantum, "money_quantum", positive=True)
        if self.withholding_rate > 1 or self.money_quantum.normalize().as_tuple().digits != (1,):
            raise ValueError("invalid withholding or money quantum")


@dataclass(frozen=True)
class Entitlement:
    dividend: Dividend
    quantity: Decimal


@dataclass(frozen=True)
class Account:
    account_id: str
    currency: str
    initial_cash: Decimal
    created_at: datetime
    events: tuple[Event, ...] = ()
    orders: tuple[Order, ...] = ()
    entitlements: tuple[Entitlement, ...] = ()
    desired_state: Literal["created", "running", "paused", "stopped"] = "running"
    issues: tuple[str, ...] = ()

    def __post_init__(self):
        _id(self.account_id)
        _id(self.currency)
        _decimal(self.initial_cash, "initial_cash", positive=True)
        _time(self.created_at)
        if self.desired_state not in ("created", "running", "paused", "stopped"):
            raise ValueError("invalid desired account state")
        if not all(
            isinstance(value, tuple)
            for value in (self.events, self.orders, self.entitlements, self.issues)
        ):
            raise ValueError("account collections must be immutable tuples")


@dataclass(frozen=True)
class Position:
    instrument_id: str
    quantity: Decimal
    cost: Decimal

    @property
    @_exact
    def average_cost(self) -> Decimal | None:
        return self.cost / self.quantity if self.quantity else None


@dataclass(frozen=True)
class Projection:
    cash: Decimal
    frozen: Decimal
    positions: tuple[Position, ...]
    receivables: tuple[tuple[str, Decimal], ...]
    payables: tuple[tuple[str, Decimal], ...]
    fees: Decimal
    realized_pnl: Decimal

    @property
    @_exact
    def available_cash(self) -> Decimal:
        return self.cash - self.frozen

    def position(self, instrument_id: str) -> Position:
        return next(
            (position for position in self.positions if position.instrument_id == instrument_id),
            Position(instrument_id, ZERO, ZERO),
        )


@_exact
def project(account: Account) -> Projection:
    """Rebuild balances only from the immutable financial event sequence."""
    cash, frozen, fees, pnl = account.initial_cash, ZERO, ZERO, ZERO
    positions: dict[str, tuple[Decimal, Decimal]] = {}
    receivables: dict[str, Decimal] = {}
    payables: dict[str, Decimal] = {}
    seen: set[str] = set()
    last = account.created_at
    for event in account.events:
        _id(event.event_id)
        _time(event.effective_at)
        _time(event.booked_at)
        if event.event_id in seen or event.booked_at < last:
            raise ValueError("duplicate or non-chronological event sequence")
        if not account.created_at <= event.effective_at <= event.booked_at:
            raise ValueError("invalid event effective time")
        for name in (
            "cash",
            "frozen",
            "quantity",
            "cost",
            "receivable",
            "payable",
            "commission",
            "tax",
            "realized_pnl",
        ):
            value = getattr(event, name)
            if not isinstance(value, Decimal) or not value.is_finite():
                raise ValueError("event values must be finite Decimals")
        if event.commission < 0 or event.tax < 0:
            raise ValueError("expenses must not be negative")
        seen.add(event.event_id)
        last = event.booked_at
        cash += event.cash
        frozen += event.frozen
        fees += event.commission + event.tax
        pnl += event.realized_pnl
        if event.instrument_id:
            quantity, cost = positions.get(event.instrument_id, (ZERO, ZERO))
            positions[event.instrument_id] = quantity + event.quantity, cost + event.cost
            if quantity + event.quantity < 0 or cost + event.cost < 0:
                raise ValueError("short positions and negative cost are forbidden")
            if quantity + event.quantity == 0 and cost + event.cost != 0:
                raise ValueError("empty positions cannot retain cost")
        elif event.quantity or event.cost:
            raise ValueError("position changes require an instrument")
        if event.claim_id:
            receivables[event.claim_id] = receivables.get(event.claim_id, ZERO) + event.receivable
            payables[event.claim_id] = payables.get(event.claim_id, ZERO) + event.payable
            if receivables[event.claim_id] < 0 or payables[event.claim_id] < 0:
                raise ValueError("claims cannot be paid twice")
        elif event.receivable or event.payable:
            raise ValueError("claim changes require a claim id")
        if cash < 0 or frozen < 0 or frozen > cash:
            raise ValueError("cash and reservations violate the no-leverage invariant")
    return Projection(
        cash,
        frozen,
        tuple(Position(key, quantity, cost) for key, (quantity, cost) in sorted(positions.items())),
        tuple(sorted(receivables.items())),
        tuple(sorted(payables.items())),
        fees,
        pnl,
    )


def _append(account: Account, event: Event) -> Account:
    old = next((item for item in account.events if item.event_id == event.event_id), None)
    if old is not None:
        if old != event:
            raise ValueError("event id was reused with different content")
        return account
    result = replace(account, events=(*account.events, event))
    project(result)
    return result


def _order(account: Account, order_id: str) -> Order:
    try:
        return next(order for order in account.orders if order.request.order_id == order_id)
    except StopIteration as error:
        raise ValueError("unknown order") from error


def _replace_order(account: Account, order: Order) -> Account:
    return replace(
        account,
        orders=tuple(
            order if item.request.order_id == order.request.order_id else item
            for item in account.orders
        ),
    )


def next_legal_session(decision_at: datetime, calendar: Calendar) -> Session:
    _time(decision_at)
    if not calendar.covers_from <= decision_at < calendar.covers_through:
        raise ValueError("decision is outside proven calendar coverage")
    try:
        return next(session for session in calendar.sessions if session.opens_at > decision_at)
    except StopIteration as error:
        raise ValueError("next legal opening is outside proven calendar coverage") from error


@_exact
def submit_order(account: Account, request: Request, rules: Rules, calendar: Calendar) -> Account:
    old = next(
        (order for order in account.orders if order.request.order_id == request.order_id), None
    )
    if old:
        if old.request != request or old.rules != rules:
            raise ValueError("order id was reused with different content")
        return account
    if any(order.request.intent_id == request.intent_id for order in account.orders):
        raise ValueError("intent already has an order")
    if account.desired_state != "running" or account.issues:
        raise ValueError("account is not eligible for new orders")
    if any(order.status == "pending" for order in account.orders):
        raise ValueError("unknown execution must be resolved before further trading")
    if account.currency != rules.currency:
        raise ValueError("cross-currency execution is unsupported")
    if calendar.available_at > request.submitted_at:
        raise ValueError("calendar was not available at submission")
    session = next_legal_session(request.decision_at, calendar)
    if request.submitted_at >= session.opens_at - timedelta(minutes=rules.cutoff_minutes):
        raise ValueError("missed submission cutoff; cannot skip or backfill an execution")
    if request.quantity % rules.lot_size:
        raise ValueError("quantity must be a whole number of lots")
    if rules.max_order_quantity is not None and request.quantity > rules.max_order_quantity:
        raise ValueError("quantity exceeds the frozen maximum order quantity")
    balances = project(account)
    if request.side == "buy":
        if (
            request.cash_budget <= 0
            or request.cash_budget > balances.available_cash - rules.cash_buffer
        ):
            raise ValueError("cash budget exceeds available cash after buffer")
    else:
        reserved = sum(
            (
                order.request.quantity
                for order in account.orders
                if (
                    order.request.side == "sell"
                    and order.status in ("accepted", "pending")
                    and order.request.instrument_id == request.instrument_id
                )
            ),
            ZERO,
        )
        if request.quantity > balances.position(request.instrument_id).quantity - reserved:
            raise ValueError("insufficient unreserved long position")
    cap = (request.historical_volume * rules.participation / rules.lot_size).to_integral_value(
        rounding=ROUND_FLOOR
    ) * rules.lot_size
    order = Order(request, rules, session, cap)
    result = _append(
        account,
        Event(
            f"order:{request.order_id}:reserve",
            "order_accepted",
            request.submitted_at,
            request.submitted_at,
            frozen=request.cash_budget,
        ),
    )
    return replace(result, orders=(*result.orders, order))


@_exact
def fees_for(quantity: Decimal, price: Decimal, side: str, rules: Rules) -> tuple[Decimal, Decimal]:
    _decimal(quantity, "quantity")
    _decimal(price, "price", positive=True)
    if side not in ("buy", "sell"):
        raise ValueError("invalid fee side")
    if quantity == 0:
        return ZERO, ZERO
    notional = quantity * price
    rate = rules.buy_fee_rate if side == "buy" else rules.sell_fee_rate
    tax_rate = rules.buy_tax_rate if side == "buy" else rules.sell_tax_rate
    return (
        max(rules.minimum_fee, notional * rate).quantize(rules.money_quantum),
        (notional * tax_rate).quantize(rules.money_quantum),
    )


def _affordable(maximum: Decimal, price: Decimal, budget: Decimal, rules: Rules) -> Decimal:
    # Binary search avoids a per-lot loop for tiny lot sizes or very large budgets.
    low, high = 0, int(maximum / rules.lot_size)
    while low < high:
        middle = (low + high + 1) // 2
        quantity = D(middle) * rules.lot_size
        commission, tax = fees_for(quantity, price, "buy", rules)
        if quantity * price + commission + tax <= budget:
            low = middle
        else:
            high = middle - 1
    return D(low) * rules.lot_size


@_exact
def confirm_open(
    account: Account, order_id: str, evidence: OpenEvidence | None, confirmed_at: datetime
) -> Account:
    """Confirm one frozen execution opportunity after its close, using opening evidence only."""
    _time(confirmed_at)
    order = _order(account, order_id)
    if order.status not in ("accepted", "pending"):
        if order.evidence == evidence:
            return account
        raise ValueError("terminal order cannot be rewritten with revised evidence")
    if confirmed_at < order.session.closes_at:
        raise ValueError("daily execution must not be confirmed before the session closes")
    if evidence is not None:
        if (
            evidence.instrument_id != order.request.instrument_id
            or evidence.opens_at != order.session.opens_at
        ):
            raise ValueError("execution evidence belongs to another instrument or opening")
        if evidence.available_at > confirmed_at:
            raise ValueError("execution evidence was not yet available")
    if (
        evidence is None
        or evidence.state == "missing"
        or (evidence.state == "tradable" and evidence.open_price is None)
    ):
        if order.status == "pending":
            return account
        result = _append(
            account,
            Event(
                f"order:{order_id}:pending",
                "execution_pending",
                order.session.opens_at,
                confirmed_at,
                reason="missing_open_evidence",
            ),
        )
        return _replace_order(
            result, replace(order, status="pending", reason="missing_open_evidence")
        )
    request, rules = order.request, order.rules
    quantity, price, commission, tax = ZERO, None, ZERO, ZERO
    reason = evidence.state
    if evidence.state == "tradable":
        assert evidence.open_price is not None
        if evidence.open_price % rules.tick_size:
            raise ValueError("raw opening price violates the frozen tick size")
        multiplier = 1 + rules.slippage_bps / 10000 * (1 if request.side == "buy" else -1)
        rounding = ROUND_CEILING if request.side == "buy" else ROUND_FLOOR
        price = (evidence.open_price * multiplier / rules.tick_size).to_integral_value(
            rounding=rounding
        ) * rules.tick_size
        if price <= 0:
            raise ValueError("slippage/tick rules produced a nonpositive execution price")
        quantity = min(request.quantity, order.liquidity_cap)
        if request.side == "buy":
            quantity = _affordable(quantity, price, request.cash_budget, rules)
        commission, tax = fees_for(quantity, price, request.side, rules)
        if request.side == "sell" and commission + tax > quantity * price:
            quantity, commission, tax = ZERO, ZERO, ZERO
        reason = "filled" if quantity == request.quantity else "budget_or_liquidity_limit"
    balances = project(account)
    notional = quantity * price if price is not None else ZERO
    total_fee = commission + tax
    if request.side == "buy":
        cash_delta, cost_delta, quantity_delta, pnl = (
            -notional - total_fee,
            notional + total_fee,
            quantity,
            ZERO,
        )
    else:
        position = balances.position(request.instrument_id)
        if quantity == position.quantity:
            removed_cost = position.cost
        else:
            removed_cost = position.cost * quantity / position.quantity if quantity else ZERO
        cash_delta, cost_delta, quantity_delta = notional - total_fee, -removed_cost, -quantity
        pnl = cash_delta - removed_cost
    # Reservation belongs to cash already. Release it without adding it to cash.
    result = _append(
        account,
        Event(
            f"order:{order_id}:settle",
            "fill" if quantity else "unfilled",
            order.session.opens_at,
            confirmed_at,
            instrument_id=request.instrument_id,
            cash=cash_delta,
            frozen=-request.cash_budget,
            quantity=quantity_delta,
            cost=cost_delta,
            commission=commission,
            tax=tax,
            realized_pnl=pnl,
            reason=reason,
        ),
    )
    remaining = request.quantity - quantity
    if remaining:
        result = _append(
            result,
            Event(
                f"order:{order_id}:cancel_remainder",
                "remainder_cancelled",
                order.session.closes_at,
                confirmed_at,
                reason=reason,
            ),
        )
    status = "filled" if not remaining else ("partial_cancelled" if quantity else "cancelled")
    return _replace_order(
        result,
        replace(
            order,
            status=status,
            filled_quantity=quantity,
            cancelled_quantity=remaining,
            execution_price=price if quantity else None,
            confirmed_at=confirmed_at,
            evidence=evidence,
            reason=reason,
        ),
    )


@_exact
def cancel_before_cutoff(account: Account, order_id: str, at: datetime) -> Account:
    _time(at)
    order = _order(account, order_id)
    if order.status == "cancelled" and order.reason == "user_cancelled":
        return account
    if order.status != "accepted" or at >= order.cutoff_at or at < order.request.submitted_at:
        raise ValueError("only an unlocked order may be cancelled")
    result = _append(
        account,
        Event(
            f"order:{order_id}:user_cancel",
            "order_cancelled",
            at,
            at,
            frozen=-order.request.cash_budget,
            reason="user_cancelled",
        ),
    )
    return _replace_order(
        result,
        replace(
            order,
            status="cancelled",
            cancelled_quantity=order.request.quantity,
            reason="user_cancelled",
        ),
    )


def set_desired_state(account: Account, state: str, at: datetime, event_id: str) -> Account:
    if state not in ("running", "paused", "stopped"):
        raise ValueError("invalid desired state")
    if account.desired_state == "created" and state == "paused":
        raise ValueError("an experiment must be activated before it can be paused")
    result = _append(account, Event(event_id, "desired_state", at, at, reason=state))
    if result is account:
        return account
    # A pause cannot retroactively cancel a locked order; confirmation still works.
    return replace(result, desired_state=state)


@_exact
def register_dividend(account: Account, dividend: Dividend, at: datetime) -> Account:
    _time(at)
    old = next(
        (item for item in account.entitlements if item.dividend.action_id == dividend.action_id),
        None,
    )
    if old:
        if old.dividend != dividend:
            raise ValueError("dividend id was reused with revised terms")
        return account
    if dividend.currency != account.currency:
        raise ValueError("cross-currency dividend is unsupported")
    if not dividend.available_at <= at or not dividend.record_at <= at < dividend.ex_at:
        raise ValueError("entitlement must be recorded with available terms before ex-date")
    if any(
        order.status in ("accepted", "pending")
        and (
            order.request.instrument_id == dividend.instrument_id
            and order.session.opens_at <= dividend.record_at
        )
        for order in account.orders
    ):
        raise ValueError("cannot fix entitlement while record-date execution is unresolved")
    quantity = sum(
        (
            event.quantity
            for event in account.events
            if (
                event.instrument_id == dividend.instrument_id
                and event.effective_at <= dividend.record_at
            )
        ),
        ZERO,
    )
    result = _append(
        account,
        Event(
            f"dividend:{dividend.action_id}:record",
            "dividend_record",
            dividend.record_at,
            at,
            instrument_id=dividend.instrument_id,
        ),
    )
    return replace(result, entitlements=(*result.entitlements, Entitlement(dividend, quantity)))


def _entitlement(account: Account, action_id: str) -> Entitlement:
    try:
        return next(item for item in account.entitlements if item.dividend.action_id == action_id)
    except StopIteration as error:
        raise ValueError("dividend entitlement is not registered") from error


@_exact
def accrue_dividend(account: Account, action_id: str, at: datetime) -> Account:
    _time(at)
    entitlement = _entitlement(account, action_id)
    dividend = entitlement.dividend
    if any(event.event_id == f"dividend:{action_id}:accrue" for event in account.events):
        return account
    if at < dividend.ex_at:
        raise ValueError("dividend cannot accrue before ex-date")
    amount = (entitlement.quantity * dividend.gross_per_share).quantize(dividend.money_quantum)
    tax = (amount * dividend.withholding_rate).quantize(dividend.money_quantum)
    return _append(
        account,
        Event(
            f"dividend:{action_id}:accrue",
            "dividend_receivable",
            dividend.ex_at,
            at,
            claim_id=f"dividend:{action_id}",
            receivable=amount,
            payable=tax,
        ),
    )


@_exact
def pay_dividend(account: Account, action_id: str, at: datetime) -> Account:
    _time(at)
    entitlement = _entitlement(account, action_id)
    dividend = entitlement.dividend
    if any(event.event_id == f"dividend:{action_id}:pay" for event in account.events):
        return account
    if at < dividend.pay_at:
        raise ValueError("dividend cannot be paid before payment date")
    if not any(event.event_id == f"dividend:{action_id}:accrue" for event in account.events):
        raise ValueError("dividend must be accrued before payment")
    amount = (entitlement.quantity * dividend.gross_per_share).quantize(dividend.money_quantum)
    tax = (amount * dividend.withholding_rate).quantize(dividend.money_quantum)
    return _append(
        account,
        Event(
            f"dividend:{action_id}:pay",
            "dividend_payment",
            dividend.pay_at,
            at,
            claim_id=f"dividend:{action_id}",
            cash=amount - tax,
            receivable=-amount,
            payable=-tax,
        ),
    )


@_exact
def apply_split(
    account: Account,
    action_id: str,
    instrument_id: str,
    ratio: Decimal,
    effective_at: datetime,
    available_at: datetime,
    at: datetime,
) -> Account:
    _id(action_id)
    _id(instrument_id)
    _decimal(ratio, "split ratio", positive=True)
    for stamp in (effective_at, available_at, at):
        _time(stamp)
    if effective_at > at or available_at > at:
        raise ValueError("split is not effective or not yet available")
    event_id = f"split:{action_id}"
    old = next((event for event in account.events if event.event_id == event_id), None)
    signature = f"ratio={ratio};known={available_at.isoformat()}"
    if old:
        if (
            old.instrument_id != instrument_id
            or old.effective_at != effective_at
            or old.reason != signature
        ):
            raise ValueError("split id was reused with revised terms")
        return account
    if any(
        order.status in ("accepted", "pending") and order.request.instrument_id == instrument_id
        for order in account.orders
    ):
        raise ValueError("resolve outstanding orders before changing share units")
    # Late data cannot silently apply today's position to a past corporate action.
    if any(
        event.instrument_id == instrument_id and event.effective_at > effective_at
        for event in account.events
    ):
        raise ValueError("late split requires a separate revised report, not rewriting this ledger")
    position = project(account).position(instrument_id)
    result = _append(
        account,
        Event(
            event_id,
            "split",
            effective_at,
            at,
            instrument_id=instrument_id,
            quantity=position.quantity * (ratio - 1),
            reason=signature,
        ),
    )
    if position.quantity * ratio % 1:
        # Cash-in-lieu and fractional-share settlement need an asset-specific adapter.
        return mark_incomplete(result, "fractional_split_entitlement", at, f"{event_id}:fractional")
    return result


def mark_incomplete(account: Account, reason: str, at: datetime, event_id: str) -> Account:
    _id(reason)
    result = _append(account, Event(event_id, "integrity_issue", at, at, reason=reason))
    return replace(result, issues=tuple(dict.fromkeys((*result.issues, reason))))


@dataclass(frozen=True)
class Price:
    instrument_id: str
    currency: str
    amount: Decimal
    as_of: datetime
    available_at: datetime
    basis: Literal["raw"]

    def __post_init__(self):
        _id(self.instrument_id)
        _id(self.currency)
        _decimal(self.amount, "price", positive=True)
        _time(self.as_of)
        _time(self.available_at)
        if self.as_of > self.available_at or self.basis != "raw":
            raise ValueError("valuation needs available, unadjusted prices")


@dataclass(frozen=True)
class Valuation:
    as_of: datetime
    complete: bool
    reasons: tuple[str, ...]
    cash: Decimal
    frozen: Decimal
    market_value: Decimal | None
    receivables: Decimal
    payables: Decimal
    equity: Decimal | None
    nav: Decimal | None
    cumulative_return: Decimal | None


@_exact
def value_account(
    account: Account,
    prices: tuple[Price, ...],
    *,
    price_at: datetime,
    known_at: datetime,
) -> Valuation:
    _time(price_at)
    _time(known_at)
    if price_at > known_at or price_at < account.created_at:
        raise ValueError("invalid valuation time")
    if any(
        event.booked_at > known_at
        or (
            event.effective_at > price_at
            and any(
                (
                    event.cash,
                    event.frozen,
                    event.quantity,
                    event.cost,
                    event.receivable,
                    event.payable,
                )
            )
        )
        for event in account.events
    ):
        raise ValueError("past valuations need the corresponding historical account state")
    by_id = {price.instrument_id: price for price in prices}
    if len(by_id) != len(prices):
        raise ValueError("duplicate instrument valuation")
    for price in prices:
        if (
            price.currency != account.currency
            or price.available_at > known_at
            or price.as_of > price_at
        ):
            raise ValueError("wrong-currency or future valuation price")
    balances = project(account)
    reasons = list(account.issues)
    if any(order.status == "pending" for order in account.orders):
        reasons.append("unresolved_execution")
    market_value = ZERO
    for position in balances.positions:
        if not position.quantity:
            continue
        price = by_id.get(position.instrument_id)
        if price is None:
            reasons.append(f"missing_price:{position.instrument_id}")
        elif price.as_of != price_at:
            reasons.append(f"stale_price:{position.instrument_id}")
        else:
            market_value += position.quantity * price.amount
    receivables = sum((amount for _, amount in balances.receivables), ZERO)
    payables = sum((amount for _, amount in balances.payables), ZERO)
    complete = not reasons
    equity = balances.cash + market_value + receivables - payables if complete else None
    nav = equity / account.initial_cash if equity is not None else None
    return Valuation(
        price_at,
        complete,
        tuple(dict.fromkeys(reasons)),
        balances.cash,
        balances.frozen,
        market_value if complete else None,
        receivables,
        payables,
        equity,
        nav,
        nav - 1 if nav is not None else None,
    )


def submit_buy_and_hold(
    account: Account,
    request: Request,
    rules: Rules,
    calendar: Calendar,
    *,
    activated_at: datetime | None = None,
) -> Account:
    """An independent shadow account's first legal opportunity, not a bullish-signal callback.

    Its caller supplies the explicit activation as decision_at and a precommitted
    quantity/budget/history. Residual cash stays cash; this never retries later dates.
    """
    if any(order.request.order_id == request.order_id for order in account.orders):
        return submit_order(account, request, rules, calendar)
    if account.orders or account.events or request.side != "buy":
        raise ValueError("buy-and-hold initialization requires a fresh independent account")
    if account.desired_state == "created":
        if activated_at is not None:
            _time(activated_at)
        if (
            activated_at is None
            or not account.created_at <= activated_at <= request.submitted_at
            or request.decision_at != activated_at
        ):
            raise ValueError("a created benchmark requires its original activation boundary")
        account = set_desired_state(
            account, "running", request.submitted_at, "benchmark-activation:" + request.intent_id
        )
    elif activated_at is not None or request.decision_at != account.created_at:
        raise ValueError(
            "a running benchmark must retain its original experiment creation boundary"
        )
    return submit_order(account, request, rules, calendar)
