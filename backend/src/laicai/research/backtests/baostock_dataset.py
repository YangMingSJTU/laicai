"""Register a bounded reviewed experiment from a sealed market view, without I/O to providers.

The only input path is the existing immutable publication. Never accept uploaded
prices, guess missing sessions, or replace today's receipt with a historical time.
"""

# The -m shell must install logging before converter dependency imports.
# ruff: noqa: E402

import copy
import importlib
import json
import logging
import re
import sys
from contextlib import redirect_stderr, redirect_stdout

from laicai.platform.safe_logging import configure_safe_logging


class _DiscardOutput:
    """Do not retain direct runtime print output or forward it to the terminal."""

    def write(self, value):
        return len(value)

    def flush(self):
        pass


class _CleanupWitness(logging.Handler):
    """Observe only failed pool-close severity, never arbitrary messages/repr."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.failed = False

    def emit(self, record):
        self.failed = True


def _dispose(engine):
    witness = _CleanupWitness()
    logger = None
    try:
        candidate = getattr(getattr(engine, "pool", None), "logger", None)
        if not isinstance(candidate, logging.Logger):
            candidate = getattr(candidate, "logger", None)
        if isinstance(candidate, logging.Logger):
            logger = candidate
            logger.addHandler(witness)
    except (Exception, SystemExit):
        witness.failed = True
    try:
        engine.dispose()
    except (Exception, SystemExit, KeyboardInterrupt):
        witness.failed = True
    finally:
        if logger is not None:
            try:
                logger.removeHandler(witness)
            except (Exception, SystemExit):
                witness.failed = True
        witness.close()
    return not witness.failed


def _cli_runtime():
    # Under -m, the small shell runs before the heavy converter imports below.
    # Library imports still expose the original business functions without
    # installing logging hooks or loading another calculation implementation.
    return importlib.import_module("laicai.research.backtests.baostock_dataset")


def _diagnostic(status, reason):
    try:
        print(json.dumps({"status": status, "reason_code": reason}), file=sys.stderr)
    except BaseException:
        pass


def main(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        _diagnostic("failed", "DATASET_LOGGING_UNAVAILABLE")
        return 1
    try:
        args = list(sys.argv[1:] if argv is None else argv)
        if any(type(value) is not str for value in args):
            raise ValueError
    except BaseException:
        _diagnostic("rejected", "DATASET_ARGUMENTS_REJECTED")
        return 2
    if args == ["--help"]:
        try:
            print(
                "Usage: python -m laicai.research.backtests.baostock_dataset "
                "--context <view_context.id>"
            )
            return 0
        except BaseException:
            _diagnostic("failed", "DATASET_OUTPUT_UNCONFIRMED")
            return 1
    if (
        len(args) != 2
        or args[0] != "--context"
        or type(args[1]) is not str
        or not args[1]
        or args[1].startswith("-")
    ):
        _diagnostic("rejected", "DATASET_ARGUMENTS_REJECTED")
        return 2
    engine = None
    identifier = None
    code, status, reason = 1, "failed", "DATASET_CONFIGURATION_UNAVAILABLE"
    # The safe handler already owns the original stderr. Suppress only direct
    # in-process runtime print output; do not buffer private text or OS streams.
    with redirect_stdout(_DiscardOutput()), redirect_stderr(_DiscardOutput()):
        try:
            runtime = _cli_runtime()
            engine = runtime.create_database_engine(runtime.Settings())
            # Once database work can have begun, an exception must not assert that
            # COMMIT or rollback was observed, nor reveal a staged ID as successful.
            code, status, reason = 3, "unconfirmed", "DATASET_REGISTRATION_UNCONFIRMED"
            with runtime.Session(engine) as session, session.begin():
                item = runtime.register_reviewed_dataset(session, args[1])
                candidate = item.id
                if type(candidate) is not str or not re.fullmatch(r"[0-9a-f]{64}", candidate):
                    raise ValueError
                identifier = candidate
            code = 0
        except (Exception, SystemExit, KeyboardInterrupt):
            pass
        finally:
            if engine is not None:
                try:
                    closed = _dispose(engine) is True
                except BaseException:
                    closed = False
                if not closed and code == 0:
                    code, status, reason = 3, "unconfirmed", "DATASET_CLEANUP_UNCONFIRMED"
    if code == 0:
        try:
            print(identifier)
        except BaseException:
            _diagnostic("unconfirmed", "DATASET_OUTPUT_UNCONFIRMED")
            return 3
    else:
        _diagnostic(status, reason)
    return code


if __name__ == "__main__":
    raise SystemExit(main())

# CLI execution exits through the safe shell above. Only a normal library
# import reaches the converter dependencies; _cli_runtime performs that import
# after logging and argument admission, including for dependency-load failures.
from datetime import UTC, date, datetime, time, timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal, localcontext
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from laicai.execution import kernel
from laicai.market import source_policy
from laicai.market.baostock_review import (
    CALENDAR_EVIDENCE_HASH,
    CALENDAR_ID,
    NORMALIZATION_VERSION,
    SOURCE_EVIDENCE_HASH,
    SOURCE_ID,
)
from laicai.market.calendars import calendar_from_rows
from laicai.market.history import load_view, snapshot_bars
from laicai.market.models import BarRevision, CalendarSnapshot, Instrument
from laicai.market.providers.baostock_provider import completed_at
from laicai.platform.config import Settings as Settings
from laicai.platform.database import create_database_engine as create_database_engine
from laicai.research.backtest.engine import EXECUTION_CODE_HASH
from laicai.research.backtest.types import BacktestInput, Coverage, FrozenStrategy, HistoricalBar
from laicai.research.backtests import baostock_review as review
from laicai.research.backtests.service import BacktestConflict, check_research, register_dataset
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    CalendarInput,
    SourceEvidence,
    digest,
    utc_string,
)
from laicai.research.strategies.registry import CODE_HASH

ZONE = ZoneInfo("Asia/Shanghai")
D = Decimal


def clock(day: date, hour: int, minute: int = 0) -> datetime:
    return datetime.combine(day, time(hour, minute), ZONE).astimezone(UTC)


def reviewed_rules() -> kernel.Rules:
    return kernel.Rules(
        **{
            key: value if key in ("currency", "cutoff_minutes") else D(value)
            for key, value in review.EVIDENCE["rules"].items()
        }
    )


def historical_bar(bar: BarRevision, previous_close: Decimal | None) -> HistoricalBar:
    """Conservative daily proxy, not an assertion about real opening liquidity."""
    rules = reviewed_rules()
    state = "tradable"
    if bar.volume == 0:
        state = "zero_volume"
    elif previous_close is not None:
        with localcontext() as context:
            context.prec = 40
            upper = (previous_close * D("1.1")).quantize(rules.tick_size, ROUND_HALF_UP)
            lower = (previous_close * D("0.9")).quantize(rules.tick_size, ROUND_HALF_UP)
            slipped_buy = (
                bar.open * (1 + rules.slippage_bps / 10000) / rules.tick_size
            ).to_integral_value(rounding=ROUND_CEILING) * rules.tick_size
            slipped_sell = (
                bar.open * (1 - rules.slippage_bps / 10000) / rules.tick_size
            ).to_integral_value(rounding=ROUND_FLOOR) * rules.tick_size
            if (
                bar.open >= upper
                or bar.open <= lower
                or slipped_buy >= upper
                or slipped_sell <= lower
            ):
                state = "price_limit_blocked"
    return HistoricalBar(
        session_open=clock(bar.trading_date, 9, 30),
        open=bar.open if state == "tradable" else None,
        high=bar.high,
        low=bar.low,
        close=bar.close,
        volume=bar.volume,
        available_at=None,
        captured_at=bar.received_at.astimezone(UTC),
        source_hash=digest(
            {"bar_id": bar.id, "raw_hash": bar.raw_hash, "content_hash": bar.content_hash}
        ),
        state=state,
    )


def _source_bar(bar: BarRevision, cutoff: datetime) -> None:
    source = SourceEvidence.model_validate(bar.source_evidence)
    if (
        not isinstance(bar.raw_hash, str)
        or re.fullmatch(r"[0-9a-f]{64}", bar.raw_hash) is None
        or bar.instrument_id != review.EVIDENCE["instrument_id"]
        or bar.data_mode != "real"
        or bar.source_id != SOURCE_ID
        or source.source_id != SOURCE_ID
        or source.evidence_hash != SOURCE_EVIDENCE_HASH
        or not all(
            (
                source.identity_verified,
                source.usage_verified,
                source.units_verified,
                source.completion_verified,
            )
        )
        or bar.normalization_version != NORMALIZATION_VERSION
        or source.normalization_version != NORMALIZATION_VERSION
        or bar.price_basis != "unadjusted"
        or source.price_basis != "unadjusted"
        or bar.currency != "CNY"
        or source.currency != "CNY"
        or bar.volume_unit != "share"
        or source.volume_unit != "share"
        or not source.covered_start <= bar.trading_date <= source.covered_end
        or not bar.completed_at == completed_at(bar.trading_date) <= bar.received_at <= cutoff
        or source.reviewed_at > bar.received_at
        or bar.source_published_at is not None
    ):
        raise BacktestConflict("REVIEWED_SOURCE_MISMATCH", 422)
    expected = digest(
        {
            "instrument_id": bar.instrument_id,
            "data_mode": bar.data_mode,
            "source_id": bar.source_id,
            "evidence_hash": source.evidence_hash,
            "normalization_version": bar.normalization_version,
            "currency": bar.currency,
            "volume_unit": bar.volume_unit,
            "price_basis": bar.price_basis,
            "trading_date": bar.trading_date.isoformat(),
            **{
                key: str(getattr(bar, key).normalize())
                for key in ("open", "high", "low", "close", "volume", "turnover")
            },
            "completed_at": utc_string(bar.completed_at),
        }
    )
    if bar.content_hash != expected or bar.id != digest(
        {"instrument": bar.instrument_id, "bar": expected}
    ):
        raise BacktestConflict("SEALED_INPUT_MISMATCH", 422)


def _build_input(session: Session, context: str, *, check_capability: bool) -> BacktestInput:
    instrument_id = review.EVIDENCE["instrument_id"]
    if check_capability:
        check_research(session, instrument_id, lock=True)
    identity = session.get(Instrument, instrument_id)
    if identity is None or (
        identity.venue,
        identity.symbol,
        identity.currency,
        identity.timezone,
        identity.asset_type,
        identity.verification_status,
    ) != ("XSHG", "510300", "CNY", "Asia/Shanghai", "etf", "verified"):
        raise BacktestConflict("IDENTITY_NOT_VERIFIED", 422)
    if (
        source_policy.REAL_SOURCE_APPROVALS.get(SOURCE_ID) != SOURCE_EVIDENCE_HASH
        or source_policy.REAL_CALENDAR_APPROVALS.get(CALENDAR_ID) != CALENDAR_EVIDENCE_HASH
    ):
        raise BacktestConflict("EXECUTION_DATA_NOT_APPROVED", 403)
    view = load_view(session, instrument_id, context)
    if view is None or view.snapshot.data_mode != "real":
        raise BacktestConflict("SEALED_INPUT_REQUIRED", 422)
    snapshot = view.snapshot
    now = datetime.now(UTC)
    if snapshot.cutoff > now or snapshot.quality.get("status") != "valid":
        raise BacktestConflict("SEALED_INPUT_MISMATCH", 422)
    stored_calendar = session.get(CalendarSnapshot, snapshot.calendar_id)
    if stored_calendar is None or stored_calendar.data_mode != "real":
        raise BacktestConflict("CALENDAR_NOT_APPROVED", 403)
    calendar = CalendarInput.model_validate(
        {**stored_calendar.evidence, "sessions": stored_calendar.sessions}
    )
    if (
        not calendar.verified
        or calendar.as_of > snapshot.cutoff
        or calendar.calendar_id != CALENDAR_ID
        or calendar.evidence_hash != CALENDAR_EVIDENCE_HASH
        or calendar.venue != "XSHG"
        or calendar.timezone != "Asia/Shanghai"
        or digest({"mode": "real", **calendar.model_dump(mode="json")}) != stored_calendar.id
    ):
        raise BacktestConflict("CALENDAR_NOT_APPROVED", 403)
    # Cross-check every civil day against reviewed closures, not the dates having prices.
    open_dates = {item.trading_date for item in calendar.sessions}
    rows = [
        {
            "calendar_date": (date(2026, 1, 1) + timedelta(days=i)).isoformat(),
            "is_trading_day": "1" if date(2026, 1, 1) + timedelta(days=i) in open_dates else "0",
        }
        for i in range(365)
    ]
    checked = calendar_from_rows(
        rows,
        now=calendar.as_of,
        year=2026,
        evidence_hash=CALENDAR_EVIDENCE_HASH,
        evidence_refs=calendar.evidence_refs,
    )
    if calendar.sessions != checked.sessions:
        raise BacktestConflict("CALENDAR_NOT_APPROVED", 403)
    all_bars = snapshot_bars(session, snapshot.id)
    if (
        not all_bars
        or snapshot.quality.get("sample_count") != len(all_bars)
        or [bar.trading_date for bar in all_bars]
        != [
            item.trading_date
            for item in checked.sessions
            if date.fromisoformat(review.WARMUP_DATE) <= item.trading_date <= snapshot.decision_date
        ]
        or snapshot.input_hash
        != digest(
            {
                "bars": [bar.id for bar in all_bars],
                "calendar": stored_calendar.id,
                "strategy": STRATEGY_ID,
                "strategy_code": STRATEGY_CODE_HASH,
                "decision_date": snapshot.decision_date.isoformat(),
            }
        )
        or snapshot.id
        != digest({"input_hash": snapshot.input_hash, "cutoff": utc_string(snapshot.cutoff)})
    ):
        raise BacktestConflict("SEALED_INPUT_MISMATCH", 422)
    for bar in all_bars:
        _source_bar(bar, snapshot.cutoff)
    first, last = date.fromisoformat(review.WARMUP_DATE), date.fromisoformat(review.END_DATE)
    bars = [bar for bar in all_bars if first <= bar.trading_date <= last]
    expected_days = [
        item.trading_date for item in checked.sessions if first <= item.trading_date <= last
    ]
    if [bar.trading_date for bar in bars] != expected_days:
        raise BacktestConflict("TRADING_DAY_GAP", 422)
    sessions = tuple(kernel.Session(clock(day, 9, 30), clock(day, 15)) for day in expected_days)
    start = clock(date.fromisoformat(review.START_DATE), 18)
    end = clock(last, 18)
    coverage = Coverage(
        True, start - timedelta(hours=18), clock(last + timedelta(days=1), 0), review.EVIDENCE_HASH
    )
    # This is a published calendar known-by bound, NOT today's metadata receipt.
    execution_calendar = kernel.Calendar(
        sessions,
        clock(date(2026, 1, 1), 0),
        clock(last + timedelta(days=1), 0),
        datetime.fromisoformat(review.EVIDENCE["calendar_known_by"]).astimezone(UTC),
    )
    return BacktestInput(
        dataset_id="pending-registration",
        snapshot_hash=snapshot.id,
        execution_code_hash=EXECUTION_CODE_HASH,
        data_mode="real",
        instrument_id=instrument_id,
        currency="CNY",
        start_at=start,
        end_at=end,
        initial_cash=D("100000"),
        benchmark_budget=D("100000"),
        strategy=FrozenStrategy(
            "dataset-template",
            "dual-ma",
            (("fast_period", 5), ("slow_period", 20)),
            CODE_HASH,
            D("0.9"),
            D("0.1"),
            20,
        ),
        calendar=execution_calendar,
        bars=tuple(
            historical_bar(bar, bars[index - 1].close if index else None)
            for index, bar in enumerate(bars)
        ),
        rules=reviewed_rules(),
        rules_coverage=coverage,
        corporate_action_coverage=coverage,
        dividends=(),
        splits=(),
        availability_policy="assume_after_close",
        decision_delay_minutes=review.DECISION_DELAY,
    )


def build_input(session: Session, context: str) -> BacktestInput:
    return _build_input(session, context, check_capability=True)


def register_reviewed_dataset(session: Session, context: str):
    return register_dataset(
        session,
        build_input(session, context),
        label="沪深300ETF · 2026上半年 · 真实价格受限研究",
        evidence=copy.deepcopy(review.EVIDENCE),
    )
