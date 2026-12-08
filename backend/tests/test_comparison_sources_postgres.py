"""Real read-only provider isolation; only UUID-owned, rolled-back TEST instruments."""

from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest
from sqlalchemy import insert, text
from test_comparison_sources import NOW, inputs, install
from test_execution_accounts_postgres import database, workspace

from laicai.execution import comparison_sources as sources
from laicai.execution import valuation_sources
from laicai.market.models import Instrument

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def seed(session, monkeypatch):
    item = inputs()
    token = uuid4().hex.upper()
    item.row.instrument_id = "TEST:" + token
    item.row.binding["instrument_id"] = item.row.instrument_id
    item.row.binding["subject"]["id"] = item.row.instrument_id
    item.row.binding["config"]["instrument_ids"] = [item.row.instrument_id]
    item.approval = replace(item.approval, instrument_id=item.row.instrument_id)
    session.add(
        Instrument(
            id=item.row.instrument_id,
            symbol=token,
            venue="TEST",
            name="合成比较日历事务验收",
            asset_type="etf",
            currency="CNY",
            timezone="UTC",
            verification_status="fixture",
            capabilities={},
        )
    )
    session.flush()
    install(monkeypatch, item)
    return item


@pytest.mark.parametrize("transaction_action", ["none", "commit", "rollback"])
def test_provider_write_cannot_escape_readonly_or_abort_outer_transaction(
    workspace, monkeypatch, transaction_action
):
    item = seed(workspace, monkeypatch)
    token = uuid4().hex.upper()
    forbidden_id = "TEST:" + token

    def provider(loader, *_):
        assert loader.scalar(text("SHOW transaction_read_only")) == "on"
        if transaction_action != "none":
            getattr(loader, transaction_action)()
        loader.execute(
            insert(Instrument).values(
                id=forbidden_id,
                symbol=token,
                venue="TEST",
                name="Forbidden comparison provider write",
                asset_type="etf",
                currency="CNY",
                timezone="UTC",
                verification_status="fixture",
                capabilities={},
            )
        )
        return item.supplied

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.row.instrument_id: provider})
    with pytest.raises(sources.SourceRejected, match="COMPARISON_PROVIDER_STORAGE_UNAVAILABLE"):
        sources.load(workspace, item.row, NOW)
    assert workspace.get(Instrument, forbidden_id) is None
    assert workspace.scalar(text("SHOW transaction_read_only")) == "off"
    assert workspace.scalar(text("SELECT 1")) == 1
    workspace.get(Instrument, item.row.instrument_id).name = "Outer transaction remains writable"
    workspace.flush()


def test_provider_uses_separate_connection_detached_context_and_frozen_registry(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    original = deepcopy(item.row.binding)
    outer_pid = workspace.scalar(text("SELECT pg_backend_pid()"))

    def provider(loader, context, now):
        assert now == NOW
        assert loader.scalar(text("SELECT pg_backend_pid()")) != outer_pid
        assert loader.scalar(text("SHOW transaction_read_only")) == "on"
        loader.commit()
        assert loader.scalar(text("SHOW transaction_read_only")) == "on"
        assert loader.get(Instrument, item.row.instrument_id) is None
        context.binding["config"]["instrument_ids"].append("TEST:MUST-NOT-LEAK")
        context.projection["fake_cash"] = "0"
        return item.supplied

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.row.instrument_id: provider})
    captured = sources.load(workspace, item.row, NOW)
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", ())
    monkeypatch.setattr(valuation_sources, "PROVIDERS", {})
    assert (
        sources.validate(
            captured,
            instrument_id=item.row.instrument_id,
            currency=item.row.currency,
            created_at=item.row.created_at,
            known_at=NOW,
        )
        == item.supplied.calendar.calendar
    )
    assert item.row.binding == original and "fake_cash" not in item.row.projection


def test_provider_cannot_replace_registry_during_real_readonly_load(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", ())

    def provider(loader, *_):
        assert loader.scalar(text("SHOW transaction_read_only")) == "on"
        monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", (item.approval,))
        return item.supplied

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.row.instrument_id: provider})
    with pytest.raises(sources.SourceRejected, match="COMPARISON_CALENDAR_UNAPPROVED"):
        sources.load(workspace, item.row, NOW)


def test_provider_exception_is_sanitized(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)

    def provider(*_):
        raise RuntimeError("postgresql://private-user:private-password@private-host/private-db")

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.row.instrument_id: provider})
    with pytest.raises(sources.SourceRejected) as error:
        sources.load(workspace, item.row, NOW)
    assert str(error.value) == "COMPARISON_PROVIDER_UNAVAILABLE"
    assert workspace.scalar(text("SELECT 1")) == 1
