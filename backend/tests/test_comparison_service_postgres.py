"""Fixed paired-report semantics on real PG; no live instrument authorization."""

from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from corporate_fixtures import drain, install
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event
from sqlalchemy.orm import Session
from test_benchmark_valuation_postgres import prepared_pair
from test_execution_accounts_postgres import counts, database, workspace
from valuation_fixtures import approve, change_input

from laicai.execution import (
    accounts,
    kernel,
    replay,
    valuation_service,
    valuation_sources,
)
from laicai.execution import (
    comparison_service as service,
)
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.main import create_app
from laicai.platform.config import Settings

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def prepare(session, monkeypatch, *, mode="complete", sides=("strategy", "benchmark")):
    item = prepared_pair(session, monkeypatch, mode=mode)
    monkeypatch.setattr(service, "utc_now", lambda: item.clock.now)
    for side in sides:
        result = valuation_service.refresh(
            session, getattr(item, side + "_account_id"), test_scope=True
        )
        assert result["status"] in ("complete", "incomplete"), result
    return item


def refresh(session, item):
    return service.refresh(session, item.strategy_account_id, test_scope=True)


def detail(session, item, identifier):
    return service.detail(session, item.strategy_account_id, identifier, scope="fixture")


@pytest.mark.parametrize("mode", ["complete", "missing", "pending"])
def test_fixed_pair_report_preserves_ledgers_and_financial_semantics(workspace, monkeypatch, mode):
    item = prepare(workspace, monkeypatch, mode=mode)
    ids = (item.strategy_account_id, item.benchmark_account_id)
    before = {identifier: counts(workspace, identifier) for identifier in ids}
    result = refresh(workspace, item)
    assert result["status"] == ("complete" if mode == "complete" else "incomplete"), result
    report = detail(workspace, item, result["report_id"])
    assert report["points"][0]["kind"] == "inception"
    assert report["points"][0]["strategy"]["nav"] == "1"
    assert len(report["points"]) == 2
    end = report["points"][-1]
    if mode == "complete":
        assert end["benchmark"]["equity"] == "114160"
        assert end["benchmark"]["nav"] == "1.1416"
        assert end["benchmark"]["fees"] == "20"
        assert end["benchmark"]["dividend_net_paid"] == "180"
        assert end["benchmark"]["dividend_tax_paid"] == "20"
        assert report["summary"]["strategy"]["period_return"] == "0"
        assert report["summary"]["excess_return"] == "-0.1416"
    else:
        assert end["benchmark"]["nav"] is None
        assert report["summary"]["excess_return"] is None
    pair, rows, facts = service.lock_pair(workspace, item.strategy_account_id, scope="fixture")
    saved = workspace.get(SimulationComparisonReport, result["report_id"])
    assert service.verify_report(workspace, pair, rows, facts, saved, reproduce=True) == report
    assert {identifier: counts(workspace, identifier) for identifier in ids} == before


def test_idempotent_refresh_advancing_wall_clock_and_offline_history(workspace, monkeypatch):
    item = prepare(workspace, monkeypatch)
    first = refresh(workspace, item)
    original = deepcopy(detail(workspace, item, first["report_id"]))
    item.clock.now += timedelta(seconds=2)
    second = refresh(workspace, item)
    assert second == {**first, "created": False}
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {})
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", ())
    assert detail(workspace, item, first["report_id"]) == original
    blocked = refresh(workspace, item)
    assert blocked["status"] == "blocked"
    history = service.history(workspace, item.strategy_account_id, scope="fixture")
    assert history["latest_report_id"] == first["report_id"]
    assert history["job"]["status"] == "blocked"
    assert history["current_report_id"] is None and history["current_status"] == "blocked"


@pytest.mark.parametrize("sides", [(), ("strategy",), ("benchmark",)])
def test_missing_side_stays_missing_not_zero(workspace, monkeypatch, sides):
    item = prepare(workspace, monkeypatch, sides=sides)
    result = refresh(workspace, item)
    report = detail(workspace, item, result["report_id"])
    assert report["status"] == "incomplete"
    assert report["summary"]["excess_return"] is None
    for side in {"strategy", "benchmark"} - set(sides):
        assert report["points"][-1][side]["status"] == "missing"
        assert report["points"][-1][side]["equity"] is None


