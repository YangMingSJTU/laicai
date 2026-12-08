"""Atomic company-action phases, original truth, scoped reads and retries."""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from corporate_fixtures import drain, install, seed
from sqlalchemy import event, func, select
from test_execution_accounts_postgres import counts, database, key, workspace

from laicai.execution import accounts, corporate_service, corporate_views
from laicai.execution.corporate_models import CorporateActionJob, SimulationActionEvidence
from laicai.execution.models import SimulationFact

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def details(session, item):
    return corporate_views.detail(session, item.account_id, scope="fixture")


def test_three_phases_and_split_change_same_cash_positions_but_not_trading_fees(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch, split=True)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    result = drain(workspace, item)
    assert result.get("status") != "blocked", result
    after = accounts.read_account(workspace, item.account_id, test_scope=True)
    assert Decimal(after["cash"]) == Decimal(before["cash"]) + 180
    assert after["fees"] == before["fees"] == "20"
    assert after["positions"][0]["quantity"] == "400"
    assert after["positions"][0]["cost"] == before["positions"][0]["cost"]
    assert after["revision"] == before["revision"] + 4
    view = details(workspace, item)
    assert view["totals"] == {
        "receivables": "0",
        "payables": "0",
        "gross_dividend_accrued": "200",
        "dividend_tax_accrued": "20",
        "net_dividend_paid": "180",
        "dividend_tax_paid": "20",
    }
    assert [row["financial_stage"] for row in view["items"]] == ["applied", "paid"]
    assert view["items"][1]["dividend"]["entitlement_quantity"] == "200"
    assert all(stage["event_id"] for row in view["items"] for stage in row["stages"])
    assert view["coverage"]["status"] == "ready"
    assert view["account_revision"] == after["revision"]


def test_unconfirmed_payment_keeps_claims_then_new_receipt_can_pay(workspace, monkeypatch):
    item = seed(workspace, monkeypatch, paid=False)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    blocked = drain(workspace, item)
    assert blocked["reason_code"] == "ACTION_PAYMENT_UNCONFIRMED"
    view = details(workspace, item)
    assert view["totals"]["receivables"] == "200"
    assert view["totals"]["payables"] == "20"
    assert view["items"][0]["financial_stage"] == "blocked"
    assert view["items"][0]["dividend"]["net_cash_paid"] is None
    assert (
        accounts.read_account(workspace, item.account_id, test_scope=True)["cash"] == before["cash"]
    )
    old_facts = list(
        workspace.scalars(
            select(SimulationFact.id).where(SimulationFact.account_id == item.account_id)
        )
    )
    item.clock.now += timedelta(minutes=1)
    install(item, monkeypatch, paid=True)
    drain(workspace, item)
    assert details(workspace, item)["totals"]["net_dividend_paid"] == "180"
    assert all(workspace.get(SimulationFact, identifier) for identifier in old_facts)


def test_repeated_refresh_does_not_grow_financial_history(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    drain(workspace, item)
    before = counts(workspace, item.account_id)
    state = accounts.read_account(workspace, item.account_id, test_scope=True)
    for _ in range(3):
        item.clock.now += timedelta(seconds=1)
        drain(workspace, item)
    assert counts(workspace, item.account_id) == before
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == state
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationActionEvidence)
            .where(SimulationActionEvidence.account_id == item.account_id)
        )
        == 1
    )


@pytest.mark.parametrize("change", ["omit", "revise"])
def test_changed_or_omitted_terms_preserve_original_facts_and_show_block(
    workspace, monkeypatch, change
):
    item = seed(workspace, monkeypatch)
    drain(workspace, item)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    item.actions = (
        () if change == "omit" else (replace(item.actions[0], gross_per_share=Decimal("2")),)
    )
    item.clock.now += timedelta(seconds=1)
    install(item, monkeypatch)
    result = drain(workspace, item)
    code = "ACTION_HISTORY_OMITTED" if change == "omit" else "ACTION_TERMS_CONFLICT"
    assert result["reason_code"] == code
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == before
    view = details(workspace, item)
    assert view["items"][0]["reason_code"] == code
    assert view["items"][0]["dividend"]["net_cash_paid"] == "180"


