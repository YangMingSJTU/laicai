"""Actions cannot launder an old-unit fill or an expired original opportunity."""

from dataclasses import replace
from datetime import datetime, timedelta

import pytest
from corporate_fixtures import drain, install, seed
from sqlalchemy import select
from test_confirmation_accounts_postgres import confirm, receipt
from test_execution_accounts_postgres import counts, database, submit, workspace
from test_execution_accounts_postgres import seed as seed_empty

from laicai.execution import accounts, corporate_sources, corporate_views, kernel, replay
from laicai.execution.models import SimulationAccount, SimulationFact

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def pending_order(session, item):
    current = accounts.read_account(session, item.account_id, test_scope=True)
    order = current["orders"][0]
    opening = kernel.Session(
        datetime.fromisoformat(order["opens_at"]),
        datetime.fromisoformat(order["confirmation_due_at"]),
    )
    return current, opening


def test_earlier_original_confirmation_unblocks_real_late_dividend_registration(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch, mode="pending")
    current, opening = pending_order(workspace, item)
    assert drain(workspace, item)["reason_code"] == "ACTION_EXECUTION_UNRESOLVED"
    record = receipt(workspace, item, opening, price="100")
    done = confirm(workspace, item, current, record)
    assert done["frozen_cash"] == "0"
    drain(workspace, item)
    view = corporate_views.detail(workspace, item.account_id, scope="fixture")
    assert view["items"][0]["dividend"]["entitlement_quantity"] == "200"
    assert view["totals"]["net_dividend_paid"] == "180"
    facts = list(
        workspace.scalars(
            select(SimulationFact).where(SimulationFact.account_id == item.account_id)
        )
    )
    guarded = [
        fact
        for fact in facts
        if fact.operation == "confirm" and fact.payload.get("corporate_guard")
    ]
    assert len(guarded) == 1
    assert guarded[0].payload["corporate_guard"]["opens_at"] == replay.encode(opening.opens_at)
    workspace.expire_all()
    assert accounts.read_account(workspace, item.account_id, test_scope=True)["cash"] == "80160"


@pytest.mark.parametrize("offset", [0, -1])
def test_pending_old_units_cannot_confirm_at_or_after_unapplied_split(
    workspace, monkeypatch, offset
):
    item = seed(workspace, monkeypatch, mode="pending", split=True)
    current, opening = pending_order(workspace, item)
    item.actions = (
        replace(item.actions[1], effective_at=opening.opens_at + timedelta(seconds=offset)),
    )
    install(item, monkeypatch)
    record = receipt(workspace, item, opening, price="50")
    before = counts(workspace, item.account_id)
    with (
        pytest.raises(accounts.AccountConflict, match="ACTION_ORDER_UNSETTLED"),
        workspace.begin_nested(),
    ):
        confirm(workspace, item, current, record)
    assert counts(workspace, item.account_id) == before
    assert (
        accounts.read_account(workspace, item.account_id, test_scope=True)["frozen_cash"] == "90000"
    )


def test_source_latency_cannot_backdate_submit_before_cutoff(workspace, monkeypatch):
    item = seed_empty(workspace, monkeypatch)
    item.actions = ()
    install(item, monkeypatch)
    before = counts(workspace, item.account_id)

    def slow(*_):
        item.clock.now += timedelta(days=2)
        return item.corporate_input

    monkeypatch.setattr(corporate_sources, "PROVIDERS", {item.instrument_id: slow})
    with (
        pytest.raises(accounts.AccountConflict, match="SIGNAL_SUBMISSION_CUTOFF_PASSED"),
        workspace.begin_nested(),
    ):
        submit(workspace, item)
    assert counts(workspace, item.account_id) == before


def test_source_latency_cannot_publish_after_final_approval_expiry(workspace, monkeypatch):
    item = seed_empty(workspace, monkeypatch)
    item.actions = ()
    install(item, monkeypatch)
    approval = replace(item.corporate_registry.approvals[0], max_age=timedelta(seconds=5))
    monkeypatch.setattr(
        corporate_sources,
        "TRUSTED_REGISTRY",
        replace(item.corporate_registry, approvals=(approval,)),
    )

    def slow(*_):
        item.clock.now += timedelta(seconds=10)
        return item.corporate_input

    monkeypatch.setattr(corporate_sources, "PROVIDERS", {item.instrument_id: slow})
    with (
        pytest.raises(accounts.AccountConflict, match="CORPORATE_APPROVAL_EXPIRED"),
        workspace.begin_nested(),
    ):
        submit(workspace, item)
    assert workspace.get(SimulationAccount, item.account_id).revision == 0


def test_source_latency_rechecks_confirmation_lease_at_final_clock(workspace, monkeypatch):
    item = seed(workspace, monkeypatch, mode="pending")
    current, opening = pending_order(workspace, item)
    record = receipt(workspace, item, opening, price="100")
    expires = item.clock.now + timedelta(seconds=5)

    def slow(*_):
        item.clock.now += timedelta(seconds=10)
        return item.corporate_input

    def lease(at):
        if at >= expires:
            raise accounts.AccountConflict("TEST_LEASE_EXPIRED")

    monkeypatch.setattr(corporate_sources, "PROVIDERS", {item.instrument_id: slow})
    with (
        pytest.raises(accounts.AccountConflict, match="TEST_LEASE_EXPIRED"),
        workspace.begin_nested(),
    ):
        confirm(workspace, item, current, record, guard=lease)
    assert (
        accounts.read_account(workspace, item.account_id, test_scope=True)["frozen_cash"] == "90000"
    )


def test_valid_empty_coverage_is_frozen_in_submit_and_replayed(workspace, monkeypatch):
    item = seed_empty(workspace, monkeypatch)
    item.actions = ()
    install(item, monkeypatch)
    result = submit(workspace, item)
    fact = workspace.scalar(
        select(SimulationFact).where(SimulationFact.account_id == item.account_id)
    )
    assert fact.payload["provenance"]["corporate_guard"]["input_hash"]
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == result
