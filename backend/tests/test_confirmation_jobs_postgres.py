"""Committed, UUID-owned synthetic confirmation runs in an isolated PostgreSQL database."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import database as database  # noqa: F401
from test_execution_accounts_postgres import key, seed, submit

from laicai.execution import accounts, evidence, kernel
from laicai.execution import confirmation_jobs as jobs
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
    SimulationFact,
)
from laicai.platform.config import Settings
from laicai.platform.tasks import create_task_app

pytestmark = pytest.mark.integration


@pytest.fixture
def job_env(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
        result = submit(session, item)
        item.order = result["orders"][0]
        run = session.scalar(
            select(SimulationConfirmationRun).where(
                SimulationConfirmationRun.account_id == item.account_id
            )
        )
        item.run_id = run.id
        item.due_at = run.due_at
    monkeypatch.setattr(jobs, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(evidence, "utc_now", lambda: item.clock.now)
    settings = Settings(database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]))
    task = create_task_app(settings, synchronous=True).tasks["simulation.confirm"]
    item.clock.now = item.due_at
    yield database, task, item
    # Retain immutable financial history. Test-owned unfinished delivery records
    # become terminal so another test or worker cannot accidentally execute them.
    with Session(database) as session, session.begin():
        run = session.get(SimulationConfirmationRun, item.run_id, with_for_update=True)
        if run.status not in ("succeeded", "failed"):
            run.status, run.reason_code = "failed", "TEST_FINISHED"
            run.lease_until = run.next_attempt_at = None


def read(job_env):
    engine, _, item = job_env
    with Session(engine) as session:
        run = session.get(SimulationConfirmationRun, item.run_id)
        result = accounts.read_account(session, item.account_id, test_scope=True)
        return run, result


def enqueue(job_env):
    engine, task, item = job_env
    jobs.scan(engine, task)
    with Session(engine) as session:
        run = session.get(SimulationConfirmationRun, item.run_id)
        assert run.status == "queued"
        return run.id, run.attempt, run.token


def receipt(job_env, *, state="tradable", price="100"):
    engine, _, item = job_env
    with Session(engine) as session, session.begin():
        return evidence.register_evidence(
            session,
            kernel.OpenEvidence(
                key(),
                item.instrument_id,
                datetime.fromisoformat(item.order["opens_at"]),
                item.clock.now,
                state,
                Decimal(price) if price is not None else None,
            ),
            test_scope=True,
        ).id


def facts(job_env):
    with Session(job_env[0]) as session:
        return session.scalar(
            select(func.count())
            .select_from(SimulationFact)
            .where(SimulationFact.account_id == job_env[2].account_id)
        )


def test_submit_has_one_durable_intent_and_idempotent_registration(job_env):
    engine, _, item = job_env
    with Session(engine) as session, session.begin():
        run = session.get(SimulationConfirmationRun, item.run_id)
        again = jobs.register_intent(
            session,
            account_id=item.account_id,
            order_id=item.order["id"],
            submit_fact_id=run.submit_fact_id,
            due_at=run.due_at,
            now=run.created_at,
        )
        assert again.id == run.id and run.status == "waiting" and run.attempt == 0
        assert run.due_at == datetime.fromisoformat(item.order["confirmation_due_at"])
        with pytest.raises(jobs.ConfirmationRejected, match="INTENT_MISMATCH"):
            jobs.register_intent(
                session,
                account_id=item.account_id,
                order_id=item.order["id"],
                submit_fact_id=run.submit_fact_id,
                due_at=run.due_at + timedelta(seconds=1),
                now=run.created_at,
            )


def test_register_intent_failure_rolls_back_entire_order_transaction(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)

    def fail_registration(*_args, **_kwargs):
        raise RuntimeError("injected intent persistence failure")

    monkeypatch.setattr(jobs, "register_intent", fail_registration)
    with pytest.raises(RuntimeError, match="intent persistence failure"):
        with Session(database) as session, session.begin():
            submit(session, item)
    with Session(database) as session:
        result = accounts.read_account(session, item.account_id, test_scope=True)
        assert result["revision"] == 0 and result["orders"] == []
        assert result["frozen_cash"] == "0" and result["available_cash"] == "100000"
        for model in (SimulationFact, SimulationConfirmationRun):
            assert (
                session.scalar(
                    select(func.count())
                    .select_from(model)
                    .where(model.account_id == item.account_id)
                )
                == 0
            )
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationCommand)
                .where(SimulationCommand.account_id == item.account_id)
            )
            == 1
        )  # only the original account opening


@pytest.mark.parametrize(
    "field", ["account_id", "order_id", "submit_fact_id", "due_at", "created_at"]
)
def test_confirmation_binding_cannot_be_rewritten(job_env, field):
    engine, _, item = job_env
    value = item.due_at + timedelta(seconds=1) if field.endswith("_at") else key()[-32:]
    with Session(engine) as session, session.begin():
        with pytest.raises(DBAPIError, match="binding is immutable"):
            with session.begin_nested():
                session.execute(
                    update(SimulationConfirmationRun)
                    .where(SimulationConfirmationRun.id == item.run_id)
                    .values(**{field: value})
                )
        with pytest.raises(DBAPIError, match="cannot be deleted"):
            with session.begin_nested():
                session.execute(
                    delete(SimulationConfirmationRun).where(
                        SimulationConfirmationRun.id == item.run_id
                    )
                )


def test_no_early_delivery_and_duplicate_scans_do_not_duplicate_attempt(job_env):
    engine, task, item = job_env
    item.clock.now = item.due_at - timedelta(microseconds=1)
    jobs.scan(engine, task)
    assert read(job_env)[0].status == "waiting"
    item.clock.now = item.due_at
    ticket = enqueue(job_env)
    jobs.scan(engine, task)
    run, account = read(job_env)
    assert run.attempt == ticket[1] == 1 and account["revision"] == 1


def test_queue_failure_rolls_back_run_attempt_and_actual_queue_insert(job_env):
    engine, task, item = job_env

    class BrokenTask:
        def configure(self, **kwargs):
            self.configured = task.configure(**kwargs)
            return self

        def defer(self, **kwargs):
            self.configured.defer(**kwargs)
            raise RuntimeError("failure after real transactional enqueue")

    with Session(engine) as session:
        before = session.scalar(text("SELECT count(*) FROM procrastinate_jobs"))
    with pytest.raises(RuntimeError, match="transactional enqueue"):
        jobs.scan(engine, BrokenTask())
    run, _ = read(job_env)
    assert run.status == "waiting" and run.attempt == 0
    with Session(engine) as session:
        assert session.scalar(text("SELECT count(*) FROM procrastinate_jobs")) == before
        assert session.get(SimulationConfirmationAttempt, (item.run_id, 1)) is None


def test_missing_evidence_keeps_money_and_rechecks_without_growing_facts(job_env):
    engine, _, item = job_env
    for index in range(5):
        ticket = enqueue(job_env)
        jobs.execute(engine, *ticket)
        run, account = read(job_env)
        assert run.status == "waiting_evidence" and run.attempt == index + 1
        assert account["orders"][0]["status"] == "pending"
        assert account["cash"] == "100000" and account["frozen_cash"] == "90000"
        assert account["revision"] == 2 and facts(job_env) == 2
        assert run.next_attempt_at == item.clock.now + jobs.EVIDENCE_RETRY
        item.clock.now = run.next_attempt_at
    receipt(job_env)
    jobs.execute(engine, *enqueue(job_env))
    assert read(job_env)[0].status == "succeeded"


def test_explicit_opening_partially_fills_and_correction_cannot_rewrite(job_env):
    engine, _, item = job_env
    proof = receipt(job_env)
    ticket = enqueue(job_env)
    jobs.execute(engine, *ticket)
    run, account = read(job_env)
    assert run.status == "succeeded" and run.last_evidence_id == proof
    assert account["orders"][0]["status"] == "partial_cancelled"
    assert account["orders"][0]["filled_quantity"] == "200"
    assert account["frozen_cash"] == "0" and account["cash"] == "79980"
    revision, state_hash = account["revision"], account["state_hash"]
    item.clock.now += timedelta(minutes=1)
    receipt(job_env, price="90")
    jobs.execute(engine, *ticket)
    assert read(job_env)[1]["state_hash"] == state_hash
    assert read(job_env)[1]["revision"] == revision


@pytest.mark.parametrize("state", ["suspended", "zero_volume", "price_limit_blocked"])
def test_explicit_nontradable_is_terminal_zero_fill_and_releases_only_reservation(job_env, state):
    engine, _, _ = job_env
    receipt(job_env, state=state, price=None)
    jobs.execute(engine, *enqueue(job_env))
    run, account = read(job_env)
    assert run.status == "succeeded"
    assert account["orders"][0]["status"] == "cancelled"
    assert account["orders"][0]["reason"] == state
    assert account["cash"] == "100000" and account["frozen_cash"] == "0"


def test_cancelled_order_delivery_succeeds_without_financial_fact(job_env):
    engine, _, item = job_env
    item.clock.now = datetime.fromisoformat(item.order["submitted_at"]) + timedelta(seconds=1)
    with Session(engine) as session, session.begin():
        cancelled = accounts.cancel_order(
            session,
            item.account_id,
            order_id=item.order["id"],
            expected_revision=1,
            key=key(),
            test_scope=True,
        )
    item.clock.now = item.due_at
    jobs.execute(engine, *enqueue(job_env))
    run, account = read(job_env)
    assert run.status == "succeeded" and account["revision"] == cancelled["revision"]
    assert facts(job_env) == 2 and account["frozen_cash"] == "0"


def test_stale_delivery_is_fenced_after_lease_recovery(job_env):
    engine, _, item = job_env
    stale = enqueue(job_env)
    assert jobs.claim(engine, *stale)
    item.clock.now += jobs.LEASE
    current = enqueue(job_env)
    assert current[1] == stale[1] + 1 and current[2] != stale[2]
    receipt(job_env)
    assert jobs.publish(engine, *stale, None) is False
    jobs.execute(engine, *current)
    assert read(job_env)[0].status == "succeeded"
    with Session(engine) as session:
        assert (
            session.get(SimulationConfirmationAttempt, (item.run_id, stale[1])).status == "expired"
        )


def test_account_lock_wait_crossing_lease_cannot_book_cash(job_env, monkeypatch):
    engine, _, item = job_env
    proof = receipt(job_env)
    ticket = enqueue(job_env)
    assert jobs.claim(engine, *ticket)
    original = accounts._row

    def delayed_row(session, account_id):
        result = original(session, account_id)
        item.clock.now += jobs.LEASE
        return result

    with monkeypatch.context() as patch:
        patch.setattr(accounts, "_row", delayed_row)
        with pytest.raises(jobs.StaleAttempt):
            jobs.publish(engine, *ticket, proof)
    run, account = read(job_env)
    assert run.status == "running" and account["revision"] == 1
    assert account["frozen_cash"] == "90000" and facts(job_env) == 1


def test_expiry_after_financial_append_rolls_back_facts_commands_and_projection(
    job_env, monkeypatch
):
    engine, _, item = job_env
    proof = receipt(job_env)
    ticket = enqueue(job_env)
    assert jobs.claim(engine, *ticket)
    original_time = jobs._time

    def expires_at_commit(value=None, *, after=None):
        if after is not None:
            item.clock.now += jobs.LEASE
        return original_time(value, after=after)

    with monkeypatch.context() as patch:
        patch.setattr(jobs, "_time", expires_at_commit)
        with pytest.raises(jobs.StaleAttempt):
            jobs.publish(engine, *ticket, proof)
    run, result = read(job_env)
    assert run.status == "running" and run.last_evidence_id is None
    assert result["revision"] == 1 and result["frozen_cash"] == "90000"
    assert result["orders"][0]["status"] == "accepted" and facts(job_env) == 1
    with Session(engine) as session:
        assert session.get(SimulationCommand, f"confirm:{item.run_id}:1") is None
        assert session.get(SimulationAccount, item.account_id).revision == 1
        assert session.get(SimulationConfirmationAttempt, (item.run_id, 1)).status == "running"


def test_transport_failures_are_bounded_and_never_release_money(job_env):
    engine, task, item = job_env
    for index in range(3):
        ticket = enqueue(job_env)
        jobs.fail_attempt(engine, *ticket, "TRANSPORT_FAILED", retryable=True)
        run, account = read(job_env)
        assert run.status == ("retry_wait" if index < 2 else "failed")
        assert account["revision"] == 1 and account["frozen_cash"] == "90000"
        if index < 2:
            item.clock.now = run.next_attempt_at
    item.clock.now += timedelta(days=1)
    jobs.scan(engine, task)
    assert read(job_env)[0].attempt == 3


def test_missing_evidence_resets_transport_failure_streak(job_env):
    engine, _, item = job_env
    jobs.fail_attempt(engine, *enqueue(job_env), "TRANSIENT", retryable=True)
    item.clock.now = read(job_env)[0].next_attempt_at
    jobs.execute(engine, *enqueue(job_env))
    item.clock.now = read(job_env)[0].next_attempt_at
    for index in range(3):
        jobs.fail_attempt(engine, *enqueue(job_env), "TRANSIENT", retryable=True)
        run, _ = read(job_env)
        assert run.status == ("retry_wait" if index < 2 else "failed")
        if index < 2:
            item.clock.now = run.next_attempt_at
    assert run.attempt == 5


def test_competing_scanners_enqueue_one_current_attempt(job_env):
    engine, task, item = job_env
    with ThreadPoolExecutor(max_workers=2) as workers:
        list(workers.map(lambda _: jobs.scan(engine, task), range(2)))
    run, _ = read(job_env)
    assert run.attempt == 1 and run.status == "queued"
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationConfirmationAttempt)
                .where(SimulationConfirmationAttempt.run_id == item.run_id)
            )
            == 1
        )


def test_frozen_environment_failure_is_terminal_without_financial_fact(job_env, monkeypatch):
    engine, _, item = job_env
    ticket = enqueue(job_env)

    def incompatible():
        raise accounts.AccountConflict("LOADED_ARTIFACT_MISMATCH")

    with monkeypatch.context() as patch:
        patch.setattr(accounts, "environment_manifest", incompatible)
        jobs.execute(engine, *ticket)
    run, account = read(job_env)
    assert run.status == "failed" and run.reason_code == "LOADED_ARTIFACT_MISMATCH"
    assert account["revision"] == 1 and account["frozen_cash"] == "90000"
    with Session(engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationCommand)
                .where(
                    SimulationCommand.account_id == item.account_id,
                    SimulationCommand.operation == "confirm",
                )
            )
            == 0
        )
