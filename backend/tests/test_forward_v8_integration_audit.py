"""Detached mode/initial-state seams; no real data, source approval or resources."""

from contextlib import nullcontext
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

import pytest

from laicai.execution import accounts, corporate_views, decision_history, kernel, replay

AT = datetime(2026, 10, 25, 10, tzinfo=UTC)


@pytest.fixture
def reader(monkeypatch):
    account = kernel.Account(
        "original-account", "CNY", Decimal("100000"), AT, desired_state="created"
    )
    row = SimpleNamespace(
        id=account.account_id,
        currency="CNY",
        data_mode="real",
        instrument_id="XSHG:510300",
        revision=0,
        created_at=AT,
        initial_cash=account.initial_cash,
        state_hash=replay.account_hash(account),
        binding_hash="a" * 64,
        binding={"initial_state": "created"},
    )

    def scope(session, selected, original):
        if selected != original.data_mode:
            raise accounts.AccountConflict("ACCOUNT_SCOPE_MISMATCH", 403)

    session = SimpleNamespace(
        get=lambda model, identifier: row if identifier == row.id else None,
        scalars=lambda query: [],
        no_autoflush=nullcontext(),
    )
    monkeypatch.setattr(accounts, "_row", lambda *a, **k: row)
    monkeypatch.setattr(accounts, "_reconstruct", lambda *a, **k: (account, [], False))
    monkeypatch.setattr(accounts, "_clock", lambda *a: AT)
    monkeypatch.setattr(corporate_views.account_views, "require_scope", scope)
    monkeypatch.setattr(decision_history.account_views, "require_strategy", lambda row: None)
    monkeypatch.setattr(decision_history, "_database", lambda session: "b" * 64)
    monkeypatch.setattr(decision_history.decision_jobs, "summary", lambda *a: None)
    # CorporateActionJob IDs also use the account ID, and must represent no job here.
    from laicai.execution.corporate_models import CorporateActionJob

    original_get = session.get
    session.get = lambda model, identifier: (
        None if model is CorporateActionJob else original_get(model, identifier)
    )
    return SimpleNamespace(account=account, row=row, session=session)


def test_real_corporate_history_uses_original_account_without_new_source_lookup(reader):
    value = corporate_views.detail(reader.session, reader.row.id, scope="real")
    assert value["data_mode"] == "real" and value["account_revision"] == 0
    assert value["items"] == [] and value["job"] is None
    assert value["coverage"]["status"] == "unknown"


def test_real_decision_history_keeps_the_created_initial_state(reader):
    value = decision_history.load_page(reader.session, reader.row.id, scope="real")
    assert value["items"] == [] and value["watermarks"]["state_hash"] == reader.row.state_hash
    assert value["data_mode"] == "real" and value["next_cursor"] is None
    assert not any("TEST 合成" in text for text in value["limitations"])


@pytest.mark.parametrize("module", [corporate_views, decision_history])
def test_readers_do_not_relabel_real_rows_as_fixture(reader, module):
    with pytest.raises(accounts.AccountConflict, match="ACCOUNT_SCOPE_MISMATCH"):
        (module.detail if module is corporate_views else module.load_page)(
            reader.session, reader.row.id, scope="fixture"
        )


@pytest.mark.parametrize("no_trade", [False, True])
def test_decision_projection_passes_its_original_mode_to_the_frozen_receipt(monkeypatch, no_trade):
    provenance = {
        "snapshot_id": "a" * 64,
        "calendar_id": "b" * 64,
        "observation_id": "c" * 64,
        "source_observed_at": replay.encode(AT),
        "decision_generated_at": replay.encode(AT),
        "input_cutoff": replay.encode(AT),
        "target_weight": "0.9",
        "decision_close_at": replay.encode(AT),
    }
    calls = []

    def receipt(original, *, submitted_at, expected_mode="fixture", expected_instrument_id=None):
        calls.append((expected_mode, expected_instrument_id))
        assert original is provenance
        return None

    monkeypatch.setattr(decision_history.account_views, "_registered_observation", receipt)
    if no_trade:
        value = SimpleNamespace(
            id="d" * 64,
            decision_close=AT,
            consumed_at=AT,
            window_id="e" * 64,
            reason_code="TARGET_ALREADY_MET",
            account_revision=1,
            payload={"plan": {"provenance": provenance}},
        )
        project = decision_history.project_no_trade
    else:
        value = SimpleNamespace(
            id="d" * 64,
            processed_at=AT,
            sequence=1,
            payload={"provenance": provenance, "request": {"order_id": "f" * 64}},
        )
        project = decision_history.project_submit
    result = project(value, expected_mode="real", expected_instrument_id="XSHG:510300")
    assert result["kind"] == ("no_trade" if no_trade else "submitted")
    assert calls == [("real", "XSHG:510300")]