def test_latest_incomplete_is_not_replaced_by_older_complete(workspace, monkeypatch):
    item = prepare(workspace, monkeypatch)
    first = refresh(workspace, item)
    original = deepcopy(detail(workspace, item, first["report_id"]))
    item.clock.now += timedelta(seconds=3)
    change_input(item, monkeypatch, prices=())
    latest = valuation_service.refresh(workspace, item.benchmark_account_id, test_scope=True)
    assert latest["status"] == "incomplete"
    second = refresh(workspace, item)
    report = detail(workspace, item, second["report_id"])
    assert second["report_id"] != first["report_id"]
    assert report["points"][-1]["benchmark"]["valuation_report_id"] == latest["report_id"]
    assert report["points"][-1]["benchmark"]["nav"] is None
    assert detail(workspace, item, first["report_id"]) == original
    page = service.history(workspace, item.strategy_account_id, scope="fixture", limit=1)
    assert page["has_more"] and page["items"][0] == report
    rest = service.history(
        workspace, item.strategy_account_id, scope="fixture", cursor=page["next_cursor"]
    )
    assert rest["items"] == [original]


def test_missing_calendar_close_is_explicit_and_not_last_good_summary(workspace, monkeypatch):
    item = prepare(workspace, monkeypatch)
    first = refresh(workspace, item)
    next_day = kernel.Session(item.opens_at + timedelta(days=1), item.closes_at + timedelta(days=1))
    item.calendar = replace(
        item.calendar,
        sessions=(*item.calendar.sessions, next_day),
        covers_through=next_day.closes_at + timedelta(days=1),
    )
    item.clock.now = next_day.closes_at + timedelta(minutes=1)
    item.valuation_input = replace(
        item.valuation_input,
        as_of=next_day.closes_at,
        prices=(),
        calendar=replace(item.valuation_input.calendar, calendar=item.calendar),
    )
    approve(item, monkeypatch)
    result = refresh(workspace, item)
    report = detail(workspace, item, result["report_id"])
    assert len(report["points"]) == 3
    assert report["end_at"] == replay.encode(next_day.closes_at)
    assert report["points"][-1]["strategy"]["status"] == "missing"
    assert report["summary"]["strategy"]["period_return"] is None
    assert detail(workspace, item, first["report_id"])["status"] == "complete"


def test_late_economic_facts_invalidate_new_comparison_not_saved_history(workspace, monkeypatch):
    item = prepare(workspace, monkeypatch)
    first = refresh(workspace, item)
    original = deepcopy(detail(workspace, item, first["report_id"]))
    item.clock.now += timedelta(seconds=10)
    item.actions += (
        kernel.Dividend(
            "late-comparison-dividend",
            item.instrument_id,
            "CNY",
            item.opens_at + timedelta(hours=4, minutes=10),
            item.opens_at + timedelta(hours=4, minutes=20),
            item.opens_at + timedelta(hours=4, minutes=30),
            item.opens_at - timedelta(hours=1),
            Decimal("0.2"),
            Decimal("0.1"),
            Decimal("0.01"),
        ),
    )
    install(item, monkeypatch)
    drain(workspace, item)
    second = refresh(workspace, item)
    assert second["report_id"] != first["report_id"]
    report = detail(workspace, item, second["report_id"])
    assert report["status"] == "incomplete"
    assert report["points"][-1]["benchmark"]["nav"] is None
    assert detail(workspace, item, first["report_id"]) == original


@pytest.mark.parametrize(
    "field",
    ["input_hash", "manifest_hash", "payload_hash", "known_at", "strategy_watermark", "pair_id"],
)
def test_mutated_report_rejected_without_write(workspace, monkeypatch, field):
    item = prepare(workspace, monkeypatch)
    result = refresh(workspace, item)
    report = workspace.get(SimulationComparisonReport, result["report_id"])
    original = getattr(report, field)
    setattr(
        report,
        field,
        original + timedelta(days=1)
        if field == "known_at"
        else 0
        if field == "strategy_watermark"
        else "f" * 64,
    )
    try:
        with pytest.raises(accounts.AccountConflict):
            detail(workspace, item, result["report_id"])
    finally:
        workspace.expire(report)


