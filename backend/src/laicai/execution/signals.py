"""Plan a TEST trade or no-trade from an exact registered decision, without writes.

The caller owns the account lock, server clock, transaction and idempotency record.
Scheduled dispatch requires its published registered fact. The lower-level TEST
mechanism primitive is internal only and never an automatic-input fallback.
Neither entry point grants real-data or HTTP trading authority.
"""

import hashlib
from copy import deepcopy
from datetime import datetime, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from laicai.execution import kernel, subjects
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
)
from laicai.research.pipeline import CalendarInput, digest, utc_string
from laicai.research.strategies import registry
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig

ZERO = Decimal("0")


class SignalRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _aware(*values: datetime) -> None:
    if any(not isinstance(value, datetime) or value.utcoffset() is None for value in values):
        raise SignalRejected("SIGNAL_TIME_INVALID")


def _calendar(
    stored: CalendarSnapshot,
    supplied: kernel.Calendar,
    identity: Instrument,
    cutoff: datetime,
) -> CalendarInput:
    try:
        parsed = CalendarInput.model_validate({**stored.evidence, "sessions": stored.sessions})
        zone = ZoneInfo(identity.timezone)
    except (ValidationError, TypeError, ValueError, KeyError):
        raise SignalRejected("SIGNAL_CALENDAR_INVALID") from None
    if (
        stored.data_mode != subjects.mode_for(identity.id)
        or parsed.venue != identity.venue
        or stored.venue != parsed.venue
        or stored.timezone != identity.timezone
        or parsed.timezone != identity.timezone
        or not stored.verified
        or not parsed.verified
        or stored.as_of != parsed.as_of
        or stored.covered_start != parsed.covered_start
        or stored.covered_end != parsed.covered_end
        or not parsed.as_of <= supplied.available_at <= cutoff
        or supplied.covers_from.astimezone(zone).date() < parsed.covered_start
        or supplied.covers_through.astimezone(zone).date() > parsed.covered_end
    ):
        raise SignalRejected("SIGNAL_CALENDAR_MISMATCH")
    dates = [item.trading_date for item in parsed.sessions]
    if (
        dates != sorted(set(dates))
        or parsed.covered_start > parsed.covered_end
        or any(
            item.close_at.astimezone(zone).date() != item.trading_date
            or not parsed.covered_start <= item.trading_date <= parsed.covered_end
            for item in parsed.sessions
        )
    ):
        raise SignalRejected("SIGNAL_CALENDAR_INVALID")
    closes = {item.trading_date: item.close_at for item in parsed.sessions}
    supplied_dates = []
    for item in supplied.sessions:
        day = item.opens_at.astimezone(zone).date()
        if closes.get(day) != item.closes_at:
            raise SignalRejected("SIGNAL_CALENDAR_MISMATCH")
        supplied_dates.append(day)
    # A close-only snapshot cannot provide opens. The explicit adapter must supply
    # every covered opening, with the already sealed closes, never guessed weekdays.
    expected = [
        item.trading_date
        for item in parsed.sessions
        if supplied.covers_from < item.close_at <= supplied.covers_through
    ]
    if supplied_dates != expected:
        raise SignalRejected("SIGNAL_CALENDAR_MISMATCH")
    return parsed


