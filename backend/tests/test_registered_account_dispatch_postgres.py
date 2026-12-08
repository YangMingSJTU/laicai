"""Registered-result to account dispatch through real isolated PostgreSQL transactions.

Publication uses the normal in-process research jobs, not a Worker or fabricated
successful receipts. Tests never connect a real identity or approve real trading.
"""

from copy import deepcopy
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from resume_account_fixtures import (
    approve,
    key,
    publish,
    publish_market,
    publish_registered,
    seed,
)
from sqlalchemy import event, func, select
from test_execution_accounts_postgres import database, workspace
from test_resume_accounts_postgres import dispatch, resume, window

from laicai.execution import account_exports, accounts, signals
from laicai.execution.models import (
    SimulationAccount,
    SimulationConfirmationRun,
    SimulationDecisionWindow,
    SimulationFact,
)
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.research.strategies import service as strategies
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
)

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def financial_state(session, item):
    """Commands/diagnostics may advance; financial facts and balances must not."""
    row = session.get(SimulationAccount, item.account_id)
    session.refresh(row)
    return (
        row.revision,
        row.state_hash,
        deepcopy(row.projection),
        session.scalar(
            select(func.count())
            .select_from(SimulationFact)
            .where(SimulationFact.account_id == item.account_id)
        ),
        session.scalar(
            select(func.count())
            .select_from(SimulationConfirmationRun)
            .where(SimulationConfirmationRun.account_id == item.account_id)
        ),
    )


def peer_release(session, item):
    base = session.get(StrategyRelease, item.release_id)
    config = StrategyConfig.model_validate({**base.config, "name": "另一个独立 TEST 发布 " + key()})
    draft = strategies.create_draft(session, CreateDraft(config=config, idempotency_key=key()))
    strategies.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
    )
    release = strategies.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
    )
    strategies.change_instance(
        session,
        release["id"],
        InstanceCommand(expected_revision=1, idempotency_key=key(), desired_state="running"),
    )
    return release["id"]


def due_clock(item, monkeypatch):
    item.clock.now = item.batch.cutoff + timedelta(seconds=2)
    approve(item, monkeypatch)


