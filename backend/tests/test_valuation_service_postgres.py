"""Real database/service/API acceptance for immutable valuation snapshots."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import delete, event, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import counts, database, key, workspace
from valuation_fixtures import change_input, seed

from laicai.execution import accounts, valuation_service, valuation_sources
from laicai.execution.models import SimulationAccount
from laicai.execution.valuation_models import SimulationValuationJob, SimulationValuationReport
from laicai.main import create_app
from laicai.platform.config import Settings

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def refresh(session, item):
    return valuation_service.refresh(session, item.account_id, test_scope=True)


def reports(session, item):
    return valuation_service.history(session, item.account_id, scope="fixture")


@pytest.mark.parametrize(
    "mode,status",
    [
        ("cash", "complete"),
        ("complete", "complete"),
        ("missing", "incomplete"),
        ("pending", "incomplete"),
    ],
)
def test_persistent_reports_match_ledger_without_writing_financial_history(
    workspace, monkeypatch, mode, status
):
    item = seed(workspace, monkeypatch, mode=mode)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    fact_counts = counts(workspace, item.account_id)
    result = refresh(workspace, item)
    assert result["status"] == status, result
    history = reports(workspace, item)
    report = history["items"][0]
    assert report["report_id"] == result["report_id"]
    assert report["account_revision"] == before["revision"]
    assert report["components"]["cash"] == before["cash"]
    assert (report["components"]["equity"] is not None) == (status == "complete")
    if mode == "complete":
        assert Decimal(report["components"]["held_market_value"]) > 0
        assert report["sources"][0]["bar_id"] == item.price.bar_id
    assert all(name not in report for name in ("nav", "return", "benchmark"))
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == before
    assert counts(workspace, item.account_id) == fact_counts
    assert history["job"]["status"] == ("ready" if status == "complete" else "incomplete")


def test_same_inputs_and_revision_deduplicate_even_when_clock_advances(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    first = refresh(workspace, item)
    original = reports(workspace, item)["items"][0]
    item.clock.now += timedelta(minutes=1)
    second = refresh(workspace, item)
    assert first["created"] is True and second["created"] is False
    assert first["report_id"] == second["report_id"]
    assert reports(workspace, item)["items"] == [original]


def test_missing_price_later_arrives_appends_and_keeps_original(workspace, monkeypatch):
    item = seed(workspace, monkeypatch, mode="missing")
    refresh(workspace, item)
    old = reports(workspace, item)["items"][0]
    item.clock.now += timedelta(seconds=1)
    change_input(item, monkeypatch, prices=(item.price,))
    new = refresh(workspace, item)
    history = reports(workspace, item)["items"]
    assert len(history) == 2 and history[1] == old
    assert old["components"]["equity"] is None
    assert history[0]["status"] == "complete" and history[0]["report_id"] == new["report_id"]


@pytest.mark.parametrize(
    "state,archived", [("paused", False), ("stopped", False), ("stopped", True)]
)
def test_paused_stopped_archived_accounts_keep_valuation(workspace, monkeypatch, state, archived):
    item = seed(workspace, monkeypatch)
    revision = accounts.read_account(workspace, item.account_id, test_scope=True)["revision"]
    accounts.set_state(
        workspace,
        item.account_id,
        state=state,
        expected_revision=revision,
        key=key(),
        test_scope=True,
    )
    if archived:
        accounts.set_archived(
            workspace,
            item.account_id,
            archived=True,
            expected_revision=revision + 1,
            key=key(),
            test_scope=True,
        )
    assert refresh(workspace, item)["status"] == "complete"


@pytest.mark.parametrize("missing", ["provider", "calendar", "market", "actions"])
def test_independent_approval_is_required(workspace, monkeypatch, missing):
    item = seed(workspace, monkeypatch)
    if missing == "provider":
        monkeypatch.setattr(valuation_sources, "PROVIDERS", {})
    else:
        monkeypatch.setattr(
            valuation_sources,
            "TRUSTED_REGISTRY",
            tuple(a for a in valuation_sources.TRUSTED_REGISTRY if a.category != missing),
        )
    result = refresh(workspace, item)
    assert result["status"] == ("blocked" if missing in ("provider", "calendar") else "incomplete")
    history = reports(workspace, item)
    if result["status"] == "blocked":
        assert history["items"] == [] and history["job"]["status"] == "blocked"
    else:
        assert history["items"][0]["components"]["equity"] is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("amount", Decimal("123.45")),
        ("currency", "USD"),
        ("as_of", "old"),
        ("available_at", "future"),
    ],
)
def test_provider_cannot_relabel_immutable_price(workspace, monkeypatch, field, value):
    item = seed(workspace, monkeypatch)
    if value == "old":
        value = item.valuation_input.as_of - timedelta(days=1)
    if value == "future":
        value = item.clock.now + timedelta(days=1)
    bad = replace(item.price, price=replace(item.price.price, **{field: value}))
    change_input(item, monkeypatch, prices=(bad,))
    result = refresh(workspace, item)
    assert (
        result["status"] == "blocked"
        and result["reason_code"] == "VALUATION_SNAPSHOT_PRICE_MISMATCH"
    )


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_reports_cannot_be_rewritten_or_deleted(workspace, monkeypatch, operation):
    item = seed(workspace, monkeypatch)
    result = refresh(workspace, item)
    statement = (
        update(SimulationValuationReport).values(status="incomplete")
        if operation == "update"
        else delete(SimulationValuationReport)
    )
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(statement.where(SimulationValuationReport.id == result["report_id"]))
    assert reports(workspace, item)["items"][0]["status"] == "complete"


def test_failed_report_write_rolls_back_job_and_leaves_cash_untouched(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    before = counts(workspace, item.account_id)

    def fail(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO account_valuations"):
            raise RuntimeError("injected report insertion failure")

    connection = workspace.connection()
    event.listen(connection, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError), workspace.begin_nested():
            refresh(workspace, item)
    finally:
        event.remove(connection, "before_cursor_execute", fail)
    assert reports(workspace, item)["items"] == []
    assert (
        workspace.scalar(
            select(SimulationValuationJob.account_id).where(
                SimulationValuationJob.account_id == item.account_id
            )
        )
        is None
    )
    assert counts(workspace, item.account_id) == before


def test_pagination_watermark_does_not_mix_new_reports_at_identical_timestamp(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch, mode="missing")
    refresh(workspace, item)
    change_input(item, monkeypatch, actions=None)
    refresh(workspace, item)
    first = valuation_service.history(workspace, item.account_id, scope="fixture", limit=1)
    change_input(item, monkeypatch, prices=(item.price,))
    refresh(workspace, item)
    second = valuation_service.history(
        workspace, item.account_id, scope="fixture", limit=1, cursor=first["next_cursor"]
    )
    assert first["latest_report_id"] == second["latest_report_id"]
    assert second["has_more"] is False
    assert reports(workspace, item)["latest_report_id"] != first["latest_report_id"]


@pytest.mark.parametrize("cursor", ["!", "null", "e30", "bnVsbA", "W10", "MQ"])
def test_bad_cursor_rejected(workspace, monkeypatch, cursor):
    item = seed(workspace, monkeypatch)
    with pytest.raises(accounts.AccountConflict, match="INVALID_VALUATION_CURSOR"):
        valuation_service.history(workspace, item.account_id, scope="fixture", cursor=cursor)


def test_concurrent_refresh_is_exactly_once_and_provider_is_read_only(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
    original = item.valuation_input
    seen = []

    def provider(loader, context, now):
        seen.append(loader.scalar(text("SHOW transaction_read_only")))
        assert loader.get(SimulationAccount, item.account_id) is not None
        loader.commit()
        seen.append(loader.scalar(text("SHOW transaction_read_only")))
        context.projection.clear()
        return original

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: provider})

    def run():
        with Session(database) as session, session.begin():
            return refresh(session, item)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: run(), range(2)))
    assert all(r["status"] == "complete" for r in results), results
    assert sum(r["created"] for r in results) == 1
    assert seen == ["on"] * 4
    with Session(database) as session:
        assert len(reports(session, item)["items"]) == 1


def test_get_api_reads_without_refresh_and_rejects_price_parameters(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
        refresh(session, item)

    def forbidden(*args, **kwargs):
        raise AssertionError("GET must never compute")

    monkeypatch.setattr(valuation_service, "refresh", forbidden)
    settings = Settings(
        database_url=SecretStr(database.url.render_as_string(hide_password=False)), static_dir=None
    )
    with TestClient(create_app(settings)) as client:
        path = f"/api/v1/simulations/accounts/{item.account_id}/valuation-reports"
        result = client.get(path, params={"scope": "fixture"})
        assert result.status_code == 200, result.text
        assert result.headers["cache-control"] == "no-store"
        assert result.json()["items"][0]["status"] == "complete"
        assert client.get(path, params={"scope": "real"}).status_code == 403
        assert client.get(path + "?scope=fixture&scope=fixture").status_code == 422
        assert client.get(path, params={"scope": "fixture", "price": 0}).status_code == 422
        assert client.post(path, json={"price": 1}).status_code == 405
