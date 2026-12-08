"""Real storage/HTTP read-through and isolation of passive accounts from controls."""

from copy import deepcopy
from decimal import Decimal

import pytest
from benchmark_fixtures import seed
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import database, key, workspace
from test_execution_accounts_postgres import seed as standalone_seed

from laicai.execution import account_views, accounts, benchmark_sources, benchmark_views
from laicai.main import create_app
from laicai.platform.config import Settings

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def test_read_shows_precommitted_plan_and_independent_cash_without_source_callbacks(
    workspace, monkeypatch
):
    item = seed(workspace, monkeypatch)
    before = accounts.read_account(workspace, item.benchmark_account_id, test_scope=True)

    def forbidden(*_):
        raise AssertionError("GET cannot load a source")

    monkeypatch.setattr(benchmark_sources, "PROVIDERS", {item.instrument_id: forbidden})
    statements = []

    def capture(_connection, _cursor, statement, *_args):
        statements.append(statement.lstrip().split()[0].upper())

    event.listen(workspace.get_bind(), "before_cursor_execute", capture)
    try:
        view = benchmark_views.detail(workspace, item.strategy_account_id, scope="fixture")
    finally:
        event.remove(workspace.get_bind(), "before_cursor_execute", capture)
    assert set(statements) <= {"SELECT"}
    assert view["status"] == "linked"
    assert view["pair"]["id"] == item.pair_id
    passive = view["pair"]["account"]
    plan = view["pair"]["plan"]
    assert passive["id"] != view["strategy_account_id"]
    assert passive["id"] == item.benchmark_account_id
    assert passive["revision"] == 1
    assert len(passive["orders"]) == 1
    assert passive["orders"][0]["status"] == "accepted"
    assert passive["orders"][0]["confirmation"]["status"] == "waiting"
    assert Decimal(passive["frozen_cash"]) == Decimal(plan["budget"])
    assert Decimal(passive["cash"]) == Decimal(passive["initial_cash"])
    assert Decimal(passive["available_cash"]) + Decimal(passive["frozen_cash"]) == Decimal(
        passive["cash"]
    )
    assert passive["positions"] == []
    assert passive["corporate"] == {
        "receivables": "0",
        "payables": "0",
        "net_dividend_paid": "0",
        "dividend_tax_paid": "0",
    }
    assert "nav" not in passive and "return" not in passive
    assert accounts.read_account(workspace, item.benchmark_account_id, test_scope=True) == before


@pytest.mark.parametrize("state", ["paused", "stopped", "archived"])
def test_parent_lifecycle_does_not_cancel_or_change_precommitted_baseline(
    workspace, monkeypatch, state
):
    item = seed(workspace, monkeypatch)
    before = accounts.read_account(workspace, item.benchmark_account_id, test_scope=True)
    parent = accounts.read_account(workspace, item.strategy_account_id, test_scope=True)
    parent = accounts.set_state(
        workspace,
        item.strategy_account_id,
        state="paused" if state == "archived" else state,
        expected_revision=parent["revision"],
        key=key(),
        test_scope=True,
    )
    if state == "archived":
        accounts.set_archived(
            workspace,
            item.strategy_account_id,
            archived=True,
            expected_revision=parent["revision"],
            key=key(),
            test_scope=True,
        )
    after = accounts.read_account(workspace, item.benchmark_account_id, test_scope=True)
    assert after == before
    view = benchmark_views.detail(workspace, item.strategy_account_id, scope="fixture")
    assert view["pair"]["account"]["revision"] == 1
    assert view["current_revision"] == (2 if state == "archived" else 1)
    assert view["pair"]["policy"]["strategy_lifecycle"] == "independent"


def test_standalone_has_no_fabricated_pair_and_list_excludes_passive(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    standalone = standalone_seed(workspace, monkeypatch)
    result = benchmark_views.detail(workspace, standalone.account_id, scope="fixture")
    assert result["status"] == "not_configured" and result["pair"] is None
    listing = account_views.list_accounts(
        workspace, scope="fixture", include_archived=True, limit=50
    )
    context, context_id = listing["context"], listing["context_id"]
    identifiers, cursors = set(), set()
    # A shared TEST database retains other cases' immutable openings, including
    # later fixture clocks. This case's accounts need not be on the first page.
    while True:
        assert listing["context"] == context and listing["context_id"] == context_id
        page_ids = [entry["id"] for entry in listing["items"]]
        assert len(page_ids) <= 50 and len(page_ids) == len(set(page_ids))
        assert not identifiers.intersection(page_ids)
        assert item.benchmark_account_id not in page_ids
        identifiers.update(page_ids)
        cursor = listing["next_cursor"]
        if not listing["has_more"]:
            assert cursor is None
            break
        assert page_ids and isinstance(cursor, str) and cursor
        assert cursor not in cursors
        cursors.add(cursor)
        listing = account_views.list_accounts(
            workspace,
            scope="fixture",
            include_archived=True,
            limit=50,
            context=context,
            cursor=cursor,
        )
    assert {item.strategy_account_id, standalone.account_id} <= identifiers
    for method in (account_views.detail, account_views.resume_check, benchmark_views.detail):
        with pytest.raises(accounts.AccountConflict, match="BENCHMARK_ACCOUNT_READ_ONLY"):
            method(workspace, item.benchmark_account_id, scope="fixture")


def test_http_read_and_all_generic_controls_preserve_passive_history(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch)
    settings = Settings(database_url=SecretStr(database.url.render_as_string(hide_password=False)))
    with Session(database) as session:
        before = deepcopy(
            accounts.read_account(session, item.benchmark_account_id, test_scope=True)
        )
    with TestClient(create_app(settings), base_url="http://127.0.0.1") as client:
        base = f"/api/v1/simulations/accounts/{item.strategy_account_id}/benchmark"
        response = client.get(base + "?scope=fixture")
        assert response.status_code == 200, response.json()
        assert response.headers["cache-control"] == "no-store"
        assert response.json()["pair"]["account"]["id"] == item.benchmark_account_id
        assert client.get(base + "?scope=real").status_code == 403
        for query in ("scope=fixture&price=1", "scope=fixture&scope=fixture", "scope=bad"):
            assert client.get(base + "?" + query).status_code == 422
        assert client.post(base + "?scope=fixture", json={}).status_code == 405
        passive = f"/api/v1/simulations/accounts/{item.benchmark_account_id}"
        for suffix in ("", "/resume-check", "/benchmark"):
            assert client.get(passive + suffix + "?scope=fixture").status_code == 403
        common = {"confirmed": True, "expected_revision": 1, "idempotency_key": key()}
        commands = (
            ("post", "/state", {**common, "state": "paused"}),
            ("post", "/state", {**common, "state": "stopped"}),
            ("put", "/visibility", {**common, "archived": True}),
            ("post", "/resume", {**common, "check_id": "a" * 64}),
            ("post", f"/orders/{before['orders'][0]['id']}/cancel", common),
        )
        for method, suffix, payload in commands:
            denied = getattr(client, method)(passive + suffix + "?scope=fixture", json=payload)
            assert denied.status_code == 403, denied.json()
            assert denied.json()["detail"]["code"] == "BENCHMARK_ACCOUNT_READ_ONLY"
    with Session(database) as session:
        assert accounts.read_account(session, item.benchmark_account_id, test_scope=True) == before
