"""Synthetic new-execution withdrawal checks, not real provider authorization."""

from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from resume_fixtures import fixture_rules
from test_execution_v8_subjects import NOW, Session, bound_row

from laicai.execution import benchmark_sources, kernel, replay, resume_gate, signals
from laicai.research.pipeline import digest
from laicai.research.strategies import registry
from laicai.research.strategies.schemas import StrategyConfig


def prospective():
    session = Session("real")
    row = bound_row(session)
    session.identity.capabilities = {"simulation": {"status": "disabled"}}
    account = kernel.Account(
        "synthetic-real-execution-gate",
        "CNY",
        Decimal("100000"),
        NOW - timedelta(days=1),
        desired_state="created",
    )
    row.id, row.created_at, row.archived, row.revision = (
        account.account_id,
        account.created_at,
        False,
        0,
    )
    row.state_hash = replay.account_hash(account)
    return session, row, account


@pytest.mark.parametrize("kind", ["resume", "benchmark"])
def test_new_enable_and_benchmark_activation_reject_withdrawn_cap_before_any_provider(kind):
    session, row, account = prospective()
    if kind == "resume":
        with pytest.raises(resume_gate.ResumeRejected, match="^REAL_SIMULATION_DISABLED$"):
            resume_gate.evaluate(session, row, account, NOW)
    else:
        with pytest.raises(benchmark_sources.SourceRejected, match="^REAL_SIMULATION_DISABLED$"):
            benchmark_sources.load(session, row, now=NOW, rules=fixture_rules())
    assert set(session.operations) <= {"select", "get"}
    assert session.records == {}


def test_new_submission_rejects_withdrawal_before_reading_observation_or_market_membership():
    session, row, _ = prospective()
    account = kernel.Account(row.id, row.currency, Decimal("100000"), row.created_at)
    config = StrategyConfig(
        name="Synthetic mode gate",
        hypothesis="Unit inputs only",
        algorithm_id="dual-ma",
        instrument_ids=(row.instrument_id,),
        parameters={"fast_period": 2, "slow_period": 3},
        minimum_history=3,
    ).model_dump(mode="json")
    release = SimpleNamespace(
        id="synthetic-release",
        published_at=row.created_at,
        config=config,
        config_hash=digest(config),
        code_hash=registry.CODE_HASH,
    )
    snapshot_id = "a" * 64
    session.records[snapshot_id] = SimpleNamespace(instrument_id=row.instrument_id)
    calendar = kernel.Calendar(
        (kernel.Session(NOW + timedelta(hours=1), NOW + timedelta(hours=7)),),
        NOW,
        NOW + timedelta(days=1),
        NOW - timedelta(days=1),
    )
    with pytest.raises(signals.SignalRejected, match="^REAL_SIMULATION_DISABLED$"):
        signals.build_submission(
            session,
            account=account,
            release=release,
            snapshot_id=snapshot_id,
            rules=fixture_rules(),
            calendar=calendar,
            submitted_at=NOW,
            expected_mode="real",
            expected_instrument_id=row.instrument_id,
        )
    assert session.operations == ["get", "select", "get"]
