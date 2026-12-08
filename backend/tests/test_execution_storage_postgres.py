"""Database-enforced execution history invariants; all synthetic rows roll back."""

import os
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.market.models import Instrument, StrategyVersion
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.strategies.models import StrategyDraft, StrategyRelease

pytestmark = pytest.mark.integration
AT = datetime(2026, 9, 18, 12, tzinfo=UTC)
INITIAL_HASH = "0" * 64
NEXT_HASH = "1" * 64


@pytest.fixture
def workspace():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    engine = create_database_engine(Settings(database_url=SecretStr(url)))
    try:
        configured = engine.url.database or ""
        assert "test" in configured.lower().split("_"), "dedicated test database required"
        with engine.connect() as connection:
            connected = connection.scalar(text("SELECT current_database()"))
            assert connected == configured and "test" in connected.lower().split("_")
        assert database_health(engine).status == "ready"
        with engine.connect() as connection, connection.begin():
            with Session(connection, expire_on_commit=False) as session:
                try:
                    yield session
                finally:
                    # Session close rolls back the inner transaction; the explicit outer
                    # rollback protects against an accidentally added session.commit().
                    connection.rollback()
    finally:
        engine.dispose()


def opening_values(session):
    suffix = uuid4().hex
    identity = "TEST:" + suffix
    draft_id, release_id = str(uuid4()), str(uuid4())
    session.execute(
        insert(Instrument).values(
            id=identity,
            symbol=suffix,
            venue="XTEST",
            name="合成执行存储验收",
            asset_type="etf",
            currency="CNY",
            timezone="Asia/Shanghai",
            verification_status="fixture",
            capabilities={},
        )
    )
    session.execute(
        insert(StrategyVersion).values(
            id=suffix, code_hash=INITIAL_HASH, parameters={}, output_type="target_weight"
        )
    )
    session.execute(
        insert(StrategyDraft).values(
            id=draft_id,
            revision=1,
            status="validated",
            config={},
            created_at=AT,
            updated_at=AT,
        )
    )
    session.execute(
        insert(StrategyRelease).values(
            id=release_id,
            draft_id=draft_id,
            draft_revision=1,
            version=1,
            strategy_version_id=suffix,
            config={},
            config_hash=INITIAL_HASH,
            code_hash=INITIAL_HASH,
            published_at=AT,
        )
    )
    return {
        "id": str(uuid4()),
        "release_id": release_id,
        "instrument_id": identity,
        "currency": "CNY",
        "data_mode": "fixture",
        "initial_cash": Decimal("10000"),
        "created_at": AT,
        "binding": {"synthetic_storage_test": True},
        "binding_hash": INITIAL_HASH,
        "revision": 0,
        "state_hash": INITIAL_HASH,
        "projection": {"cash": "10000"},
    }


def opened(session):
    values = opening_values(session)
    session.execute(insert(SimulationAccount).values(**values))
    return values


def fact_values(opening_id, **updates):
    return {
        "id": uuid4().hex * 2,
        "account_id": opening_id,
        "sequence": 1,
        "command_key": uuid4().hex,
        "operation": "submit",
        "payload": {"synthetic_storage_test": True},
        "payload_hash": "2" * 64,
        "processed_at": AT + timedelta(seconds=1),
        "event_id": "storage:" + uuid4().hex,
        "previous_hash": INITIAL_HASH,
        "result_hash": NEXT_HASH,
        "events": [],
        **updates,
    }


def command_values(opening_id, **updates):
    return {
        "key": uuid4().hex,
        "request_hash": "3" * 64,
        "operation": "open",
        "account_id": opening_id,
        "response": {"account_id": opening_id},
        "created_at": AT,
        **updates,
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "different"),
        ("release_id", "different"),
        ("instrument_id", "TEST:different"),
        ("currency", "USD"),
        ("data_mode", "real"),
        ("initial_cash", Decimal("20000")),
        ("created_at", AT + timedelta(seconds=1)),
        ("binding", {"replaced": True}),
        ("binding_hash", NEXT_HASH),
    ],
)
def test_opening_fields_cannot_be_rewritten(workspace, field, value):
    account = opened(workspace)
    with pytest.raises(DBAPIError, match="opening metadata is immutable"):
        with workspace.begin_nested():
            workspace.execute(
                update(SimulationAccount)
                .where(SimulationAccount.id == account["id"])
                .values(**{field: value})
            )
    stored = workspace.get(SimulationAccount, account["id"])
    assert stored.binding == account["binding"] and stored.initial_cash == account["initial_cash"]


