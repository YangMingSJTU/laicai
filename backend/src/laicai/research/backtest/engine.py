"""Single-instrument historical simulation using the shared accounting kernel.

The historical clock never supplies the decision function with future bars. Unknown
availability is only usable under an explicit, permanently labelled research
assumption; the original source capture timestamps remain in the frozen manifest.
"""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal, localcontext
from pathlib import Path

from laicai.execution import kernel
from laicai.research.backtest import types as input_contract
from laicai.research.backtest.types import (
    BacktestInput,
    BacktestRejected,
    FrozenStrategy,
    HistoricalBar,
    input_from_dict,
    input_to_dict,
    json_value,
)
from laicai.research.strategies import registry

D = Decimal
ZERO = D(0)
EXECUTION_CODE_HASH = hashlib.sha256(
    Path(kernel.__file__).read_text(encoding="utf-8").encode()
).hexdigest()
INPUT_CONTRACT_CODE_HASH = hashlib.sha256(
    Path(input_contract.__file__).read_text(encoding="utf-8").encode()
).hexdigest()


def canonical_json(value) -> str:
    return json.dumps(
        json_value(value), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
    )


def digest(value) -> str:
    return hashlib.sha256(canonical_json(value).encode()).hexdigest()


@dataclass(frozen=True)
class Decision:
    decision_at: datetime
    target_weight: Decimal | None
    reason_code: str | None
    history_count: int
    history_hash: str
    order_id: str | None


@dataclass(frozen=True)
class SeriesPoint:
    as_of: datetime
    known_at: datetime
    strategy: kernel.Valuation
    benchmark: kernel.Valuation
    strategy_daily_return: Decimal | None
    benchmark_daily_return: Decimal | None


@dataclass(frozen=True)
class Metrics:
    complete: bool
    as_of: datetime
    equity: Decimal | None
    nav: Decimal | None
    cumulative_return: Decimal | None
    interval_return: Decimal | None
    maximum_drawdown: Decimal | None
    current_drawdown: Decimal | None
    fees: Decimal
    order_count: int
    fill_count: int
    turnover: Decimal | None


@dataclass(frozen=True)
class PositionRow:
    instrument_id: str
    quantity: Decimal
    total_cost: Decimal
    average_cost: Decimal | None


@dataclass(frozen=True)
class Trade:
    order_id: str
    instrument_id: str
    side: str
    quantity: Decimal
    price: Decimal
    commission: Decimal
    tax: Decimal
    assumed_executed_at: datetime
    confirmed_at: datetime


@dataclass(frozen=True)
class BacktestReport:
    report_type: str
    input_hash: str
    report_hash: str
    data_mode: str
    research_quality: str
    status: str
    warnings: tuple[str, ...]
    manifest_json: str
    series: tuple[SeriesPoint, ...]
    strategy_metrics: Metrics
    benchmark_metrics: Metrics
    return_difference: Decimal | None
    strategy_account: kernel.Account
    benchmark_account: kernel.Account
    strategy_positions: tuple[PositionRow, ...]
    benchmark_positions: tuple[PositionRow, ...]
    strategy_trades: tuple[Trade, ...]
    benchmark_trades: tuple[Trade, ...]
    decisions: tuple[Decision, ...]


def report_to_dict(report: BacktestReport) -> dict:
    result = json_value(report)
    result["manifest"] = json.loads(result.pop("manifest_json"))
    return result


def _coverage(coverage, spec: BacktestInput) -> bool:
    return (
        coverage.complete
        and coverage.starts_at <= spec.start_at
        and coverage.ends_at >= spec.end_at
    )


