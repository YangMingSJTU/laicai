"""Bounded operational records, separate from immutable business/alert history.

Compact versioned arrays fit the existing 128-character metadata value. Exact
integer UTC microseconds preserve clock ordering without floating point rounding.
Only this module knows the storage encoding; public APIs use named fields.
"""

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

COVERAGE = (
    "market_collection",
    "registered_observation",
    "market_research",
    "fund_distributions",
    "fund_profiles",
    "fund_cash_sources",
    "stock_profiles",
    "stock_daily",
    "backtest",
    "prediction",
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "decision_window",
    "order_confirmation",
)
COMPONENT_SCOPES = {
    "market_collection": "real",
    "registered_observation": "real",
    "market_research": "shared",
    "fund_distributions": "real",
    "fund_profiles": "real",
    "fund_cash_sources": "real",
    "stock_profiles": "real",
    "stock_daily": "real",
    "backtest": "shared",
    "prediction": "shared",
    "corporate_action": "shared",
    "account_valuation": "shared",
    "account_comparison": "shared",
    "decision_window": "shared",
    "order_confirmation": "shared",
}
# A scanner's operational scope is independent of each account/source mode.
# Keep the research-only exclusion explicit when these shared scopes change.
FINANCIAL = frozenset(
    {
        "corporate_action",
        "account_valuation",
        "account_comparison",
        "decision_window",
        "order_confirmation",
    }
)
PROFILE_KEY = "worker_scan.v5.profile"
MODES = ("full", "research_only")
PHASES = ("pending", "running", "returned", "raised", "disabled", "skipped", "dispatch_errors")
DISPATCH_ERROR_COMPONENTS = frozenset(
    {
        "market_research",
        "corporate_action",
        "account_valuation",
        "account_comparison",
        "decision_window",
    }
)
MAX_SAFE = 9007199254740991
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_RUN = re.compile(r"[0-9a-f]{32}\Z")


class ScanRecordInvalid(ValueError):
    def __init__(self):
        super().__init__("SCAN_RECORD_INVALID")


@dataclass(frozen=True)
class Profile:
    run_id: str
    cycle: int
    mode: str
    market_enabled: bool
    disclosures_enabled: bool
    profiles_enabled: bool
    fund_cash_sources_enabled: bool
    stock_profiles_enabled: bool
    stock_daily_enabled: bool
    fixture_database: bool
    started_at: datetime


@dataclass(frozen=True)
class ScanRecord:
    run_id: str
    cycle: int
    phase: str
    started_at: datetime | None
    finished_at: datetime | None


def metadata_key(key):
    if type(key) is not str or key not in COMPONENT_SCOPES:
        raise ScanRecordInvalid()
    return f"worker_scan.v5.{COMPONENT_SCOPES[key]}.{key}"


def _integer(value, *, positive=False):
    if type(value) is not int or not int(positive) <= value <= MAX_SAFE:
        raise ScanRecordInvalid()
    return value


def _run_id(value):
    if type(value) is not str or _RUN.fullmatch(value) is None:
        raise ScanRecordInvalid()
    return value


def _micros(value):
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ScanRecordInvalid()
    delta = value - EPOCH
    return _integer((delta.days * 86400 + delta.seconds) * 1000000 + delta.microseconds)


def _moment(value):
    try:
        return EPOCH + timedelta(microseconds=_integer(value))
    except (OverflowError, ValueError):
        raise ScanRecordInvalid() from None


def _dump(value):
    encoded = json.dumps(value, separators=(",", ":"), ensure_ascii=True, allow_nan=False)
    if len(encoded) > 128:
        raise ScanRecordInvalid()
    return encoded


def _load(value, length):
    try:
        if type(value) is not str or not 1 <= len(value) <= 128:
            raise ScanRecordInvalid()
        parsed = json.loads(value)
        if type(parsed) is not list or len(parsed) != length or _dump(parsed) != value:
            raise ScanRecordInvalid()
        if type(parsed[0]) is not int or parsed[0] != 5:
            raise ScanRecordInvalid()
        _run_id(parsed[1])
        _integer(parsed[2], positive=True)
        return parsed
    except (TypeError, ValueError, OverflowError, RecursionError):
        raise ScanRecordInvalid() from None


def decode_profile(value):
    parsed = _load(value, 12)
    if (
        type(parsed[3]) is not int
        or not 0 <= parsed[3] < len(MODES)
        or any(type(item) is not bool for item in parsed[4:11])
    ):
        raise ScanRecordInvalid()
    return Profile(parsed[1], parsed[2], MODES[parsed[3]], *parsed[4:11], _moment(parsed[11]))


def encode_profile(value):
    try:
        if type(value) is not Profile or value.mode not in MODES:
            raise ScanRecordInvalid()
        encoded = _dump(
            [
                5,
                _run_id(value.run_id),
                _integer(value.cycle, positive=True),
                MODES.index(value.mode),
                value.market_enabled,
                value.disclosures_enabled,
                value.profiles_enabled,
                value.fund_cash_sources_enabled,
                value.stock_profiles_enabled,
                value.stock_daily_enabled,
                value.fixture_database,
                _micros(value.started_at),
            ]
        )
        decode_profile(encoded)
        return encoded
    except (TypeError, ValueError, AttributeError, OverflowError):
        raise ScanRecordInvalid() from None


def decode_record(value):
    parsed = _load(value, 6)
    if type(parsed[3]) is not int or not 0 <= parsed[3] < len(PHASES):
        raise ScanRecordInvalid()
    phase = PHASES[parsed[3]]
    started = _moment(parsed[4]) if parsed[4] is not None else None
    finished = _moment(parsed[5]) if parsed[5] is not None else None
    if (
        (
            phase in {"pending", "disabled", "skipped"}
            and (started is not None or finished is not None)
        )
        or (phase == "running" and (started is None or finished is not None))
        or (
            phase in {"returned", "raised", "dispatch_errors"}
            and (started is None or finished is None or finished < started)
        )
    ):
        raise ScanRecordInvalid()
    return ScanRecord(parsed[1], parsed[2], phase, started, finished)


def encode_record(value):
    try:
        if type(value) is not ScanRecord or value.phase not in PHASES:
            raise ScanRecordInvalid()
        encoded = _dump(
            [
                5,
                _run_id(value.run_id),
                _integer(value.cycle, positive=True),
                PHASES.index(value.phase),
                _micros(value.started_at) if value.started_at is not None else None,
                _micros(value.finished_at) if value.finished_at is not None else None,
            ]
        )
        decode_record(encoded)
        return encoded
    except (TypeError, ValueError, AttributeError, OverflowError):
        raise ScanRecordInvalid() from None
