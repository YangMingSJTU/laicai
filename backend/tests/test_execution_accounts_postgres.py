"""Real PG transactions for fictional forward accounts, never personal data.

Ordinary cases roll back. Concurrent cases retain UUID-owned immutable histories
in the explicitly configured test database; they never disable history triggers.
"""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from threading import Barrier, Event
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event, func, select, text, update
from sqlalchemy.orm import Session
from test_snapshot_pipeline import make_batch

from laicai.execution import accounts, confirmation_jobs, evidence, kernel, replay, signals
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.main import create_app
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

pytestmark = pytest.mark.integration
D = Decimal


def key():
    return "account-test-" + uuid4().hex


def rules():
    return kernel.Rules(
        currency="CNY",
        lot_size=D("100"),
        tick_size=D("0.01"),
        buy_fee_rate=D("0.001"),
        sell_fee_rate=D("0.001"),
        minimum_fee=D("0"),
        buy_tax_rate=D("0"),
        sell_tax_rate=D("0"),
        slippage_bps=D("0"),
        money_quantum=D("0.01"),
        participation=D("0.1"),
        cash_buffer=D("0"),
    )


@pytest.fixture
def database():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    engine = create_database_engine(Settings(database_url=SecretStr(url)))
    assert "test" in engine.url.database.lower().split("_")
    with engine.connect() as conn:
        assert conn.scalar(text("SELECT current_database()")) == engine.url.database
    assert database_health(engine).status == "ready"
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def workspace(database):
    with database.connect() as connection:
        transaction = connection.begin()
        with Session(connection, expire_on_commit=False) as session:
            try:
                yield session
            finally:
                transaction.rollback()


def seed(session, monkeypatch, *, kind="formal"):
    token = uuid4().hex.upper()
    identity = candidate_instrument().model_copy(
        update={
            "id": "TEST:" + token,
            "symbol": token,
            "venue": "TEST",
            "timezone": "UTC",
            "name": "合成账户事务验收",
            "verification_status": "fixture",
        }
    )
    session.add(Instrument(**identity.model_dump(mode="json")))
    session.flush()
    config = StrategyConfig.model_validate(
        {
            **strategies.templates()[0]["default_config"],
            "instrument_ids": [identity.id],
        }
    )
    draft = strategies.create_draft(session, CreateDraft(config=config, idempotency_key=key()))
    strategies.validate_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
    )
    release = strategies.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
    )
    batch = make_batch(identity.id)
    cutoff = (datetime.now(UTC) + timedelta(days=1)).replace(
        hour=23, minute=30, second=0, microsecond=0
    )
    delta = cutoff - batch.cutoff
    days = cutoff.date() - batch.cutoff.date()
    calendar = batch.calendar.model_copy(
        update={
            "timezone": "UTC",
            "covered_start": batch.calendar.covered_start + days,
            "covered_end": batch.calendar.covered_end + days,
            "as_of": batch.calendar.as_of + delta,
            "sessions": tuple(
                item.model_copy(
                    update={
                        "trading_date": item.trading_date + days,
                        "close_at": item.close_at + delta,
                    }
                )
                for item in batch.calendar.sessions
            ),
        }
    )
    batch = batch.model_copy(
        update={
            "kind": kind,
            "cutoff": cutoff,
            "decision_date": cutoff.date(),
            "calendar": calendar,
            "source": batch.source.model_copy(
                update={
                    "reviewed_at": batch.source.reviewed_at + delta,
                    "covered_start": batch.source.covered_start + days,
                    "covered_end": batch.source.covered_end + days,
                }
            ),
            "bars": tuple(
                item.model_copy(
                    update={
                        "trading_date": item.trading_date + days,
                        "completed_at": item.completed_at + delta,
                        "received_at": item.received_at + delta,
                    }
                )
                for item in batch.bars
            ),
        }
    )
    supplied = kernel.Calendar(
        tuple(
            kernel.Session(
                datetime.combine(
                    item.trading_date, time(1 if item.trading_date > cutoff.date() else 9), UTC
                ),
                item.close_at,
            )
            for item in calendar.sessions
        ),
        datetime.combine(calendar.covered_start, time.min, UTC),
        datetime.combine(calendar.covered_end, time(23, 59), UTC),
        calendar.as_of,
    )
    clock = SimpleNamespace(now=cutoff - timedelta(minutes=1))
    monkeypatch.setattr(accounts, "utc_now", lambda: clock.now)
    open_key = key()
    opened = accounts.open_account(
        session,
        release_id=release["id"],
        initial_cash=D("100000"),
        rules=rules(),
        key=open_key,
        test_scope=True,
    )
    published = commit_observation(
        session,
        prepare_batch(batch),
        run_id=key(),
        attempt=1,
        observed_at=cutoff + timedelta(seconds=1),
    )
    clock.now = cutoff + timedelta(seconds=2)
    return SimpleNamespace(
        opened=opened,
        account_id=opened["id"],
        snapshot_id=published.snapshot_id,
        calendar=supplied,
        clock=clock,
        cutoff=cutoff,
        release_id=release["id"],
        open_key=open_key,
        instrument_id=identity.id,
    )


