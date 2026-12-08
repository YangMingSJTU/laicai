"""Same-response missing sessions from original seals; no external resources."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, date, datetime, time, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from market_summaries_test_support import example
from market_summaries_test_support import no_external_resources as no_external_resources
from test_market_coverage import public_client as public_client
from test_market_coverage import real_case

from laicai.market import coverage, history, routes, stock_dailies, stock_daily_routes
from laicai.platform.health import DependencyHealth


def expected_projection(dates):
    return {"contract": "market-session-projection/v1", "missing_completed_dates": dates}


def read_signature(call):
    name, arguments, keywords = call
    return (
        name,
        [
            (str(value), value.compile().params) if name in {"scalar", "execute"} else value
            for value in arguments
        ],
        keywords,
    )


@pytest.mark.parametrize(
    "now,dates",
    [
        (datetime(2026, 10, 22, 9, 29, 59, 999999, UTC), []),
        (datetime(2026, 10, 22, 9, 30, tzinfo=UTC), ["2026-10-22"]),
        (datetime(2026, 10, 22, 9, 30, 0, 1, UTC), ["2026-10-22"]),
        (datetime(2026, 10, 24, 10, tzinfo=UTC), ["2026-10-22", "2026-10-23"]),
        (datetime(2026, 10, 26, 10, tzinfo=UTC), ["2026-10-22", "2026-10-23", "2026-10-26"]),
        (datetime(2027, 1, 1, tzinfo=UTC), None),
    ],
)
def test_etf_response_projects_original_sessions_at_one_clock_without_extra_reads(
    monkeypatch, now, dates
):
    case = real_case()
    covered, bars, _calendar = coverage.etf_coverage(
        case.session, case.identity, case.view, now=now
    )
    original_reads = [read_signature(call) for call in case.session.mock_calls]
    original_bars = deepcopy([vars(bar) for bar in bars])
    case.session.reset_mock()
    clock = MagicMock(return_value=now)
    monkeypatch.setattr(coverage, "utc_now", clock)

    result = history.bars_data(case.session, case.view, "all", identity=case.identity)

    assert result["session_projection"] == (None if dates is None else expected_projection(dates))
    assert result["coverage"] == covered
    assert [read_signature(call) for call in case.session.mock_calls] == original_reads
    clock.assert_called_once_with()
    assert [vars(bar) for bar in bars] == original_bars
    assert result["items"][-1]["close"] == history.decimal_string(bars[-1].close)
    assert result["view_context"] == case.view.context()
    if dates:
        assert len(dates) == covered["later_completed_count"]
        assert dates[-1] == covered["latest_completed_date"]


@pytest.mark.parametrize(
    "last_day,now,dates",
    [
        (date(2026, 9, 30), datetime(2026, 10, 7, 10, tzinfo=UTC), []),
        (date(2026, 9, 30), datetime(2026, 10, 8, 9, 29, 59, 999999, UTC), []),
        (date(2026, 9, 30), datetime(2026, 10, 8, 9, 30, tzinfo=UTC), ["2026-10-08"]),
        (date(2026, 12, 31), datetime(2026, 12, 31, 15, 59, 59, 999999, UTC), []),
        (date(2026, 12, 31), datetime(2026, 12, 31, 16, tzinfo=UTC), None),
    ],
)
def test_holidays_and_calendar_midnight_do_not_manufacture_missing_days(last_day, now, dates):
    case = real_case()
    covered = coverage.build_coverage(
        case.calendar,
        [last_day],
        now,
        anchor={"kind": "etf", "view_context": case.view.context()},
        sealed_hash=case.stored.id,
        delay=coverage.REAL_DELAY,
    )
    assert coverage.session_projection(case.calendar, covered) == (
        None if dates is None else expected_projection(dates)
    )


@pytest.mark.parametrize("count", [10000, 10001])
def test_full_original_calendar_bound_is_not_the_5000_price_limit_or_a_truncated_prefix(count):
    start = date(2000, 1, 1)
    days = [start + timedelta(days=offset) for offset in range(count)]
    calendar = SimpleNamespace(
        calendar_id="TEST:explicit-session-limit",
        evidence_hash="a" * 64,
        timezone="UTC",
        covered_start=days[0],
        covered_end=days[-1],
        as_of=datetime.combine(start, time(), UTC),
        sessions=tuple(
            SimpleNamespace(trading_date=day, close_at=datetime.combine(day, time(7), UTC))
            for day in days
        ),
    )
    original = deepcopy(vars(calendar))
    covered = coverage.build_coverage(
        calendar,
        [start],
        datetime.combine(days[-1], time(8), UTC),
        anchor={"kind": "etf", "view_context": {"id": "explicit TEST limit"}},
        sealed_hash="b" * 64,
        delay=coverage.FIXTURE_DELAY,
    )
    if count == 10001:
        with pytest.raises(coverage.CoverageRejected, match="MARKET_COVERAGE_UNAVAILABLE"):
            coverage.session_projection(calendar, covered)
    else:
        result = coverage.session_projection(calendar, covered)
        assert result == expected_projection([day.isoformat() for day in days[1:]])
        assert len(result["missing_completed_dates"]) == 9999
        assert result["missing_completed_dates"][-1] == covered["latest_completed_date"]
    assert vars(calendar) == original


@pytest.mark.parametrize(
    "now,dates",
    [
        (datetime(2026, 10, 22, 9, 29, 59, 999999, UTC), []),
        (datetime(2026, 10, 22, 9, 30, tzinfo=UTC), ["2026-10-22"]),
        (datetime(2026, 10, 26, 10, tzinfo=UTC), ["2026-10-22", "2026-10-23", "2026-10-26"]),
        (datetime(2027, 1, 1, tzinfo=UTC), None),
    ],
)
def test_stock_same_receipt_calendar_and_facts_get_no_new_queries_or_clock(now, dates):
    case = example()
    original = deepcopy((vars(case.receipt), vars(case.daily)))
    result = stock_dailies.load_daily(case.session, stock_dailies.INSTRUMENT_ID, now=now)
    assert result["session_projection"] == (None if dates is None else expected_projection(dates))
    assert [query[0] for query in case.queries] == ["scalar", "get", "scalar", "get", "get"]
    assert original == (vars(case.receipt), vars(case.daily))
    assert result["coverage"]["checked_at"] == now.isoformat().replace("+00:00", "Z")
    assert result["snapshot"]["fact"] == case.daily.payload


def test_uncollected_stock_projection_is_explicitly_null():
    case = example(stock=False)
    result = stock_dailies.load_daily(case.session, stock_dailies.INSTRUMENT_ID, now=case.now)
    assert result["session_projection"] is None
    assert result["coverage"] is None and result["snapshot"] is None


@pytest.mark.parametrize("identifier", ["XSHG:510300", "XSHG:600519"])
def test_uncollected_bars_transport_keeps_mandatory_null_projection(public_client, identifier):
    response = public_client.get(f"/api/v1/instruments/{identifier}/bars?interval=all")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["session_projection"] is None
    assert response.json()["items"] == []


@pytest.mark.parametrize("change", ["missing_member", "calendar_sessions"])
def test_session_layer_does_not_downgrade_invalid_original_etf_seals(monkeypatch, change):
    case = real_case()
    monkeypatch.setattr(coverage, "utc_now", lambda: case.now)
    if change == "missing_member":
        case.session.execute.return_value = []
    else:
        case.stored.sessions.pop()
    with pytest.raises(coverage.CoverageRejected, match="MARKET_COVERAGE_UNAVAILABLE"):
        history.bars_data(case.session, case.view, "all", identity=case.identity)


def test_etf_projection_rejection_is_closed_no_store_asgi_without_quote_fallback(
    public_client, monkeypatch
):
    case = real_case()
    monkeypatch.setattr(routes, "history_engine", lambda _request: object())
    monkeypatch.setattr(routes, "history_session", lambda _engine: nullcontext(case.session))
    monkeypatch.setattr(routes, "load_view", lambda *_args: case.view)
    monkeypatch.setattr(coverage, "utc_now", lambda: case.now)
    error = coverage.CoverageRejected()
    error.args = ("PRIVATE_PROJECTION_DIAGNOSTIC",)
    project = MagicMock(side_effect=error)
    monkeypatch.setattr(coverage, "session_projection", project)

    response = public_client.get(
        f"/api/v1/instruments/{case.identity.id}/bars",
        params={"interval": "all", "view_context": case.view.id},
    )

    project.assert_called_once()
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {"detail": {"code": "MARKET_COVERAGE_UNAVAILABLE"}}
    assert "PRIVATE_PROJECTION_DIAGNOSTIC" not in response.text
    case.session.flush.assert_not_called()
    case.session.commit.assert_not_called()


def test_stock_projection_rejection_is_closed_no_store_asgi_without_fact_fallback(
    public_client, monkeypatch
):
    case = example()
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.execution_options.return_value = connection
    engine = SimpleNamespace(connect=lambda: connection)
    original_engine = public_client.app.state.engine
    monkeypatch.setattr(public_client.app.state, "engine", engine)
    monkeypatch.setattr(
        stock_daily_routes, "database_health", lambda _engine: DependencyHealth(status="ready")
    )
    monkeypatch.setattr(
        stock_daily_routes, "Session", lambda *_args, **_kwargs: nullcontext(case.session)
    )
    monkeypatch.setattr(coverage, "utc_now", lambda: case.now)
    error = coverage.CoverageRejected()
    error.args = ("PRIVATE_PROJECTION_DIAGNOSTIC",)
    project = MagicMock(side_effect=error)
    monkeypatch.setattr(coverage, "session_projection", project)

    try:
        response = public_client.get(
            "/api/v1/instruments/XSHG:600519/stock-daily",
            params={"snapshot_id": case.daily.id, "receipt_id": case.receipt.id},
        )
    finally:
        public_client.app.state.engine = original_engine

    project.assert_called_once()
    assert response.status_code == 503
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "detail": {
            "code": "STOCK_DAILY_STORAGE_UNAVAILABLE",
            "message": "个股日线暂不可读取。",
        }
    }
    assert "PRIVATE_PROJECTION_DIAGNOSTIC" not in response.text
    assert [str(call.args[0]) for call in connection.execute.call_args_list] == [
        "SET TRANSACTION READ ONLY",
        "SELECT 1",
    ]
