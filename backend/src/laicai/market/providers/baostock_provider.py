"""BaoStock daily ETF observations with explicit local source/calendar evidence.

The 17:30 completion time is the provider's daily publication rule, not a claim
that a historical price can never be revised. Actual receipt times stay separate.
"""

from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

from laicai.platform.research_jobs import Ticket, WindowSpec
from laicai.research.pipeline import (
    BarInput,
    CalendarInput,
    ObservationBatch,
    PipelineRejected,
    SourceEvidence,
    digest,
)

INSTRUMENT_ID = "XSHG:510300"
SOURCE_CODE = "sh.510300"
SOURCE_FIELDS = ("date", "code", "open", "high", "low", "close", "volume", "amount", "adjustflag")
MARKET_ZONE = ZoneInfo("Asia/Shanghai")
MAX_BARS = 5000
FetchRows = Callable[[date, date], list[dict[str, str]]]


def utc_now() -> datetime:
    return datetime.now(UTC)


def completed_at(day: date) -> datetime:
    return datetime.combine(day, time(17, 30), MARKET_ZONE).astimezone(UTC)


class BaoStockProvider:
    """A fixed, unadjusted daily ETF adapter; no SDK or network use at construction."""

    def __init__(
        self,
        source: SourceEvidence,
        calendar: CalendarInput,
        *,
        fetch_rows: FetchRows | None = None,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.source = SourceEvidence.model_validate(source.model_dump(mode="python"))
        self.calendar = CalendarInput.model_validate(calendar.model_dump(mode="python"))
        if (
            self.source.currency != "CNY"
            or self.calendar.venue != "XSHG"
            or self.calendar.timezone != "Asia/Shanghai"
        ):
            raise ValueError("BAOSTOCK_CONTEXT_INVALID")
        self.source_id = self.source.source_id
        self._fetch_rows = fetch_rows
        self._clock = clock

    def _calendar_current(self, now: datetime) -> bool:
        return (
            self.calendar.as_of <= now <= self.calendar.as_of + timedelta(hours=36)
            and self.calendar.covered_start
            <= now.astimezone(MARKET_ZONE).date()
            <= self.calendar.covered_end
        )

    def windows(self, now: datetime) -> Iterable[WindowSpec]:
        """Discover a stable formal window using only the reviewed local calendar."""
        if now.utcoffset() is None:
            raise ValueError("BAOSTOCK_CLOCK_INVALID")
        today = now.astimezone(MARKET_ZONE).date()
        if not self._calendar_current(now):
            return ()
        eligible = [
            session
            for session in self.calendar.sessions
            if self.source.covered_start <= session.trading_date <= today
            and session.trading_date <= self.source.covered_end
        ]
        if not eligible:
            return ()
        session = max(eligible, key=lambda item: item.trading_date)
        return (
            WindowSpec(
                instrument_id=INSTRUMENT_ID,
                source_id=self.source_id,
                source_evidence_hash=self.source.evidence_hash,
                calendar_id=self.calendar.calendar_id,
                calendar_evidence_hash=self.calendar.evidence_hash,
                decision_date=session.trading_date,
                session_close=session.close_at,
                window_start=session.close_at + timedelta(minutes=30),
                window_end=session.close_at + timedelta(hours=6),
            ),
        )

    def fetch(self, ticket: Ticket) -> ObservationBatch:
        """Fetch without a database transaction; never infer or fill missing bars."""
        spec = ticket.spec
        sessions = {item.trading_date: item.close_at for item in self.calendar.sessions}
        if (
            spec.instrument_id != INSTRUMENT_ID
            or spec.data_mode != "real"
            or spec.source_id != self.source_id
            or spec.source_evidence_hash != self.source.evidence_hash
            or spec.calendar_id != self.calendar.calendar_id
            or spec.calendar_evidence_hash != self.calendar.evidence_hash
            or sessions.get(spec.decision_date) != spec.session_close
        ):
            raise PipelineRejected("BATCH_RUN_CONTEXT_MISMATCH")
        before = self._clock()
        if before.utcoffset() is None:
            raise PipelineRejected("INVALID_RECEIPT_TIME")
        if not self._calendar_current(before):
            raise PipelineRejected("CALENDAR_COVERAGE_EXPIRED")
        if before < completed_at(spec.decision_date):
            raise PipelineRejected("INCOMPLETE_BAR")
        start = max(self.source.covered_start, self.calendar.covered_start)
        if start > spec.decision_date or spec.decision_date > self.source.covered_end:
            raise PipelineRejected("SOURCE_COVERAGE_INCOMPLETE")
        fetch_rows = self._fetch_rows
        if fetch_rows is None:
            from laicai.market.providers.baostock_transport import fetch_rows as isolated_fetch

            fetch_rows = isolated_fetch
        rows = fetch_rows(start, spec.decision_date)
        received = self._clock()
        if received.utcoffset() is None or received < before or received < ticket.claimed_at:
            raise PipelineRejected("INVALID_RECEIPT_TIME")
        if not self._calendar_current(received):
            raise PipelineRejected("CALENDAR_COVERAGE_EXPIRED")
        if not isinstance(rows, list) or len(rows) > MAX_BARS:
            raise PipelineRejected("SOURCE_RESPONSE_INVALID")
        if not rows:
            raise PipelineRejected("INCOMPLETE_BAR")
        bars = []
        for row in rows:
            if (
                not isinstance(row, dict)
                or set(row) != set(SOURCE_FIELDS)
                or any(not isinstance(value, str) or len(value) > 128 for value in row.values())
            ):
                raise PipelineRejected("SOURCE_RESPONSE_INVALID")
            if row["code"] != SOURCE_CODE:
                raise PipelineRejected("SOURCE_IDENTITY_MISMATCH")
            if row["adjustflag"] != "3":
                raise PipelineRejected("SOURCE_PRICE_BASIS_MISMATCH")
            try:
                trading_date = date.fromisoformat(row["date"])
                if (
                    row["date"] != trading_date.isoformat()
                    or not start <= trading_date <= spec.decision_date
                ):
                    raise ValueError
                bars.append(
                    BarInput(
                        trading_date=trading_date,
                        **{
                            name: Decimal(row[name])
                            for name in ("open", "high", "low", "close", "volume")
                        },
                        turnover=Decimal(row["amount"]),
                        completed_at=completed_at(trading_date),
                        received_at=received,
                        source_published_at=None,
                        raw_hash=digest(row),
                    )
                )
            except (InvalidOperation, ValueError):
                raise PipelineRejected("SOURCE_RESPONSE_INVALID") from None
        if bars[-1].trading_date != spec.decision_date:
            raise PipelineRejected("INCOMPLETE_BAR")
        dates = [bar.trading_date for bar in bars]
        if dates != sorted(set(dates)):
            raise PipelineRejected("UNORDERED_OR_DUPLICATE_INPUT")
        # The SDK can silently stop pagination without changing error_code. Check
        # the entire requested range, including its first day, against the
        # independently verified calendar rather than accepting a returned suffix.
        expected = [
            session.trading_date
            for session in self.calendar.sessions
            if start <= session.trading_date <= spec.decision_date
        ]
        if dates != expected:
            raise PipelineRejected("TRADING_DAY_GAP")
        return ObservationBatch(
            instrument_id=INSTRUMENT_ID,
            data_mode="real",
            decision_date=spec.decision_date,
            cutoff=received,
            kind=spec.kind,
            source=self.source,
            calendar=self.calendar,
            bars=tuple(bars),
        )
