"""Command prefetch is bounded; account replay and ORM identity remain authoritative.

Only the command table uses an in-memory SQLite connection. Account/release/fact
rows are detached TEST inputs; these tests do not exercise PostgreSQL or grants.
"""

import gc
import json
import weakref
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import Session

from laicai.execution import accounts, kernel, replay
from laicai.execution.models import SimulationCommand, SimulationFact
from laicai.research.strategies.models import StrategyRelease

AT = datetime(2026, 10, 25, tzinfo=UTC)
ENVIRONMENT = {"contract": "test-command-batch-environment/v1"}


class CommandSession:
    def __init__(self, orm, row, release, facts, opening):
        self.orm, self.row, self.release = orm, row, release
        self.facts, self.opening = facts, opening
        self.command_gets, self.batches, self.loaded = [], [], []
        self.before_get = None

    @property
    def no_autoflush(self):
        return self.orm.no_autoflush

    def get(self, model, key):
        if model is StrategyRelease:
            assert key == self.release.id
            return self.release
        assert model is SimulationCommand
        self.command_gets.append(key)
        if self.before_get is not None:
            self.before_get(key)
        return self.orm.get(model, key)

    def scalars(self, statement):
        model = statement.column_descriptions[0]["entity"]
        if model is SimulationFact:
            assert statement.compile().params == {"account_id_1": self.row.id}
            assert str(statement).endswith("ORDER BY simulation_facts.sequence")
            return self.facts
        assert model is SimulationCommand
        parameters = statement.compile().params
        if "operation_1" in parameters:
            assert parameters == {"account_id_1": self.row.id, "operation_1": "open"}
            return [self.opening]
        assert set(parameters) == {"key_1"}
        assert statement.get_execution_options() == {}
        assert list(statement.selected_columns) == list(SimulationCommand.__table__.columns)
        self.batches.append(tuple(parameters["key_1"]))
        assert self.orm.autoflush is False

        def loaded():
            for row in self.orm.scalars(statement):
                self.loaded.append(weakref.ref(row))
                yield row

        return loaded()


@pytest.fixture
def history(monkeypatch):
    monkeypatch.setattr(accounts, "environment_manifest", lambda: deepcopy(ENVIRONMENT))
    engine = create_engine("sqlite:///:memory:")
    with engine.begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE simulation_commands (key VARCHAR(128) PRIMARY KEY, "
                "request_hash VARCHAR(64) NOT NULL, operation VARCHAR(16) NOT NULL, "
                "account_id VARCHAR(36) NOT NULL, response JSON NOT NULL, "
                "created_at DATETIME NOT NULL)"
            )
        )
    statements = []

    @event.listens_for(engine, "before_cursor_execute")
    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement)

    sessions = []

    def make(count=65):
        initial = kernel.Account("TEST:command-batches", "CNY", Decimal("100000"), AT)
        config = {"instrument_ids": ["TEST:batch"]}
        release = SimpleNamespace(
            id="TEST:batch-release",
            config=config,
            config_hash=accounts.config_digest(config),
            code_hash="a" * 64,
        )
        binding = {
            "role": "strategy",
            "name": "Command batch fixture",
            "data_mode": "fixture",
            "initial_state": "running",
            "subject": {
                "id": "TEST:batch",
                "venue": "TEST",
                "currency": "CNY",
                "timezone": "UTC",
                "data_mode": "fixture",
            },
            "pair_id": None,
            "environment": deepcopy(ENVIRONMENT),
            "release_id": release.id,
            "instrument_id": "TEST:batch",
            "currency": "CNY",
            "initial_cash": "100000",
            "created_at": replay.encode(AT),
            "config": config,
            "config_hash": release.config_hash,
            "strategy_code_hash": release.code_hash,
            "benchmark": {"kind": "buy_and_hold", "status": "not_configured"},
        }
        facts, inserts = [], []
        state_hash = replay.account_hash(initial)
        for sequence in range(1, count + 1):
            key = f"command-{sequence:06d}"
            fact = SimulationFact(
                account_id=initial.account_id,
                sequence=sequence,
                command_key=key,
                operation="archive",
                payload={"archived": bool(sequence % 2)},
                payload_hash=replay.digest({"archived": bool(sequence % 2)}),
                processed_at=AT + timedelta(seconds=sequence),
                event_id=f"event-{sequence}",
                previous_hash=state_hash,
                result_hash=state_hash,
                events=[],
            )
            fact.id = replay.digest({"account_id": initial.account_id, **accounts.fact_dict(fact)})
            facts.append(fact)
            inserts.append(
                {
                    "key": key,
                    "request_hash": "b" * 64,
                    "operation": fact.operation,
                    "account_id": initial.account_id,
                    "response": json.dumps({"revision": sequence, "state_hash": state_hash}),
                    "created_at": AT.isoformat(),
                }
            )
        if inserts:
            with engine.begin() as connection:
                connection.execute(
                    text(
                        "INSERT INTO simulation_commands "
                        "(key, request_hash, operation, account_id, response, created_at) "
                        "VALUES (:key, :request_hash, :operation, :account_id, "
                        ":response, :created_at)"
                    ),
                    inserts,
                )
        archived = bool(count % 2)
        row = SimpleNamespace(
            id=initial.account_id,
            role="strategy",
            data_mode="fixture",
            binding=binding,
            binding_hash=replay.digest(binding),
            release_id=release.id,
            instrument_id="TEST:batch",
            currency="CNY",
            initial_cash=initial.initial_cash,
            created_at=AT,
            revision=count,
            state_hash=state_hash,
            projection=accounts._cache(initial, archived),
            archived=archived,
        )
        opening = SimpleNamespace(
            response={
                "id": row.id,
                "revision": 0,
                "state_hash": state_hash,
                "binding_hash": row.binding_hash,
                "processed_at": replay.encode(AT),
                "initial_cash": replay.encode(initial.initial_cash),
            }
        )
        orm = Session(engine)
        sessions.append(orm)
        session = CommandSession(orm, row, release, facts, opening)
        statements.clear()
        return SimpleNamespace(
            session=session,
            row=row,
            release=release,
            facts=facts,
            initial=initial,
            statements=statements,
            engine=engine,
        )

    yield make
    for session in sessions:
        session.close()
    engine.dispose()


