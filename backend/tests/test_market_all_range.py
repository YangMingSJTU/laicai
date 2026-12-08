"""The all range projects only the current snapshot; these tests perform no database IO."""

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, localcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from test_market_identity_wiring import ready_database, registered

from laicai.main import create_app
from laicai.market import catalog, history, routes
from laicai.market.catalog import CatalogIdentityUnavailable
from laicai.market.history import (
    HistoryRejected,
    MarketView,
    _project_bars,
    bar_dict,
    snapshot_bars,
    subtract_months,
)
from laicai.market.models import BarRevision, DataSnapshot, Instrument
from laicai.platform.config import Settings

END = date(2026, 10, 22)
SNAPSHOT_ID = "a" * 64


def snapshot_view() -> MarketView:
    snapshot = DataSnapshot(
        id=SNAPSHOT_ID,
        instrument_id=catalog.CANDIDATE_ID,
        calendar_id="c" * 64,
        data_mode="fixture",
        decision_date=END,
        cutoff=datetime(2026, 10, 22, 8, tzinfo=UTC),
        input_hash="d" * 64,
        quality={"status": "valid", "reason_code": None, "reason": "合成封存快照"},
    )
    return MarketView(f"v1:{SNAPSHOT_ID}:none:7", snapshot, None, 7)


def member_bars(count: int = 480) -> list[BarRevision]:
    result = []
    for index in range(count):
        day = END - timedelta(days=count - index - 1)
        completed = datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=7)
        price = Decimal(100 + index)
        result.append(
            BarRevision(
                id=f"{index + 1:064x}",
                instrument_id=catalog.CANDIDATE_ID,
                trading_date=day,
                data_mode="fixture",
                open=price,
                high=price + 1,
                low=price - 1,
                close=price,
                volume=Decimal("123456.78"),
                turnover=Decimal("987654321.12"),
                completed_at=completed,
                received_at=completed + timedelta(minutes=30),
                source_published_at=None,
                source_id="synthetic-all-range/v1",
                source_evidence={"fixture": True},
                raw_hash=f"{index + 1000:064x}",
                content_hash=f"{index + 2000:064x}",
                price_basis="unadjusted",
                currency="CNY",
                volume_unit="fund_unit",
                normalization_version="synthetic-all-range/v1",
                revises_id=None,
            )
        )
    return result


def read_session(bars: list[BarRevision]) -> MagicMock:
    session = MagicMock(spec=Session)
    session.scalars.return_value = bars
    return session


def projection_seal(bars):
    """The range-routing unit supplies a detached seal; full seals have own tests."""

    def seal(_session, _identity, view, *, now):
        calendar = SimpleNamespace(
            calendar_id="synthetic-range-unit",
            evidence_hash="c" * 64,
            timezone="Asia/Shanghai",
            covered_start=bars[0].trading_date,
            covered_end=END,
            as_of=bars[0].completed_at - timedelta(days=1),
            sessions=[
                SimpleNamespace(trading_date=bar.trading_date, close_at=bar.completed_at)
                for bar in bars
            ],
        )
        value = history.coverage.build_coverage(
            calendar,
            [bar.trading_date for bar in bars],
            datetime(2026, 10, 22, 10, tzinfo=UTC),
            anchor={"kind": "etf", "view_context": view.context()},
            sealed_hash=view.snapshot.calendar_id,
            delay=timedelta(minutes=30),
        )
        return value, bars, calendar

    return seal


