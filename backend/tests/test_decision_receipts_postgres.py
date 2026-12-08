"""Owned rollback transactions verify immutable receipt and unified history storage."""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from resume_account_fixtures import approve, publish, seed
from sqlalchemy import delete, select, text, update
from sqlalchemy.exc import SQLAlchemyError
from test_execution_accounts_postgres import counts, database, workspace
from test_resume_accounts_postgres import cash_target_due, dispatch, due, window

from laicai.execution import accounts, decision_history, decision_jobs, decision_receipts, replay
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def page(session, item, **changes):
    return decision_history.load_page(session, item.account_id, scope="fixture", **changes)


def receipt(session, item):
    return session.scalar(
        select(SimulationDecisionReceipt).where(
            SimulationDecisionReceipt.account_id == item.account_id
        )
    )


def next_cash_decision(session, item, monkeypatch):
    following = decision_jobs.summary(session, item.account_id)
    win = session.get(SimulationDecisionWindow, following["id"])
    last = item.batch.bars[-1]
    close = last.completed_at + timedelta(days=1)
    price = last.close - Decimal("0.5")
    added = last.model_copy(
        update={
            "trading_date": close.date(),
            "completed_at": close,
            "received_at": close + timedelta(minutes=2),
            "open": price,
            "high": price + 1,
            "low": price - 1,
            "close": price,
        }
    )
    item.batch = item.batch.model_copy(
        update={
            "bars": item.batch.bars + (added,),
            "decision_date": close.date(),
            "cutoff": close + timedelta(hours=1),
        }
    )
    publish(session, item)
    item.clock.now = item.batch.cutoff + timedelta(seconds=2)
    approve(item, monkeypatch)
    return dispatch(session, item, win)


