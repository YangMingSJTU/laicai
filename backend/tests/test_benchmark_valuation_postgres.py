"""A passive ledger uses the original valuation service, never strategy signals."""

from datetime import timedelta
from decimal import Decimal

import pytest
from benchmark_fixtures import key, seed
from corporate_fixtures import install
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import counts, database, workspace
from valuation_fixtures import approve

from laicai.execution import (
    accounts,
    corporate_service,
    evidence,
    kernel,
    readiness,
    valuation,
    valuation_audit,
    valuation_service,
    valuation_sources,
)
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.main import create_app
from laicai.market.models import BarRevision, DataSnapshot, SnapshotBar
from laicai.platform.config import Settings
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.strategies import registry

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def prepared_pair(session, monkeypatch, *, mode="complete"):
    def forbidden(*_args, **_kwargs):
        pytest.fail("passive valuation must not invoke a strategy decision")

    monkeypatch.setattr(registry, "evaluate_snapshot", forbidden)
    item = seed(session, monkeypatch)
    item.account_id = item.benchmark_account_id
    accounts.set_state(
        session,
        item.strategy_account_id,
        state="paused",
        expected_revision=0,
        key=key(),
        test_scope=True,
    )
    item.clock.now = item.closes_at + timedelta(seconds=3)
    monkeypatch.setattr(evidence, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(corporate_service, "utc_now", lambda: item.clock.now)
    item.actions = ()
    install(item, monkeypatch)
    receipt = None
    if mode != "pending":
        receipt = evidence.register_evidence(
            session,
            kernel.OpenEvidence(
                key(),
                item.instrument_id,
                item.opens_at,
                item.clock.now,
                "tradable",
                Decimal("100"),
            ),
            test_scope=True,
        )
    accounts.confirm_order(
        session,
        item.account_id,
        order_id=item.result["benchmark_account"]["orders"][0]["id"],
        evidence_id=receipt.id if receipt else None,
        key=key(),
        test_scope=True,
    )
    if mode != "pending":
        item.actions = (
            kernel.Dividend(
                "baseline-valuation-dividend",
                item.instrument_id,
                "CNY",
                item.opens_at + timedelta(hours=1),
                item.opens_at + timedelta(hours=2),
                item.opens_at + timedelta(hours=3),
                item.opens_at - timedelta(hours=1),
                Decimal("1"),
                Decimal("0.1"),
                Decimal("0.01"),
            ),
            readiness.SplitEvent(
                "baseline-valuation-split",
                item.instrument_id,
                "CNY",
                item.opens_at + timedelta(hours=4),
                item.opens_at - timedelta(hours=1),
                Decimal("2"),
            ),
        )
        install(item, monkeypatch)
        for _ in range(8):
            result = corporate_service.refresh(session, item.account_id, test_scope=True)
            if not result["more_due"]:
                break
        else:
            pytest.fail("fixture corporate action drain did not finish")

    # Publish a genuine immutable TEST snapshot at the original execution day's
    # close. The raw post-split price is 85, not a rewritten entry price.
    original = item.batch
    delta = item.closes_at - original.bars[-1].completed_at
    days = item.closes_at.date() - original.decision_date
    calendar = original.calendar.model_copy(
        update={
            "covered_start": original.calendar.covered_start + days,
            "covered_end": original.calendar.covered_end + days,
            "as_of": original.calendar.as_of + delta,
            "sessions": tuple(
                value.model_copy(
                    update={
                        "trading_date": value.trading_date + days,
                        "close_at": value.close_at + delta,
                    }
                )
                for value in original.calendar.sessions
            ),
        }
    )
    bars = tuple(
        value.model_copy(
            update={
                "trading_date": value.trading_date + days,
                "completed_at": value.completed_at + delta,
                "received_at": value.completed_at + delta + timedelta(minutes=2),
                **(
                    {
                        "open": Decimal("85"),
                        "close": Decimal("85"),
                        "high": Decimal("86"),
                        "low": Decimal("84"),
                    }
                    if index == len(original.bars) - 1
                    else {}
                ),
            }
        )
        for index, value in enumerate(original.bars)
    )
    batch = original.model_copy(
        update={
            "calendar": calendar,
            "bars": bars,
            "decision_date": item.closes_at.date(),
            "cutoff": item.closes_at + timedelta(hours=1),
            "source": original.source.model_copy(
                update={
                    "reviewed_at": original.source.reviewed_at + delta,
                    "covered_start": original.source.covered_start + days,
                    "covered_end": original.source.covered_end + days,
                }
            ),
        }
    )
    publication = commit_observation(
        session,
        prepare_batch(batch),
        run_id=key(),
        attempt=1,
        observed_at=batch.cutoff + timedelta(seconds=1),
    )
    snapshot = session.get(DataSnapshot, publication.snapshot_id)
    bar = session.scalar(
        select(BarRevision)
        .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
        .where(SnapshotBar.snapshot_id == snapshot.id)
        .order_by(SnapshotBar.position.desc())
        .limit(1)
    )
    item.clock.now = batch.cutoff + timedelta(seconds=2)
    monkeypatch.setattr(valuation_service, "utc_now", lambda: item.clock.now)
    price = valuation.PriceReceipt(
        bar.source_id,
        snapshot.id,
        bar.id,
        snapshot.input_hash,
        kernel.Price(
            item.instrument_id,
            "CNY",
            bar.close,
            bar.completed_at,
            bar.source_published_at or bar.received_at,
            "raw",
        ),
        bar.received_at,
    )
    item.valuation_input = valuation_sources.ValuationInput(
        item.closes_at,
        valuation_sources.CalendarReceipt(
            "fixture-baseline-calendar",
            "c" * 64,
            item.calendar,
            item.calendar.available_at,
            "UTC",
        ),
        () if mode == "missing" else (price,),
        valuation.ActionCoverage(
            "fixture-baseline-actions",
            "d" * 64,
            item.instrument_id,
            "CNY",
            item.calendar.covers_from,
            item.calendar.covers_through,
            item.clock.now - timedelta(seconds=1),
            item.clock.now - timedelta(seconds=1),
            True,
            item.actions,
        ),
    )
    item.price = price
    approve(item, monkeypatch)
    return item


@pytest.mark.parametrize("mode", ["complete", "missing", "pending"])
def test_passive_valuation_uses_same_ledger_after_parent_pause(workspace, monkeypatch, mode):
    item = prepared_pair(workspace, monkeypatch, mode=mode)
    ids = (item.strategy_account_id, item.benchmark_account_id)
    before = {
        identifier: accounts.read_account(workspace, identifier, test_scope=True)
        for identifier in ids
    }
    before_counts = {identifier: counts(workspace, identifier) for identifier in ids}
    assert before[item.strategy_account_id]["desired_state"] == "paused"
    result = valuation_service.refresh(workspace, item.account_id, test_scope=True)
    expected = "complete" if mode == "complete" else "incomplete"
    assert result["status"] == expected, result
    history = valuation_service.history(workspace, item.account_id, scope="fixture")
    report = history["items"][0]
    assert report["report_id"] == result["report_id"]
    assert report["account_id"] == item.benchmark_account_id
    assert report["account_revision"] == before[item.account_id]["revision"]
    assert report["account_state_hash"] == before[item.account_id]["state_hash"]
    if mode == "complete":
        assert report["components"] == {
            "cash": "80160",
            "frozen_cash": "0",
            "available_cash": "80160",
            "fees": "20",
            "held_market_value": "34000",
            "receivables": "0",
            "payables": "0",
            "equity": "114160",
        }
        assert report["positions"][0]["quantity"] == "400"
        assert report["positions"][0]["cost"] == "20020"
        assert report["sources"][0]["bar_id"] == item.price.bar_id
    else:
        assert report["components"]["equity"] is None
        assert ("PRICE_MISSING" if mode == "missing" else "EXECUTION_UNRESOLVED") in {
            reason["code"] for reason in report["reasons"]
        }
        if mode == "pending":
            assert report["components"]["cash"] == report["components"]["frozen_cash"] == "100000"
            assert report["components"]["available_cash"] == "0"
    row = workspace.get(SimulationValuationReport, result["report_id"])
    assert row.account_id == item.benchmark_account_id and row.sequence > 0
    valuation_audit.verify(workspace, item.account_id, row.id, test_scope=True)
    repeated = valuation_service.refresh(workspace, item.account_id, test_scope=True)
    assert repeated["report_id"] == result["report_id"] and not repeated["created"]
    assert valuation_service.history(workspace, item.account_id, scope="fixture")["items"] == [
        report
    ]
    assert all(
        accounts.read_account(workspace, identifier, test_scope=True) == before[identifier]
        for identifier in ids
    )
    assert all(counts(workspace, identifier) == before_counts[identifier] for identifier in ids)


def test_passive_valuation_http_history_reads_persisted_report_without_calculation(
    database, monkeypatch
):
    with Session(database) as session, session.begin():
        item = prepared_pair(session, monkeypatch)
        result = valuation_service.refresh(session, item.account_id, test_scope=True)
        before = accounts.read_account(session, item.account_id, test_scope=True)
        before_counts = counts(session, item.account_id)

    def forbidden(*_args, **_kwargs):
        pytest.fail("valuation GET must not refresh or contact a provider")

    monkeypatch.setattr(valuation_service, "refresh", forbidden)
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: forbidden})
    settings = Settings(database_url=SecretStr(database.url.render_as_string(hide_password=False)))
    statements = []

    def capture(_connection, _cursor, statement, *_args):
        statements.append(statement.lstrip().split()[0].upper())

    with TestClient(create_app(settings)) as client:
        engine = client.app.state.engine
        event.listen(engine, "before_cursor_execute", capture)
        try:
            path = f"/api/v1/simulations/accounts/{item.account_id}/valuation-reports"
            response = client.get(path, params={"scope": "fixture"})
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        assert response.status_code == 200, response.json()
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["items"][0]["report_id"] == result["report_id"]
        assert response.json()["items"][0]["components"]["equity"] == "114160"
        assert set(statements) <= {"SELECT"}
        assert client.get(path, params={"scope": "real"}).status_code == 403
    with Session(database) as session:
        assert accounts.read_account(session, item.account_id, test_scope=True) == before
        assert counts(session, item.account_id) == before_counts