def _validate(spec: BacktestInput, evaluator) -> None:
    if spec.execution_code_hash != EXECUTION_CODE_HASH:
        raise BacktestRejected("EXECUTION_VERSION_MISMATCH")
    if spec.currency != spec.rules.currency:
        raise BacktestRejected("CURRENCY_MISMATCH")
    if not _coverage(spec.rules_coverage, spec):
        raise BacktestRejected("EXECUTION_RULE_COVERAGE_REQUIRED")
    if not spec.calendar.covers_from <= spec.start_at < spec.end_at <= spec.calendar.covers_through:
        raise BacktestRejected("EXECUTION_CALENDAR_COVERAGE_REQUIRED")
    if spec.calendar.available_at > spec.start_at:
        raise BacktestRejected("CALENDAR_NOT_KNOWN_AT_START")
    if len(spec.calendar.sessions) > 5500:
        raise BacktestRejected("CALENDAR_TOO_LARGE")
    sessions = {item.opens_at: item for item in spec.calendar.sessions}
    opens = [bar.session_open for bar in spec.bars]
    if opens != sorted(set(opens)):
        raise BacktestRejected("UNORDERED_OR_DUPLICATE_BARS")
    for bar in spec.bars:
        session = sessions.get(bar.session_open)
        if session is None:
            raise BacktestRejected("BAR_SESSION_MISMATCH")
        if bar.captured_at < session.closes_at or (
            bar.available_at is not None and bar.available_at < session.closes_at
        ):
            raise BacktestRejected("DAILY_BAR_AVAILABLE_BEFORE_CLOSE")
        if bar.available_at is None and spec.availability_policy == "strict":
            raise BacktestRejected("HISTORICAL_AVAILABILITY_UNKNOWN")
    action_ids = [item.action_id for item in (*spec.dividends, *spec.splits)]
    if len(action_ids) != len(set(action_ids)):
        raise BacktestRejected("DUPLICATE_CORPORATE_ACTION")
    for action in spec.dividends:
        if action.instrument_id != spec.instrument_id or action.currency != spec.currency:
            raise BacktestRejected("CORPORATE_ACTION_IDENTITY_MISMATCH")
    if evaluator is not None:
        if spec.data_mode != "fixture" or not spec.strategy.algorithm_id.startswith("fixture:"):
            raise BacktestRejected("CUSTOM_EVALUATOR_FIXTURE_ONLY")
    else:
        try:
            manifest = registry.algorithm_manifest(spec.strategy.algorithm_id)
            minimum = registry.minimum_history(
                spec.strategy.algorithm_id, dict(spec.strategy.parameters)
            )
        except registry.StrategyInputError as error:
            raise BacktestRejected(error.code) from None
        if manifest["code_hash"] != spec.strategy.code_hash:
            raise BacktestRejected("STRATEGY_VERSION_MISMATCH")
        if spec.strategy.minimum_history < minimum:
            raise BacktestRejected("MINIMUM_HISTORY_INVALID")


def _available(spec: BacktestInput, bar: HistoricalBar, session: kernel.Session) -> datetime:
    # An internal *assumed* historical clock, never written back as capture/source receipt.
    return bar.available_at or session.closes_at + timedelta(minutes=spec.decision_delay_minutes)


def _history(spec: BacktestInput, bars: dict, at: datetime) -> tuple[HistoricalBar, ...]:
    result = []
    for session in reversed(spec.calendar.sessions):
        if session.closes_at > at:
            continue
        bar = bars.get(session.opens_at)
        if bar is None or bar.close is None or _available(spec, bar, session) > at:
            break  # Never compress an unexplained trading-day gap into a valid sample window.
        result.append(bar)
    return tuple(reversed(result))


def _issue(account: kernel.Account, reason: str, at: datetime) -> kernel.Account:
    if reason in account.issues:
        return account
    return kernel.mark_incomplete(account, reason, at, f"integrity:{reason}")


def _confirm(
    spec: BacktestInput, account: kernel.Account, bars: dict, at: datetime
) -> kernel.Account:
    for order in account.orders:
        if order.status not in ("accepted", "pending") or order.session.closes_at > at:
            continue
        bar = bars.get(order.session.opens_at)
        evidence = None
        # Do not invent old-unit fills when an unresolved split conflicts with an order.
        blocked = any(
            reason.startswith(("SPLIT_ORDER_CONFLICT", "LATE_SPLIT_EVIDENCE"))
            for reason in account.issues
        )
        if bar is not None and _available(spec, bar, order.session) <= at and not blocked:
            evidence = kernel.OpenEvidence(
                f"open:{bar.source_hash}",
                spec.instrument_id,
                order.session.opens_at,
                _available(spec, bar, order.session),
                bar.state,
                bar.open,
            )
        account = kernel.confirm_open(account, order.request.order_id, evidence, at)
    return account


