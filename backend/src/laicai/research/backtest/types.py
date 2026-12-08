"""Frozen backtest input contract and explicit JSON conversion.

An availability assumption is a research clock policy, never a rewritten captured_at.
The service owns source approval and export rights; these types do not grant either.
"""

import re
from dataclasses import asdict, dataclass, fields
from datetime import datetime
from decimal import Decimal
from typing import Literal

from laicai.execution.kernel import Calendar, Dividend, Rules, Session

D = Decimal


class BacktestRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def number(value: Decimal, *, positive: bool = False) -> None:
    if not isinstance(value, Decimal) or not value.is_finite():
        raise BacktestRejected("FINITE_DECIMAL_REQUIRED")
    if value < 0 or (positive and value == 0) or value > D("1e18"):
        raise BacktestRejected("DECIMAL_RANGE_INVALID")
    if value.as_tuple().exponent < -12:
        raise BacktestRejected("DECIMAL_PRECISION_INVALID")


def timestamp(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise BacktestRejected("AWARE_TIMESTAMP_REQUIRED")


def identifier(value: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > 128:
        raise BacktestRejected("IDENTIFIER_INVALID")


def content_hash(value: str) -> None:
    if not isinstance(value, str) or re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise BacktestRejected("CONTENT_HASH_INVALID")


@dataclass(frozen=True)
class FrozenStrategy:
    release_id: str
    algorithm_id: str
    parameters: tuple[tuple[str, int | str], ...]
    code_hash: str
    max_position_weight: Decimal
    min_cash_weight: Decimal
    minimum_history: int

    def __post_init__(self):
        identifier(self.release_id)
        identifier(self.algorithm_id)
        content_hash(self.code_hash)
        number(self.max_position_weight)
        number(self.min_cash_weight)
        if self.max_position_weight + self.min_cash_weight > 1:
            raise BacktestRejected("RISK_LIMITS_INVALID")
        if type(self.minimum_history) is not int or not 1 <= self.minimum_history <= 5000:
            raise BacktestRejected("MINIMUM_HISTORY_INVALID")
        if not isinstance(self.parameters, tuple):
            raise BacktestRejected("IMMUTABLE_PARAMETERS_REQUIRED")
        names = []
        for item in self.parameters:
            if not isinstance(item, tuple) or len(item) != 2:
                raise BacktestRejected("PARAMETERS_INVALID")
            key, value = item
            identifier(key)
            if type(value) not in (str, int):
                raise BacktestRejected("PARAMETERS_INVALID")
            names.append(key)
        if len(names) != len(set(names)):
            raise BacktestRejected("DUPLICATE_PARAMETER")


@dataclass(frozen=True)
class Coverage:
    complete: bool
    starts_at: datetime
    ends_at: datetime
    evidence_hash: str

    def __post_init__(self):
        if type(self.complete) is not bool:
            raise BacktestRejected("COVERAGE_FLAG_INVALID")
        timestamp(self.starts_at)
        timestamp(self.ends_at)
        content_hash(self.evidence_hash)
        if self.starts_at >= self.ends_at:
            raise BacktestRejected("COVERAGE_INTERVAL_INVALID")


@dataclass(frozen=True)
class HistoricalBar:
    session_open: datetime
    open: Decimal | None
    high: Decimal | None
    low: Decimal | None
    close: Decimal | None
    volume: Decimal | None
    available_at: datetime | None
    captured_at: datetime
    source_hash: str
    state: Literal["tradable", "missing", "suspended", "zero_volume", "price_limit_blocked"]

    def __post_init__(self):
        timestamp(self.session_open)
        timestamp(self.captured_at)
        content_hash(self.source_hash)
        if self.available_at is not None:
            timestamp(self.available_at)
            if self.available_at > self.captured_at:
                raise BacktestRejected("CAPTURE_PRECEDES_AVAILABILITY")
        for value in (self.open, self.high, self.low, self.close):
            if value is not None:
                number(value, positive=True)
        if self.volume is not None:
            number(self.volume)
        if self.state not in (
            "tradable",
            "missing",
            "suspended",
            "zero_volume",
            "price_limit_blocked",
        ):
            raise BacktestRejected("OPEN_EVIDENCE_STATE_INVALID")
        if self.state != "tradable" and self.open is not None:
            raise BacktestRejected("NONTRADABLE_OPEN_MUST_BE_NULL")
        for price in (self.open, self.close):
            if price is not None and (
                (self.high is not None and price > self.high)
                or (self.low is not None and price < self.low)
            ):
                raise BacktestRejected("INVALID_OHLC")
        if self.high is not None and self.low is not None and self.high < self.low:
            raise BacktestRejected("INVALID_OHLC")


@dataclass(frozen=True)
class Split:
    action_id: str
    ratio: Decimal
    effective_at: datetime
    available_at: datetime
    captured_at: datetime

    def __post_init__(self):
        identifier(self.action_id)
        number(self.ratio, positive=True)
        for value in (self.effective_at, self.available_at, self.captured_at):
            timestamp(value)
        if self.available_at > self.captured_at:
            raise BacktestRejected("CAPTURE_PRECEDES_AVAILABILITY")


@dataclass(frozen=True)
class BacktestInput:
    dataset_id: str
    snapshot_hash: str
    execution_code_hash: str
    data_mode: Literal["real", "fixture"]
    instrument_id: str
    currency: str
    start_at: datetime
    end_at: datetime
    initial_cash: Decimal
    benchmark_budget: Decimal
    strategy: FrozenStrategy
    calendar: Calendar
    bars: tuple[HistoricalBar, ...]
    rules: Rules
    rules_coverage: Coverage
    corporate_action_coverage: Coverage
    dividends: tuple[Dividend, ...]
    splits: tuple[Split, ...]
    availability_policy: Literal["strict", "assume_after_close"]
    decision_delay_minutes: int = 30

    def __post_init__(self):
        for value in (self.dataset_id, self.instrument_id, self.currency):
            identifier(value)
        content_hash(self.snapshot_hash)
        content_hash(self.execution_code_hash)
        timestamp(self.start_at)
        timestamp(self.end_at)
        number(self.initial_cash, positive=True)
        number(self.benchmark_budget, positive=True)
        if self.start_at >= self.end_at:
            raise BacktestRejected("RESEARCH_INTERVAL_INVALID")
        if self.benchmark_budget > self.initial_cash:
            raise BacktestRejected("BENCHMARK_BUDGET_INVALID")
        if self.data_mode not in ("real", "fixture"):
            raise BacktestRejected("DATA_MODE_INVALID")
        if (self.data_mode == "fixture") != self.instrument_id.startswith("TEST:"):
            raise BacktestRejected("DATA_MODE_IDENTITY_MISMATCH")
        if self.availability_policy not in ("strict", "assume_after_close"):
            raise BacktestRejected("AVAILABILITY_POLICY_INVALID")
        if (
            type(self.decision_delay_minutes) is not int
            or not 1 <= self.decision_delay_minutes <= 360
        ):
            raise BacktestRejected("DECISION_DELAY_INVALID")
        for value, kind in (
            (self.strategy, FrozenStrategy),
            (self.calendar, Calendar),
            (self.rules, Rules),
            (self.rules_coverage, Coverage),
            (self.corporate_action_coverage, Coverage),
        ):
            if not isinstance(value, kind):
                raise BacktestRejected("INPUT_CONTRACT_INVALID")
        for items, kind, maximum in (
            (self.bars, HistoricalBar, 5000),
            (self.dividends, Dividend, 1000),
            (self.splits, Split, 1000),
        ):
            if (
                not isinstance(items, tuple)
                or len(items) > maximum
                or any(not isinstance(item, kind) for item in items)
            ):
                raise BacktestRejected("INPUT_COLLECTION_INVALID")


def json_value(value):
    """Canonical-compatible JSON values; all monetary values stay decimal strings."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.isoformat()
    if hasattr(value, "__dataclass_fields__"):
        return {key: json_value(item) for key, item in asdict(value).items()}
    if isinstance(value, dict):
        return {key: json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [json_value(item) for item in value]
    return value


def input_to_dict(spec: BacktestInput) -> dict:
    return json_value(spec)


def _shape(value, kind) -> dict:
    if not isinstance(value, dict):
        raise BacktestRejected("INPUT_OBJECT_REQUIRED")
    expected = {field.name for field in fields(kind)}
    if set(value) != expected:
        raise BacktestRejected("INPUT_FIELDS_MISMATCH")
    return dict(value)


def _decimal(value):
    if not isinstance(value, str) or not re.fullmatch(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?", value):
        raise BacktestRejected("DECIMAL_STRING_REQUIRED")
    parsed = D(value)
    number(parsed)
    return parsed


def _datetime(value):
    if not isinstance(value, str):
        raise BacktestRejected("ISO_TIMESTAMP_REQUIRED")
    try:
        result = datetime.fromisoformat(value)
    except ValueError:
        raise BacktestRejected("ISO_TIMESTAMP_REQUIRED") from None
    timestamp(result)
    return result


def _list(value):
    if not isinstance(value, list):
        raise BacktestRejected("INPUT_ARRAY_REQUIRED")
    return value


def _build(value, kind, decimal_fields=(), time_fields=(), optional_decimal=(), optional_time=()):
    data = _shape(value, kind)
    for key in decimal_fields:
        data[key] = _decimal(data[key])
    for key in time_fields:
        data[key] = _datetime(data[key])
    for key in optional_decimal:
        data[key] = _decimal(data[key]) if data[key] is not None else None
    for key in optional_time:
        data[key] = _datetime(data[key]) if data[key] is not None else None
    return kind(**data)


def input_from_dict(value: dict) -> BacktestInput:
    """Exact field sets and decimal/time strings; no guessed sessions or default costs."""
    try:
        data = _shape(value, BacktestInput)
        for key in ("start_at", "end_at"):
            data[key] = _datetime(data[key])
        for key in ("initial_cash", "benchmark_budget"):
            data[key] = _decimal(data[key])
        strategy = _shape(data["strategy"], FrozenStrategy)
        strategy["parameters"] = tuple(tuple(_list(item)) for item in _list(strategy["parameters"]))
        for key in ("max_position_weight", "min_cash_weight"):
            strategy[key] = _decimal(strategy[key])
        data["strategy"] = FrozenStrategy(**strategy)
        calendar = _shape(data["calendar"], Calendar)
        calendar["sessions"] = tuple(
            _build(item, Session, time_fields=("opens_at", "closes_at"))
            for item in _list(calendar["sessions"])
        )
        for key in ("covers_from", "covers_through", "available_at"):
            calendar[key] = _datetime(calendar[key])
        data["calendar"] = Calendar(**calendar)
        data["bars"] = tuple(
            _build(
                item,
                HistoricalBar,
                time_fields=("session_open", "captured_at"),
                optional_decimal=("open", "high", "low", "close", "volume"),
                optional_time=("available_at",),
            )
            for item in _list(data["bars"])
        )
        data["rules"] = _build(
            data["rules"],
            Rules,
            decimal_fields=(
                "lot_size",
                "tick_size",
                "buy_fee_rate",
                "sell_fee_rate",
                "minimum_fee",
                "buy_tax_rate",
                "sell_tax_rate",
                "slippage_bps",
                "money_quantum",
                "participation",
                "cash_buffer",
            ),
            optional_decimal=("max_order_quantity",),
        )
        for key in ("rules_coverage", "corporate_action_coverage"):
            data[key] = _build(data[key], Coverage, time_fields=("starts_at", "ends_at"))
        data["dividends"] = tuple(
            _build(
                item,
                Dividend,
                decimal_fields=("gross_per_share", "withholding_rate", "money_quantum"),
                time_fields=("record_at", "ex_at", "pay_at", "available_at"),
            )
            for item in _list(data["dividends"])
        )
        data["splits"] = tuple(
            _build(
                item,
                Split,
                decimal_fields=("ratio",),
                time_fields=("effective_at", "available_at", "captured_at"),
            )
            for item in _list(data["splits"])
        )
        return BacktestInput(**data)
    except BacktestRejected:
        raise
    except (TypeError, ValueError, KeyError, AttributeError):
        raise BacktestRejected("INPUT_CONTRACT_INVALID") from None
