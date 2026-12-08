"""Pure construction checks for the current raw DDL fixture, not SQL execution."""

from copy import deepcopy
from decimal import Decimal
from types import SimpleNamespace

import pytest
import test_benchmark_storage_postgres as fixture

from laicai.execution import accounts, replay, subjects
from laicai.execution.models import SimulationAccount
from laicai.market.models import Instrument


@pytest.fixture
def captured(monkeypatch):
    identity = Instrument(
        id="TEST:PAIRDDL",
        symbol="PAIRDDL",
        venue="XTEST",
        name="Storage only",
        asset_type="etf",
        currency="CNY",
        timezone="Asia/Shanghai",
        verification_status="fixture",
        capabilities={},
    )
    opening = {
        "id": "187e8cd3-4948-48ad-a50d-8854e4c6effd",
        "release_id": "51706be9-16cc-4829-8932-d33c75b2eef6",
        "instrument_id": identity.id,
        "currency": "CNY",
        "data_mode": "fixture",
        "initial_cash": Decimal("10000"),
        "created_at": fixture.AT,
        "binding": {"synthetic_storage_test": True},
        "binding_hash": "0" * 64,
        "revision": 0,
        "state_hash": "0" * 64,
        "projection": {"cash": "10000"},
    }
    writes = []

    class Session:
        def get(self, model, identifier):
            assert model is Instrument and identifier == identity.id
            return identity

        def get_bind(self):
            return SimpleNamespace(
                engine=SimpleNamespace(url=SimpleNamespace(database="laicai_test_ddl"))
            )

        def scalar(self, statement):
            assert str(statement) == "SELECT current_database()"
            return "laicai_test_ddl"

        def flush(self):
            assert writes == []  # Catalog admission precedes either immutable opening.

        def execute(self, statement):
            assert statement.table.name == "simulation_accounts"
            assert identity.venue == "TEST"
            writes.append(deepcopy(statement.compile().params))

    monkeypatch.setattr(fixture, "opening_values", lambda _: deepcopy(opening))
    return SimpleNamespace(identity=identity, session=Session(), writes=writes)


def assert_current_opening(item, values):
    row = SimulationAccount(**values)
    assert subjects.require_account_subject(item.session, row) is item.identity
    assert subjects.frozen_subject(row) == {
        "id": item.identity.id,
        "venue": "TEST",
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "data_mode": "fixture",
    }
    assert row.binding["name"] == "Benchmark DDL fixture"
    assert row.binding["initial_state"] == "running"
    assert row.binding["environment"] == accounts.environment_manifest()
    assert row.binding_hash == replay.digest(row.binding)
    # These are explicitly synthetic storage inputs, with no financial opening
    # command, approved source bundle or complete account projection.
    assert row.binding["synthetic_storage_test"] is True
    assert row.projection == {"cash": "10000"}
    return row


def test_pair_ddl_baseline_has_current_subject_and_exact_fifteen_key_plan(captured):
    values = fixture.pair_values(captured.session)
    strategy, benchmark = [assert_current_opening(captured, row) for row in captured.writes]
    assert strategy.role == "strategy" and benchmark.role == "benchmark"
    assert strategy.id != benchmark.id
    assert strategy.binding["subject"] == benchmark.binding["subject"]
    plan = values["policy"]["plan"]
    assert set(plan) == set(fixture.PLAN_KEYS) and len(plan) == 15
    assert plan["contract"] == "benchmark-plan/v2"
    assert plan["planned_at"] == plan["created_at"] == replay.encode(fixture.AT)
    assert plan["proof"]["inputs"]["request"] == {
        "instrument_id": captured.identity.id,
        "venue": "TEST",
        "currency": "CNY",
        "timezone": "Asia/Shanghai",
        "data_mode": "fixture",
    }
    assert values["policy"] == {
        "contract": "benchmark-pair/v1",
        "strategy_binding_hash": strategy.binding_hash,
        "benchmark_binding_hash": benchmark.binding_hash,
        "plan": benchmark.binding["benchmark"]["plan"],
    }
    assert values["policy_hash"] == replay.digest(values["policy"])
    assert len(captured.writes) == 2


@pytest.mark.parametrize("field", fixture.PLAN_KEYS)
@pytest.mark.parametrize("operation", ["missing", "null"])
def test_plan_negative_changes_only_the_selected_plan_field(captured, field, operation):
    seen = []

    def change(plan):
        assert set(plan) == set(fixture.PLAN_KEYS)
        seen.append(deepcopy(plan))
        if operation == "missing":
            plan.pop(field)
        else:
            plan[field] = None

    values = fixture.pair_values(captured.session, plan_change=change)
    strategy, benchmark = [assert_current_opening(captured, row) for row in captured.writes]
    changed = values["policy"]["plan"]
    assert len(seen) == 1
    assert {key: value for key, value in changed.items() if key != field} == {
        key: value for key, value in seen[0].items() if key != field
    }
    assert (field not in changed) if operation == "missing" else changed[field] is None
    assert benchmark.binding["benchmark"]["plan"] == changed
    assert strategy.binding["rules"] == benchmark.binding["rules"] == seen[0]["rules"]


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
@pytest.mark.parametrize(
    "field,value",
    [("role", None), ("pair_id", "f" * 64), ("rules", None), ("rules", {"currency": "USD"})],
)
def test_frozen_binding_negative_starts_from_valid_current_metadata(captured, side, field, value):
    before = []

    def change(row):
        assert_current_opening(captured, row)
        before.append(deepcopy(row["binding"]))
        row["binding"][field] = value

    fixture.pair_values(captured.session, **{side + "_change": change})
    selected = captured.writes[0 if side == "strategy" else 1]
    assert len(before) == 1
    assert selected["binding"] == {**before[0], field: value}
    assert selected["binding_hash"] == replay.digest(selected["binding"])
