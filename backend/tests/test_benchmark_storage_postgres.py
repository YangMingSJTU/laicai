"""Rollback-only DDL contracts for independent, immutable TEST benchmark pairs.

These deliberately minimal rows exercise storage, not approved business inputs.
Every identity is UUID-owned; no old opening or immutable history is rewritten.
"""

from copy import deepcopy
from datetime import timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
from resume_fixtures import fixture_rules
from sqlalchemy import delete, insert, text, update
from sqlalchemy.exc import DBAPIError
from test_execution_storage_postgres import AT, opening_values
from test_execution_storage_postgres import workspace as workspace  # noqa: F401

from laicai.execution import accounts, replay
from laicai.execution import benchmark as benchmark_plan
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import SimulationAccount
from laicai.market.models import Instrument

pytestmark = pytest.mark.integration
PLAN_KEYS = (
    "contract",
    "policy",
    "instrument_id",
    "currency",
    "created_at",
    "planned_at",
    "rules",
    "calendar",
    "opens_at",
    "closes_at",
    "cutoff_at",
    "quantity",
    "cash_budget",
    "reference",
    "proof",
)


def pair_values(session, *, strategy_change=None, benchmark_change=None, plan_change=None):
    strategy = opening_values(session)
    identity = session.get(Instrument, strategy["instrument_id"])
    # The generic DDL fixture uses XTEST. Change only this newly owned catalog
    # metadata before freezing either opening; immutable accounts are never edited.
    identity.venue = "TEST"
    session.flush()
    benchmark = {**deepcopy(strategy), "id": str(uuid4())}
    identifier = replay.digest(
        {
            "strategy_account_id": strategy["id"],
            "benchmark_account_id": benchmark["id"],
            "key": uuid4().hex,
        }
    )
    rules = replay.encode(fixture_rules())
    subject = {
        "id": identity.id,
        "venue": identity.venue,
        "currency": identity.currency,
        "timezone": identity.timezone,
        "data_mode": "fixture",
    }
    plan = {
        "contract": "benchmark-plan/v2",
        "policy": deepcopy(benchmark_plan.POLICY),
        "instrument_id": strategy["instrument_id"],
        "currency": "CNY",
        "created_at": replay.encode(AT),
        "planned_at": replay.encode(AT),
        "rules": rules,
        "calendar": {"synthetic_storage_test": True},
        "opens_at": replay.encode(AT + timedelta(days=1)),
        "closes_at": replay.encode(AT + timedelta(days=1, hours=6)),
        "cutoff_at": replay.encode(AT + timedelta(days=1, minutes=-15)),
        "quantity": "100",
        "cash_budget": "10000",
        "reference": {"close": "10", "volume": "10000"},
        "proof": {
            "synthetic_storage_test": True,
            "inputs": {
                "request": {
                    "instrument_id": identity.id,
                    **{k: v for k, v in subject.items() if k != "id"},
                }
            },
        },
    }
    if plan_change:
        plan_change(plan)
    for account, role, changes in (
        (strategy, "strategy", strategy_change),
        (benchmark, "benchmark", benchmark_change),
    ):
        account["role"] = role
        account["binding"] = {
            "synthetic_storage_test": True,
            "role": role,
            "name": "Benchmark DDL fixture",
            "release_id": account["release_id"],
            "data_mode": account["data_mode"],
            "instrument_id": account["instrument_id"],
            "currency": account["currency"],
            "initial_state": "running",
            "environment": accounts.environment_manifest(),
            "subject": deepcopy(subject),
            "pair_id": identifier,
            "rules": deepcopy(rules),
            "benchmark": {
                "kind": "buy_and_hold",
                "status": "configured",
                "pair_id": identifier,
                **(
                    {"strategy_decision": False, "plan": deepcopy(plan)}
                    if role == "benchmark"
                    else {}
                ),
            },
        }
        account["binding_hash"] = replay.digest(account["binding"])
        if changes:
            changes(account)
        account["binding_hash"] = replay.digest(account["binding"])
        session.execute(insert(SimulationAccount).values(**account))
    policy = {
        "contract": "benchmark-pair/v1",
        "strategy_binding_hash": strategy["binding_hash"],
        "benchmark_binding_hash": benchmark["binding_hash"],
        "plan": plan,
    }
    return {
        "id": identifier,
        "strategy_account_id": strategy["id"],
        "benchmark_account_id": benchmark["id"],
        "created_at": AT,
        "policy": policy,
        "policy_hash": replay.digest(policy),
    }


def paired(session, **kwargs):
    values = pair_values(session, **kwargs)
    session.execute(insert(SimulationBenchmarkPair).values(**values))
    return session.get(SimulationBenchmarkPair, values["id"])