def _actions(
    spec: BacktestInput, account: kernel.Account, at: datetime, last_valuation_at: datetime
) -> kernel.Account:
    effective_through = min(at, last_valuation_at)
    for split in sorted(spec.splits, key=lambda action: (action.effective_at, action.action_id)):
        if split.effective_at < spec.start_at or split.effective_at > effective_through:
            continue
        event_id = f"split:{split.action_id}"
        if any(event.event_id == event_id for event in account.events):
            continue
        if split.available_at > at:
            continue  # Later knowledge must not change decisions before its publication.
        if split.available_at > split.effective_at:
            account = _issue(account, f"LATE_SPLIT_EVIDENCE:{split.action_id}", at)
            continue  # No retroactive repair of a historical account from later-known actions.
        if any(order.status in ("accepted", "pending") for order in account.orders):
            account = _issue(account, f"SPLIT_ORDER_CONFLICT:{split.action_id}", at)
            continue
        account = kernel.apply_split(
            account,
            split.action_id,
            spec.instrument_id,
            split.ratio,
            split.effective_at,
            split.available_at,
            at,
        )
    for dividend in sorted(spec.dividends, key=lambda action: (action.record_at, action.action_id)):
        if dividend.record_at < spec.start_at or dividend.record_at > effective_through:
            continue  # An account created after the eligibility record owns no entitlement.
        registered = any(
            item.dividend.action_id == dividend.action_id for item in account.entitlements
        )
        if not registered:
            if dividend.available_at > at:
                continue
            if at >= dividend.ex_at:
                account = _issue(
                    account, f"UNRESOLVED_DIVIDEND_ENTITLEMENT:{dividend.action_id}", at
                )
                continue
            pending = any(
                order.status in ("accepted", "pending")
                and order.session.opens_at <= dividend.record_at
                for order in account.orders
            )
            if pending:
                continue  # May resolve after record but before ex-date; do not guess eligibility.
            account = kernel.register_dividend(account, dividend, at)
        if effective_through >= dividend.ex_at:
            account = kernel.accrue_dividend(account, dividend.action_id, at)
        if effective_through >= dividend.pay_at:
            account = kernel.pay_dividend(account, dividend.action_id, at)
    return account


def _quote(spec: BacktestInput, bars: dict, session: kernel.Session, at: datetime):
    bar = bars.get(session.opens_at)
    if bar is None or bar.close is None or _available(spec, bar, session) > at:
        return ()
    return (
        kernel.Price(
            spec.instrument_id,
            spec.currency,
            bar.close,
            session.closes_at,
            _available(spec, bar, session),
            "raw",
        ),
    )


def _latest_valuation(spec: BacktestInput, account: kernel.Account, history, at: datetime):
    if not history:
        return None
    bar = history[-1]
    session = next(item for item in spec.calendar.sessions if item.opens_at == bar.session_open)
    # Use current historical clock for a sizing mark, explicitly based on the last known close.
    # This mark is not published as a new market close or added to the report series.
    price = kernel.Price(spec.instrument_id, spec.currency, bar.close, at, at, "raw")
    value = kernel.value_account(account, (price,), price_at=at, known_at=at)
    return value if value.complete and _available(spec, bar, session) <= at else None


def _request(
    spec: BacktestInput,
    account: kernel.Account,
    history,
    at: datetime,
    target: Decimal | None,
    *,
    baseline: bool = False,
) -> tuple[kernel.Account, str | None, str | None]:
    if account.issues or any(order.status in ("accepted", "pending") for order in account.orders):
        return account, None, "ACCOUNT_EXECUTION_UNRESOLVED"
    if not history or history[-1].volume is None:
        return account, None, "PRIOR_PRICE_OR_LIQUIDITY_MISSING"
    try:
        execution_session = kernel.next_legal_session(at, spec.calendar)
    except ValueError:
        return account, None, "NO_NEXT_SESSION_IN_CALENDAR"
    if execution_session.closes_at + timedelta(minutes=spec.decision_delay_minutes) > spec.end_at:
        return account, None, "NEXT_EXECUTION_OUTSIDE_REPORT"
    if at >= execution_session.opens_at - timedelta(minutes=spec.rules.cutoff_minutes):
        return account, None, "SUBMISSION_CUTOFF_MISSED"
    bar = history[-1]
    previous_session = next(
        item for item in spec.calendar.sessions if item.opens_at == bar.session_open
    )
    balances = kernel.project(account)
    position = balances.position(spec.instrument_id)
    if baseline:
        cash_budget = min(spec.benchmark_budget, balances.available_cash - spec.rules.cash_buffer)
        delta = cash_budget
    else:
        value = _latest_valuation(spec, account, history, at)
        if value is None:
            return account, None, "SIZING_VALUATION_INCOMPLETE"
        delta = value.equity * target - position.quantity * bar.close
        cash_budget = min(
            max(ZERO, delta),
            balances.available_cash - spec.rules.cash_buffer,
            balances.available_cash - value.equity * spec.strategy.min_cash_weight,
        )
    side = "buy" if delta > 0 else "sell"
    if not baseline and side == "sell" and target == 0 and position.quantity % spec.rules.lot_size:
        return _issue(account, "UNSUPPORTED_ODD_LOT", at), None, "UNSUPPORTED_ODD_LOT"
    quantity = (abs(delta) / bar.close / spec.rules.lot_size).to_integral_value(
        rounding=ROUND_FLOOR
    ) * spec.rules.lot_size
    if side == "sell":
        quantity = min(quantity, position.quantity)
        cash_budget = ZERO
    else:
        cash_budget = max(ZERO, cash_budget).quantize(
            spec.rules.money_quantum, rounding=ROUND_FLOOR
        )
    if quantity == 0 or (side == "buy" and cash_budget == 0):
        return account, None, "BELOW_LOT_OR_BUDGET"
    if spec.rules.max_order_quantity is not None and quantity > spec.rules.max_order_quantity:
        return account, None, "ORDER_QUANTITY_LIMIT_EXCEEDED"
    if quantity > D("1e18") or cash_budget > D("1e18"):
        raise BacktestRejected("EXECUTION_MAGNITUDE_EXCEEDED")
    if quantity % spec.rules.lot_size:
        return _issue(account, "UNSUPPORTED_ODD_LOT", at), None, "UNSUPPORTED_ODD_LOT"
    order_id = f"{account.account_id}:{at.isoformat()}"
    request = kernel.Request(
        order_id,
        order_id,
        spec.instrument_id,
        side,
        quantity,
        cash_budget,
        at,
        _available(spec, bar, previous_session),
        at,
        bar.volume,
        previous_session.closes_at,
        _available(spec, bar, previous_session),
    )
    submit = kernel.submit_buy_and_hold if baseline else kernel.submit_order
    return submit(account, request, spec.rules, spec.calendar), order_id, None