def plan_quantity(
    account: kernel.Account,
    rules: kernel.Rules,
    instrument_id: str,
    close: Decimal,
    target: Decimal,
    min_cash_weight: Decimal,
) -> dict:
    """One exact planning algorithm for orders and explicit no-trade receipts."""
    if any(
        not isinstance(value, Decimal) or not value.is_finite()
        for value in (close, target, min_cash_weight)
    ) or not (close > 0 and 0 <= target <= 1 and 0 <= min_cash_weight <= 1):
        raise SignalRejected("SIGNAL_PLANNING_INVALID")
    balances = kernel.project(account)
    if any(item.quantity and item.instrument_id != instrument_id for item in balances.positions):
        raise SignalRejected("SIGNAL_ACCOUNT_INSTRUMENT_MISMATCH")
    claims = {
        f"dividend:{item.dividend.action_id}"
        for item in account.entitlements
        if item.dividend.instrument_id == instrument_id
        and item.dividend.currency == account.currency
    }
    if any(
        amount and identifier not in claims
        for identifier, amount in (*balances.receivables, *balances.payables)
    ):
        raise SignalRejected("SIGNAL_ACCOUNT_VALUATION_UNSUPPORTED")
    position = balances.position(instrument_id)
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        equity = (
            balances.cash
            + position.quantity * close
            + sum((amount for _, amount in balances.receivables), ZERO)
            - sum((amount for _, amount in balances.payables), ZERO)
        )
        gap = equity * target - position.quantity * close
        cash_reserve = max(rules.cash_buffer, equity * min_cash_weight)
        if gap > 0:
            budget = max(
                ZERO,
                min(gap, balances.available_cash - cash_reserve).quantize(
                    rules.money_quantum, rounding=ROUND_FLOOR
                ),
            )
            price = (close * (1 + rules.slippage_bps / 10000) / rules.tick_size).to_integral_value(
                rounding=ROUND_CEILING
            ) * rules.tick_size
            low, high = 0, int(budget / price / rules.lot_size)
            while low < high:
                middle = (low + high + 1) // 2
                quantity = Decimal(middle) * rules.lot_size
                fee, tax = kernel.fees_for(quantity, price, "buy", rules)
                if quantity * price + fee + tax <= budget:
                    low = middle
                else:
                    high = middle - 1
            quantity, side = Decimal(low) * rules.lot_size, "buy"
        else:
            quantity = min(
                position.quantity,
                (-gap / close / rules.lot_size).to_integral_value(rounding=ROUND_FLOOR)
                * rules.lot_size,
            )
            quantity = (quantity / rules.lot_size).to_integral_value(
                rounding=ROUND_FLOOR
            ) * rules.lot_size
            side, budget = "sell", ZERO
        reason = (
            "TARGET_ALREADY_MET"
            if gap == 0
            else "CASH_RESERVE_LIMIT"
            if gap > 0 and balances.available_cash <= cash_reserve
            else "BELOW_LOT_SIZE"
            if quantity == 0
            else None
        )
        return {
            "outcome": "no_trade" if reason is not None else "trade",
            "reason_code": reason,
            "side": side,
            "quantity": quantity,
            "cash_budget": budget,
            "planning": {
                "reference_close": format(close, "f"),
                "reference_equity": format(equity, "f"),
                "target_value_gap": format(gap, "f"),
                "required_cash_reserve": format(cash_reserve, "f"),
                "price_role": "planning_only_not_execution_price",
            },
        }


def _quantity_and_budget(
    account: kernel.Account,
    rules: kernel.Rules,
    instrument_id: str,
    close: Decimal,
    target: Decimal,
    min_cash_weight: Decimal,
) -> tuple[str, Decimal, Decimal, dict]:
    result = plan_quantity(account, rules, instrument_id, close, target, min_cash_weight)
    if result["outcome"] == "no_trade":
        raise SignalRejected("SIGNAL_NO_ORDER")
    return result["side"], result["quantity"], result["cash_budget"], result["planning"]


def _evaluate(config: StrategyConfig, snapshot: registry.EvaluationSnapshot):
    # A worker's ambient Decimal traps must not change a frozen strategy decision.
    with localcontext(Context(prec=50, rounding=ROUND_HALF_UP)):
        return registry.evaluate_snapshot(config, snapshot)["evaluation"]