@pytest.fixture
def client():
    settings = Settings(
        database_url=None,
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as value:
        yield value


def test_all_keeps_every_current_snapshot_member_and_original_wire_anchors():
    view = snapshot_view()
    bars = member_bars()
    original = [bar_dict(bar) for bar in bars]
    session = read_session(bars)

    result = _project_bars(view, bars, "all")

    assert len(result["items"]) == 480
    assert [
        {key: value for key, value in item.items() if key not in ("ma5", "ma20")}
        for item in result["items"]
    ] == original
    assert result["items"][0]["trading_date"] < subtract_months(END, 12).isoformat()
    assert result["view_context"] == view.context()
    assert result["as_of"] == END.isoformat()
    assert result["instrument_id"] == view.snapshot.instrument_id
    assert result["data_mode"] == "fixture"
    assert result["quality"] == view.snapshot.quality
    assert result["summary"] == {"price_basis": "unadjusted", "ma5_period": 5, "ma20_period": 20}
    assert result["next_cursor"] is None
    assert snapshot_bars(session, view.snapshot.id) == bars
    statement = session.scalars.call_args.args[0]
    assert statement.compile().params == {"snapshot_id_1": SNAPSHOT_ID}
    assert "JOIN snapshot_bars" in str(statement)
    assert "ORDER BY snapshot_bars.position" in str(statement)
    session.scalars.assert_called_once()
    session.flush.assert_not_called()
    session.execute.assert_not_called()
    session.commit.assert_not_called()
    assert [bar_dict(bar) for bar in bars] == original


@pytest.mark.parametrize("interval,months", [("1m", 1), ("3m", 3), ("6m", 6), ("1y", 12)])
def test_old_ranges_are_identical_subsets_with_full_snapshot_ma_warmup(interval, months):
    view, bars = snapshot_view(), member_bars()
    full = _project_bars(view, bars, "all")
    limited = _project_bars(view, bars, interval)
    expected = [
        item
        for item in full["items"]
        if item["trading_date"] >= subtract_months(END, months).isoformat()
    ]
    assert limited == {**full, "items": expected}
    assert 0 < len(limited["items"]) < len(full["items"])
    first_index = next(
        index for index, bar in enumerate(bars) if bar.id == limited["items"][0]["id"]
    )
    expected_ma20 = (
        sum((bar.close for bar in bars[first_index - 19 : first_index + 1]), Decimal(0)) / 20
    )
    assert limited["items"][0]["ma20"] == history.decimal_string(expected_ma20)


def test_all_ma_uses_the_full_member_order_and_its_existing_decimal_context():
    view, bars = snapshot_view(), member_bars(25)
    with localcontext() as context:
        context.prec = 3
        result = _project_bars(view, bars, "all")
    assert [item["ma5"] for item in result["items"][:5]] == [None] * 4 + ["102"]
    assert [item["ma20"] for item in result["items"][:20]] == [None] * 19 + ["109.5"]
    assert result["items"][-1]["ma5"] == "122"
    assert result["items"][-1]["ma20"] == "114.5"


@pytest.mark.parametrize("count", [0, 1])
def test_all_preserves_empty_and_single_member_projection_without_fabricated_ma(count):
    view, bars = snapshot_view(), member_bars(count)
    result = _project_bars(view, bars, "all")
    assert len(result["items"]) == count
    assert result["view_context"] == view.context()
    assert all(item["ma5"] is None and item["ma20"] is None for item in result["items"])


@pytest.mark.parametrize("interval", ["1d", "ALL", "all "])
def test_projection_does_not_turn_unknown_ranges_into_all(interval):
    with pytest.raises(KeyError):
        _project_bars(snapshot_view(), member_bars(1), interval)


@pytest.mark.parametrize("research_disabled", [False, True])
def test_route_admits_all_and_retains_exact_context_and_quote_only_projection(
    client, research_disabled
):
    identity = registered()
    view = replace(snapshot_view(), strategy=SimpleNamespace(id="b" * 64))
    view = replace(view, id=f"v1:{SNAPSHOT_ID}:{view.strategy.id}:7")
    context = view.id
    if research_disabled:
        identity.capabilities = {
            **identity.capabilities,
            "research": {
                "status": "disabled",
                "reason_code": "RESEARCH_DISABLED",
                "reason": "仅行情",
            },
        }
        context = f"v1:{SNAPSHOT_ID}:none:7"
    bars = member_bars()
    with (
        ready_database(client, identity) as session,
        patch.object(routes, "load_view", return_value=view) as load,
        patch.object(history.coverage, "etf_coverage", side_effect=projection_seal(bars)),
    ):
        session.scalars.return_value = bars
        response = client.get(
            f"/api/v1/instruments/{identity.id}/bars",
            params={"interval": "all", "view_context": context},
        )
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    payload = response.json()
    assert len(payload["items"]) == 480
    assert payload["items"][-1]["close"] == "579"
    assert payload["items"][0]["id"] == bars[0].id
    assert payload["items"][-1]["id"] == bars[-1].id
    assert payload["view_context"]["id"] == context
    if research_disabled:
        assert all(item["ma5"] is None and item["ma20"] is None for item in payload["items"])
        assert payload["view_context"]["strategy_result_id"] is None
    else:
        assert payload["items"][-1]["ma20"] == "569.5"
        assert payload["view_context"]["strategy_result_id"] == view.strategy.id
    load.assert_called_once_with(session, identity.id, context)
    session.flush.assert_not_called()
    session.commit.assert_not_called()
    assert view.strategy is not None


@pytest.mark.parametrize("interval", [None, "1m", "3m", "6m", "1y"])
def test_route_keeps_default_three_months_and_each_existing_range(client, interval):
    identity, view, bars = registered(), snapshot_view(), member_bars()
    with (
        ready_database(client, identity) as session,
        patch.object(routes, "load_view", return_value=view),
        patch.object(history.coverage, "etf_coverage", side_effect=projection_seal(bars)),
    ):
        session.scalars.return_value = bars
        response = client.get(
            f"/api/v1/instruments/{identity.id}/bars",
            params={} if interval is None else {"interval": interval},
        )
    assert response.status_code == 200
    expected = {
        **_project_bars(view, bars, interval or "3m"),
        "coverage": projection_seal(bars)(None, None, view, now=None)[0],
        "session_projection": {
            "contract": "market-session-projection/v1",
            "missing_completed_dates": [],
        },
    }
    assert response.json() == expected


@pytest.mark.parametrize("interval", ["1d", "ALL", "all ", " all", "", "2y"])
def test_route_unknown_ranges_still_reject_before_reading_history(client, interval):
    with (
        patch.object(routes, "history_engine") as engine,
        patch.object(routes, "load_view") as load,
    ):
        response = client.get(
            f"/api/v1/instruments/{catalog.CANDIDATE_ID}/bars", params={"interval": interval}
        )
    assert response.status_code == 422
    engine.assert_not_called()
    load.assert_not_called()


def test_all_still_rejects_a_bad_anchor_before_reading_members(client):
    identity = registered()
    with (
        ready_database(client, identity) as session,
        patch.object(
            routes, "load_view", side_effect=HistoryRejected("VIEW_CONTEXT_MISMATCH")
        ) as load,
    ):
        response = client.get(
            f"/api/v1/instruments/{identity.id}/bars",
            params={"interval": "all", "view_context": "broken"},
        )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "VIEW_CONTEXT_MISMATCH"
    load.assert_called_once_with(session, identity.id, "broken")
    session.scalars.assert_not_called()


def test_all_does_not_bypass_registered_identity(client):
    with ready_database(client, None), patch.object(routes, "load_view") as load:
        response = client.get(
            f"/api/v1/instruments/{catalog.CANDIDATE_ID}/bars", params={"interval": "all"}
        )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "CATALOG_UNAVAILABLE"
    load.assert_not_called()


def test_all_does_not_open_stock_etf_history_or_replace_uncollected_prices(client):
    with patch.object(routes, "load_view") as load:
        stock = client.get(
            f"/api/v1/instruments/{catalog.STOCK_CANDIDATE_ID}/bars", params={"interval": "all"}
        )
        etf = client.get(
            f"/api/v1/instruments/{catalog.CANDIDATE_ID}/bars", params={"interval": "all"}
        )
    assert stock.status_code == etf.status_code == 200
    assert stock.json()["items"] == etf.json()["items"] == []
    assert stock.json()["session_projection"] is etf.json()["session_projection"] is None
    assert stock.json()["quality"]["reason_code"] == "STOCK_DAILY_BARS_NOT_APPROVED"
    assert etf.json()["data_mode"] == "unavailable"
    assert etf.json()["summary"] is None
    load.assert_not_called()


@pytest.mark.parametrize("context", ["", " ", "\t"])
def test_explicit_empty_or_blank_anchor_never_means_latest(context):
    view = snapshot_view()
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [7, SimpleNamespace(snapshot_id=SNAPSHOT_ID), None]
    session.get.return_value = view.snapshot
    with pytest.raises(HistoryRejected, match="VIEW_CONTEXT_MISMATCH"):
        history.load_view(session, view.snapshot.instrument_id, context)
    session.get.assert_not_called()


def test_omitted_anchor_still_selects_the_existing_latest_view():
    view = snapshot_view()
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [7, SimpleNamespace(snapshot_id=SNAPSHOT_ID), None]
    session.get.return_value = view.snapshot
    assert history.load_view(session, view.snapshot.instrument_id) == view


@pytest.mark.parametrize("interval", ["1m", "3m", "6m", "1y", "all"])
def test_every_range_rejects_an_explicit_empty_anchor_instead_of_returning_latest(client, interval):
    identity, view = registered(), snapshot_view()
    with ready_database(client, identity) as session:
        session.get.side_effect = lambda model, _identifier: (
            identity if model is Instrument else view.snapshot
        )
        session.scalar.side_effect = [7, SimpleNamespace(snapshot_id=SNAPSHOT_ID), None]
        session.scalars.return_value = member_bars()
        response = client.get(
            f"/api/v1/instruments/{identity.id}/bars",
            params={"interval": interval, "view_context": ""},
        )
    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "VIEW_CONTEXT_MISMATCH"
    session.scalars.assert_not_called()


@pytest.mark.parametrize(
    "error,status,detail",
    [
        (HistoryRejected("VIEW_CONTEXT_MISMATCH"), 409, {"code": "VIEW_CONTEXT_MISMATCH"}),
        (HistoryRejected("INVALID_CURSOR"), 400, {"code": "INVALID_CURSOR"}),
        (
            CatalogIdentityUnavailable(),
            503,
            {"code": "CATALOG_UNAVAILABLE", "message": "品种身份登记暂不可用。"},
        ),
        (
            SQLAlchemyError("SYNTHETIC_HISTORY_PRIVATE_DIAGNOSTIC"),
            503,
            {"code": "DATABASE_UNAVAILABLE", "message": "历史数据暂不可用。"},
        ),
    ],
)
def test_error_responses_keep_no_store_without_changing_status_or_safe_body(
    client, error, status, detail
):
    identity = registered()
    with (
        ready_database(client, identity) as session,
        patch.object(routes, "load_view", side_effect=error),
    ):
        response = client.get(
            f"/api/v1/instruments/{identity.id}/bars",
            params={"interval": "all", "view_context": "broken"},
        )
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert "SYNTHETIC_HISTORY_PRIVATE_DIAGNOSTIC" not in response.text
    session.scalars.assert_not_called()
    assert response.headers.get("Cache-Control") == "no-store"