def _metric(
    values: tuple[kernel.Valuation, ...], account: kernel.Account, cancelled: bool
) -> Metrics:
    first, last = values[0], values[-1]
    complete = not cancelled and all(value.complete for value in values)
    interval = (
        last.nav / first.nav - 1
        if last.nav is not None and first.nav is not None and first.nav != 0
        else None
    )
    peak, worst, current = first.nav, ZERO, ZERO
    if complete:
        for value in values:
            peak = max(peak, value.nav)
            current = value.nav / peak - 1 if peak else ZERO
            worst = max(worst, -current)
    else:
        worst, current = None, None
    fills = [order for order in account.orders if order.filled_quantity]
    amount = sum((order.filled_quantity * order.execution_price for order in fills), ZERO)
    average_equity = (
        sum((value.equity for value in values), ZERO) / len(values) if complete else None
    )
    return Metrics(
        complete,
        last.as_of,
        last.equity,
        last.nav,
        last.cumulative_return,
        interval,
        worst,
        current,
        kernel.project(account).fees,
        len(account.orders),
        len(fills),
        amount / average_equity if average_equity else None,
    )


def _daily(previous: kernel.Valuation, current: kernel.Valuation) -> Decimal | None:
    if previous.nav is None or current.nav is None or previous.nav == 0:
        return None
    return current.nav / previous.nav - 1


