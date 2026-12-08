"""Transactional independent benchmark creation in a dedicated TEST database."""
# ruff: noqa: F811

from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Barrier

import pytest
from benchmark_fixtures import key, prepare, seed
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import database, workspace  # noqa: F401

from laicai.execution import (
    accounts,
    benchmark_service,
    benchmark_sources,
    corporate_service,
    corporate_sources,
    evidence,
    kernel,
    readiness,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationConfirmationRun,
    SimulationFact,
)
from laicai.research.strategies import registry

pytestmark = pytest.mark.integration


def counts(session):
    return tuple(
        session.scalar(select(func.count()).select_from(kind))
        for kind in (
            SimulationAccount,
            SimulationBenchmarkPair,
            SimulationCommand,
            SimulationFact,
            SimulationConfirmationRun,
        )
    )


def test_first_buy_is_independent_of_a_nonbullish_strategy_and_replays(workspace, monkeypatch):
    monkeypatch.setattr(registry, "evaluate_snapshot", lambda *_: pytest.fail("strategy evaluated"))
    item = seed(workspace, monkeypatch)
    parent = accounts.read_account(workspace, item.strategy_account_id, test_scope=True)
    child = accounts.read_account(workspace, item.benchmark_account_id, test_scope=True)
    assert parent["orders"] == [] and parent["revision"] == 0
    assert child["revision"] == 1 and len(child["orders"]) == 1
    assert child["frozen_cash"] == child["cash"] == "100000"
    assert parent["created_at"] == child["created_at"]
    assert (
        child["orders"][0]["opens_at"] == item.result["benchmark_account"]["orders"][0]["opens_at"]
    )
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationConfirmationRun)
            .where(SimulationConfirmationRun.account_id == item.benchmark_account_id)
        )
        == 1
    )


def test_same_key_retry_returns_original_pair_and_conflict_cannot_create_another(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    before = counts(workspace)
    item.clock.now += timedelta(days=30)
    monkeypatch.setattr(benchmark_sources, "PROVIDERS", {})
    repeated = benchmark_service.open_experiment(
        workspace,
        release_id=item.release_id,
        initial_cash=item.initial_cash,
        rules=item.rules,
        key=item.key,
        test_scope=True,
    )
    assert repeated == item.result and counts(workspace) == before
    with pytest.raises(accounts.AccountConflict, match="IDEMPOTENCY_CONFLICT"):
        benchmark_service.open_experiment(
            workspace,
            release_id=item.release_id,
            initial_cash=item.initial_cash + 1,
            rules=item.rules,
            key=item.key,
            test_scope=True,
        )
    assert counts(workspace) == before


def test_expiry_after_creation_rolls_back_pair_both_accounts_and_financial_work(
    workspace, monkeypatch
):
    item = prepare(workspace, monkeypatch)
    before = counts(workspace)
    original = accounts._append

    def delayed(*args, **kwargs):
        result = original(*args, **kwargs)
        item.clock.now = item.calendar.sessions[-1].opens_at
        return result

    monkeypatch.setattr(accounts, "_append", delayed)
    with pytest.raises(accounts.AccountConflict, match="BENCHMARK_INITIAL_WINDOW_EXPIRED"):
        benchmark_service.open_experiment(
            workspace,
            release_id=item.release_id,
            initial_cash=item.initial_cash,
            rules=item.rules,
            key=item.key,
            test_scope=True,
        )
    assert counts(workspace) == before


def test_parent_pause_does_not_cancel_benchmark_and_missing_action_source_blocks_confirmation(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    accounts.set_state(
        workspace,
        item.strategy_account_id,
        state="paused",
        expected_revision=0,
        key=key(),
        test_scope=True,
    )
    child = accounts.read_account(workspace, item.benchmark_account_id, test_scope=True)
    assert child["orders"][0]["status"] == "accepted" and child["frozen_cash"] == "100000"
    item.clock.now = item.closes_at
    monkeypatch.setattr(corporate_sources, "PROVIDERS", {})
    before = counts(workspace)
    with pytest.raises(accounts.AccountConflict, match="CORPORATE_EVIDENCE_MISSING"):
        accounts.confirm_order(
            workspace,
            item.benchmark_account_id,
            order_id=child["orders"][0]["id"],
            evidence_id=None,
            key=key(),
            test_scope=True,
        )
    assert counts(workspace) == before


@pytest.mark.parametrize(
    "operation", ["state", "cancel", "archive", "submit", "scheduled", "resume"]
)
def test_strategy_control_paths_reject_benchmark_role(workspace, monkeypatch, operation):
    item = seed(workspace, monkeypatch)
    arguments = {"key": key(), "test_scope": True}
    with pytest.raises(accounts.AccountConflict, match="BENCHMARK_CONTROL_FORBIDDEN"):
        if operation == "state":
            accounts.set_state(
                workspace,
                item.benchmark_account_id,
                state="paused",
                expected_revision=1,
                **arguments,
            )
        elif operation == "cancel":
            accounts.cancel_order(
                workspace,
                item.benchmark_account_id,
                order_id="any",
                expected_revision=1,
                **arguments,
            )
        elif operation == "archive":
            accounts.set_archived(
                workspace,
                item.benchmark_account_id,
                archived=True,
                expected_revision=1,
                **arguments,
            )
        elif operation == "submit":
            accounts.submit_snapshot(
                workspace,
                item.benchmark_account_id,
                snapshot_id=item.snapshot_id,
                calendar=item.calendar,
                expected_revision=1,
                **arguments,
            )
        elif operation == "scheduled":
            accounts.submit_scheduled(
                workspace, item.benchmark_account_id, window_id="any", **arguments
            )
        else:
            accounts.resume_account(
                workspace,
                item.benchmark_account_id,
                expected_revision=1,
                check_id="a" * 64,
                **arguments,
            )


def test_pending_original_open_then_partial_fill_dividend_and_split_do_not_reinvest(
    workspace, monkeypatch
):
    from corporate_fixtures import install

    item = seed(workspace, monkeypatch)
    item.clock.now = item.closes_at
    item.actions = ()
    install(item, monkeypatch)
    child = accounts.read_account(workspace, item.benchmark_account_id, test_scope=True)
    order_id = child["orders"][0]["id"]
    pending = accounts.confirm_order(
        workspace,
        item.benchmark_account_id,
        order_id=order_id,
        evidence_id=None,
        key=key(),
        test_scope=True,
    )
    assert pending["orders"][0]["status"] == "pending" and pending["frozen_cash"] == "100000"
    item.clock.now += timedelta(minutes=1)
    monkeypatch.setattr(evidence, "utc_now", lambda: item.clock.now)
    receipt = evidence.register_evidence(
        workspace,
        kernel.OpenEvidence(
            "late-original",
            item.instrument_id,
            item.opens_at,
            item.opens_at,
            "tradable",
            Decimal("100"),
        ),
        test_scope=True,
    )
    filled = accounts.confirm_order(
        workspace,
        item.benchmark_account_id,
        order_id=order_id,
        evidence_id=receipt.id,
        key=key(),
        test_scope=True,
    )
    assert filled["orders"][0]["status"] == "partial_cancelled"
    assert filled["cash"] == "79980" and filled["frozen_cash"] == "0"
    item.actions = (
        kernel.Dividend(
            "dividend",
            item.instrument_id,
            "CNY",
            item.opens_at + timedelta(hours=1),
            item.opens_at + timedelta(hours=2),
            item.opens_at + timedelta(hours=3),
            item.opens_at - timedelta(days=1),
            Decimal("1"),
            Decimal("0.1"),
            Decimal("0.01"),
        ),
        readiness.SplitEvent(
            "split",
            item.instrument_id,
            "CNY",
            item.opens_at + timedelta(hours=4),
            item.opens_at - timedelta(days=1),
            Decimal("2"),
        ),
    )
    install(item, monkeypatch)
    monkeypatch.setattr(corporate_service, "utc_now", lambda: item.clock.now)
    for _ in range(5):
        result = corporate_service.refresh(workspace, item.benchmark_account_id, test_scope=True)
        if not result["more_due"]:
            break
    after = accounts.read_account(workspace, item.benchmark_account_id, test_scope=True)
    assert after["cash"] == "80160" and after["fees"] == "20"
    assert after["positions"][0]["quantity"] == "400" and after["positions"][0]["cost"] == "20020"
    assert len(after["orders"]) == 1
    assert (
        accounts.read_account(workspace, item.strategy_account_id, test_scope=True)["cash"]
        == "100000"
    )


def test_concurrent_same_key_creates_exactly_one_independent_pair(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = prepare(session, monkeypatch)
    barrier = Barrier(2)

    def create():
        with Session(database) as session, session.begin():
            barrier.wait(timeout=10)
            return benchmark_service.open_experiment(
                session,
                release_id=item.release_id,
                initial_cash=item.initial_cash,
                rules=item.rules,
                key=item.key,
                test_scope=True,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(create), pool.submit(create)]
        responses = [future.result(timeout=20) for future in futures]
    assert responses[0] == responses[1]
    with Session(database) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationAccount)
                .where(SimulationAccount.release_id == item.release_id)
            )
            == 2
        )
        result = responses[0]
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationFact)
                .where(SimulationFact.account_id == result["benchmark_account"]["id"])
            )
            == 1
        )
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationConfirmationRun)
                .where(SimulationConfirmationRun.account_id == result["benchmark_account"]["id"])
            )
            == 1
        )


