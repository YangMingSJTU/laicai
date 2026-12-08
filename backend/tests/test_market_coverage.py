"""Same-anchor saved coverage: no database, collector or external resources."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from market_summaries_test_support import example
from market_summaries_test_support import no_external_resources as no_external_resources
from sqlalchemy.orm import Session
from stock_daily_test_support import collection
from test_market_identity_wiring import ready_database, registered
from test_snapshot_pipeline import make_batch

from laicai.main import create_app
from laicai.market import catalog, coverage, history, routes, stock_dailies, summaries
from laicai.market.calendars import calendar_from_rows
from laicai.market.catalog import candidate_instrument
from laicai.market.collection import source_evidence
from laicai.market.models import CalendarSnapshot, DataSnapshot
from laicai.platform.config import Settings
from laicai.platform.health import DependencyHealth
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    ObservationBatch,
    digest,
    prepare_batch,
    utc_string,
)


def real_case():
    """Normal reviewed evidence with explicitly synthetic prices, never source IO."""
    raw = collection()
    checked = datetime(2026, 10, 22, 8, tzinfo=UTC)
    calendar = calendar_from_rows(
        raw["metadata"]["calendar"],
        now=datetime(2026, 10, 21, 9, 35, tzinfo=UTC),
        year=2026,
        evidence_hash=source_calendar_hash(),
        evidence_refs=("offline synthetic review fixture",),
    )
    original = make_batch(count=1).bars[0]
    batch = ObservationBatch(
        instrument_id="XSHG:510300",
        data_mode="real",
        decision_date=date(2026, 10, 21),
        cutoff=datetime(2026, 10, 21, 10, tzinfo=UTC),
        source=source_evidence(),
        calendar=calendar,
        bars=(
            original.model_copy(
                update={
                    "trading_date": date(2026, 10, 21),
                    "completed_at": datetime(2026, 10, 21, 9, 30, tzinfo=UTC),
                    "received_at": datetime(2026, 10, 21, 10, tzinfo=UTC),
                }
            ),
        ),
    )
    prepared = prepare_batch(batch)
    identity = candidate_instrument().model_copy(update={"verification_status": "verified"})
    bars = [
        SimpleNamespace(
            **bar.model_dump(),
            id=digest({"instrument": identity.id, "bar": hashed}),
            content_hash=hashed,
            instrument_id=identity.id,
            data_mode=batch.data_mode,
            source_id=batch.source.source_id,
            source_evidence=batch.source.model_dump(mode="json"),
            normalization_version=batch.source.normalization_version,
            volume_unit=batch.source.volume_unit,
            currency=batch.source.currency,
            price_basis=batch.source.price_basis,
            revises_id=None,
        )
        for bar, hashed in zip(batch.bars, prepared.bar_hashes, strict=True)
    ]
    stored = SimpleNamespace(
        **calendar.model_dump(
            exclude={"calendar_id", "evidence_hash", "sessions", "evidence_refs"}
        ),
        id=prepared.calendar_hash,
        data_mode="real",
        evidence=calendar.model_dump(mode="json", exclude={"sessions"}),
        sessions=[item.model_dump(mode="json") for item in calendar.sessions],
    )
    original_hash = digest(
        {
            "bars": [bar.id for bar in bars],
            "calendar": stored.id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    snapshot = SimpleNamespace(
        id=digest({"input_hash": original_hash, "cutoff": utc_string(batch.cutoff)}),
        instrument_id=identity.id,
        calendar_id=stored.id,
        data_mode="real",
        cutoff=batch.cutoff,
        decision_date=batch.decision_date,
        input_hash=original_hash,
        quality={"status": "valid", "sample_count": 1, "price_basis": "unadjusted"},
    )
    observation = SimpleNamespace(
        id=digest(
            {"input_hash": original_hash, "instrument": identity.id, "kind": "initialization"}
        ),
        instrument_id=identity.id,
        strategy_version_id=STRATEGY_ID,
        snapshot_id=snapshot.id,
        input_hash=original_hash,
        decision_date=batch.decision_date,
        kind="initialization",
        status="unavailable",
        reason_code="INSUFFICIENT_SAMPLES",
        observed_at=batch.cutoff + timedelta(seconds=1),
        sequence=1,
    )
    session = MagicMock(spec=Session)
    session.scalars.return_value = bars
    session.scalar.return_value = observation
    session.execute.return_value = list(enumerate(bars))
    session.get.side_effect = lambda model, _key: (
        stored if model is CalendarSnapshot else snapshot if model is DataSnapshot else identity
    )
    return SimpleNamespace(
        session=session,
        identity=identity,
        calendar=calendar,
        stored=stored,
        snapshot=snapshot,
        observation=observation,
        bars=bars,
        now=checked,
        view=history.MarketView(f"v1:{snapshot.id}:none:1", snapshot, None, 1),
    )


def source_calendar_hash():
    from laicai.market.baostock_review import CALENDAR_EVIDENCE_HASH

    return CALENDAR_EVIDENCE_HASH


def test_reviewed_real_overview_does_not_expire_at_the_fixture_1530_clock(monkeypatch):
    case = real_case()

    monkeypatch.setattr(coverage, "utc_now", lambda: case.now)
    result = history.overview_data(case.session, case.identity.model_dump(mode="json"), case.view)
    assert result["quality"]["status"] == "valid"
    assert result["quality"]["reason_code"] is None
    assert result["quote"]["trading_date"] == "2026-10-21"


@pytest.mark.parametrize(
    "micros,count,status",
    [(-1, 0, "complete"), (0, 1, "later_completed_sessions"), (1, 1, "later_completed_sessions")],
)
def test_real_completion_exact_boundary_and_shortest_expiry(micros, count, status):
    case = real_case()
    boundary = datetime(2026, 10, 22, 9, 30, tzinfo=UTC)
    now = boundary + timedelta(microseconds=micros)
    result, bars, calendar = coverage.etf_coverage(case.session, case.identity, case.view, now=now)
    assert result["status"] == status
    assert result["later_completed_count"] == count
    assert result["latest_completed_date"] == ("2026-10-21" if micros < 0 else "2026-10-22")
    assert datetime.fromisoformat(result["expires_at"]) == (
        boundary if micros < 0 else now + timedelta(seconds=60)
    )
    assert result["completion"]["last_bar_completed_at"] == "2026-10-21T09:30:00Z"
    assert result["completion"]["next_session_completed_at"] == (
        "2026-10-22T09:30:00Z" if micros < 0 else "2026-10-23T09:30:00Z"
    )
    assert bars == case.bars and calendar == case.calendar


def test_exact_ten_keys_calendar_range_and_public_quote_only_anchor():
    case = real_case()
    result, _bars, _calendar = coverage.etf_coverage(
        case.session, case.identity, case.view, now=case.now
    )
    assert set(result) == {
        "contract",
        "status",
        "checked_at",
        "expires_at",
        "anchor",
        "calendar",
        "completion",
        "range",
        "later_completed_count",
        "latest_completed_date",
    }
    assert result["contract"] == "market-coverage/v1"
    assert result["anchor"] == {"kind": "etf", "view_context": case.view.context()}
    assert result["anchor"]["view_context"]["strategy_result_id"] is None
    assert "publisher" not in str(result["anchor"])
    assert result["range"] == {
        "first_date": "2026-10-21",
        "last_date": "2026-10-21",
        "observed_count": 1,
        "expected_count": 1,
    }
    assert result["calendar"] == {
        "calendar_id": case.calendar.calendar_id,
        "evidence_hash": case.calendar.evidence_hash,
        "sealed_hash": case.stored.id,
        "timezone": "Asia/Shanghai",
        "covered_start": "2026-01-01",
        "covered_end": "2026-12-31",
        "as_of": "2026-10-21T09:35:00Z",
    }
    statement = case.session.scalar.call_args.args[0]
    assert statement.compile().params == {
        "instrument_id_1": case.identity.id,
        "snapshot_id_1": case.snapshot.id,
        "strategy_version_id_1": STRATEGY_ID,
        "sequence_1": 1,
        "param_1": 1,
    }
    assert "ORDER BY observations.sequence DESC" in str(statement)
    assert "FOR UPDATE" not in str(statement)
    case.session.flush.assert_not_called()
    case.session.commit.assert_not_called()


@pytest.mark.parametrize("day", [date(2026, 10, 24), date(2026, 10, 25)])
def test_weekend_is_not_a_missing_session(day):
    case = real_case()
    result = coverage.completion_state(
        case.calendar,
        date(2026, 10, 23),
        datetime.combine(day, datetime.min.time(), tzinfo=UTC) + timedelta(hours=10),
        delay=coverage.REAL_DELAY,
    )
    assert result["status"] == "complete" and result["later_completed_count"] == 0
    assert result["latest_completed_date"] == "2026-10-23"
    assert result["completion"]["next_session_completed_at"] == "2026-10-26T09:30:00Z"


def test_closed_holiday_does_not_become_missing_and_calendar_midnight_expires():
    case = real_case()
    holiday = coverage.completion_state(
        case.calendar,
        date(2026, 9, 30),
        datetime(2026, 10, 7, 10, tzinfo=UTC),
        delay=coverage.REAL_DELAY,
    )
    assert holiday["status"] == "complete" and holiday["later_completed_count"] == 0
    end = datetime(2026, 12, 31, 16, tzinfo=UTC)
    before = coverage.completion_state(
        case.calendar,
        date(2026, 12, 31),
        end - timedelta(microseconds=1),
        delay=coverage.REAL_DELAY,
    )
    assert datetime.fromisoformat(before["expires_at"]) == end
    unknown = coverage.completion_state(
        case.calendar, date(2026, 12, 31), end, delay=coverage.REAL_DELAY
    )
    assert unknown["status"] == "calendar_unknown"
    assert unknown["later_completed_count"] is unknown["latest_completed_date"] is None
    assert unknown["completion"]["next_session_completed_at"] is None
    assert datetime.fromisoformat(unknown["expires_at"]) == end + timedelta(seconds=60)


def test_calendar_unknown_overview_is_not_a_later_session_claim(monkeypatch):
    case = real_case()
    monkeypatch.setattr(coverage, "utc_now", lambda: datetime(2027, 1, 1, tzinfo=UTC))
    value = history.overview_data(case.session, case.identity.model_dump(mode="json"), case.view)
    assert value["quality"]["reason_code"] == "CALENDAR_COVERAGE_EXPIRED"
    assert "未知" in value["quality"]["reason"]
    assert "未覆盖较晚" not in value["quality"]["reason"]


@pytest.mark.parametrize(
    "change",
    [
        "no_publisher",
        "future_publisher",
        "wrong_publisher",
        "future_watermark",
        "bool_watermark",
        "missing_member",
        "position",
        "dangling_member",
        "bar_hash",
        "input_hash",
        "calendar_hash",
        "calendar_sessions",
        "wrong_completion",
        "wrong_normalization",
        "source_evidence",
    ],
)
def test_bad_original_seal_fails_closed_without_older_fallback(change):
    case = real_case()
    if change == "no_publisher":
        case.session.scalar.return_value = None
    elif change == "future_publisher":
        case.observation.observed_at = case.now + timedelta(microseconds=1)
    elif change == "wrong_publisher":
        case.observation.snapshot_id = "f" * 64
    elif change == "future_watermark":
        case.observation.sequence = 2
    elif change == "bool_watermark":
        case.view = replace(case.view, watermark=True)
    elif change == "missing_member":
        case.session.execute.return_value = []
    elif change == "position":
        case.session.execute.return_value = [(1, case.bars[0])]
    elif change == "dangling_member":
        case.session.execute.return_value = [(0, None)]
    elif change == "bar_hash":
        case.bars[0].content_hash = "f" * 64
    elif change == "input_hash":
        case.snapshot.input_hash = "f" * 64
    elif change == "calendar_hash":
        case.stored.id = "f" * 64
    elif change == "calendar_sessions":
        case.stored.sessions.pop()
    elif change == "wrong_completion":
        case.bars[0].completed_at -= timedelta(minutes=1)
    elif change == "wrong_normalization":
        case.bars[0].normalization_version = "unreviewed"
    else:
        case.bars[0].source_evidence["completion_verified"] = False
    with pytest.raises(coverage.CoverageRejected, match="MARKET_COVERAGE_UNAVAILABLE"):
        coverage.etf_coverage(case.session, case.identity, case.view, now=case.now)
    assert case.session.scalar.call_count == (0 if change == "bool_watermark" else 1)


def test_backfill_snapshot_does_not_borrow_an_older_formal_strategy():
    case = real_case()
    case.observation.kind = "backfill"
    case.observation.id = digest(
        {"input_hash": case.snapshot.input_hash, "instrument": case.identity.id, "kind": "backfill"}
    )
    older = SimpleNamespace(id="e" * 64)
    view = replace(case.view, strategy=older, id=f"v1:{case.snapshot.id}:{older.id}:1")
    value, _bars, _calendar = coverage.etf_coverage(case.session, case.identity, view, now=case.now)
    assert value["anchor"]["view_context"]["strategy_result_id"] == older.id
    assert value["anchor"]["view_context"]["snapshot_id"] == case.snapshot.id


def test_all_and_short_range_keep_same_full_snapshot_coverage(monkeypatch):
    case = example(count=30, stock=False)
    for _position, bar in case.members:
        bar.revises_id = None
    view = history.MarketView(f"v1:{case.snapshot.id}:none:1", case.snapshot, None, 1)
    monkeypatch.setattr(coverage, "utc_now", lambda: case.now)
    full = history.bars_data(case.session, view, "all", identity=case.identities[0])
    short = history.bars_data(case.session, view, "1m", identity=case.identities[0])
    assert full["coverage"] == short["coverage"]
    assert full["session_projection"] == short["session_projection"]
    assert full["coverage"]["range"]["observed_count"] == 30
    assert full["coverage"]["completion"]["last_bar_completed_at"] == "2026-08-30T07:30:00Z"
    assert full["items"][-1]["completed_at"] == "2026-08-30T07:00:00+00:00"
    assert full["items"][-1]["ma20"] == "120.5"


def test_stock_receipt_and_complete_calendar_are_reused_not_reanchored(monkeypatch):
    case = example()
    monkeypatch.setattr(coverage, "utc_now", lambda: case.now)
    before = deepcopy((vars(case.receipt), vars(case.daily)))
    value = stock_dailies.load_daily(case.session, stock_dailies.INSTRUMENT_ID)
    covered = value["coverage"]
    assert covered["anchor"] == {
        "kind": "stock",
        "instrument_id": stock_dailies.INSTRUMENT_ID,
        "snapshot_id": case.daily.id,
        "receipt_id": case.receipt.id,
        "receipt_ordinal": case.receipt.ordinal,
    }
    assert covered["calendar"]["sealed_hash"] == case.daily.payload["calendar"]["raw_hash"]
    assert covered["calendar"]["as_of"] == value["receipt"]["completed_at"]
    assert covered["range"]["observed_count"] == len(case.daily.payload["rows"])
    assert covered["range"]["expected_count"] == covered["range"]["observed_count"]
    assert covered["completion"]["last_bar_completed_at"] == "2026-10-21T09:30:00Z"
    assert before == (vars(case.receipt), vars(case.daily))
    # An exact previous dual anchor is kept even when the caller does not ask for latest.
    anchored = stock_dailies.load_daily(
        case.session,
        stock_dailies.INSTRUMENT_ID,
        snapshot_id=case.daily.id,
        receipt_id=case.receipt.id,
        now=case.now,
    )
    assert anchored == value


def test_never_collected_stock_has_no_invented_coverage_counts():
    case = example(stock=False)
    value = stock_dailies.load_daily(case.session, stock_dailies.INSTRUMENT_ID, now=case.now)
    assert value["availability"] == "not_collected" and value["coverage"] is None
    assert value["session_projection"] is None


def test_orphan_snapshot_without_a_publisher_is_not_never_collected():
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [None, "a" * 64]
    with pytest.raises(coverage.CoverageRejected):
        history.load_view(session, "TEST:COVERAGE")


def test_empty_history_without_a_snapshot_is_still_never_collected():
    session = MagicMock(spec=Session)
    session.scalar.side_effect = [None, None]
    assert history.load_view(session, "TEST:COVERAGE") is None


def test_summary_keeps_its_existing_wire_but_uses_the_same_rule(monkeypatch):
    case = real_case()
    covered, _bars, _calendar = coverage.etf_coverage(
        case.session, case.identity, case.view, now=case.now
    )
    quality, expiry = summaries._quality(
        case.calendar, date(2026, 10, 21), case.now, delay=coverage.REAL_DELAY
    )
    assert quality == {"status": "latest_completed", "reason_code": "LATEST_COMPLETED_SESSION"}
    assert expiry == datetime.fromisoformat(covered["expires_at"])
    monkeypatch.setattr(coverage, "utc_now", lambda: case.now)
    assert summaries.utc_now() == case.now


def test_rr_read_only_context_is_established_before_loading_or_read_clock(monkeypatch):
    events = []
    connection = MagicMock()
    connection.__enter__.return_value = connection
    connection.execution_options.side_effect = lambda **kw: (
        events.append(("isolation", kw)) or connection
    )
    connection.execute.side_effect = lambda query: events.append(str(query))
    engine = SimpleNamespace(connect=lambda: connection)
    session = MagicMock()
    session.__enter__.return_value = session
    with patch.object(routes, "Session", return_value=session) as factory:
        with routes.history_session(engine) as owned:
            assert owned is session
            assert events == [
                ("isolation", {"isolation_level": "REPEATABLE READ"}),
                "SET TRANSACTION READ ONLY",
                "SELECT 1",
            ]
            factory.assert_called_once_with(connection, autoflush=False)


@pytest.fixture
def public_client():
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
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000") as client:
        yield client


@pytest.mark.parametrize("section", ["overview", "bars"])
@pytest.mark.parametrize(
    "status,code",
    [("unreachable", "DATABASE_UNAVAILABLE"), ("schema_pending", "MIGRATIONS_REQUIRED")],
)
def test_actual_asgi_health_failure_is_not_cacheable(public_client, section, status, code):
    public_client.app.state.engine = object()
    try:
        with patch.object(
            routes,
            "database_health",
            return_value=DependencyHealth(status=status, reason_code=code),
        ):
            response = public_client.get(f"/api/v1/instruments/{catalog.CANDIDATE_ID}/{section}")
    finally:
        public_client.app.state.engine = None
    assert response.status_code == 503
    assert response.json() == {"detail": {"code": code, "message": "历史数据暂不可用。"}}
    assert response.headers.get("Cache-Control") == "no-store"


@pytest.mark.parametrize("configured", [False, True])
def test_actual_asgi_absent_view_with_explicit_context_is_not_cacheable(public_client, configured):
    path = f"/api/v1/instruments/{catalog.CANDIDATE_ID}/bars"
    query = {"view_context": "not-an-existing-context", "interval": "all"}
    if configured:
        with (
            ready_database(public_client, registered()),
            patch.object(routes, "load_view", return_value=None),
        ):
            response = public_client.get(path, params=query)
    else:
        response = public_client.get(path, params=query)
    assert response.status_code == 409
    assert response.json() == {"detail": {"code": "VIEW_CONTEXT_MISMATCH"}}
    assert response.headers.get("Cache-Control") == "no-store"