def _build_decision(
    session: Session,
    *,
    account: kernel.Account,
    release: StrategyRelease,
    snapshot_id: str,
    rules: kernel.Rules,
    calendar: kernel.Calendar,
    submitted_at: datetime,
    registered=None,
    expected_mode="fixture",
    expected_instrument_id=None,
) -> dict:
    """Return frozen replay input; caller must never expose supplied evidence over HTTP."""
    from laicai.execution.replay import encode

    _aware(account.created_at, release.published_at, submitted_at)
    if any(order.status in ("accepted", "pending") for order in account.orders):
        raise SignalRejected("SIGNAL_ACTIVE_ORDER")
    if account.desired_state != "running" or account.issues:
        raise SignalRejected("SIGNAL_ACCOUNT_NOT_RUNNING")
    if any(event.booked_at > submitted_at for event in account.events):
        raise SignalRejected("SIGNAL_ACCOUNT_FROM_FUTURE")
    try:
        config = StrategyConfig.model_validate(release.config)
    except ValidationError:
        raise SignalRejected("SIGNAL_CONFIG_INVALID") from None
    loaded_hash = hashlib.sha256(Path(registry.__file__).read_text(encoding="utf-8").encode())
    if release.code_hash != registry.CODE_HASH or loaded_hash.hexdigest() != registry.CODE_HASH:
        raise SignalRejected("SIGNAL_STRATEGY_VERSION_UNAVAILABLE")
    if digest(release.config) != release.config_hash:
        raise SignalRejected("SIGNAL_CONFIG_HASH_MISMATCH")
    snapshot = session.get(DataSnapshot, snapshot_id)
    if snapshot is None or snapshot.instrument_id not in config.instrument_ids:
        raise SignalRejected("SIGNAL_SNAPSHOT_NOT_FOUND")
    try:
        subjects.require_mode(snapshot.instrument_id, expected_mode)
        if (
            expected_instrument_id is not None and snapshot.instrument_id != expected_instrument_id
        ) or (expected_mode == "real" and expected_instrument_id is None):
            raise subjects.SubjectRejected()
        identity = subjects.require_subject(session, snapshot.instrument_id, expected_mode)
        subjects.require_execution(identity, expected_mode)
    except subjects.SubjectRejected as error:
        raise SignalRejected(
            "SIGNAL_FIXTURE_IDENTITY_REQUIRED"
            if error.code == "FIXTURE_IDENTITY_REQUIRED"
            else error.code
        ) from None
    if (
        snapshot.data_mode != expected_mode
        or identity.asset_type != "etf"
        or identity.currency != account.currency
        or rules.currency != account.currency
    ):
        raise SignalRejected("SIGNAL_FIXTURE_IDENTITY_REQUIRED")
    if not isinstance(snapshot.quality, dict) or snapshot.quality.get("status") != "valid":
        raise SignalRejected("SIGNAL_SNAPSHOT_NOT_VALID")
    observation = (
        registered.source
        if registered is not None
        else session.scalar(
            select(Observation)
            .where(Observation.snapshot_id == snapshot.id, Observation.kind == "formal")
            .order_by(Observation.observed_at, Observation.id)
            .limit(1)
        )
    )
    if (
        observation is None
        or observation.kind != "formal"
        or observation.status not in ("bullish", "neutral")
        or observation.snapshot_id != snapshot.id
        or observation.instrument_id != identity.id
        or observation.decision_date != snapshot.decision_date
        or observation.input_hash != snapshot.input_hash
    ):
        raise SignalRejected("SIGNAL_FORMAL_OBSERVATION_REQUIRED")
    _aware(snapshot.cutoff, observation.observed_at)
    resume_fence = max(
        (
            event.booked_at
            for event in account.events
            if event.kind == "desired_state" and event.reason == "running"
        ),
        default=None,
    )
    if resume_fence is not None and (
        snapshot.cutoff <= resume_fence or observation.observed_at <= resume_fence
    ):
        raise SignalRejected("SIGNAL_BEFORE_RESUME_BOUNDARY")
    if not (
        release.published_at
        <= account.created_at
        <= snapshot.cutoff
        <= observation.observed_at
        <= submitted_at
    ):
        raise SignalRejected("SIGNAL_PROSPECTIVE_TIME_REQUIRED")
    stored = session.get(CalendarSnapshot, snapshot.calendar_id)
    if stored is None:
        raise SignalRejected("SIGNAL_CALENDAR_NOT_FOUND")
    parsed = _calendar(stored, calendar, identity, snapshot.cutoff)
    closes = {item.trading_date: item.close_at for item in parsed.sessions}
    close_at = closes.get(snapshot.decision_date)
    if resume_fence is not None and close_at is not None and close_at <= resume_fence:
        raise SignalRejected("SIGNAL_BEFORE_RESUME_BOUNDARY")
    if close_at is None or not (
        close_at + timedelta(minutes=config.timing.delay_minutes)
        <= observation.observed_at
        <= submitted_at
        <= close_at + timedelta(minutes=config.timing.deadline_minutes)
    ):
        raise SignalRejected("SIGNAL_OUTSIDE_FORMAL_WINDOW")
    if any(close_at < item.close_at <= submitted_at for item in parsed.sessions):
        raise SignalRejected("SIGNAL_LATER_SESSION_COMPLETED")
    try:
        # The source observation fixes the original opportunity even though this
        # release's decision is being computed now. A late rebuild must not skip it.
        opportunity = kernel.next_legal_session(observation.observed_at, calendar)
    except ValueError:
        raise SignalRejected("SIGNAL_NEXT_OPEN_UNAVAILABLE") from None
    if submitted_at >= opportunity.opens_at - timedelta(minutes=rules.cutoff_minutes):
        raise SignalRejected("SIGNAL_SUBMISSION_CUTOFF_PASSED")
    bars = list(
        session.scalars(
            select(BarRevision)
            .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
        )
    )
    if not bars:
        raise SignalRejected("SIGNAL_SNAPSHOT_EMPTY")
    last_split = max(
        (
            event.effective_at
            for event in account.events
            if event.kind == "split" and event.instrument_id == identity.id
        ),
        default=None,
    )
    if last_split is not None and any(bar.completed_at < last_split for bar in bars):
        # Raw pre/post-split histories have different share and liquidity units.
        # Wait for sufficient homogeneous history, never silently adjust a series.
        raise SignalRejected("ACTION_PRICE_UNIT_MISMATCH")
    if kernel.project(account).position(identity.id).quantity and any(
        event.kind == "dividend_receivable" and event.effective_at > bars[-1].completed_at
        for event in account.events
    ):
        # Claims must not be added to an old cum-dividend price that still
        # includes them; await a confirmed post-ex-date reference close.
        raise SignalRejected("ACTION_PRICE_TIME_MISMATCH")
    for bar in bars:
        _aware(bar.completed_at, bar.received_at)
        if bar.source_published_at is not None:
            _aware(bar.source_published_at)
        if (
            bar.instrument_id != identity.id
            or bar.data_mode != expected_mode
            or bar.currency != identity.currency
            or bar.price_basis != "unadjusted"
            or bar.volume_unit != "share"
            or not isinstance(bar.close, Decimal)
            or not bar.close.is_finite()
            or bar.close <= 0
            or not isinstance(bar.volume, Decimal)
            or not bar.volume.is_finite()
            or bar.volume < 0
            or bar.trading_date not in closes
            or not closes[bar.trading_date]
            <= bar.completed_at
            <= bar.received_at
            <= snapshot.cutoff
            or (
                bar.source_published_at is not None
                and not bar.completed_at <= bar.source_published_at <= bar.received_at
            )
        ):
            raise SignalRejected("SIGNAL_BAR_EVIDENCE_INVALID")
    try:
        evaluated = (
            registered.fact
            if registered is not None
            else _evaluate(
                config,
                registry.EvaluationSnapshot(
                    instrument_id=identity.id,
                    snapshot_id=snapshot.id,
                    decision_date=snapshot.decision_date,
                    decision_at=snapshot.cutoff,
                    valid_until=opportunity.opens_at,
                    expected_trading_dates=tuple(
                        day for day in closes if day <= snapshot.decision_date
                    ),
                    prices=tuple(
                        registry.PriceSample(
                            bar.trading_date, bar.close, bar.completed_at, bar.received_at
                        )
                        for bar in bars
                    ),
                ),
            )
        )
    except registry.StrategyInputError as error:
        raise SignalRejected(error.code) from None
    if evaluated.status != "valid" or evaluated.target_weight is None:
        raise SignalRejected(evaluated.reason_code or "SIGNAL_OUTPUT_UNAVAILABLE")
    plan = plan_quantity(
        account,
        rules,
        identity.id,
        bars[-1].close,
        evaluated.target_weight,
        config.risk.min_cash_weight,
    )
    result = {
        "rules": encode(rules),
        "calendar": encode(calendar),
        "provenance": {
            "kind": subjects.submission_kind(expected_mode, registered=registered is not None),
            "release_id": release.id,
            # Keep the exact release JSON, including absent optional fields, so its
            # content hash remains the one checked above rather than a new schema dump.
            "release_config": deepcopy(release.config),
            "config_hash": release.config_hash,
            "strategy_code_hash": release.code_hash,
            "snapshot_id": snapshot.id,
            "snapshot_input_hash": snapshot.input_hash,
            "observation_id": observation.id,
            "source_observed_at": utc_string(observation.observed_at),
            "decision_generated_at": utc_string(submitted_at),
            "calendar_id": stored.id,
            "bar_ids": [bar.id for bar in bars],
            "input_cutoff": utc_string(snapshot.cutoff),
            "decision_close_at": utc_string(close_at),
            "direction": evaluated.direction,
            "target_weight": format(evaluated.target_weight, "f"),
            "cash_weight": format(evaluated.cash_weight, "f"),
            "trade_mapping": config.trade_mapping,
            "submission_deadline_at": utc_string(
                close_at + timedelta(minutes=config.timing.deadline_minutes)
            ),
            "execution_opens_at": utc_string(opportunity.opens_at),
            "submission_cutoff_at": utc_string(
                opportunity.opens_at - timedelta(minutes=rules.cutoff_minutes)
            ),
            "confirmed_due_at": utc_string(opportunity.closes_at),
            "planning": plan["planning"],
            "limitations": subjects.submission_limitations(expected_mode),
            **(registered.provenance if registered is not None else {}),
        },
    }
    if plan["outcome"] == "no_trade":
        return {"outcome": "no_trade", "reason_code": plan["reason_code"], **result}
    intent_identity = {
        "account": account.account_id,
        "release": release.id,
        "observation": observation.id,
        "snapshot": snapshot.id,
    }
    if registered is not None:
        intent_identity["registered_observation"] = registered.fact.id
    intent = digest(intent_identity)
    try:
        request = kernel.Request(
            order_id=digest({"intent": intent, "operation": "order"}),
            intent_id=intent,
            instrument_id=identity.id,
            side=plan["side"],
            quantity=plan["quantity"],
            cash_budget=plan["cash_budget"],
            decision_at=submitted_at,
            data_available_at=max(bar.received_at for bar in bars),
            submitted_at=submitted_at,
            historical_volume=bars[-1].volume,
            historical_volume_at=bars[-1].completed_at,
            historical_volume_available_at=bars[-1].received_at,
        )
        kernel.submit_order(account, request, rules, calendar)
    except ValueError:
        raise SignalRejected("SIGNAL_ORDER_REJECTED") from None
    return {"outcome": "trade", "submission": {"request": encode(request), **result}}


