"""Pure boundaries for parent-only normal strategy-overview preparation."""

from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import strategy_overview_live_fixtures as fixtures


class _Session:
    def __init__(self, scalar_values=(0, 0), account=None):
        self.values = iter(scalar_values)
        self.account = account or SimpleNamespace(role="strategy", revision=0, archived=False)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def begin(self):
        return self

    def scalar(self, _query):
        return next(self.values)

    def get(self, *_args):
        return self.account


def _mock_prepare(monkeypatch, *, account=None, scalars=(0, 0)):
    session = _Session(scalars, account)
    monkeypatch.setattr(fixtures, "Session", lambda *_args: session)
    identity = Mock()
    monkeypatch.setattr(fixtures, "_identity", identity)
    history = SimpleNamespace(
        batch=SimpleNamespace(instrument_id="TEST:OVERVIEW_LIVE"),
        first={"id": "first-v1"},
        second={"id": "same-draft-v2"},
        momentum={"id": "momentum"},
        archived={"id": "archived"},
    )
    representative = Mock(return_value=history)
    monkeypatch.setattr(fixtures, "_representative", representative)
    monkeypatch.setattr(fixtures, "_config", lambda instrument, **values: (instrument, values))
    monkeypatch.setattr(fixtures, "CreateDraft", lambda **values: values)
    editor = {"id": "unpublished", "created_at": datetime.now(UTC).isoformat(), "status": "draft"}
    create = Mock(return_value=editor)
    open_cash = Mock(return_value={"id": "private-cash-account", "orders": []})
    monkeypatch.setattr(fixtures.service, "create_draft", create)
    monkeypatch.setattr(fixtures.accounts, "open_account", open_cash)
    return SimpleNamespace(
        session=session,
        identity=identity,
        representative=representative,
        create=create,
        open_cash=open_cash,
        editor=editor,
    )


def test_parent_preparation_returns_exact_public_inputs_and_private_account_separately(monkeypatch):
    setup = _mock_prepare(monkeypatch)
    engine, task = object(), object()
    # Capture the real-clock writer argument at invocation, not before prepare.
    setup.create.side_effect = lambda *_args: {
        **setup.editor,
        "created_at": datetime.now(UTC).isoformat(),
    }
    value = fixtures.prepare(engine, task)
    assert set(value) == {"editor", "targets", "instrument_id", "cash_account_id"}
    assert value["targets"] == {
        "first_release_id": "first-v1",
        "second_release_id": "same-draft-v2",
        "momentum_release_id": "momentum",
        "archived_release_id": "archived",
    }
    assert value["editor"]["status"] == "draft"
    assert value["cash_account_id"] == "private-cash-account"
    assert "cash_account_id" not in value["targets"]
    setup.identity.assert_called_once_with(engine)
    parent = setup.representative.call_args.args[0]
    assert parent.engine is engine and parent.task is task
    assert parent.clock == [fixtures.HISTORICAL_CHECK]
    supplied = setup.open_cash.call_args.kwargs
    assert supplied["release_id"] == "first-v1" and supplied["test_scope"] is True
    assert supplied["initial_cash"].as_tuple().exponent == 0


@pytest.mark.parametrize(
    "field,value", [("revision", 1), ("role", "benchmark"), ("archived", True)]
)
def test_rejects_non_cash_or_hidden_or_archived_account(monkeypatch, field, value):
    fields = {"role": "strategy", "revision": 0, "archived": False, field: value}
    setup = _mock_prepare(monkeypatch, account=SimpleNamespace(**fields))
    setup.create.side_effect = lambda *_args: {
        **setup.editor,
        "created_at": datetime.now(UTC).isoformat(),
    }
    with pytest.raises(fixtures.OverviewFixtureRejected, match="CASH_ACCOUNT_INVALID"):
        fixtures.prepare(object(), object())


@pytest.mark.parametrize("values", [(1, 0), (0, 1)])
def test_rejects_any_financial_fact_or_order_in_the_prepared_cash_only_chain(monkeypatch, values):
    setup = _mock_prepare(monkeypatch, scalars=values)
    setup.create.side_effect = lambda *_args: {
        **setup.editor,
        "created_at": datetime.now(UTC).isoformat(),
    }
    with pytest.raises(fixtures.OverviewFixtureRejected, match="CASH_ACCOUNT_INVALID"):
        fixtures.prepare(object(), object())


@pytest.mark.parametrize(
    "database", ["laicai_local_20261020", "postgres", "laicai_test_retained", None]
)
def test_business_or_retained_targets_reject_before_connection(database):
    engine = SimpleNamespace(url=SimpleNamespace(database=database), connect=Mock())
    with pytest.raises(fixtures.OverviewFixtureRejected, match="DATABASE_INVALID"):
        fixtures._identity(engine)
    engine.connect.assert_not_called()