def submit(session, item, **changes):
    return accounts.submit_snapshot(
        session,
        item.account_id,
        **{
            "snapshot_id": item.snapshot_id,
            "calendar": item.calendar,
            "expected_revision": 0,
            "key": key(),
            "test_scope": True,
            **changes,
        },
    )


def counts(session, account_id):
    return tuple(
        session.scalar(
            select(func.count()).select_from(model).where(model.account_id == account_id)
        )
        for model in (SimulationFact, SimulationCommand)
    )


def test_create_submit_cancel_replay_and_exact_retries(workspace, monkeypatch):
    before_jobs = workspace.scalar(text("SELECT count(*) FROM procrastinate_jobs"))
    item = seed(workspace, monkeypatch)
    command = key()
    accepted = submit(workspace, item, key=command)
    assert accepted["cash"] == "100000" and accepted["frozen_cash"] == "90000"
    assert accepted["available_cash"] == "10000" and accepted["event_count"] == 1
    assert len(accepted["orders"]) == 1 and accepted["valuation"] is None
    assert submit(workspace, item, key=command) == accepted
    cancel_key = key()
    cancelled = accounts.cancel_order(
        workspace,
        item.account_id,
        order_id=accepted["orders"][0]["id"],
        expected_revision=1,
        key=cancel_key,
        test_scope=True,
    )
    assert cancelled["cash"] == "100000" and cancelled["frozen_cash"] == "0"
    assert cancelled["event_count"] == 2 and cancelled["orders"][0]["status"] == "cancelled"
    assert counts(workspace, item.account_id) == (2, 3)
    assert submit(workspace, item, key=command) == accepted  # original response, not latest state
    assert (
        accounts.cancel_order(
            workspace,
            item.account_id,
            order_id=accepted["orders"][0]["id"],
            expected_revision=1,
            key=cancel_key,
            test_scope=True,
        )
        == cancelled
    )
    workspace.expire_all()
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == cancelled
    fact = workspace.scalar(
        select(SimulationFact).where(
            SimulationFact.account_id == item.account_id, SimulationFact.operation == "submit"
        )
    )
    assert fact.payload["provenance"]["snapshot_id"] == item.snapshot_id
    assert fact.payload["provenance"]["confirmed_due_at"]
    assert workspace.scalar(text("SELECT count(*) FROM procrastinate_jobs")) == before_jobs