def test_legacy_opening_defaults_to_strategy_without_rewriting_its_binding(workspace):
    values = opening_values(workspace)
    workspace.execute(insert(SimulationAccount).values(**values))
    row = workspace.get(SimulationAccount, values["id"])
    assert row.role == "strategy" and row.binding == values["binding"]
    assert row.binding_hash == values["binding_hash"]
    assert row.created_at == values["created_at"]


@pytest.mark.parametrize("role", [None, "", "unknown", "STRATEGY"])
def test_account_role_is_a_required_closed_enum(workspace, role):
    values = opening_values(workspace) | {"role": role}
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationAccount).values(**values))


@pytest.mark.parametrize(
    "original,replacement", [("strategy", "benchmark"), ("benchmark", "strategy")]
)
def test_role_is_automatically_protected_by_original_opening_trigger(
    workspace, original, replacement
):
    values = opening_values(workspace) | {"role": original}
    workspace.execute(insert(SimulationAccount).values(**values))
    with pytest.raises(DBAPIError, match="opening metadata is immutable"), workspace.begin_nested():
        workspace.execute(
            update(SimulationAccount)
            .where(SimulationAccount.id == values["id"])
            .values(role=replacement)
        )
    assert workspace.get(SimulationAccount, values["id"]).role == original


def test_role_preserves_existing_disposable_head_and_visibility_updates(workspace):
    row = paired(workspace)
    workspace.execute(
        update(SimulationAccount)
        .where(SimulationAccount.id == row.benchmark_account_id)
        .values(revision=1, state_hash="2" * 64, projection={"rebuilt": True}, archived=True)
    )
    account = workspace.get(SimulationAccount, row.benchmark_account_id)
    assert account.role == "benchmark" and account.archived is True
    assert account.revision == 1 and account.projection == {"rebuilt": True}


def test_pair_binds_independent_accounts_frozen_hashes_and_initial_plan(workspace):
    pair = paired(workspace)
    strategy = workspace.get(SimulationAccount, pair.strategy_account_id)
    benchmark = workspace.get(SimulationAccount, pair.benchmark_account_id)
    assert strategy.id != benchmark.id
    assert strategy.role == "strategy" and benchmark.role == "benchmark"
    assert strategy.created_at == benchmark.created_at == pair.created_at
    assert strategy.initial_cash == benchmark.initial_cash == Decimal("10000")
    assert pair.policy["strategy_binding_hash"] == strategy.binding_hash
    assert pair.policy["benchmark_binding_hash"] == benchmark.binding_hash
    assert pair.policy["plan"] == benchmark.binding["benchmark"]["plan"]
    assert replay.digest(pair.policy) == pair.policy_hash


@pytest.mark.parametrize(
    "field", [column.name for column in SimulationBenchmarkPair.__table__.columns]
)
def test_every_pair_field_is_immutable_even_for_noop_update(workspace, field):
    row = paired(workspace)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(
            update(SimulationBenchmarkPair)
            .where(SimulationBenchmarkPair.id == row.id)
            .values(**{field: getattr(row, field)})
        )


def test_pair_delete_is_forbidden(workspace):
    row = paired(workspace)
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(
            delete(SimulationBenchmarkPair).where(SimulationBenchmarkPair.id == row.id)
        )


