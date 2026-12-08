"""Same-price-anchor ETF cash yield; no collection, permission or account writes.

Source evidence is independent of the quote clock. Only the reviewed policy may
admit historical public knowledge; a later local receipt is never backdated.
All percentages are derived from exact fractions, never float or Decimal division.
"""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Context, localcontext
from zoneinfo import ZoneInfo

from fastapi import HTTPException

from laicai.market import coverage, fund_cash_sources
from laicai.market.cash_yield_math import CashYieldMathRejected
from laicai.market.fund_cash_coverage import (
    EARLIEST_PRICE,
    LAST_PRICE,
    FundCashCoverageRejected,
    calculate_reviewed_fund_cash_yield,
)
from laicai.market.history import decimal_string
from laicai.market.providers.sse_fund_cash_listing import (
    parse_listing_page,
    validate_two_rounds,
)
from laicai.market.summary_contract import utc

INSTRUMENT_ID = "XSHG:510300"
CONTRACT = "fund-cash-yield/v1"
_ZONE = ZoneInfo("Asia/Shanghai")


class FundCashYieldReadRejected(ValueError):
    def __init__(self, *, real_price=False):
        self.code = (
            "FUND_CASH_YIELD_REAL_PRICE_REQUIRED" if real_price else "FUND_CASH_YIELD_UNAVAILABLE"
        )
        self.status = 403 if real_price else 503
        super().__init__(self.code)


def utc_now():
    return datetime.now(UTC)


def _stamp(value):
    return utc(value).isoformat().replace("+00:00", "Z")


def _fraction(value):
    return {"numerator": str(value.numerator), "denominator": str(value.denominator)}


def percent(value):
    """Six percentage decimal places, exact nonnegative half-up rounding."""
    if value < 0:
        raise FundCashYieldReadRejected()
    units, remainder = divmod(value.numerator * 100_000_000, value.denominator)
    units += int(2 * remainder >= value.denominator)
    return f"{units // 1_000_000}.{units % 1_000_000:06d}"


def _enumeration(bundle):
    rounds = []
    for frames in (bundle.round_one, bundle.round_two):
        rounds.append(
            tuple(
                parse_listing_page(
                    frame.raw_utf8.encode("utf-8"),
                    start=frame.start,
                    end=frame.end,
                    page=frame.page,
                    received_at=frame.received_at,
                )
                for frame in frames
            )
        )
    return validate_two_rounds(*rounds)


def _source(loaded, index):
    # Snapshots intentionally retain their first payload. The chosen receipt's
    # bundle is the evidence for this check, including all original source clocks.
    bundle = loaded.batch.bundle
    return {
        "snapshot_id": loaded.snapshot.id,
        "receipt_id": loaded.receipt.id,
        "ordinal": str(loaded.receipt.ordinal),
        "started_at": bundle.started_at,
        "completed_at": bundle.completed_at,
        "recorded_at": _stamp(loaded.receipt.recorded_at),
        "ranges": [
            {"start": date(year, 1, 1).isoformat(), "end": end.isoformat()}
            for year, end in ((2025, date(2025, 12, 31)), (2026, index.round_one[-1].end))
        ],
        "row_count": len(index.rows),
        "pages_per_round": len(bundle.round_one),
        "reports": [
            {
                "kind": report.report_kind,
                "year": report.report_year,
                "published_on": report.published_on.isoformat(),
                "document_url": report.document_url,
                "document_sha256": report.document_sha256,
                "document_size": report.document_size,
                "page_count": report.page_count,
                "received_at": report.received_at,
            }
            for report in bundle.reports
        ],
    }


def _result(reviewed, bundle, knowledge_cutoff):
    included = set(reviewed.math.included_ids)
    by_id = {event.event_id: event for event in reviewed.cash_events}
    excluded = {row.event_id: row.reason for row in reviewed.math.excluded}
    return {
        "policy_id": reviewed.policy_id,
        "coverage_start": reviewed.coverage_start.isoformat(),
        "coverage_end": reviewed.coverage_end.isoformat(),
        "window_start_exclusive": reviewed.math.window_start_exclusive.isoformat(),
        "window_end_inclusive": reviewed.math.window_end_inclusive.isoformat(),
        "knowledge_cutoff": _stamp(knowledge_cutoff),
        "knowledge_rule": "earlier_quote_cutoff_or_price_day_end",
        "cash_per_unit": _fraction(reviewed.math.cash_sum),
        "yield_ratio": _fraction(reviewed.math.yield_ratio),
        "yield_percent": percent(reviewed.math.yield_ratio),
        "events": [
            {
                "id": event.event_id,
                "ex_date": event.ex_date.isoformat(),
                "declared_on": event.declared_on.isoformat(),
                "cash_per_unit": decimal_string(by_id[event.event_id].cash_per_unit),
                "kind": "ordinary",
                "included": event.event_id in included,
                "exclusion_reason": excluded.get(event.event_id),
                "report_url": report.document_url,
            }
            for report in bundle.reports
            for event in report.events
        ],
    }


def project(session, instrument, view, *, checked_at=None):
    """Caller owns one RR/RO transaction, identity and exact public ViewContext."""
    # Existing saved-price seals quantize fixed DB numerics. Isolate their exact
    # checks from a caller's low precision or Inexact trap without changing seals.
    with localcontext(Context(prec=100)), session.no_autoflush:
        return _project(session, instrument, view, checked_at=checked_at)