def test_false_test_scope_is_rejected_even_for_idempotent_retry(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    with pytest.raises(accounts.AccountConflict, match="SIMULATION_MODE_IDENTITY_MISMATCH"):
        benchmark_service.open_experiment(
            workspace,
            release_id=item.release_id,
            initial_cash=item.initial_cash,
            rules=item.rules,
            key=item.key,
            test_scope=False,
        )


def test_read_validation_detects_changed_plan_and_second_submission(workspace, monkeypatch):
    from copy import deepcopy
    from types import SimpleNamespace

    from laicai.execution import replay

    item = seed(workspace, monkeypatch)
    pair = workspace.get(SimulationBenchmarkPair, item.pair_id)
    strategy_row = workspace.get(SimulationAccount, item.strategy_account_id)
    benchmark_row = workspace.get(SimulationAccount, item.benchmark_account_id)
    facts = list(
        workspace.scalars(
            select(SimulationFact)
            .where(SimulationFact.account_id == item.benchmark_account_id)
            .order_by(SimulationFact.sequence)
        )
    )
    with pytest.raises(accounts.AccountConflict, match="BENCHMARK_PAIR_INVALID"):
        benchmark_service.verify_pair(pair, strategy_row, benchmark_row, facts + facts)
    copied = SimpleNamespace(
        **{
            name: deepcopy(getattr(pair, name))
            for name in (
                "id",
                "strategy_account_id",
                "benchmark_account_id",
                "created_at",
                "policy",
                "policy_hash",
            )
        }
    )
    copied.policy["plan"]["quantity"] = "10000"
    copied.policy_hash = replay.digest(copied.policy)
    with pytest.raises(accounts.AccountConflict, match="BENCHMARK_PAIR_INVALID"):
        benchmark_service.verify_pair(copied, strategy_row, benchmark_row, facts)