@pytest.mark.parametrize("field", ["strategy_account_id", "benchmark_account_id"])
def test_pair_requires_both_existing_accounts(workspace, field):
    values = pair_values(workspace) | {field: str(uuid4())}
    with pytest.raises(DBAPIError, match="requires its"), workspace.begin_nested():
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize("case", ["same", "swapped"])
def test_pair_cannot_use_one_balance_twice_or_swap_account_roles(workspace, case):
    values = pair_values(workspace)
    if case == "same":
        values["benchmark_account_id"] = values["strategy_account_id"]
    else:
        values["strategy_account_id"], values["benchmark_account_id"] = (
            values["benchmark_account_id"],
            values["strategy_account_id"],
        )
    with pytest.raises(DBAPIError, match="matching independent"), workspace.begin_nested():
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize(
    "field,value",
    [
        ("created_at", AT + timedelta(seconds=1)),
        ("currency", "USD"),
        ("initial_cash", Decimal("9999")),
        ("role", "strategy"),
    ],
)
def test_pair_rejects_different_opening_boundary_funds_currency_or_roles(workspace, field, value):
    values = pair_values(workspace, benchmark_change=lambda row: row.update({field: value}))
    with pytest.raises(DBAPIError, match="matching independent"), workspace.begin_nested():
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize("field", ["instrument_id", "release_id"])
def test_pair_rejects_other_existing_instrument_or_release_lineage(workspace, field):
    other = opening_values(workspace)
    values = pair_values(workspace, benchmark_change=lambda row: row.update({field: other[field]}))
    with pytest.raises(DBAPIError, match="matching independent"), workspace.begin_nested():
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize("side", ["strategy", "benchmark"])
@pytest.mark.parametrize(
    "field,value",
    [("role", None), ("pair_id", "f" * 64), ("rules", None), ("rules", {"currency": "USD"})],
)
def test_pair_rejects_missing_or_conflicting_frozen_role_pair_and_rules(
    workspace, side, field, value
):
    values = pair_values(
        workspace,
        **{side + "_change": lambda row: row["binding"].update({field: value})},
    )
    with (
        pytest.raises(DBAPIError, match="frozen roles, pair identity and rules"),
        workspace.begin_nested(),
    ):
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize(
    "field", ["contract", "strategy_binding_hash", "benchmark_binding_hash", "plan"]
)
def test_pair_policy_requires_every_explicit_binding_field(workspace, field):
    values = pair_values(workspace)
    del values["policy"][field]
    values["policy_hash"] = replay.digest(values["policy"])
    with pytest.raises(DBAPIError, match="bind both openings"), workspace.begin_nested():
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize(
    "changes",
    [
        {"contract": "benchmark-pair/v0"},
        {"strategy_binding_hash": "f" * 64},
        {"benchmark_binding_hash": "f" * 64},
        {"strategy_binding_hash": None},
        {"benchmark_binding_hash": 1},
        {"plan": {}},
        {"plan": []},
        {"plan": {"different": True}},
        {"extra": "unknown"},
    ],
)
def test_rehashed_policy_cannot_hide_wrong_binding_or_initial_request(workspace, changes):
    values = pair_values(workspace)
    values["policy"].update(changes)
    values["policy_hash"] = replay.digest(values["policy"])
    with pytest.raises(DBAPIError, match="bind both openings"), workspace.begin_nested():
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize("field", PLAN_KEYS)
def test_frozen_plan_missing_field_is_rejected_even_when_both_plan_copies_match(workspace, field):
    values = pair_values(workspace, plan_change=lambda plan: plan.pop(field))
    with (
        pytest.raises(DBAPIError, match="complete typed initial request"),
        workspace.begin_nested(),
    ):
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize("field", PLAN_KEYS)
def test_frozen_plan_wrong_type_is_rejected_even_when_both_plan_copies_match(workspace, field):
    values = pair_values(workspace, plan_change=lambda plan: plan.update({field: None}))
    with (
        pytest.raises(DBAPIError, match="complete typed initial request"),
        workspace.begin_nested(),
    ):
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize(
    "field,value",
    [
        ("extra", True),
        ("instrument_id", "TEST:other"),
        ("currency", "USD"),
        ("rules", {"currency": "USD"}),
    ],
)
def test_frozen_plan_cannot_add_unknown_keys_or_change_account_rules(workspace, field, value):
    values = pair_values(workspace, plan_change=lambda plan: plan.update({field: value}))
    with (
        pytest.raises(DBAPIError, match="complete typed initial request"),
        workspace.begin_nested(),
    ):
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "not-a-hash"),
        ("policy_hash", "x" * 64),
        ("created_at", AT + timedelta(seconds=1)),
        ("policy", []),
    ],
)
def test_pair_storage_shapes_and_creation_anchor_fail_closed(workspace, field, value):
    values = pair_values(workspace) | {field: value}
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))


def test_pair_duplicates_and_cross_pair_account_reuse_are_rejected(workspace):
    first, second = paired(workspace), paired(workspace)
    values = {
        column.name: getattr(first, column.name)
        for column in SimulationBenchmarkPair.__table__.columns
    }
    with pytest.raises(DBAPIError), workspace.begin_nested():
        workspace.execute(insert(SimulationBenchmarkPair).values(**values))
    for field in ("strategy_account_id", "benchmark_account_id"):
        other = values | {field: getattr(second, field)}
        with pytest.raises(DBAPIError), workspace.begin_nested():
            workspace.execute(insert(SimulationBenchmarkPair).values(**other))


def test_database_enforces_distinct_role_uniqueness_and_immutable_trigger(workspace):
    definitions = dict(
        workspace.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE tablename = 'simulation_benchmark_pairs'"
            )
        ).all()
    )
    assert "UNIQUE" in definitions["benchmark_pair_strategy"]
    assert "(strategy_account_id)" in definitions["benchmark_pair_strategy"]
    assert "UNIQUE" in definitions["benchmark_pair_benchmark"]
    assert "(benchmark_account_id)" in definitions["benchmark_pair_benchmark"]
    assert (
        workspace.scalar(
            text(
                "SELECT count(*) FROM pg_trigger "
                "WHERE tgrelid = 'simulation_benchmark_pairs'::regclass AND NOT tgisinternal"
            )
        )
        == 2
    )