def _project(session, instrument, view, *, checked_at):
    checked = utc(utc_now() if checked_at is None else checked_at)
    if instrument.id != INSTRUMENT_ID or view.snapshot.instrument_id != INSTRUMENT_ID:
        raise FundCashYieldReadRejected()
    if view.snapshot.data_mode != "real":
        raise FundCashYieldReadRejected(real_price=True)
    covered, bars, _calendar = coverage.etf_coverage(session, instrument, view, now=checked)
    latest = bars[-1]
    cutoff = utc(view.snapshot.cutoff)
    expiry = utc(covered["expires_at"])
    if not checked < expiry <= checked + timedelta(seconds=60):
        raise FundCashYieldReadRejected()
    value = {
        "contract": CONTRACT,
        "instrument_id": INSTRUMENT_ID,
        "data_mode": "real",
        "status": "unknown",
        "reason_code": "SOURCE_NOT_COLLECTED",
        "checked_at": _stamp(checked),
        "expires_at": _stamp(expiry),
        "view_context": view.context(),
        "price": {
            "bar_id": latest.id,
            "date": latest.trading_date.isoformat(),
            "close": decimal_string(latest.close),
            "cutoff": _stamp(cutoff),
            "currency": "CNY",
            "basis": "unadjusted",
            "unit": "fund_unit",
        },
        "source": None,
        "result": None,
        "payment_status": "unverified",
    }
    loaded = fund_cash_sources.load_source(session, instrument.id, now=checked)
    if loaded is None:
        return value
    index = _enumeration(loaded.batch.bundle)
    value["source"] = _source(loaded, index)
    if not EARLIEST_PRICE <= latest.trading_date <= LAST_PRICE:
        value["reason_code"] = "PRICE_OUTSIDE_REVIEWED_PERIOD"
    elif latest.trading_date > index.round_one[-1].end:
        value["reason_code"] = "SOURCE_COVERAGE_BEHIND_PRICE"
    else:
        # Recollection can receive yesterday's close today. Keep its actual
        # snapshot cutoff untouched, but do not borrow public knowledge from a
        # later day. This bound is not a fabricated receipt or release timestamp.
        knowledge_cutoff = min(
            cutoff,
            datetime.combine(latest.trading_date, time.max, _ZONE).astimezone(UTC),
        )
        try:
            reviewed = calculate_reviewed_fund_cash_yield(
                enumeration=index,
                reports=loaded.batch.bundle.reports,
                price=latest.close,
                price_date=latest.trading_date,
                price_cutoff=knowledge_cutoff,
            )
        except (FundCashCoverageRejected, CashYieldMathRejected):
            value["reason_code"] = "SOURCE_POLICY_UNVERIFIED"
        else:
            value.update(
                status="ready",
                reason_code=None,
                result=_result(reviewed, loaded.batch.bundle, knowledge_cutoff),
            )
    return value


def _error(status, code):
    return HTTPException(status, detail={"code": code}, headers={"Cache-Control": "no-store"})


def cash_yield_response(request, response, instrument_id, *, engine_factory):
    """The route never collects or repairs; one explicit context and one read clock."""
    # Local import keeps this thin boundary on the existing established read path
    # without moving public-view projection or introducing a second transaction.
    from laicai.market.catalog import registered_instrument
    from laicai.market.history import HistoryRejected, load_view
    from laicai.market.routes import ensure_candidate, history_session, public_view

    response.headers["Cache-Control"] = "no-store"
    if instrument_id != INSTRUMENT_ID:
        raise _error(404, "INSTRUMENT_NOT_FOUND")
    pairs = list(request.query_params.multi_items())
    if (
        len(pairs) != 1
        or pairs[0][0] != "view_context"
        or not 1 <= len(pairs[0][1]) <= 256
        or not pairs[0][1].isascii()
        or pairs[0][1].strip() != pairs[0][1]
    ):
        raise _error(422, "INVALID_CASH_YIELD_QUERY")
    context = pairs[0][1]
    try:
        engine = engine_factory(request)
        if engine is None:
            raise _error(503, "FUND_CASH_YIELD_UNAVAILABLE")
        with history_session(engine) as session:
            instrument = registered_instrument(session, ensure_candidate(instrument_id))
            view = load_view(session, instrument_id, context)
            if view is None:
                raise HistoryRejected("VIEW_CONTEXT_MISMATCH")
            view = public_view(view, instrument, context)
            return project(session, instrument, view, checked_at=utc_now())
    except HTTPException as error:
        error.headers = {**(error.headers or {}), "Cache-Control": "no-store"}
        raise
    except HistoryRejected:
        raise _error(409, "VIEW_CONTEXT_MISMATCH") from None
    except fund_cash_sources.FundCashSourceStorageRejected as error:
        raise _error(
            403 if error.code == "FUND_CASH_SOURCE_DISABLED" else 503,
            "FUND_CASH_YIELD_DISABLED"
            if error.code == "FUND_CASH_SOURCE_DISABLED"
            else "FUND_CASH_YIELD_UNAVAILABLE",
        ) from None
    except FundCashYieldReadRejected as error:
        raise _error(error.status, error.code) from None
    except Exception:
        raise _error(503, "FUND_CASH_YIELD_UNAVAILABLE") from None