def test_market_seal_alone_never_falls_back_to_recomputed_submission(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    publish_market(workspace, item)
    due_clock(item, monkeypatch)
    before = financial_state(workspace, item)

    def forbid_manual_adapter(*_args, **_kwargs):
        pytest.fail("Scheduled dispatch must not fall back to the manual TEST adapter")

    monkeypatch.setattr(signals, "build_submission", forbid_manual_adapter)
    result = dispatch(workspace, item)
    win = window(workspace, item)
    assert result["orders"] == [] and result["frozen_cash"] == "0"
    assert financial_state(workspace, item) == before
    assert win.status == "waiting_input"
    assert win.reason_code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    assert win.next_check_at == item.clock.now + timedelta(minutes=15)


@pytest.mark.parametrize("case", ["initialization", "another_release"])
def test_only_bound_release_formal_facts_are_candidates(workspace, monkeypatch, case):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    source = publish_market(workspace, item)
    if case == "initialization":
        release = workspace.get(StrategyRelease, item.release_id)
        deadline = StrategyConfig.model_validate(release.config).timing.deadline_minutes
        observed = publish_registered(
            workspace,
            item,
            source,
            generated_at=item.close + timedelta(minutes=deadline, microseconds=1),
        )
        assert observed.kind == "initialization"
    else:
        observed = publish_registered(
            workspace, item, source, release_id=peer_release(workspace, item)
        )
        assert observed.release_id != item.release_id and observed.kind == "formal"
    due_clock(item, monkeypatch)
    before = financial_state(workspace, item)
    result = dispatch(workspace, item)
    assert result["orders"] == []
    assert financial_state(workspace, item) == before
    assert window(workspace, item).reason_code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED"


@pytest.mark.parametrize("boundary", ["before_generation", "before_recording"])
def test_future_registered_receipt_cannot_trade(workspace, monkeypatch, boundary):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    source = publish_market(workspace, item)
    observed = publish_registered(workspace, item, source)
    item.clock.now = (
        observed.generated_at - timedelta(microseconds=1)
        if boundary == "before_generation"
        else observed.recorded_at - timedelta(microseconds=1)
    )
    approve(item, monkeypatch)
    before = financial_state(workspace, item)
    result = dispatch(workspace, item)
    assert result["orders"] == [] and result["frozen_cash"] == "0"
    assert financial_state(workspace, item) == before
    win = window(workspace, item)
    assert win.status in ("waiting_input", "blocked")
    assert win.reason_code and "REGISTERED" in win.reason_code


def test_observation_validity_does_not_extend_original_order_deadline(workspace, monkeypatch):
    # Keep future coverage complete, so the missed original opportunity retains
    # its own reason instead of the unrelated NEXT_COVERAGE_MISSING diagnostic.
    item = seed(workspace, monkeypatch, extra_sessions=1)
    resume(workspace, item)
    source = publish_market(workspace, item)
    observed = publish_registered(workspace, item, source)
    win = window(workspace, item)
    assert observed.valid_until > win.window_end
    item.clock.now = win.window_end
    approve(item, monkeypatch)
    before = financial_state(workspace, item)
    result = dispatch(workspace, item, win)
    assert result["orders"] == [] and win.status == "missed"
    assert win.reason_code == "DECISION_WINDOW_EXPIRED"
    assert financial_state(workspace, item) == before


def test_expired_registered_result_never_moves_to_a_later_open(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    source = publish_market(workspace, item)
    observed = publish_registered(workspace, item, source)
    win = window(workspace, item)
    original_open = win.opens_at
    item.clock.now = observed.valid_until
    before = financial_state(workspace, item)
    result = dispatch(workspace, item, win)
    assert result["orders"] == [] and win.status == "missed"
    assert win.opens_at == original_open and win.order_id is None
    assert financial_state(workspace, item) == before


def test_research_pause_does_not_revoke_an_already_published_formal_fact(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    publish(workspace, item)
    due_clock(item, monkeypatch)
    observed = workspace.get(StrategyObservation, item.registered_observation_id)
    instance = workspace.get(StrategyInstance, item.release_id)
    strategies.change_instance(
        workspace,
        item.release_id,
        InstanceCommand(
            expected_revision=instance.revision, idempotency_key=key(), desired_state="paused"
        ),
    )
    assert instance.revision > observed.instance_revision
    result = dispatch(workspace, item)
    assert len(result["orders"]) == 1 and result["frozen_cash"] == "90000"
    assert workspace.get(StrategyInstance, item.release_id).desired_state == "paused"


def test_account_pause_does_reject_a_published_formal_fact(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    publish(workspace, item)
    due_clock(item, monkeypatch)
    accounts.set_state(
        workspace, item.account_id, state="paused", expected_revision=2, key=key(), test_scope=True
    )
    before = financial_state(workspace, item)
    result = dispatch(workspace, item)
    assert result["orders"] == []
    assert financial_state(workspace, item) == before
    assert window(workspace, item).status == "superseded"


def test_new_resume_cannot_reuse_previous_epoch_registered_result(workspace, monkeypatch):
    item = seed(workspace, monkeypatch, extra_sessions=2)
    resume(workspace, item)
    publish(workspace, item)
    due_clock(item, monkeypatch)
    old_window = window(workspace, item)
    observed = workspace.get(StrategyObservation, item.registered_observation_id)
    accounts.set_state(
        workspace, item.account_id, state="paused", expected_revision=2, key=key(), test_scope=True
    )
    item.clock.now += timedelta(seconds=1)
    approve(item, monkeypatch)
    resumed = resume(workspace, item)
    assert resumed["desired_state"] == "running"
    following = workspace.scalar(
        select(SimulationDecisionWindow)
        .where(
            SimulationDecisionWindow.account_id == item.account_id,
            SimulationDecisionWindow.id != old_window.id,
        )
        .order_by(SimulationDecisionWindow.decision_close)
    )
    assert following.decision_close > observed.generated_at
    before = financial_state(workspace, item)
    assert dispatch(workspace, item, old_window)["orders"] == []
    assert old_window.status == "superseded"
    item.clock.now = following.window_start
    approve(item, monkeypatch)
    assert dispatch(workspace, item, following)["orders"] == []
    assert following.reason_code == "REGISTERED_FORMAL_OBSERVATION_REQUIRED"
    assert financial_state(workspace, item) == before


def test_successful_registered_dispatch_binds_exact_receipt_and_confirmation(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    publish(workspace, item)
    due_clock(item, monkeypatch)
    observed = workspace.get(StrategyObservation, item.registered_observation_id)
    run = workspace.get(ResearchRun, observed.run_id)
    attempt = workspace.get(ResearchAttempt, (observed.run_id, observed.attempt))
    assert run.status == attempt.status == "succeeded"
    assert run.request["release_id"] == item.release_id
    assert attempt.finished_at == observed.recorded_at
    result = dispatch(workspace, item)
    fact = workspace.scalar(
        select(SimulationFact).where(
            SimulationFact.account_id == item.account_id, SimulationFact.operation == "submit"
        )
    )
    provenance = fact.payload["provenance"]
    assert provenance["kind"] == "registered_formal_fixture_submission"
    assert provenance["registered_observation"]["id"] == observed.id
    assert provenance["observation_id"] == observed.source_observation_id
    assert provenance["snapshot_id"] == observed.snapshot_id
    assert provenance["release_id"] == observed.release_id
    assert Decimal(provenance["target_weight"]) == Decimal("0.9")
    assert provenance["direction"] == observed.direction
    assert datetime.fromisoformat(provenance["source_observed_at"]) <= observed.generated_at
    confirmation = workspace.scalar(
        select(SimulationConfirmationRun).where(
            SimulationConfirmationRun.account_id == item.account_id
        )
    )
    assert confirmation.submit_fact_id == fact.id
    assert confirmation.order_id == result["orders"][0]["id"]
    assert confirmation.status == "waiting"
    assert confirmation.created_at == fact.processed_at
    assert confirmation.due_at == window(workspace, item).execution_closes_at
    before = financial_state(workspace, item)
    assert dispatch(workspace, item)["orders"] == result["orders"]
    assert financial_state(workspace, item) == before


def test_frozen_history_ignores_later_research_job_projection_changes(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    resume(workspace, item)
    publish(workspace, item)
    due_clock(item, monkeypatch)
    accepted = dispatch(workspace, item)
    before = accounts.read_account(workspace, item.account_id, test_scope=True)
    original = account_exports.load(
        workspace, item.account_id, scope="fixture", expected_revision=accepted["revision"]
    )
    exported = {
        format: account_exports.render(original, format).content for format in ("json", "csv")
    }
    observed = workspace.get(StrategyObservation, item.registered_observation_id)
    run_id, attempt_number = observed.run_id, observed.attempt
    run = workspace.get(ResearchRun, run_id)
    attempt = workspace.get(ResearchAttempt, (run_id, attempt_number))
    assert run.status == attempt.status == "succeeded"
    run.status = attempt.status = "failed"
    run.reason_code = attempt.reason_code = "LATER_TEST_DIAGNOSTIC"
    run.updated_at = attempt.finished_at = item.clock.now + timedelta(minutes=1)
    workspace.flush()
    # Remove ORM cache as an alternate explanation for ignoring the changed rows.
    workspace.expire_all()
    statements = []

    def trace(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)
        lowered = statement.lower()
        if lowered.lstrip().startswith("select"):
            assert "from research_runs" not in lowered
            assert "from research_attempts" not in lowered

    connection = workspace.connection()
    event.listen(connection, "before_cursor_execute", trace)
    try:
        after = accounts.read_account(workspace, item.account_id, test_scope=True)
        reloaded = account_exports.load(
            workspace, item.account_id, scope="fixture", expected_revision=accepted["revision"]
        )
        assert after == before and reloaded == original
        for format in ("json", "csv"):
            assert account_exports.render(reloaded, format).content == exported[format]
    finally:
        event.remove(connection, "before_cursor_execute", trace)
    assert any("from simulation_facts" in statement.lower() for statement in statements)
    assert workspace.get(ResearchRun, run_id).status == "failed"
    assert workspace.get(ResearchAttempt, (run_id, attempt_number)).status == "failed"
    references = reloaded["source_refs"]
    assert any(
        reference["registered_observation_id"] == item.registered_observation_id
        for reference in references
    )