def command_selects(history):
    return [sql for sql in history.statements if sql.startswith("SELECT ")]


@pytest.mark.parametrize("count", [0, 1, 31, 32, 33, 64, 65, 97])
def test_normal_commands_use_only_bounded_full_orm_batches(history, count):
    item = history(count)
    before = deepcopy([accounts.fact_dict(fact) for fact in item.facts])
    actual, facts, archived = accounts._reconstruct(item.session, item.row)
    assert actual == item.initial and facts is not item.facts
    assert facts == item.facts and archived is bool(count % 2)
    assert item.session.command_gets == [fact.command_key for fact in item.facts]
    expected = [
        tuple(fact.command_key for fact in item.facts[start : start + 32])
        for start in range(0, count, 32)
    ]
    assert item.session.batches == expected
    assert len(command_selects(item)) == (count + 31) // 32
    assert all(" IN (" in sql for sql in command_selects(item))
    assert before == [accounts.fact_dict(fact) for fact in item.facts]
    assert not item.session.orm.dirty and not item.session.orm.new


def test_batch_objects_are_held_then_released_instead_of_accumulating(history):
    item = history(65)
    observed = []

    def before_get(key):
        if key in {"command-000001", "command-000033", "command-000065"}:
            gc.collect()
            observed.append(sum(reference() is not None for reference in item.session.loaded))

    item.session.before_get = before_get
    accounts._reconstruct(item.session, item.row)
    assert observed == [32, 33, 2]  # the previous loop's command may retain one object
    gc.collect()
    assert not any(reference() is not None for reference in item.session.loaded)


@pytest.mark.parametrize(
    "field,value",
    [
        ("operation", "cancel"),
        ("account_id", "TEST:other"),
        ("response", {"revision": 9, "state_hash": "c" * 64}),
    ],
)
def test_dirty_identity_is_not_refreshed_or_flushed(history, field, value):
    item = history(1)
    command = item.session.orm.get(SimulationCommand, item.facts[0].command_key)
    setattr(command, field, value)
    item.statements.clear()
    with pytest.raises(accounts.AccountConflict, match="^FACT_COMMAND_MISMATCH$"):
        accounts._reconstruct(item.session, item.row)
    assert getattr(command, field) == value and command in item.session.orm.dirty
    assert len(command_selects(item)) == 1
    assert all(sql.startswith("SELECT ") for sql in item.statements)


