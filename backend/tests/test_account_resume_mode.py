"""Guarded ABI seams, not evidence that any real source/account is approved."""

from contextlib import nullcontext
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest
from test_simulation_creation_service import AT

from laicai.execution import (
    account_views,
    accounts,
    benchmark_service,
    kernel,
    replay,
    resume_contract,
)


@pytest.mark.parametrize("mode,instrument", [("real", "XSHG:510300"), ("fixture", "TEST:MODE")])
@pytest.mark.parametrize("reader", [True, False])
def test_resume_uses_original_account_mode_for_the_frozen_validator(
    monkeypatch, mode, instrument, reader
):
    row = SimpleNamespace(
        id="account-original",
        instrument_id=instrument,
        data_mode=mode,
        revision=0,
        role="strategy",
        created_at=AT,
    )
    account = kernel.Account(row.id, "CNY", Decimal("100000"), AT, desired_state="created")
    proof = {
        "valid_until": replay.encode(AT + timedelta(hours=2)),
        "decision": {"closes_at": replay.encode(AT + timedelta(hours=1))},
    }
    calls = []

    def validate(original, payload, clock, *, expected_mode="fixture", expected_instrument_id=None):
        assert original is account and payload["proof"] is proof
        assert expected_mode == mode and expected_instrument_id == instrument
        calls.append((expected_mode, expected_instrument_id))

    monkeypatch.setattr(accounts, "utc_now", lambda: AT + timedelta(seconds=1))
    monkeypatch.setattr(accounts, "_row", lambda *a, **k: row)
    monkeypatch.setattr(accounts, "_reconstruct", lambda *a, **k: (account, [], False))
    monkeypatch.setattr(account_views, "require_scope", lambda *a, **k: None)
    monkeypatch.setattr(accounts, "account_gate", lambda *a, **k: None)
    monkeypatch.setattr(accounts.resume_gate, "evaluate", lambda *a: proof)
    monkeypatch.setattr(resume_contract, "validate", validate)
    session = SimpleNamespace(begin_nested=nullcontext)
    if reader:
        result = account_views.resume_check(session, row.id, scope=mode)
        assert result["resume_allowed"] is True and result["data_mode"] == mode
    else:

        def command(session, key, operation, request, action):
            assert request["test_scope"] is (mode == "fixture")
            return action()

        monkeypatch.setattr(accounts, "_command", command)
        monkeypatch.setattr(benchmark_service, "lock_experiment_accounts", lambda *a: (row, None))
        monkeypatch.setattr(benchmark_service, "prepare_pending_activation", lambda *a, **k: None)
        monkeypatch.setattr(benchmark_service, "activate_pending_experiment", lambda *a, **k: None)
        monkeypatch.setattr(accounts, "_append", lambda *a, **k: {"synthetic_guarded_seam": True})
        assert accounts.resume_account(
            session,
            row.id,
            expected_revision=0,
            check_id=resume_contract.check_id(proof),
            key="resume:original",
            test_scope=mode == "fixture",
        ) == {"synthetic_guarded_seam": True}
    assert calls == [(mode, instrument)]