def test_open_retry_does_not_create_second_capital_or_account(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    repeated = accounts.open_account(
        workspace,
        release_id=item.release_id,
        initial_cash=D("100000.0000"),
        rules=rules(),
        key=item.open_key,
        test_scope=True,
    )
    assert repeated == item.opened
    assert counts(workspace, item.account_id) == (0, 1)


@pytest.mark.parametrize("field", ["calendar", "snapshot_id", "expected_revision"])
def test_command_key_cannot_change_any_original_submission_input(workspace, monkeypatch, field):
    item = seed(workspace, monkeypatch)
    command = key()
    submit(workspace, item, key=command)
    changed = {
        "calendar": replace(
            item.calendar, available_at=item.calendar.available_at + timedelta(seconds=1)
        ),
        "snapshot_id": "f" * 64,
        "expected_revision": 1,
    }[field]
    with pytest.raises(accounts.AccountConflict, match="IDEMPOTENCY_CONFLICT"):
        submit(workspace, item, key=command, **{field: changed})
    assert counts(workspace, item.account_id) == (1, 2)


@pytest.mark.parametrize("state", ["paused", "stopped"])
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_pause_stop_pre_and_post_cutoff_preserve_cash_invariants(
    workspace, monkeypatch, state, offset
):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    item.clock.now = datetime.fromisoformat(accepted["orders"][0]["cutoff_at"]) + timedelta(
        seconds=offset
    )
    changed = accounts.set_state(
        workspace, item.account_id, state=state, expected_revision=1, key=key(), test_scope=True
    )
    assert changed["desired_state"] == state and changed["cash"] == "100000"
    assert changed["frozen_cash"] == ("0" if offset < 0 else "90000")
    assert changed["orders"][0]["status"] == ("cancelled" if offset < 0 else "accepted")
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == changed


@pytest.mark.parametrize("offset", [0, 1])
def test_cutoff_equal_or_late_rejects_without_facts(workspace, monkeypatch, offset):
    item = seed(workspace, monkeypatch)
    next_open = kernel.next_legal_session(item.clock.now, item.calendar).opens_at
    item.clock.now = next_open - timedelta(minutes=15) + timedelta(seconds=offset)
    with pytest.raises(accounts.AccountConflict, match="SIGNAL_SUBMISSION_CUTOFF_PASSED"):
        submit(workspace, item)
    assert counts(workspace, item.account_id) == (0, 1)


def test_preparation_crossing_cutoff_rechecks_actual_acceptance_time(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    deadline = kernel.next_legal_session(item.clock.now, item.calendar).opens_at - timedelta(
        minutes=15
    )
    item.clock.now = deadline - timedelta(seconds=1)
    original = signals.build_submission

    def slow(*args, **kwargs):
        payload = original(*args, **kwargs)
        item.clock.now = deadline
        return payload

    monkeypatch.setattr(signals, "build_submission", slow)
    with pytest.raises(accounts.AccountConflict, match="SIGNAL_SUBMISSION_CUTOFF_PASSED"):
        submit(workspace, item)
    assert counts(workspace, item.account_id) == (0, 1)


def test_final_acceptance_not_preparation_time_is_persisted(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    original = signals.build_submission

    def slow(*args, **kwargs):
        payload = original(*args, **kwargs)
        item.clock.now += timedelta(seconds=2)
        return payload

    monkeypatch.setattr(signals, "build_submission", slow)
    result = submit(workspace, item)
    assert result["processed_at"] == replay.encode(item.clock.now)
    assert result["orders"][0]["submitted_at"] == replay.encode(item.clock.now)
    assert result["orders"][0]["decision_at"] == replay.encode(item.clock.now)


@pytest.mark.parametrize("kind", ["initialization", "backfill"])
def test_nonformal_inputs_cannot_become_forward_orders(workspace, monkeypatch, kind):
    item = seed(workspace, monkeypatch, kind=kind)
    with pytest.raises(accounts.AccountConflict, match="SIGNAL_FORMAL_OBSERVATION_REQUIRED"):
        submit(workspace, item)
    assert counts(workspace, item.account_id) == (0, 1)


def test_activation_cannot_reuse_a_preexisting_signal(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    other = accounts.open_account(
        workspace,
        release_id=item.release_id,
        initial_cash=D("100000"),
        rules=rules(),
        key=key(),
        test_scope=True,
    )
    item.account_id = other["id"]
    with pytest.raises(accounts.AccountConflict, match="SIGNAL_PROSPECTIVE_TIME_REQUIRED"):
        submit(workspace, item)


def test_archive_requires_pause_and_does_not_resume_or_change_funds(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    with pytest.raises(accounts.AccountConflict, match="PAUSE_OR_STOP_BEFORE_ARCHIVE"):
        accounts.set_archived(
            workspace,
            item.account_id,
            archived=True,
            expected_revision=0,
            key=key(),
            test_scope=True,
        )
    accounts.set_state(
        workspace, item.account_id, state="paused", expected_revision=0, key=key(), test_scope=True
    )
    archived = accounts.set_archived(
        workspace, item.account_id, archived=True, expected_revision=1, key=key(), test_scope=True
    )
    assert archived["archived"] and archived["cash"] == "100000"
    shown = accounts.set_archived(
        workspace, item.account_id, archived=False, expected_revision=2, key=key(), test_scope=True
    )
    assert not shown["archived"] and shown["desired_state"] == "paused"
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == shown
    with pytest.raises(accounts.AccountConflict, match="RESUME_REQUIRES_READINESS"):
        accounts.set_state(
            workspace,
            item.account_id,
            state="running",
            expected_revision=3,
            key=key(),
            test_scope=True,
        )


def test_stopped_account_cannot_change_back_to_paused(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    accounts.set_state(
        workspace, item.account_id, state="stopped", expected_revision=0, key=key(), test_scope=True
    )
    with pytest.raises(accounts.AccountConflict, match="ORDER_OR_STATE_REJECTED"):
        accounts.set_state(
            workspace,
            item.account_id,
            state="paused",
            expected_revision=1,
            key=key(),
            test_scope=True,
        )


def test_corrupted_cache_fails_closed_and_explicit_rebuild_uses_original_facts(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    expected = submit(workspace, item)
    workspace.execute(
        update(SimulationAccount)
        .where(SimulationAccount.id == item.account_id)
        .values(
            projection={},
            revision=15,
            state_hash="0" * 64,
            archived=True,
        )
    )
    with pytest.raises(accounts.AccountConflict, match="PROJECTION_MISMATCH"):
        accounts.read_account(workspace, item.account_id, test_scope=True)
    assert accounts.rebuild_projection(workspace, item.account_id, test_scope=True) == expected
    assert counts(workspace, item.account_id) == (1, 2)


@pytest.mark.parametrize("module", [kernel, replay, signals, evidence, confirmation_jobs, accounts])
def test_hot_edited_execution_artifact_fails_closed(workspace, monkeypatch, module):
    item = seed(workspace, monkeypatch)
    original = accounts._source_hash
    monkeypatch.setattr(
        accounts, "_source_hash", lambda value: "f" * 64 if value is module else original(value)
    )
    with pytest.raises(accounts.AccountConflict, match="LOADED_ARTIFACT_MISMATCH"):
        accounts.read_account(workspace, item.account_id, test_scope=True)


def test_changed_confirmation_policy_cannot_publish_or_change_reserved_cash(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    item.clock.now = datetime.fromisoformat(accepted["orders"][0]["confirmation_due_at"])
    original = accounts._source_hash
    monkeypatch.setattr(
        accounts,
        "_source_hash",
        lambda module: "f" * 64 if module is confirmation_jobs else original(module),
    )
    before = counts(workspace, item.account_id)
    with pytest.raises(accounts.AccountConflict, match="LOADED_ARTIFACT_MISMATCH"):
        accounts.confirm_order(
            workspace,
            item.account_id,
            order_id=accepted["orders"][0]["id"],
            evidence_id=None,
            key=key(),
            test_scope=True,
        )
    assert counts(workspace, item.account_id) == before
    monkeypatch.setattr(accounts, "_source_hash", original)
    unchanged = accounts.read_account(workspace, item.account_id, test_scope=True)
    for field in ("cash", "frozen_cash", "available_cash", "revision", "state_hash", "orders"):
        assert unchanged[field] == accepted[field]


@pytest.mark.parametrize("fault", ["fact", "projection", "command"])
def test_transaction_failure_rolls_back_order_funds_and_intent(workspace, monkeypatch, fault):
    item = seed(workspace, monkeypatch)
    wanted = {
        "fact": "INSERT INTO simulation_facts",
        "projection": "UPDATE simulation_accounts",
        "command": "INSERT INTO simulation_commands",
    }[fault]

    def fail(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith(wanted):
            raise RuntimeError("injected transaction boundary failure")

    connection = workspace.connection()
    event.listen(connection, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="injected"), workspace.begin_nested():
            submit(workspace, item)
    finally:
        event.remove(connection, "before_cursor_execute", fail)
    workspace.expire_all()
    actual = accounts.read_account(workspace, item.account_id, test_scope=True)
    assert actual == item.opened and counts(workspace, item.account_id) == (0, 1)


def test_isolation_is_rechecked_even_for_successful_command_retries(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    with pytest.raises(accounts.AccountConflict, match="SIMULATION_MODE_IDENTITY_MISMATCH"):
        accounts.open_account(
            workspace,
            release_id=item.release_id,
            initial_cash=D("100000"),
            rules=rules(),
            key=item.open_key,
            test_scope=False,
        )
    original = workspace.scalar
    monkeypatch.setattr(
        workspace,
        "scalar",
        lambda statement, *args, **kwargs: (
            "personal"
            if str(statement) == "SELECT current_database()"
            else original(statement, *args, **kwargs)
        ),
    )
    with pytest.raises(accounts.AccountConflict, match="FIXTURE_TEST_DATABASE_REQUIRED"):
        accounts.open_account(
            workspace,
            release_id=item.release_id,
            initial_cash=D("100000"),
            rules=rules(),
            key=item.open_key,
            test_scope=True,
        )


def test_clock_regression_rejected_without_mutation(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    item.clock.now = item.cutoff - timedelta(minutes=2)
    with pytest.raises(accounts.AccountConflict, match="SERVER_CLOCK_REGRESSED"):
        submit(workspace, item)
    assert counts(workspace, item.account_id) == (0, 1)


@pytest.mark.parametrize("same_key", [True, False])
def test_two_connections_cannot_double_reserve_cash(database, monkeypatch, same_key):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
    shared = key()
    barrier = Barrier(2)

    def execute(index):
        try:
            barrier.wait(timeout=5)
            with Session(database) as session, session.begin():
                return submit(session, item, key=shared if same_key else key())
        except accounts.AccountConflict as error:
            return error.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(execute, range(2)))
    assert sum(isinstance(value, dict) for value in results) == (2 if same_key else 1)
    if same_key:
        assert results[0] == results[1]
    else:
        assert "REVISION_CONFLICT" in results
    with Session(database) as session:
        actual = accounts.read_account(session, item.account_id, test_scope=True)
        assert actual["frozen_cash"] == "90000" and actual["available_cash"] == "10000"
        assert counts(session, item.account_id) == (1, 2)


def test_waiting_for_account_lock_cannot_use_prelock_clock(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
    deadline = kernel.next_legal_session(item.clock.now, item.calendar).opens_at - timedelta(
        minutes=15
    )
    item.clock.now = deadline - timedelta(seconds=1)
    reached = Event()
    original = accounts._row

    def notified(*args, **kwargs):
        reached.set()
        return original(*args, **kwargs)

    monkeypatch.setattr(accounts, "_row", notified)

    def execute():
        with Session(database) as session, session.begin():
            return submit(session, item)

    with Session(database) as blocker, blocker.begin(), ThreadPoolExecutor(max_workers=1) as pool:
        original(blocker, item.account_id)
        future = pool.submit(execute)
        assert reached.wait(5)
        item.clock.now = deadline
        blocker.commit()
        with pytest.raises(accounts.AccountConflict, match="SIGNAL_SUBMISSION_CUTOFF_PASSED"):
            future.result(timeout=10)
    with Session(database) as session:
        assert counts(session, item.account_id) == (0, 1)


def test_public_simulation_endpoint_still_denies_clock_evidence_and_creation():
    with TestClient(create_app(Settings(database_url=None, static_dir=None))) as client:
        response = client.post(
            "/api/v1/simulations",
            json={
                "test_scope": True,
                "data_mode": "fixture",
                "instrument_id": "TEST:USER",
                "submitted_at": "2026-01-01T00:00:00Z",
                "source_approved": True,
            },
        )
    assert response.status_code == 403