def test_opening_cannot_be_deleted_but_disposable_head_can_be_rebuilt(workspace):
    account = opened(workspace)
    with pytest.raises(DBAPIError, match="cannot be deleted"):
        with workspace.begin_nested():
            workspace.execute(
                delete(SimulationAccount).where(SimulationAccount.id == account["id"])
            )
    workspace.execute(
        update(SimulationAccount)
        .where(SimulationAccount.id == account["id"])
        .values(revision=1, state_hash=NEXT_HASH, projection={"cash": "10000"}, archived=True)
    )
    stored = workspace.get(SimulationAccount, account["id"])
    assert (stored.revision, stored.state_hash, stored.archived) == (1, NEXT_HASH, True)
    assert stored.initial_cash == account["initial_cash"]


@pytest.mark.parametrize(
    "updates",
    [
        {"data_mode": "real"},
        {"instrument_id": "XSHG:510300"},
        {"initial_cash": Decimal("0")},
        {"initial_cash": Decimal("-1")},
        {"revision": -1},
        {"binding": None},
        {"projection": []},
    ],
)
def test_opening_storage_constraints_reject_invalid_or_real_accounts(workspace, updates):
    values = opening_values(workspace)
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(insert(SimulationAccount).values(**(values | updates)))


@pytest.mark.parametrize("table", [SimulationFact, SimulationCommand])
@pytest.mark.parametrize("operation", ["update", "delete"])
def test_command_and_fact_history_are_immutable(workspace, table, operation):
    account = opened(workspace)
    values = (
        fact_values(account["id"]) if table is SimulationFact else command_values(account["id"])
    )
    workspace.execute(insert(table).values(**values))
    field = "payload" if table is SimulationFact else "response"
    predicate = table.id == values["id"] if table is SimulationFact else table.key == values["key"]
    statement = (
        update(table).where(predicate).values(**{field: {"replaced": True}})
        if operation == "update"
        else delete(table).where(predicate)
    )
    with pytest.raises(DBAPIError, match="immutable"):
        with workspace.begin_nested():
            workspace.execute(statement)


@pytest.mark.parametrize(
    "updates",
    [
        {"sequence": 0},
        {"sequence": 2},
        {"previous_hash": NEXT_HASH},
        {"processed_at": AT - timedelta(microseconds=1)},
        {"operation": "open"},
        {"payload_hash": None},
        {"payload": []},
        {"events": None},
        {"account_id": "missing"},
    ],
)
def test_first_fact_requires_opening_anchor_time_and_complete_envelope(workspace, updates):
    account = opened(workspace)
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(
                insert(SimulationFact).values(**fact_values(account["id"], **updates))
            )


@pytest.mark.parametrize(
    "updates",
    [
        {"sequence": 1},
        {"sequence": 3},
        {"previous_hash": INITIAL_HASH},
        {"processed_at": AT},
    ],
)
def test_later_fact_cannot_skip_reorder_or_fork_the_chain(workspace, updates):
    account = opened(workspace)
    workspace.execute(insert(SimulationFact).values(**fact_values(account["id"])))
    values = fact_values(account["id"], sequence=2, previous_hash=NEXT_HASH) | updates
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(insert(SimulationFact).values(**values))


def test_later_fact_anchors_immutable_predecessor_not_disposable_cache(workspace):
    account = opened(workspace)
    first = fact_values(account["id"])
    workspace.execute(insert(SimulationFact).values(**first))
    workspace.execute(
        update(SimulationAccount)
        .where(SimulationAccount.id == account["id"])
        .values(state_hash="9" * 64)
    )
    second = fact_values(account["id"], sequence=2, previous_hash=NEXT_HASH, result_hash="4" * 64)
    workspace.execute(insert(SimulationFact).values(**second))
    sequence = workspace.scalars(
        select(SimulationFact.sequence)
        .where(SimulationFact.account_id == account["id"])
        .order_by(SimulationFact.sequence)
    ).all()
    assert sequence == [1, 2]


@pytest.mark.parametrize("field", ["id", "command_key", "event_id"])
def test_fact_identifiers_are_unique_across_accounts(workspace, field):
    first_account, second_account = opened(workspace), opened(workspace)
    first = fact_values(first_account["id"])
    workspace.execute(insert(SimulationFact).values(**first))
    second = fact_values(second_account["id"], **{field: first[field]})
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(insert(SimulationFact).values(**second))


@pytest.mark.parametrize(
    "updates", [{"operation": "unknown"}, {"account_id": "missing"}, {"response": None}]
)
def test_command_requires_valid_operation_and_existing_account(workspace, updates):
    account = opened(workspace)
    with pytest.raises(DBAPIError):
        with workspace.begin_nested():
            workspace.execute(
                insert(SimulationCommand).values(**command_values(account["id"], **updates))
            )