def test_empty_history_is_explicit_nonmutating_and_retains_current_schedule(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    before = counts(workspace, item.account_id)
    result = page(workspace, item)
    assert result["items"] == [] and result["next_cursor"] is None
    assert result["current_schedule"] is None
    assert result["watermarks"]["account_revision"] == 1
    assert result["watermarks"]["receipt_sequence"] == 0
    assert result["limitations"] and counts(workspace, item.account_id) == before


def test_submitted_fact_is_one_history_item_not_an_extra_receipt(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    due(workspace, item, monkeypatch)
    submitted = dispatch(workspace, item)
    before = counts(workspace, item.account_id)
    result = page(workspace, item)
    assert len(result["items"]) == 1
    entry = result["items"][0]
    assert entry["kind"] == "submitted" and entry["reason_code"] is None
    assert entry["order_id"] == submitted["orders"][0]["id"]
    assert entry["window_id"] == window(workspace, item).id
    assert entry["source"]["registered_observation"]["id"] == item.registered_observation_id
    assert receipt(workspace, item) is None and counts(workspace, item.account_id) == before


def test_no_trade_is_immutable_evidence_without_financial_revision_or_order(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    dispatch(workspace, item)
    stored = receipt(workspace, item)
    result = page(workspace, item)
    assert len(result["items"]) == 1 and result["items"][0]["id"] == stored.id
    entry = result["items"][0]
    assert entry["kind"] == "no_trade" and entry["reason_code"] == "TARGET_ALREADY_MET"
    assert entry["order_id"] is None and entry["account_revision"] == before["revision"]
    assert result["watermarks"]["state_hash"] == before["state_hash"]
    assert result["current_schedule"]["successor_reason_code"] == "NEXT_COVERAGE_MISSING"
    assert replay.digest(stored.payload) == stored.id
    # The old mutable scheduling projection is not substituted for the receipt.
    win = window(workspace, item)
    win.reason_code = "projection-changed"
    workspace.flush()
    assert page(workspace, item)["items"][0] == entry


def test_multiple_no_trade_decisions_at_same_financial_revision_paginate_at_two_watermarks(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch, extra_sessions=5)
    cash_target_due(workspace, item, monkeypatch)
    first_result = dispatch(workspace, item)
    next_cash_decision(workspace, item, monkeypatch)
    first = page(workspace, item, limit=1)
    assert first["next_cursor"] is not None
    next_cash_decision(workspace, item, monkeypatch)
    second = page(workspace, item, limit=1, cursor=first["next_cursor"])
    assert second["context"] == first["context"] and second["watermarks"] == first["watermarks"]
    assert second["items"][0]["id"] != first["items"][0]["id"] and second["next_cursor"] is None
    assert (
        first["items"][0]["account_revision"]
        == second["items"][0]["account_revision"]
        == first_result["revision"]
        == 2
    )
    refreshed = page(workspace, item, limit=10)
    assert len(refreshed["items"]) == 3
    assert refreshed["watermarks"]["receipt_sequence"] > first["watermarks"]["receipt_sequence"]
    assert refreshed["watermarks"]["account_revision"] == first["watermarks"]["account_revision"]
    assert (
        first["items"][0]["source"]["registered_observation"]["id"]
        != second["items"][0]["source"]["registered_observation"]["id"]
    )


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_database_rejects_receipt_rewrites_without_disabling_immutable_trigger(
    workspace, monkeypatch, operation
):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    dispatch(workspace, item)
    stored = receipt(workspace, item)
    query = (
        update(SimulationDecisionReceipt).values(state_hash="0" * 64)
        if operation == "update"
        else delete(SimulationDecisionReceipt)
    )
    with pytest.raises(SQLAlchemyError, match="immutable"):
        with workspace.begin_nested():
            workspace.execute(query.where(SimulationDecisionReceipt.id == stored.id))
    assert (
        decision_receipts.find_no_trade(workspace, item.account_id, stored.decision_close).id
        == stored.id
    )


@pytest.mark.parametrize(
    "column",
    [
        "id",
        "account_id",
        "window_id",
        "resume_fact_id",
        "release_id",
        "registered_observation_id",
        "account_revision",
        "head_fact_id",
        "state_hash",
        "consumed_at",
    ],
)
def test_detached_receipt_index_tampering_is_rejected_without_rewriting_database(
    workspace, monkeypatch, column
):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    dispatch(workspace, item)
    stored = receipt(workspace, item)
    values = {
        name: deepcopy(getattr(stored, name))
        for name in (
            "id",
            "account_id",
            "window_id",
            "resume_fact_id",
            "release_id",
            "registered_observation_id",
            "account_revision",
            "head_fact_id",
            "state_hash",
            "consumed_at",
            "decision_close",
            "payload",
        )
    }
    values[column] = (
        values[column] + 1
        if column == "account_revision"
        else values[column] + timedelta(microseconds=1)
        if column == "consumed_at"
        else "0" * 64
    )
    with pytest.raises(
        decision_receipts.DecisionReceiptStorageRejected, match="DECISION_RECEIPT_INVALID"
    ):
        decision_receipts.validate_stored(
            workspace,
            SimpleNamespace(**values),
            row=workspace.get(SimulationAccount, item.account_id),
        )
    assert (
        decision_receipts.find_no_trade(workspace, item.account_id, stored.decision_close).id
        == stored.id
    )


def test_reader_honors_environment_guard_and_never_locks_or_changes_financial_head(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    dispatch(workspace, item)
    before = counts(workspace, item.account_id)
    monkeypatch.setattr(
        accounts, "_row", lambda *_args, **_kwargs: pytest.fail("history cannot lock account head")
    )
    result = page(workspace, item)
    assert result["items"] and counts(workspace, item.account_id) == before
    original = accounts.environment_manifest()
    monkeypatch.setattr(
        accounts, "environment_manifest", lambda: {**original, "contract": "different"}
    )
    with pytest.raises(accounts.AccountConflict, match="FROZEN_BINDING_MISMATCH"):
        page(workspace, item)


def test_cursor_is_account_isolated_and_unknown_account_is_not_empty(workspace, monkeypatch):
    item = seed(workspace, monkeypatch, extra_sessions=5)
    cash_target_due(workspace, item, monkeypatch)
    dispatch(workspace, item)
    next_cash_decision(workspace, item, monkeypatch)
    first = page(workspace, item, limit=1)
    other = seed(workspace, monkeypatch)
    with pytest.raises(accounts.AccountConflict, match="DECISION_HISTORY_CONTEXT_MISMATCH"):
        page(workspace, other, limit=1, cursor=first["next_cursor"])
    with pytest.raises(accounts.AccountConflict, match="ACCOUNT_NOT_FOUND"):
        decision_history.load_page(workspace, "missing", scope="fixture")


def test_migration_preserves_window_evidence_and_only_allows_the_diagnostic_column(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    dispatch(workspace, item)
    win = window(workspace, item)
    with workspace.begin_nested():
        workspace.execute(
            update(SimulationDecisionWindow)
            .where(SimulationDecisionWindow.id == win.id)
            .values(successor_reason_code=None)
        )
    with pytest.raises(SQLAlchemyError, match="immutable"):
        with workspace.begin_nested():
            workspace.execute(
                update(SimulationDecisionWindow)
                .where(SimulationDecisionWindow.id == win.id)
                .values(calendar_hash="0" * 64)
            )
    assert (
        workspace.scalar(text("SELECT version_num FROM alembic_version"))
        == "0046_forward_simulation"
    )
