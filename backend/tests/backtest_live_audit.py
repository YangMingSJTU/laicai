"""Independent Decimal oracle for complete, action-free dual-MA historical reports.

Only frozen input dataclasses are read. This module never imports the production
engine, accounting functions, strategy registry, database, or network clients.
Passing verifies arithmetic against the supplied sealed bars, not source rights,
point-in-time vintages, corporate-action completeness, or prospective performance.
Unsupported evidence/action cases fail explicitly instead of weakening the audit.
"""

import hashlib
import json
from dataclasses import dataclass, fields, is_dataclass
from datetime import datetime, timedelta
from decimal import (
    ROUND_CEILING,
    ROUND_FLOOR,
    ROUND_HALF_UP,
    Context,
    Decimal,
    InvalidOperation,
    localcontext,
)

D = Decimal
ZERO = D("0")


class AuditUnsupported(ValueError):
    """The independent oracle does not cover this evidence or execution mode."""


def _plain(value):
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if is_dataclass(value):
        return {field.name: _plain(getattr(value, field.name)) for field in fields(value)}
    if isinstance(value, dict):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_plain(item) for item in value]
    return value


def _hash(value):
    return hashlib.sha256(
        json.dumps(
            _plain(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode()
    ).hexdigest()


def _equal(actual, expected, path):
    if isinstance(expected, Decimal):
        assert type(actual) is str, f"{path}: expected a decimal string"
        try:
            number = D(actual)
        except InvalidOperation:
            raise AssertionError(f"{path}: invalid decimal string") from None
        assert number.is_finite() and number == expected, f"{path}: {actual} != {expected}"
    elif isinstance(expected, datetime):
        assert type(actual) is str, f"{path}: expected a timestamp string"
        try:
            stamp = datetime.fromisoformat(actual)
        except ValueError:
            raise AssertionError(f"{path}: invalid timestamp string") from None
        assert stamp == expected, path
    elif isinstance(expected, dict):
        assert type(actual) is dict, path
        for key, item in expected.items():
            assert key in actual, f"{path}.{key}: missing"
            _equal(actual[key], item, f"{path}.{key}")
    elif isinstance(expected, list):
        assert type(actual) is list and len(actual) == len(expected), f"{path}: length mismatch"
        for index, item in enumerate(expected):
            _equal(actual[index], item, f"{path}[{index}]")
    else:
        assert type(actual) is type(expected) and actual == expected, (
            f"{path}: {actual} != {expected}"
        )


@dataclass
class _Book:
    account_id: str
    cash: Decimal
    frozen: Decimal = ZERO
    quantity: Decimal = ZERO
    cost: Decimal = ZERO
    fees: Decimal = ZERO
    pending: dict | None = None

    def __post_init__(self):
        self.orders, self.trades, self.events = [], [], []


def _event(book, event_id, kind, effective_at, booked_at, **changes):
    event = dict(
        event_id=event_id,
        kind=kind,
        effective_at=effective_at,
        booked_at=booked_at,
        instrument_id="",
        claim_id="",
        cash=ZERO,
        frozen=ZERO,
        quantity=ZERO,
        cost=ZERO,
        receivable=ZERO,
        payable=ZERO,
        commission=ZERO,
        tax=ZERO,
        realized_pnl=ZERO,
        reason="",
    )
    event.update(changes)
    book.events.append(event)


def _fees(quantity, price, side, rules):
    if not quantity:
        return ZERO, ZERO
    amount = quantity * price
    return (
        max(rules.minimum_fee, amount * getattr(rules, side + "_fee_rate")).quantize(
            rules.money_quantum
        ),
        (amount * getattr(rules, side + "_tax_rate")).quantize(rules.money_quantum),
    )


def _submit(spec, book, history, at, sessions, *, target=None, baseline=False):
    if book.pending:
        raise AuditUnsupported("unresolved execution")
    if not history or history[-1][1].volume is None:
        raise AuditUnsupported("missing prior price/liquidity")
    upcoming = next((item for item in sessions if item.opens_at > at), None)
    if upcoming is None:
        return "NO_NEXT_SESSION_IN_CALENDAR"
    if upcoming.closes_at + timedelta(minutes=spec.decision_delay_minutes) > spec.end_at:
        return "NEXT_EXECUTION_OUTSIDE_REPORT"
    if at >= upcoming.opens_at - timedelta(minutes=spec.rules.cutoff_minutes):
        return "SUBMISSION_CUTOFF_MISSED"
    prior_session, prior_bar, available = history[-1]
    rules = spec.rules
    if baseline:
        budget = min(spec.benchmark_budget, book.cash - book.frozen - rules.cash_buffer)
        delta = budget
    else:
        equity = book.cash + book.quantity * prior_bar.close
        delta = equity * target - book.quantity * prior_bar.close
        budget = min(
            max(ZERO, delta),
            book.cash - book.frozen - rules.cash_buffer,
            book.cash - book.frozen - equity * spec.strategy.min_cash_weight,
        )
    side = "buy" if delta > 0 else "sell"
    quantity = (abs(delta) / prior_bar.close / rules.lot_size).to_integral_value(
        rounding=ROUND_FLOOR
    ) * rules.lot_size
    quantity = min(quantity, book.quantity) if side == "sell" else quantity
    budget = (
        ZERO
        if side == "sell"
        else max(ZERO, budget).quantize(rules.money_quantum, rounding=ROUND_FLOOR)
    )
    if quantity == 0 or (side == "buy" and budget == 0):
        return "BELOW_LOT_OR_BUDGET"
    if rules.max_order_quantity is not None and quantity > rules.max_order_quantity:
        return "ORDER_QUANTITY_LIMIT_EXCEEDED"
    assert quantity % rules.lot_size == 0 and quantity > 0
    assert side == "sell" or ZERO < budget <= book.cash - book.frozen - rules.cash_buffer
    order_id = f"{book.account_id}:{at.isoformat()}"
    request = dict(
        order_id=order_id,
        intent_id=order_id,
        instrument_id=spec.instrument_id,
        side=side,
        quantity=quantity,
        cash_budget=budget,
        decision_at=at,
        data_available_at=available,
        submitted_at=at,
        historical_volume=prior_bar.volume,
        historical_volume_at=prior_session.closes_at,
        historical_volume_available_at=available,
    )
    cap = (prior_bar.volume * rules.participation / rules.lot_size).to_integral_value(
        rounding=ROUND_FLOOR
    ) * rules.lot_size
    order = dict(request=request, rules=_plain(rules), session=_plain(upcoming), liquidity_cap=cap)
    order["_session"] = upcoming
    book.pending = order
    book.orders.append(order)
    book.frozen += budget
    _event(book, f"order:{order_id}:reserve", "order_accepted", at, at, frozen=budget)
    return None


def _settle(spec, book, at, bars):
    order = book.pending
    if order is None or order["_session"].closes_at > at:
        return
    session = order["_session"]
    bar = bars.get(session.opens_at)
    if bar is None:
        raise AuditUnsupported("execution session has no sealed bar")
    available = bar.available_at or session.closes_at + timedelta(
        minutes=spec.decision_delay_minutes
    )
    if available > at:
        raise AuditUnsupported("execution evidence arrives after the daily confirmation")
    request, rules = order["request"], spec.rules
    assert bar.open % rules.tick_size == 0, "raw open violates tick size"
    side = request["side"]
    multiplier = D("1") + rules.slippage_bps / D("10000") * (1 if side == "buy" else -1)
    price = (bar.open * multiplier / rules.tick_size).to_integral_value(
        rounding=ROUND_CEILING if side == "buy" else ROUND_FLOOR
    ) * rules.tick_size
    maximum = min(request["quantity"], order["liquidity_cap"])
    if side == "buy":
        # Start from the fee-free upper bound and walk down whole lots. Independent
        # of the production binary-search implementation; exact rounded fees decide.
        lots = min(
            int(maximum / rules.lot_size), int(request["cash_budget"] / (price * rules.lot_size))
        )
        if lots > 1000000:
            raise AuditUnsupported("affordability walk exceeds the bounded oracle scope")
        while lots:
            candidate = D(lots) * rules.lot_size
            commission, tax = _fees(candidate, price, side, rules)
            if candidate * price + commission + tax <= request["cash_budget"]:
                break
            lots -= 1
        quantity = D(lots) * rules.lot_size
    else:
        quantity = maximum
    commission, tax = _fees(quantity, price, side, rules)
    if side == "sell" and commission + tax > quantity * price:
        quantity, commission, tax = ZERO, ZERO, ZERO
    reason = "filled" if quantity == request["quantity"] else "budget_or_liquidity_limit"
    notional = quantity * price
    if side == "buy":
        cash_delta, cost_delta, qty_delta, pnl = (
            -notional - commission - tax,
            notional + commission + tax,
            quantity,
            ZERO,
        )
    else:
        removed = (
            book.cost
            if quantity == book.quantity
            else (book.cost * quantity / book.quantity if quantity else ZERO)
        )
        cash_delta, cost_delta, qty_delta = notional - commission - tax, -removed, -quantity
        pnl = cash_delta - removed
    book.cash += cash_delta
    book.cost += cost_delta
    book.quantity += qty_delta
    book.frozen -= request["cash_budget"]
    book.fees += commission + tax
    assert book.cash >= 0 and book.frozen == 0 and book.quantity >= 0 and book.cost >= 0
    order_id = request["order_id"]
    _event(
        book,
        f"order:{order_id}:settle",
        "fill" if quantity else "unfilled",
        session.opens_at,
        at,
        instrument_id=spec.instrument_id,
        cash=cash_delta,
        frozen=-request["cash_budget"],
        quantity=qty_delta,
        cost=cost_delta,
        commission=commission,
        tax=tax,
        realized_pnl=pnl,
        reason=reason,
    )
    remainder = request["quantity"] - quantity
    if remainder:
        _event(
            book,
            f"order:{order_id}:cancel_remainder",
            "remainder_cancelled",
            session.closes_at,
            at,
            reason=reason,
        )
    order.update(
        status="filled" if not remainder else ("partial_cancelled" if quantity else "cancelled"),
        filled_quantity=quantity,
        cancelled_quantity=remainder,
        reason=reason,
        execution_price=price if quantity else None,
        confirmed_at=at,
        evidence=dict(
            evidence_id=f"open:{bar.source_hash}",
            instrument_id=spec.instrument_id,
            opens_at=session.opens_at,
            available_at=available,
            state=bar.state,
            open_price=bar.open,
        ),
    )
    if quantity:
        book.trades.append(
            dict(
                order_id=order_id,
                instrument_id=spec.instrument_id,
                side=side,
                quantity=quantity,
                price=price,
                commission=commission,
                tax=tax,
                assumed_executed_at=session.opens_at,
                confirmed_at=at,
            )
        )
    book.pending = None


def _value(spec, book, price_at, price):
    market = book.quantity * price if price is not None else ZERO
    assert price is not None or book.quantity == 0
    equity = book.cash + market
    nav = equity / spec.initial_cash
    return dict(
        as_of=price_at,
        complete=True,
        reasons=[],
        cash=book.cash,
        frozen=book.frozen,
        market_value=market,
        receivables=ZERO,
        payables=ZERO,
        equity=equity,
        nav=nav,
        cumulative_return=nav - 1,
    )


def _metrics(book, values):
    first, last = values[0], values[-1]
    peak, maximum, current = first["nav"], ZERO, ZERO
    for value in values:
        peak = max(peak, value["nav"])
        current = value["nav"] / peak - 1
        maximum = max(maximum, -current)
    average = sum((value["equity"] for value in values), ZERO) / len(values)
    amount = sum((trade["quantity"] * trade["price"] for trade in book.trades), ZERO)
    return dict(
        complete=True,
        as_of=last["as_of"],
        equity=last["equity"],
        nav=last["nav"],
        cumulative_return=last["cumulative_return"],
        interval_return=last["nav"] / first["nav"] - 1,
        maximum_drawdown=maximum,
        current_drawdown=current,
        fees=book.fees,
        order_count=len(book.orders),
        fill_count=len(book.trades),
        turnover=amount / average if average else None,
    )


def audit_dual_ma_price_only(spec, report: dict) -> dict:
    """Assert independently reconstructed values; return a compact verification summary.

    `spec` is a BacktestInput, `report` is the unredacted report_to_dict-shaped
    stored result (or its outer payload). Neither is mutated. Unsupported cases
    raise AuditUnsupported; discrepancies raise AssertionError with a field path.
    """
    if not __debug__:
        raise AuditUnsupported("independent audit requires Python assertions enabled")
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        return _audit(spec, report.get("result", report))


def _audit(spec, report):
    if spec.strategy.algorithm_id != "dual-ma" or spec.dividends or spec.splits:
        raise AuditUnsupported("only dual-ma and no frozen corporate actions are supported")
    if not spec.rules_coverage.complete or not spec.corporate_action_coverage.complete:
        raise AuditUnsupported("complete frozen rules/action coverage is required")
    if any(
        coverage.starts_at > spec.start_at or coverage.ends_at < spec.end_at
        for coverage in (spec.rules_coverage, spec.corporate_action_coverage)
    ):
        raise AuditUnsupported("frozen rules/action coverage does not span the report")
    if spec.availability_policy != "assume_after_close" and any(
        bar.available_at is None for bar in spec.bars
    ):
        raise AuditUnsupported("unknown bar availability without an explicit assumption")
    params = dict(spec.strategy.parameters)
    fast, slow = params["fast_period"], params["slow_period"]
    if not 1 <= fast < slow <= spec.strategy.minimum_history:
        raise AuditUnsupported("invalid or unsupported MA periods/minimum history")
    bars = {bar.session_open: bar for bar in spec.bars}
    sessions = spec.calendar.sessions
    if len(bars) != len(spec.bars) or list(bars) != sorted(bars):
        raise AuditUnsupported("unordered/duplicate bars")
    for bar in spec.bars:
        if bar.state != "tradable" or bar.open is None or bar.close is None or bar.volume is None:
            raise AuditUnsupported("oracle requires complete tradable open/close/volume evidence")
    span = [
        session
        for session in sessions
        if spec.start_at < session.closes_at
        and session.closes_at + timedelta(minutes=spec.decision_delay_minutes) <= spec.end_at
    ]
    if not span:
        raise AuditUnsupported("empty report interval")
    if any(session.opens_at not in bars for session in span):
        raise AuditUnsupported("report session has no sealed bar")
    daily = {
        session.closes_at + timedelta(minutes=spec.decision_delay_minutes): session
        for session in span
    }
    fingerprint = _hash(spec)
    _equal(report["input_hash"], fingerprint, "input_hash")
    assert report["manifest"]["input"] == _plain(spec), (
        "manifest does not bind the supplied frozen evidence"
    )
    books = {
        name: _Book(f"{name}:{fingerprint[:20]}", spec.initial_cash)
        for name in ("strategy", "benchmark")
    }
    series, decisions = [], []
    for at in sorted({spec.start_at, *daily}):
        for book in books.values():
            _settle(spec, book, at, bars)
        history = []
        for session in sessions:
            if session.closes_at > at:
                break
            bar = bars.get(session.opens_at)
            if bar is None:
                history = []
                continue
            available = bar.available_at or session.closes_at + timedelta(
                minutes=spec.decision_delay_minutes
            )
            if available > at:
                history = []
                continue
            history.append((session, bar, available))
        if at == spec.start_at:
            reason = _submit(spec, books["benchmark"], history, at, sessions, baseline=True)
            if reason:
                raise AuditUnsupported(f"benchmark cannot initialize: {reason}")
        session = daily.get(at)
        price_at = session.closes_at if session else at
        price = bars[session.opens_at].close if session else None
        if session and (bars[session.opens_at].available_at or at) > at:
            raise AuditUnsupported("valuation close is not available at daily clock")
        point = dict(as_of=price_at, known_at=at)
        for name, book in books.items():
            point[name] = _value(spec, book, price_at, price)
            point[name + "_daily_return"] = (
                point[name]["nav"] / series[-1][name]["nav"] - 1 if series else None
            )
        series.append(point)
        target, reason = None, None
        if len(history) < spec.strategy.minimum_history:
            reason = "INSUFFICIENT_SAMPLES"
        else:
            # Cross multiplication avoids rounded average comparisons entirely.
            closes = [bar.close for _, bar, _ in history]
            target = (
                spec.strategy.max_position_weight
                if sum(closes[-fast:], ZERO) * slow > sum(closes[-slow:], ZERO) * fast
                else ZERO
            )
            reason = _submit(spec, books["strategy"], history, at, sessions, target=target)
        order_id = (
            books["strategy"].pending["request"]["order_id"]
            if target is not None and reason is None
            else None
        )
        decisions.append(
            dict(
                decision_at=at,
                target_weight=target,
                reason_code=reason,
                history_count=len(history),
                history_hash=_hash(
                    [
                        (bar.session_open, bar.close, bar.available_at, bar.source_hash)
                        for _, bar, _ in history
                    ]
                ),
                order_id=order_id,
            )
        )
    _equal(report["series"], series, "series")
    _equal(report["decisions"], decisions, "decisions")
    for name, book in books.items():
        assert book.pending is None, f"{name}: pending order at end"
        orders = [
            {key: value for key, value in order.items() if key != "_session"}
            for order in book.orders
        ]
        _equal(
            report[name + "_account"],
            dict(
                account_id=book.account_id,
                currency=spec.currency,
                initial_cash=spec.initial_cash,
                created_at=spec.start_at,
                events=book.events,
                orders=orders,
                entitlements=[],
                desired_state="running",
                issues=[],
            ),
            name + "_account",
        )
        _equal(report[name + "_trades"], book.trades, name + "_trades")
        positions = (
            [
                dict(
                    instrument_id=spec.instrument_id,
                    quantity=book.quantity,
                    total_cost=book.cost,
                    average_cost=book.cost / book.quantity,
                )
            ]
            if book.quantity
            else []
        )
        _equal(report[name + "_positions"], positions, name + "_positions")
        _equal(
            report[name + "_metrics"],
            _metrics(book, [point[name] for point in series]),
            name + "_metrics",
        )
    relative = (
        _metrics(books["strategy"], [point["strategy"] for point in series])["interval_return"]
        - _metrics(books["benchmark"], [point["benchmark"] for point in series])["interval_return"]
    )
    _equal(report["return_difference"], relative, "return_difference")
    _equal(report["status"], "completed", "status")
    expected_quality = (
        "limited"
        if any(bar.available_at is None for bar in spec.bars)
        or any(decision["reason_code"] == "INSUFFICIENT_SAMPLES" for decision in decisions)
        else "historical"
    )
    _equal(report["research_quality"], expected_quality, "research_quality")
    return dict(
        scope="independent action-free dual-ma Decimal oracle against frozen bars",
        series_count=len(series),
        decision_count=len(decisions),
        source_bar_count=len(spec.bars),
        strategy_orders=len(books["strategy"].orders),
        strategy_fills=len(books["strategy"].trades),
        benchmark_orders=len(books["benchmark"].orders),
        benchmark_fills=len(books["benchmark"].trades),
        strategy_nav=format(series[-1]["strategy"]["nav"], "f"),
        benchmark_nav=format(series[-1]["benchmark"]["nav"], "f"),
        input_hash=fingerprint,
    )