def _submission(decision: dict) -> dict:
    if decision["outcome"] == "no_trade":
        raise SignalRejected("SIGNAL_NO_ORDER")
    return decision["submission"]


def build_submission(
    session: Session,
    *,
    account: kernel.Account,
    release: StrategyRelease,
    snapshot_id: str,
    rules: kernel.Rules,
    calendar: kernel.Calendar,
    submitted_at: datetime,
    expected_mode="fixture",
    expected_instrument_id=None,
) -> dict:
    """Explicit internal TEST primitive; never a scheduled-input fallback."""
    return _submission(
        _build_decision(
            session,
            account=account,
            release=release,
            snapshot_id=snapshot_id,
            rules=rules,
            calendar=calendar,
            submitted_at=submitted_at,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
    )


def build_registered_decision(
    session: Session,
    *,
    account: kernel.Account,
    release: StrategyRelease,
    registered_observation_id: str,
    rules: kernel.Rules,
    calendar: kernel.Calendar,
    submitted_at: datetime,
    expected_mode="fixture",
    expected_instrument_id=None,
) -> dict:
    """Consume this release's published fact, not an opportunistic recomputation."""
    from laicai.execution.registered_signal_contract import (
        SignalContractRejected,
        load_registered_signal,
    )

    resumed_at = max(
        (
            event.booked_at
            for event in account.events
            if event.kind == "desired_state" and event.reason == "running"
        ),
        default=None,
    )
    try:
        registered = load_registered_signal(
            session,
            release=release,
            observation_id=registered_observation_id,
            account_created_at=account.created_at,
            resumed_at=resumed_at,
            submitted_at=submitted_at,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
    except SignalContractRejected as error:
        raise SignalRejected(error.code) from None
    return _build_decision(
        session,
        account=account,
        release=release,
        snapshot_id=registered.snapshot.id,
        rules=rules,
        calendar=calendar,
        submitted_at=submitted_at,
        registered=registered,
        expected_mode=expected_mode,
        expected_instrument_id=expected_instrument_id,
    )


def build_registered_submission(
    session: Session,
    *,
    account: kernel.Account,
    release: StrategyRelease,
    registered_observation_id: str,
    rules: kernel.Rules,
    calendar: kernel.Calendar,
    submitted_at: datetime,
    expected_mode="fixture",
    expected_instrument_id=None,
) -> dict:
    """Explicit order-only adapter; scheduled dispatch consumes the full decision."""
    return _submission(
        build_registered_decision(
            session,
            account=account,
            release=release,
            registered_observation_id=registered_observation_id,
            rules=rules,
            calendar=calendar,
            submitted_at=submitted_at,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
    )
