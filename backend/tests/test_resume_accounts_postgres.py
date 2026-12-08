"""Real-transaction guarded resume and future decision dispatch; fictional money only."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal
from threading import Barrier

import pytest
from resume_account_fixtures import approve, key, publish, seed
from sqlalchemy import event, func, select
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import counts, database, workspace

from laicai.execution import (
    account_views,
    accounts,
    decision_receipts,
    replay,
    resume_gate,
    signals,
)
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.models import (
    SimulationAccount,
    SimulationConfirmationRun,
    SimulationDecisionWindow,
    SimulationFact,
)

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def check(session, item):
    return account_views.resume_check(session, item.account_id, scope="fixture")


def resume(session, item, **overrides):
    checked = check(session, item)
    assert checked["status"] == "ready", checked
    return accounts.resume_account(
        session,
        item.account_id,
        **{
            "expected_revision": checked["revision"],
            "check_id": checked["check_id"],
            "key": key(),
            "test_scope": True,
            **overrides,
        },
    )


def window(session, item):
    return session.scalar(
        select(SimulationDecisionWindow).where(
            SimulationDecisionWindow.account_id == item.account_id
        )
    )


def dispatch(session, item, win=None, **overrides):
    return accounts.submit_scheduled(
        session,
        item.account_id,
        **{
            "window_id": (win or window(session, item)).id,
            "key": key(),
            "test_scope": True,
            **overrides,
        },
    )


def due(session, item, monkeypatch):
    resume(session, item)
    publish(session, item)
    item.clock.now = item.batch.cutoff + timedelta(seconds=2)
    approve(item, monkeypatch)


def cash_target_due(session, item, monkeypatch):
    """Publish a genuine registered zero target, not a mocked no-order exception."""
    resume(session, item)
    item.batch = item.batch.model_copy(
        update={
            "bars": tuple(
                bar.model_copy(
                    update={
                        "open": Decimal(200 - index),
                        "high": Decimal(202 - index),
                        "low": Decimal(199 - index),
                        "close": Decimal(201 - index),
                    }
                )
                for index, bar in enumerate(item.batch.bars)
            )
        }
    )
    publish(session, item)
    item.clock.now = item.batch.cutoff + timedelta(seconds=2)
    approve(item, monkeypatch)


def test_resume_receipt_and_durable_window_are_atomic_and_replayable(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    before = counts(workspace, item.account_id)
    checked = check(workspace, item)
    assert counts(workspace, item.account_id) == before
    assert checked["first_decision"]["closes_at"] == replay.encode(item.close)
    assert datetime.fromisoformat(checked["valid_until"]) <= item.close
    result = resume(workspace, item)
    assert result["desired_state"] == "running" and result["revision"] == 2
    assert result["frozen_cash"] == "0" and result["orders"] == []
    win = window(workspace, item)
    fact = workspace.get(SimulationFact, win.resume_fact_id)
    assert fact.operation == "resume" and fact.payload["check_id"] == checked["check_id"]
    assert win.status == "waiting" and win.decision_close == item.close
    assert (
        accounts.read_account(workspace, item.account_id, test_scope=True)["state_hash"]
        == result["state_hash"]
    )
    detail = account_views.detail(workspace, item.account_id, scope="fixture")
    assert detail["decision_schedule"]["status"] == "waiting"


def test_resume_retries_reuse_original_command_and_window(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    checked, command = check(workspace, item), key()
    args = {
        "expected_revision": 1,
        "check_id": checked["check_id"],
        "key": command,
        "test_scope": True,
    }
    first = accounts.resume_account(workspace, item.account_id, **args)
    assert accounts.resume_account(workspace, item.account_id, **args) == first
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationDecisionWindow)
            .where(SimulationDecisionWindow.account_id == item.account_id)
        )
        == 1
    )
    assert counts(workspace, item.account_id) == (2, 3)


@pytest.mark.parametrize("change", ["revision", "check", "provider", "scope"])
def test_changed_resume_condition_has_no_partial_writes(workspace, monkeypatch, change):
    item = seed(workspace, monkeypatch)
    checked = check(workspace, item)
    args = {
        "expected_revision": 1,
        "check_id": checked["check_id"],
        "key": key(),
        "test_scope": True,
    }
    if change == "revision":
        args["expected_revision"] = 0
    elif change == "check":
        args["check_id"] = "0" * 64
    elif change == "scope":
        args["test_scope"] = False
    else:
        monkeypatch.setattr(resume_gate, "PROVIDERS", {})
    before = counts(workspace, item.account_id)
    with pytest.raises(accounts.AccountConflict), workspace.begin_nested():
        accounts.resume_account(workspace, item.account_id, **args)
    assert counts(workspace, item.account_id) == before and window(workspace, item) is None


def test_window_insert_failure_rolls_back_resume_and_head(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    before = counts(workspace, item.account_id)
    connection = workspace.connection()

    def fail(conn, cursor, statement, parameters, context, many):
        if statement.startswith("INSERT INTO decision_windows"):
            raise RuntimeError("window insertion failure")

    event.listen(connection, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="window insertion"), workspace.begin_nested():
            resume(workspace, item)
    finally:
        event.remove(connection, "before_cursor_execute", fail)
    assert counts(workspace, item.account_id) == before
    assert (
        accounts.read_account(workspace, item.account_id, test_scope=True)["desired_state"]
        == "paused"
    )
    assert window(workspace, item) is None


def test_registered_formal_dispatch_reserves_once_and_registers_confirmation(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    due(workspace, item, monkeypatch)
    win = window(workspace, item)
    accepted = dispatch(workspace, item, win)
    assert accepted["frozen_cash"] == "90000" and len(accepted["orders"]) == 1
    assert win.status == "submitted" and win.order_id == accepted["orders"][0]["id"]
    assert accepted["orders"][0]["opens_at"] == replay.encode(win.opens_at)
    before = counts(workspace, item.account_id)[0]
    duplicate = dispatch(workspace, item, win)
    assert duplicate["frozen_cash"] == "90000" and counts(workspace, item.account_id)[0] == before
    fact = workspace.scalar(
        select(SimulationFact).where(
            SimulationFact.account_id == item.account_id, SimulationFact.operation == "submit"
        )
    )
    assert datetime.fromisoformat(fact.payload["provenance"]["decision_close_at"]) == item.close
    assert fact.payload["provenance"]["readiness_proof"]["evidence_hashes"]


def test_before_window_never_consumes_a_formal_snapshot(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    publish(workspace, item)  # future rows must still be ignored
    result = dispatch(workspace, item)
    assert result["frozen_cash"] == "0" and result["orders"] == []
    assert window(workspace, item).last_checked_at is None


def test_missing_input_waits_without_trading_and_has_bounded_retry(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    item.clock.now = item.close + timedelta(hours=1)
    result = dispatch(workspace, item)
    win = window(workspace, item)
    assert result["frozen_cash"] == "0" and win.status == "waiting_input"
    assert win.reason_code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    assert win.next_check_at == item.clock.now + timedelta(minutes=15)


def test_expired_original_window_is_missed_not_later_open(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    win = window(workspace, item)
    item.clock.now = win.window_end
    publish(workspace, item)
    result = dispatch(workspace, item, win)
    assert result["orders"] == [] and win.status == "missed"
    assert win.order_id is None


@pytest.mark.parametrize("state", ["paused", "stopped"])
def test_inactive_epoch_cannot_dispatch(workspace, monkeypatch, state):
    item = seed(workspace, monkeypatch)
    due(workspace, item, monkeypatch)
    accounts.set_state(
        workspace, item.account_id, state=state, expected_revision=2, key=key(), test_scope=True
    )
    result = dispatch(workspace, item)
    assert result["orders"] == [] and window(workspace, item).status == "superseded"


def test_submission_rechecks_readiness_instead_of_reusing_resume_proof(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    due(workspace, item, monkeypatch)
    monkeypatch.setattr(resume_gate, "PROVIDERS", {})
    result = dispatch(workspace, item)
    assert (
        result["frozen_cash"] == "0"
        and window(workspace, item).reason_code == "RESUME_EVIDENCE_MISSING"
    )


def test_expiry_after_resume_gate_rolls_back_everything(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    original = resume_gate.evaluate

    def expired(*args):
        proof = original(*args)
        item.clock.now = item.close
        return proof

    checked = check(workspace, item)
    monkeypatch.setattr(resume_gate, "evaluate", expired)
    with pytest.raises(accounts.AccountConflict, match="EXPIRED"), workspace.begin_nested():
        accounts.resume_account(
            workspace,
            item.account_id,
            expected_revision=1,
            check_id=checked["check_id"],
            key=key(),
            test_scope=True,
        )
    assert window(workspace, item) is None
    assert workspace.get(SimulationAccount, item.account_id).revision == 1


def test_bearish_signal_is_no_trade_not_a_zero_price_order(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    result = dispatch(workspace, item)
    assert result["orders"] == [] and result["frozen_cash"] == "0"
    win = window(workspace, item)
    assert win.status == "no_trade" and win.reason_code == "TARGET_ALREADY_MET"
    assert win.successor_reason_code == "NEXT_COVERAGE_MISSING"
    assert result["revision"] == 2
    assert result["state_hash"] == before["state_hash"]
    receipt = decision_receipts.find_no_trade(workspace, item.account_id, win.decision_close)
    assert receipt is not None and receipt.window_id == win.id
    assert receipt.reason_code == "TARGET_ALREADY_MET"
    assert receipt.account_revision == before["revision"]
    assert receipt.state_hash == before["state_hash"]
    assert receipt.registered_observation_id == item.registered_observation_id
    assert receipt.consumed_at == item.clock.now
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationConfirmationRun)
            .where(SimulationConfirmationRun.account_id == item.account_id)
        )
        == 0
    )


@pytest.mark.parametrize("stage", ["gate", "append", "confirmation_insert"])
def test_dispatch_failure_or_expiry_cannot_publish_partial_reservation(
    workspace, monkeypatch, stage
):
    item = seed(workspace, monkeypatch)
    due(workspace, item, monkeypatch)
    win = window(workspace, item)
    before = counts(workspace, item.account_id)
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationConfirmationRun)
            .where(SimulationConfirmationRun.account_id == item.account_id)
        )
        == 0
    )
    if stage == "gate":
        original = resume_gate.evaluate_submission

        def delayed(*args, **kwargs):
            result = original(*args, **kwargs)
            item.clock.now = win.window_end
            return result

        monkeypatch.setattr(resume_gate, "evaluate_submission", delayed)
    elif stage == "append":
        original = accounts._append

        def delayed(*args, **kwargs):
            result = original(*args, **kwargs)
            item.clock.now = win.window_end
            return result

        monkeypatch.setattr(accounts, "_append", delayed)
    connection = workspace.connection()

    def fail(conn, cursor, statement, parameters, context, many):
        if stage == "confirmation_insert" and statement.startswith("INSERT INTO confirmation_runs"):
            raise RuntimeError("confirmation insertion failure")

    event.listen(connection, "before_cursor_execute", fail)
    try:
        with pytest.raises((RuntimeError, accounts.AccountConflict)), workspace.begin_nested():
            dispatch(workspace, item)
    finally:
        event.remove(connection, "before_cursor_execute", fail)
    assert counts(workspace, item.account_id) == before
    actual = accounts.read_account(workspace, item.account_id, test_scope=True)
    assert actual["frozen_cash"] == "0" and actual["orders"] == []
    assert window(workspace, item).status == "waiting"
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationConfirmationRun)
            .where(SimulationConfirmationRun.account_id == item.account_id)
        )
        == 0
    )


def test_two_independent_dispatchers_create_one_financial_fact(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
        due(session, item, monkeypatch)
        win_id = window(session, item).id
    barrier = Barrier(2)

    def run():
        with Session(database) as session, session.begin():
            barrier.wait(timeout=10)
            return accounts.submit_scheduled(
                session, item.account_id, window_id=win_id, key=key(), test_scope=True
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = tuple(pool.map(lambda _: run(), range(2)))
    assert one["orders"] == two["orders"] and one["frozen_cash"] == two["frozen_cash"] == "90000"
    with Session(database) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationFact)
                .where(
                    SimulationFact.account_id == item.account_id,
                    SimulationFact.operation == "submit",
                )
            )
            == 1
        )
        fact = session.scalar(
            select(SimulationFact).where(
                SimulationFact.account_id == item.account_id, SimulationFact.operation == "submit"
            )
        )
        confirmation = session.scalar(
            select(SimulationConfirmationRun).where(
                SimulationConfirmationRun.account_id == item.account_id
            )
        )
        assert fact.payload["provenance"]["registered_observation"]["id"] == (
            item.registered_observation_id
        )
        assert confirmation.submit_fact_id == fact.id
        assert confirmation.order_id == one["orders"][0]["id"]
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationConfirmationRun)
                .where(SimulationConfirmationRun.account_id == item.account_id)
            )
            == 1
        )


def test_direct_fixture_submission_cannot_bypass_registered_resume_gate(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    due(workspace, item, monkeypatch)
    with pytest.raises(accounts.AccountConflict, match="SCHEDULED_DISPATCH_REQUIRED"):
        accounts.submit_snapshot(
            workspace,
            item.account_id,
            snapshot_id=item.snapshot_id,
            calendar=item.calendar,
            expected_revision=2,
            key=key(),
            test_scope=True,
        )
    assert counts(workspace, item.account_id) == (2, 3)


def test_no_trade_computation_crossing_deadline_is_missed(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    win = window(workspace, item)
    original = signals.build_registered_decision

    def slow_no_trade(*args, **kwargs):
        result = original(*args, **kwargs)
        item.clock.now = win.window_end
        return result

    monkeypatch.setattr(signals, "build_registered_decision", slow_no_trade)
    result = dispatch(workspace, item, win)
    assert result["orders"] == [] and win.status == "missed"
    assert decision_receipts.find_no_trade(workspace, item.account_id, win.decision_close) is None


def test_no_trade_consumption_and_command_can_have_distinct_valid_timestamps(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    win = window(workspace, item)
    consumed_at = item.clock.now
    original = decision_receipts.record_no_trade

    def finite_publication(*args, **kwargs):
        result = original(*args, **kwargs)
        item.clock.now += timedelta(milliseconds=10)
        return result

    monkeypatch.setattr(decision_receipts, "record_no_trade", finite_publication)
    result = dispatch(workspace, item, win)
    assert datetime.fromisoformat(result["processed_at"]) > consumed_at
    receipt = decision_receipts.find_no_trade(workspace, item.account_id, win.decision_close)
    assert receipt.consumed_at == consumed_at
    assert result["revision"] == receipt.account_revision == 2
    assert result["state_hash"] == receipt.state_hash
    assert result["orders"] == [] and win.status == "no_trade"


def test_no_order_exception_is_blocked_not_a_successful_consumption(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    win = window(workspace, item)

    def invalid(*_args, **_kwargs):
        raise signals.SignalRejected("SIGNAL_NO_ORDER")

    monkeypatch.setattr(signals, "build_registered_decision", invalid)
    before = counts(workspace, item.account_id)[0]
    result = dispatch(workspace, item, win)
    assert result["orders"] == [] and counts(workspace, item.account_id)[0] == before
    assert win.status == "blocked" and win.reason_code == "SIGNAL_NO_ORDER"
    assert decision_receipts.find_no_trade(workspace, item.account_id, win.decision_close) is None


def test_no_trade_readiness_expiry_inside_planning_rolls_back_consumption(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    win = window(workspace, item)
    valid_until = item.clock.now + timedelta(milliseconds=10)
    evaluate = resume_gate.evaluate_submission
    build = signals.build_registered_decision

    def short_proof(*args, **kwargs):
        return {**evaluate(*args, **kwargs), "valid_until": replay.encode(valid_until)}

    def slow_plan(*args, **kwargs):
        result = build(*args, **kwargs)
        item.clock.now = valid_until
        return result

    monkeypatch.setattr(resume_gate, "evaluate_submission", short_proof)
    monkeypatch.setattr(signals, "build_registered_decision", slow_plan)
    before = counts(workspace, item.account_id)
    with (
        pytest.raises(accounts.AccountConflict, match="READINESS_EXPIRED"),
        workspace.begin_nested(),
    ):
        dispatch(workspace, item, win)
    assert counts(workspace, item.account_id) == before
    workspace.refresh(win)
    assert win.status == "waiting" and win.order_id is None
    assert decision_receipts.find_no_trade(workspace, item.account_id, win.decision_close) is None


def test_two_independent_no_trade_dispatchers_publish_one_receipt_without_financial_changes(
    database, monkeypatch
):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
        cash_target_due(session, item, monkeypatch)
        win_id = window(session, item).id
        before = accounts.read_account(session, item.account_id, test_scope=True)
    barrier = Barrier(2)

    def run():
        with Session(database) as session, session.begin():
            barrier.wait(timeout=10)
            return accounts.submit_scheduled(
                session, item.account_id, window_id=win_id, key=key(), test_scope=True
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        one, two = tuple(pool.map(lambda _: run(), range(2)))
    assert one["orders"] == two["orders"] == []
    assert one["revision"] == two["revision"] == before["revision"]
    assert one["state_hash"] == two["state_hash"] == before["state_hash"]
    assert one["frozen_cash"] == two["frozen_cash"] == "0"
    with Session(database) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationDecisionReceipt)
                .where(SimulationDecisionReceipt.account_id == item.account_id)
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationFact)
                .where(SimulationFact.account_id == item.account_id)
            )
            == before["revision"]
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationConfirmationRun)
                .where(SimulationConfirmationRun.account_id == item.account_id)
            )
            == 0
        )


def test_concurrent_pause_and_no_trade_consumption_follow_the_account_lock_order(
    database, monkeypatch
):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
        cash_target_due(session, item, monkeypatch)
        win_id = window(session, item).id
    barrier = Barrier(2)

    def consume():
        with Session(database) as session, session.begin():
            barrier.wait(timeout=10)
            return accounts.submit_scheduled(
                session, item.account_id, window_id=win_id, key=key(), test_scope=True
            )

    def pause():
        with Session(database) as session, session.begin():
            barrier.wait(timeout=10)
            return accounts.set_state(
                session,
                item.account_id,
                state="paused",
                expected_revision=2,
                key=key(),
                test_scope=True,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        consumed, paused = pool.submit(consume), pool.submit(pause)
        assert consumed.result()["orders"] == []
        assert paused.result()["desired_state"] == "paused"
    with Session(database) as session:
        row = session.get(SimulationAccount, item.account_id)
        win = session.get(SimulationDecisionWindow, win_id)
        receipt = decision_receipts.find_no_trade(session, item.account_id, win.decision_close)
        assert row.revision == 3 and row.projection["account"]["desired_state"] == "paused"
        assert win.status == ("no_trade" if receipt is not None else "superseded")
        actual = accounts.read_account(session, item.account_id, test_scope=True)
        assert actual["orders"] == [] and actual["frozen_cash"] == "0"


@pytest.mark.parametrize("state", ["paused", "stopped", "archived"])
def test_no_trade_candidate_is_not_consumed_after_account_control_change(
    workspace, monkeypatch, state
):
    item = seed(workspace, monkeypatch)
    cash_target_due(workspace, item, monkeypatch)
    win = window(workspace, item)
    if state == "archived":
        accounts.set_state(
            workspace,
            item.account_id,
            state="paused",
            expected_revision=2,
            key=key(),
            test_scope=True,
        )
        accounts.set_archived(
            workspace,
            item.account_id,
            archived=True,
            expected_revision=3,
            key=key(),
            test_scope=True,
        )
    else:
        accounts.set_state(
            workspace, item.account_id, state=state, expected_revision=2, key=key(), test_scope=True
        )
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    result = dispatch(workspace, item, win)
    assert result["revision"] == before["revision"]
    assert result["state_hash"] == before["state_hash"]
    assert result["orders"] == [] and win.status == "superseded"
    assert decision_receipts.find_no_trade(workspace, item.account_id, win.decision_close) is None


@pytest.mark.parametrize("outcome", ["trade", "no_trade"])
def test_storage_rejects_consumed_projection_rewind_and_recheck_never_replans(
    workspace, monkeypatch, outcome
):
    item = seed(workspace, monkeypatch)
    if outcome == "trade":
        due(workspace, item, monkeypatch)
    else:
        cash_target_due(workspace, item, monkeypatch)
    win = window(workspace, item)
    original = dispatch(workspace, item, win)
    before = counts(workspace, item.account_id)
    # Current source history seals terminal projections. Do not disable its
    # triggers to manufacture a state that this database is required to reject.
    with pytest.raises(DBAPIError), workspace.begin_nested():
        win.status, win.reason_code = "waiting", None
        win.order_id = None
        win.next_check_at = item.clock.now + timedelta(minutes=15)
        workspace.flush()
    workspace.refresh(win)
    assert win.status == ("submitted" if outcome == "trade" else "no_trade")

    def forbidden(*_args, **_kwargs):
        pytest.fail("Consumed registered observations must not be planned again")

    monkeypatch.setattr(signals, "build_registered_decision", forbidden)
    monkeypatch.setattr(resume_gate, "evaluate_submission", forbidden)
    recovered = dispatch(workspace, item, win)
    assert recovered["orders"] == original["orders"]
    assert recovered["revision"] == original["revision"]
    assert recovered["state_hash"] == original["state_hash"]
    assert counts(workspace, item.account_id) == (before[0], before[1] + 1)
    assert win.status == ("submitted" if outcome == "trade" else "no_trade")
    if outcome == "trade":
        assert win.order_id == original["orders"][0]["id"]
    else:
        assert win.reason_code == "TARGET_ALREADY_MET" and win.order_id is None


@pytest.mark.parametrize("stage", ["insert", "after_writer", "finish", "advance", "after_advance"])
def test_no_trade_publication_failure_rolls_back_receipt_command_and_window(
    workspace, monkeypatch, stage
):
    item = seed(workspace, monkeypatch, extra_sessions=1)
    cash_target_due(workspace, item, monkeypatch)
    win = window(workspace, item)
    before = counts(workspace, item.account_id)
    original = decision_receipts.record_no_trade

    if stage == "after_writer":

        def delayed(*args, **kwargs):
            result = original(*args, **kwargs)
            item.clock.now = win.window_end
            return result

        monkeypatch.setattr(decision_receipts, "record_no_trade", delayed)
    elif stage == "after_advance":
        original_advance = accounts.decision_jobs.advance

        def delayed_advance(*args, **kwargs):
            result = original_advance(*args, **kwargs)
            item.clock.now = win.window_end
            return result

        monkeypatch.setattr(accounts.decision_jobs, "advance", delayed_advance)
    elif stage in ("finish", "advance"):

        def fail(*_args, **_kwargs):
            raise RuntimeError("offline no-trade publication fault")

        monkeypatch.setattr(accounts.decision_jobs, stage, fail)
    connection = workspace.connection()

    def fail_insert(_connection, _cursor, statement, _parameters, _context, _many):
        if stage == "insert" and statement.startswith("INSERT INTO decision_receipts"):
            raise RuntimeError("offline no-trade insertion fault")

    event.listen(connection, "before_cursor_execute", fail_insert)
    try:
        with pytest.raises((RuntimeError, accounts.AccountConflict)), workspace.begin_nested():
            dispatch(workspace, item, win)
    finally:
        event.remove(connection, "before_cursor_execute", fail_insert)
    assert counts(workspace, item.account_id) == before
    workspace.refresh(win)
    assert win.status == "waiting" and win.order_id is None
    assert decision_receipts.find_no_trade(workspace, item.account_id, win.decision_close) is None
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationDecisionWindow)
            .where(SimulationDecisionWindow.account_id == item.account_id)
        )
        == 1
    )