@pytest.mark.parametrize("state", ["paused", "stopped", "archived"])
def test_lifecycle_controls_do_not_stop_financial_actions(workspace, monkeypatch, state):
    item = seed(workspace, monkeypatch)
    current = accounts.read_account(workspace, item.account_id, test_scope=True)
    current = accounts.set_state(
        workspace,
        item.account_id,
        state="stopped" if state == "stopped" else "paused",
        expected_revision=current["revision"],
        key=key(),
        test_scope=True,
    )
    if state == "archived":
        accounts.set_archived(
            workspace,
            item.account_id,
            archived=True,
            expected_revision=current["revision"],
            key=key(),
            test_scope=True,
        )
    drain(workspace, item)
    current = accounts.read_account(workspace, item.account_id, test_scope=True)
    assert current["desired_state"] == ("stopped" if state == "stopped" else "paused")
    assert current["archived"] == (state == "archived")
    assert details(workspace, item)["totals"]["net_dividend_paid"] == "180"


def test_fractional_split_rejected_without_touching_money_or_shares(workspace, monkeypatch):
    item = seed(workspace, monkeypatch, split=True)
    item.actions = (replace(item.actions[1], ratio=Decimal("0.003")),)
    install(item, monkeypatch)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    assert drain(workspace, item)["reason_code"] == "ACTION_FRACTIONAL_UNSUPPORTED"
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == before
    assert details(workspace, item)["items"][0]["split"]["fractional_status"] == "unsupported"


def test_missing_source_is_unknown_not_empty_coverage(workspace, monkeypatch):
    from laicai.execution import corporate_sources

    item = seed(workspace, monkeypatch)
    monkeypatch.setattr(corporate_sources, "PROVIDERS", {})
    assert drain(workspace, item)["reason_code"] == "CORPORATE_EVIDENCE_MISSING"
    view = details(workspace, item)
    assert view["items"] == [] and view["coverage"]["status"] == "blocked"
    assert view["coverage"]["covered_from"] is None


def test_append_failure_rolls_back_receipt_fact_command_head_job_together(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    before = counts(workspace, item.account_id)
    original = accounts._append

    def explode(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("simulated process write failure")

    monkeypatch.setattr(accounts, "_append", explode)
    with pytest.raises(RuntimeError), workspace.begin_nested():
        corporate_service.refresh(workspace, item.account_id, test_scope=True)
    assert counts(workspace, item.account_id) == before
    assert workspace.get(CorporateActionJob, item.account_id) is None
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationActionEvidence)
            .where(SimulationActionEvidence.account_id == item.account_id)
        )
        == 0
    )


def test_read_is_write_free(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    drain(workspace, item)
    sql = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        sql.append(statement.strip().split()[0].upper())

    event.listen(workspace.get_bind(), "before_cursor_execute", capture)
    try:
        view = details(workspace, item)
    finally:
        event.remove(workspace.get_bind(), "before_cursor_execute", capture)
    assert view["items"]
    assert not set(sql) & {"INSERT", "UPDATE", "DELETE"}


@pytest.mark.parametrize("paid", [True, False])
def test_action_phases_publish_new_complete_valuation_and_preserve_old_report(
    workspace, monkeypatch, paid
):
    from valuation_fixtures import change_input

    from laicai.execution import valuation_audit, valuation_service

    item = seed(workspace, monkeypatch)
    at = item.price.price.as_of
    item.actions = (
        replace(
            item.actions[0],
            record_at=at - timedelta(minutes=30),
            ex_at=at - timedelta(minutes=20),
            pay_at=at - timedelta(minutes=10) if paid else at + timedelta(hours=2),
        ),
    )
    install(item, monkeypatch, paid=paid)
    change_input(
        item, monkeypatch, actions=replace(item.valuation_input.actions, events=item.actions)
    )
    old = valuation_service.refresh(workspace, item.account_id, test_scope=True)
    original = valuation_service.history(workspace, item.account_id, scope="fixture")["items"][0]
    assert original["status"] == "incomplete"
    assert drain(workspace, item).get("status") != "blocked"
    item.clock.now += timedelta(seconds=1)
    new = valuation_service.refresh(workspace, item.account_id, test_scope=True)
    history = valuation_service.history(workspace, item.account_id, scope="fixture")["items"]
    assert new["report_id"] != old["report_id"]
    assert history[1] == original
    assert history[0]["status"] == "complete", history[0]["reasons"]
    assert history[0]["components"]["equity"] == "106160"
    assert history[0]["components"]["receivables"] == ("0" if paid else "200")
    assert history[0]["components"]["payables"] == ("0" if paid else "20")
    assert (
        valuation_audit.verify(workspace, item.account_id, new["report_id"], test_scope=True)[
            "status"
        ]
        == "verified"
    )
    assert (
        valuation_audit.verify(workspace, item.account_id, old["report_id"], test_scope=True)[
            "status"
        ]
        == "verified"
    )
