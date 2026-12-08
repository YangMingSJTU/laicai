"""Small pure guards for independent passive accounts and their read model."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql

from laicai.execution import account_views, accounts, benchmark_views, decision_jobs


def test_passive_accounts_cannot_enter_generic_controls_or_strategy_configuration():
    passive = SimpleNamespace(role="benchmark")
    with pytest.raises(accounts.AccountConflict, match="BENCHMARK_ACCOUNT_READ_ONLY"):
        account_views.require_strategy(passive)
    with pytest.raises(decision_jobs.DecisionRejected, match="BENCHMARK_ACCOUNT_READ_ONLY"):
        decision_jobs._config(passive)


def test_confirmation_read_model_keeps_wait_reason_and_future_retry():
    now = datetime(2026, 9, 21, tzinfo=UTC)
    run = SimpleNamespace(
        status="waiting_evidence",
        reason_code="CORPORATE_EVIDENCE_MISSING",
        attempt=4,
        next_attempt_at=now,
        updated_at=now,
    )
    result = benchmark_views._confirmation(run)
    assert result == {
        "status": "waiting_evidence",
        "reason_code": "CORPORATE_EVIDENCE_MISSING",
        "attempt": 4,
        "next_attempt_at": "2026-09-21T00:00:00.000000+00:00",
        "updated_at": "2026-09-21T00:00:00.000000+00:00",
    }
    assert benchmark_views._confirmation(None) is None


def test_strategy_scan_filters_passive_accounts_before_dispatch(monkeypatch):
    from test_decision_jobs import FakeSession

    session = FakeSession(configured="laicai_test_benchmark")
    monkeypatch.setattr(decision_jobs, "Session", lambda *_: session)
    result = decision_jobs.scan(object(), now=datetime(2026, 9, 21, tzinfo=UTC))
    assert result == {"checked": 0, "failed": 0}
    statement = str(
        session.statement.compile(
            dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
        )
    )
    assert "JOIN simulation_accounts" in statement
    assert "simulation_accounts.role = 'strategy'" in statement