def test_http_fixed_report_range_and_get_never_refreshes(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = prepare(session, monkeypatch)
        result = refresh(session, item)
        original = detail(session, item, result["report_id"])

    def forbidden(*_args, **_kwargs):
        pytest.fail("GET must not invoke a provider")

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: forbidden})
    app = create_app(
        Settings(database_url=SecretStr(database.url.render_as_string(hide_password=False)))
    )
    writes = []

    def watch(_conn, _cursor, statement, _parameters, _context, _many):
        if statement.lstrip().split()[0].upper() not in {"SELECT", "SHOW", "SET"}:
            writes.append(statement.split()[0])

    with TestClient(app) as client:
        event.listen(app.state.engine, "before_cursor_execute", watch)
        base = f"/api/v1/simulations/accounts/{item.strategy_account_id}/comparison-reports"
        response = client.get(base + f"/{result['report_id']}?scope=fixture")
        assert response.status_code == 200, response.text
        assert response.json() == original
        assert "no-store" in response.headers["cache-control"]
        assert client.get(base + "?scope=fixture").status_code == 200
        assert client.get(base).status_code == 403
        assert client.get(base + "?scope=fixture&now=2030-01-01").status_code == 422
        assert client.post(base + "?scope=fixture").status_code == 405
        assert (
            client.get(base + f"/{result['report_id']}?scope=fixture&start_at=bad").status_code
            == 422
        )
        sliced = client.get(
            base + f"/{result['report_id']}",
            params={
                "scope": "fixture",
                "start_at": original["start_at"],
                "end_at": original["end_at"],
            },
        )
        assert sliced.status_code == 200, sliced.text
        assert sliced.json()["report_id"] == original["report_id"]
        assert not writes


def test_wrong_account_cannot_read_pair_report(workspace, monkeypatch):
    item = prepare(workspace, monkeypatch)
    result = refresh(workspace, item)
    with pytest.raises(accounts.AccountConflict):
        service.detail(workspace, item.benchmark_account_id, result["report_id"], scope="fixture")
    other = prepare(workspace, monkeypatch)
    with pytest.raises(accounts.AccountConflict, match="COMPARISON_REPORT_NOT_FOUND"):
        service.detail(workspace, other.strategy_account_id, result["report_id"], scope="fixture")


def test_new_blocked_valuation_without_report_invalidates_current_comparison(
    workspace, monkeypatch
):
    item = prepare(workspace, monkeypatch)
    first = refresh(workspace, item)
    original = deepcopy(detail(workspace, item, first["report_id"]))
    item.clock.now += timedelta(seconds=5)
    malformed = replace(item.valuation_input, actions="not-an-action-receipt")
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: lambda *_: malformed})
    blocked = valuation_service.refresh(workspace, item.benchmark_account_id, test_scope=True)
    assert blocked["status"] == "blocked" and blocked["report_id"] is None
    pending = service.history(workspace, item.strategy_account_id, scope="fixture")
    assert pending["current_report_id"] is None and pending["current_status"] == "pending"
    second = refresh(workspace, item)
    current = detail(workspace, item, second["report_id"])
    assert current["status"] == "incomplete"
    assert "COMPARISON_VALUATION_BLOCKED" in current["points"][-1]["benchmark"]["reasons"]
    assert current["points"][-1]["benchmark"]["nav"] is None
    assert detail(workspace, item, first["report_id"]) == original
    monkeypatch.setattr(
        valuation_sources, "PROVIDERS", {item.instrument_id: lambda *_: item.valuation_input}
    )
    item.clock.now += timedelta(seconds=5)
    valuation_service.refresh(workspace, item.benchmark_account_id, test_scope=True)
    restored = refresh(workspace, item)
    assert restored["status"] == "complete"
    history = service.history(workspace, item.strategy_account_id, scope="fixture")
    assert history["latest_report_id"] == second["report_id"]
    assert history["current_report_id"] == restored["report_id"] == first["report_id"]
    assert detail(workspace, item, second["report_id"]) == current