def test_dirty_primary_key_keeps_original_get_identity_semantics(history):
    item = history(1)
    key = item.facts[0].command_key
    command = item.session.orm.get(SimulationCommand, key)
    command.key = "changed-unflushed-primary-key"
    item.statements.clear()
    accounts._reconstruct(item.session, item.row)
    assert item.session.orm.get(SimulationCommand, key) is command
    assert command.key == "changed-unflushed-primary-key"
    assert command in item.session.orm.dirty
    assert len(command_selects(item)) == 1


def test_resident_identity_is_not_rejected_just_because_query_returns_no_row(history):
    item = history(1)
    command = item.session.orm.get(SimulationCommand, item.facts[0].command_key)
    with item.engine.begin() as connection:
        connection.execute(text("DELETE FROM simulation_commands"))
    item.statements.clear()
    accounts._reconstruct(item.session, item.row)
    assert item.session.orm.get(SimulationCommand, command.key) is command
    assert len(command_selects(item)) == 1


@pytest.mark.parametrize("position", [0, 31, 32, 64])
def test_missing_command_fails_at_original_fact_after_prior_gets(history, position):
    item = history(65)
    key = item.facts[position].command_key
    with item.engine.begin() as connection:
        connection.execute(text("DELETE FROM simulation_commands WHERE key = :key"), {"key": key})
    item.statements.clear()
    with pytest.raises(accounts.AccountConflict, match="^FACT_COMMAND_MISMATCH$"):
        accounts._reconstruct(item.session, item.row)
    assert item.session.command_gets == [fact.command_key for fact in item.facts[: position + 1]]
    assert len(command_selects(item)) == position // 32 + 2


@pytest.mark.parametrize("bad_key", [None, ["not-a-pk"], {"key": "not-a-pk"}, 7])
def test_later_bad_key_cannot_replace_earlier_command_failure(history, bad_key):
    item = history(2)
    command = item.session.orm.get(SimulationCommand, item.facts[0].command_key)
    command.operation = "cancel"
    item.facts[1].command_key = bad_key
    with pytest.raises(accounts.AccountConflict, match="^FACT_COMMAND_MISMATCH$"):
        accounts._reconstruct(item.session, item.row)
    assert item.session.command_gets == [item.facts[0].command_key]
    assert item.session.batches == [(item.facts[0].command_key,)]


def test_missing_later_key_does_not_move_attribute_error_before_first_fact(history):
    item = history(2)
    item.facts[1] = SimpleNamespace(
        **{
            key: value
            for key, value in vars(item.facts[1]).items()
            if key not in {"command_key", "_sa_instance_state"}
        }
    )
    command = item.session.orm.get(SimulationCommand, item.facts[0].command_key)
    command.operation = "cancel"
    with pytest.raises(accounts.AccountConflict, match="^FACT_COMMAND_MISMATCH$"):
        accounts._reconstruct(item.session, item.row)
    assert item.session.command_gets == [item.facts[0].command_key]


def test_later_bad_key_does_not_preempt_original_registered_guard(history, monkeypatch):
    item = history(2)
    item.facts[0].operation = "submit"
    item.facts[0].payload = {"provenance": {"decision_window_id": "TEST:window"}}
    item.facts[1].command_key = ["invalid-later-key"]
    # Isolate the post-replay per-fact validator; other cases replay the full
    # genuine archive prefix rather than accepting this altered operation.
    monkeypatch.setattr(accounts.replay, "replay", lambda _initial, _facts, **_scope: item.initial)
    with pytest.raises(accounts.AccountConflict, match="^REGISTERED_ACCOUNT_BINDING_MISMATCH$"):
        accounts._reconstruct(item.session, item.row)
    assert item.session.command_gets == []
    assert item.session.batches == [(item.facts[0].command_key,)]


def test_frozen_environment_mismatch_still_precedes_command_reads(history):
    item = history(33)
    item.row.binding["environment"] = {"contract": "different-environment"}
    item.row.binding_hash = replay.digest(item.row.binding)
    with pytest.raises(accounts.AccountConflict, match="^FROZEN_BINDING_MISMATCH$"):
        accounts._reconstruct(item.session, item.row)
    assert item.session.command_gets == item.session.batches == item.statements == []


def test_complete_replay_rejects_corrupt_tail_before_command_batches(history):
    item = history(65)
    item.facts[-1].result_hash = "d" * 64
    with pytest.raises(accounts.AccountConflict, match="^ACCOUNT_HISTORY_INVALID$"):
        accounts._reconstruct(item.session, item.row)
    assert item.session.command_gets == item.session.batches == item.statements == []