def _value_as_of(account, prices, price_at, known_at):
    # A 15:10 payment must not change cash at the 15:00 close received at 15:30.
    events = tuple(
        event
        for event in account.events
        if (
            event.effective_at <= price_at
            or not any(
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
    )
    return kernel.value_account(
        replace(account, events=events), prices, price_at=price_at, known_at=known_at
    )


def _positions(account: kernel.Account) -> tuple[PositionRow, ...]:
    return tuple(
        PositionRow(item.instrument_id, item.quantity, item.cost, item.average_cost)
        for item in kernel.project(account).positions
        if item.quantity
    )


def _trades(account: kernel.Account) -> tuple[Trade, ...]:
    events = {event.event_id: event for event in account.events}
    result = []
    for order in account.orders:
        if not order.filled_quantity:
            continue
        event = events[f"order:{order.request.order_id}:settle"]
        result.append(
            Trade(
                order.request.order_id,
                order.request.instrument_id,
                order.request.side,
                order.filled_quantity,
                order.execution_price,
                event.commission,
                event.tax,
                order.session.opens_at,
                order.confirmed_at,
            )
        )
    return tuple(result)


def run_backtest(
    spec: BacktestInput,
    *,
    cancelled: Callable[[], bool] | None = None,
    fixture_evaluator: Callable[[FrozenStrategy, tuple[Decimal, ...]], Decimal | None]
    | None = None,
) -> BacktestReport:
    """Run a bounded single-instrument history. Custom decisions are TEST-only fixture hooks."""
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        return _run(spec, cancelled, fixture_evaluator)


def _run(spec: BacktestInput, cancelled, fixture_evaluator) -> BacktestReport:
    # Revalidate even programmatically constructed/copy-updated dataclasses at the boundary.
    spec = input_from_dict(input_to_dict(spec))
    _validate(spec, fixture_evaluator)
    fingerprint = digest(spec)
    warnings = {"SINGLE_INSTRUMENT_SELECTION_SCOPE", "HISTORICAL_NOT_PROSPECTIVE"}
    unknown_availability = any(bar.available_at is None for bar in spec.bars)
    if unknown_availability:
        warnings.add("HISTORICAL_AVAILABILITY_ASSUMED_AFTER_CLOSE")
    if spec.data_mode == "fixture":
        warnings.add("SYNTHETIC_FIXTURE_NO_MARKET_PERFORMANCE_CLAIM")
    strategy = kernel.Account(
        f"strategy:{fingerprint[:20]}", spec.currency, spec.initial_cash, spec.start_at
    )
    benchmark = kernel.Account(
        f"benchmark:{fingerprint[:20]}", spec.currency, spec.initial_cash, spec.start_at
    )
    if not _coverage(spec.corporate_action_coverage, spec):
        strategy = _issue(strategy, "CORPORATE_ACTION_COVERAGE_INCOMPLETE", spec.start_at)
        benchmark = _issue(benchmark, "CORPORATE_ACTION_COVERAGE_INCOMPLETE", spec.start_at)
        warnings.add("CORPORATE_ACTION_COVERAGE_INCOMPLETE")
    bars = {bar.session_open: bar for bar in spec.bars}
    sessions = [
        session
        for session in spec.calendar.sessions
        if (
            spec.start_at < session.closes_at
            and session.closes_at + timedelta(minutes=spec.decision_delay_minutes) <= spec.end_at
        )
    ]
    if not sessions:
        raise BacktestRejected("NO_COMPLETE_SESSION_IN_REPORT")
    daily = {
        session.closes_at + timedelta(minutes=spec.decision_delay_minutes): session
        for session in sessions
    }
    clocks = {spec.start_at, *daily}
    for action in spec.dividends:
        clocks.update(
            (
                action.record_at,
                action.ex_at,
                action.pay_at,
                max(action.record_at, action.available_at),
            )
        )
    for action in spec.splits:
        clocks.add(action.effective_at)
        clocks.add(action.available_at)
    # The report ends at its last daily confirmation. Later evidence must not mutate
    # the final account after the last series point has already been published.
    clocks = sorted(at for at in clocks if spec.start_at <= at <= max(daily))
    decisions, series = [], []
    was_cancelled = False
    for at in clocks:
        if cancelled is not None and cancelled():
            was_cancelled = True
            break
        # Newly published actions at this exact clock must invalidate old-unit
        # confirmation before any fill. A second idempotent pass can then register
        # dividend eligibility whose record-date orders have just been confirmed.
        strategy = _actions(spec, strategy, at, sessions[-1].closes_at)
        benchmark = _actions(spec, benchmark, at, sessions[-1].closes_at)
        strategy = _confirm(spec, strategy, bars, at)
        benchmark = _confirm(spec, benchmark, bars, at)
        strategy = _actions(spec, strategy, at, sessions[-1].closes_at)
        benchmark = _actions(spec, benchmark, at, sessions[-1].closes_at)
        if at == spec.start_at:
            history = _history(spec, bars, at)
            if not benchmark.issues:
                benchmark, _, reason = _request(spec, benchmark, history, at, None, baseline=True)
                if reason:
                    benchmark = _issue(benchmark, f"BENCHMARK_NOT_STARTED:{reason}", at)
                    warnings.add(f"BENCHMARK_NOT_STARTED:{reason}")
        if at == spec.start_at or at in daily:
            session = daily.get(at)
            price_at = session.closes_at if session else at
            prices = _quote(spec, bars, session, at) if session else ()
            strategy_value = _value_as_of(strategy, prices, price_at, at)
            benchmark_value = _value_as_of(benchmark, prices, price_at, at)
            previous = series[-1] if series else None
            series.append(
                SeriesPoint(
                    price_at,
                    at,
                    strategy_value,
                    benchmark_value,
                    _daily(previous.strategy, strategy_value) if previous else None,
                    _daily(previous.benchmark, benchmark_value) if previous else None,
                )
            )
            history = _history(spec, bars, at)
            history_hash = digest(
                [
                    (bar.session_open, bar.close, bar.available_at, bar.source_hash)
                    for bar in history
                ]
            )
            target, reason = None, None
            if len(history) < spec.strategy.minimum_history:
                reason = "INSUFFICIENT_SAMPLES"
                warnings.add(reason)
            elif fixture_evaluator is not None:
                target = fixture_evaluator(spec.strategy, tuple(bar.close for bar in history))
            else:
                evaluated = registry.evaluate(
                    spec.strategy.algorithm_id,
                    dict(spec.strategy.parameters),
                    tuple(bar.close for bar in history),
                    max_position_weight=spec.strategy.max_position_weight,
                    min_cash_weight=spec.strategy.min_cash_weight,
                )
                if evaluated.code_hash != spec.strategy.code_hash:
                    raise BacktestRejected("STRATEGY_VERSION_MISMATCH")
                target, reason = evaluated.target_weight, evaluated.reason_code
            order_id = None
            if target is not None:
                if (
                    not isinstance(target, Decimal)
                    or not target.is_finite()
                    or not (
                        ZERO
                        <= target
                        <= min(spec.strategy.max_position_weight, 1 - spec.strategy.min_cash_weight)
                    )
                ):
                    raise BacktestRejected("INVALID_TARGET_WEIGHT")
                strategy, order_id, reason = _request(spec, strategy, history, at, target)
            if reason == "PRIOR_PRICE_OR_LIQUIDITY_MISSING":
                warnings.add(reason)
            decisions.append(Decision(at, target, reason, len(history), history_hash, order_id))
    if not series:
        first = kernel.value_account(strategy, (), price_at=spec.start_at, known_at=spec.start_at)
        base = kernel.value_account(benchmark, (), price_at=spec.start_at, known_at=spec.start_at)
        series.append(SeriesPoint(spec.start_at, spec.start_at, first, base, None, None))
    strategy_metrics = _metric(tuple(point.strategy for point in series), strategy, was_cancelled)
    benchmark_metrics = _metric(
        tuple(point.benchmark for point in series), benchmark, was_cancelled
    )
    incomplete = not strategy_metrics.complete or not benchmark_metrics.complete
    warnings.update(strategy.issues)
    warnings.update(benchmark.issues)
    if incomplete:
        warnings.add("VALUATION_OR_BENCHMARK_INCOMPLETE")
    relative = None
    if strategy_metrics.complete and benchmark_metrics.complete:
        relative = strategy_metrics.interval_return - benchmark_metrics.interval_return
    manifest = {
        "input": input_to_dict(spec),
        "input_hash": fingerprint,
        "engine_code_hash": ENGINE_CODE_HASH,
        "input_contract_code_hash": INPUT_CONTRACT_CODE_HASH,
        "execution_code_hash": EXECUTION_CODE_HASH,
        "report_type": "historical_backtest",
        "decimal_precision": 40,
        "rounding": "ROUND_HALF_UP",
        "decision_clock": "close_plus_frozen_delay",
        "dividend_reinvestment": False,
        "end_of_report_liquidation": False,
        "partial_fill_remainder": "cancel_at_same_opportunity",
        "benchmark": "independent_buy_and_hold",
        "benchmark_entry": "one_attempt_first_legal_open_remaining_cash_not_retried",
        "signal_and_valuation_price_basis": "raw_unadjusted",
        "turnover_definition": "two_sided_trade_notional_divided_by_mean_report_equity",
        "drawdown_signs": "current_nonpositive_maximum_nonnegative",
    }
    result = BacktestReport(
        "historical_backtest",
        fingerprint,
        "",
        spec.data_mode,
        "limited"
        if unknown_availability
        or warnings.intersection({"INSUFFICIENT_SAMPLES", "PRIOR_PRICE_OR_LIQUIDITY_MISSING"})
        else "historical",
        "cancelled" if was_cancelled else ("incomplete" if incomplete else "completed"),
        tuple(sorted(warnings)),
        canonical_json(manifest),
        tuple(series),
        strategy_metrics,
        benchmark_metrics,
        relative,
        strategy,
        benchmark,
        _positions(strategy),
        _positions(benchmark),
        _trades(strategy),
        _trades(benchmark),
        tuple(decisions),
    )
    return replace(result, report_hash=digest(result))


ENGINE_CODE_HASH = hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode()).hexdigest()
