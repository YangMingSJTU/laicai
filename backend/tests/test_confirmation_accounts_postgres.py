"""Account publication and local HTTP boundaries on an isolated real PostgreSQL DB."""

from datetime import datetime, timedelta
from decimal import Decimal
from uuid import uuid4

import pytest
import test_execution_accounts_postgres as account_fixtures
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import (
    counts,
    database,
    key,
    seed,
    submit,
    workspace,
)

from laicai.execution import account_routes, accounts, evidence, kernel
from laicai.execution.models import SimulationAccount, SimulationConfirmationRun, SimulationFact
from laicai.main import create_app
from laicai.platform.config import Settings

pytestmark = pytest.mark.integration
# Imported fixtures are intentionally shared with T16A's rollback-protected tests.
__all__ = ["database", "workspace"]


def mature(item, monkeypatch):
    opening = kernel.next_legal_session(item.clock.now, item.calendar)
    item.clock.now = opening.closes_at + timedelta(seconds=1)
    monkeypatch.setattr(evidence, "utc_now", lambda: item.clock.now)
    return opening


def receipt(session, item, opening, *, state="tradable", price="130"):
    return evidence.register_evidence(
        session,
        kernel.OpenEvidence(
            key(),
            item.instrument_id,
            opening.opens_at,
            item.clock.now,
            state,
            Decimal(price) if price is not None else None,
        ),
        test_scope=True,
    )


def confirm(session, item, accepted, record=None, **changes):
    return accounts.confirm_order(
        session,
        item.account_id,
        **{
            "order_id": accepted["orders"][0]["id"],
            "evidence_id": record.id if record else None,
            "key": key(),
            "test_scope": True,
            **changes,
        },
    )


def test_submit_atomically_creates_a_bound_confirmation_intent(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    run = workspace.scalar(
        select(SimulationConfirmationRun).where(
            SimulationConfirmationRun.account_id == item.account_id
        )
    )
    fact = workspace.get(SimulationFact, run.submit_fact_id)
    assert run.status == "waiting" and run.attempt == 0
    assert run.order_id == accepted["orders"][0]["id"]
    assert fact.operation == "submit" and fact.payload["request"]["order_id"] == run.order_id
    assert run.due_at == datetime.fromisoformat(accepted["orders"][0]["confirmation_due_at"])


def test_intent_insert_failure_rolls_back_submission_and_reservation(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    connection = workspace.connection()

    def fail(conn, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO confirmation_runs"):
            raise RuntimeError("injected durable intent failure")

    event.listen(connection, "before_cursor_execute", fail)
    try:
        with pytest.raises(RuntimeError, match="durable intent"), workspace.begin_nested():
            submit(workspace, item)
    finally:
        event.remove(connection, "before_cursor_execute", fail)
    assert counts(workspace, item.account_id) == (0, 1)
    assert accounts.read_account(workspace, item.account_id, test_scope=True) == item.opened


def test_early_confirmation_is_rejected_and_missing_does_not_release_cash(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    with pytest.raises(accounts.AccountConflict, match="CONFIRMATION_NOT_DUE"):
        confirm(workspace, item, accepted)
    mature(item, monkeypatch)
    pending = confirm(workspace, item, accepted)
    assert pending["orders"][0]["status"] == "pending"
    assert pending["cash"] == "100000" and pending["frozen_cash"] == "90000"
    assert pending["orders"][0]["confirmed_at"] is None
    original_counts = counts(workspace, item.account_id)
    item.clock.now += timedelta(minutes=15)
    repeated = confirm(workspace, item, accepted)
    assert repeated["revision"] == pending["revision"]
    assert repeated["event_count"] == pending["event_count"]
    assert counts(workspace, item.account_id) == (original_counts[0], original_counts[1] + 1)


def test_pending_then_partial_fill_and_terminal_revision_does_not_reprice(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    opening = mature(item, monkeypatch)
    confirm(workspace, item, accepted)
    record = receipt(workspace, item, opening)
    command_key = key()
    filled = confirm(workspace, item, accepted, record, key=command_key)
    order = filled["orders"][0]
    assert order["quantity"] == "600" and order["filled_quantity"] == "200"
    assert order["cancelled_quantity"] == "400" and order["status"] == "partial_cancelled"
    assert order["commission"] == "26" and order["tax"] == "0"
    assert order["execution_price"] == "130"
    assert filled["cash"] == "73974" and filled["frozen_cash"] == "0"
    assert filled["fees"] == "26" and filled["valuation"] is None
    assert confirm(workspace, item, accepted, record, key=command_key) == filled
    item.clock.now += timedelta(minutes=1)
    revised = receipt(workspace, item, opening, price="131")
    unchanged = confirm(workspace, item, accepted, revised)
    assert unchanged["state_hash"] == filled["state_hash"]
    assert unchanged["orders"] == filled["orders"] and unchanged["cash"] == "73974"
    workspace.expire_all()
    reread = accounts.read_account(workspace, item.account_id, test_scope=True)
    assert reread["state_hash"] == filled["state_hash"]
    assert reread["orders"] == filled["orders"]


@pytest.mark.parametrize("state", ["suspended", "zero_volume", "price_limit_blocked"])
def test_explicit_nontradable_evidence_cancels_without_fabricated_fill(
    workspace, monkeypatch, state
):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    opening = mature(item, monkeypatch)
    result = confirm(
        workspace, item, accepted, receipt(workspace, item, opening, state=state, price=None)
    )
    assert result["cash"] == "100000" and result["frozen_cash"] == "0"
    assert result["orders"][0]["status"] == "cancelled"
    assert result["orders"][0]["filled_quantity"] == "0"
    assert result["orders"][0]["execution_price"] is None
    assert result["orders"][0]["reason"] == state and result["fees"] == "0"


@pytest.mark.parametrize("state", ["paused", "stopped"])
def test_confirmation_continues_for_locked_paused_or_stopped_accounts(
    workspace, monkeypatch, state
):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    opening = mature(item, monkeypatch)
    accounts.set_state(
        workspace, item.account_id, state=state, expected_revision=1, key=key(), test_scope=True
    )
    result = confirm(workspace, item, accepted, receipt(workspace, item, opening))
    assert result["desired_state"] == state
    assert result["orders"][0]["status"] == "partial_cancelled" and result["cash"] == "73974"


def test_wrong_instrument_receipt_cannot_settle_another_account(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    other = seed(workspace, monkeypatch)
    opening = mature(other, monkeypatch)
    monkeypatch.setattr(accounts, "utc_now", lambda: other.clock.now)
    record = receipt(workspace, other, opening)
    with pytest.raises(accounts.AccountConflict, match="OPEN_EVIDENCE_CONTEXT_MISMATCH"):
        confirm(workspace, item, accepted, record)
    assert counts(workspace, item.account_id) == (1, 2)


def test_final_attempt_guard_failure_prevents_ledger_publication(workspace, monkeypatch):
    item = seed(workspace, monkeypatch)
    accepted = submit(workspace, item)
    opening = mature(item, monkeypatch)
    record = receipt(workspace, item, opening)
    calls = []

    def guard(now):
        calls.append(now)
        if len(calls) == 2:
            raise RuntimeError("lease expired after evidence preparation")

    with pytest.raises(RuntimeError, match="lease expired"), workspace.begin_nested():
        confirm(workspace, item, accepted, record, guard=guard)
    assert len(calls) == 2 and counts(workspace, item.account_id) == (1, 2)
    assert (
        accounts.read_account(workspace, item.account_id, test_scope=True)["frozen_cash"] == "90000"
    )


@pytest.fixture
def api(workspace, database, monkeypatch):
    # Other concurrency tests intentionally retain frozen histories. Give this
    # rollback-only fixture the newest synthetic time so bounded listing tests
    # do not depend on UUID ordering or the number of earlier test runs.
    latest = workspace.scalar(
        select(SimulationAccount.created_at).order_by(SimulationAccount.created_at.desc()).limit(1)
    )
    if latest is not None:

        class FixtureDatetime(datetime):
            @classmethod
            def now(cls, tz=None):
                return max(datetime.now(tz), (latest + timedelta(days=1)).astimezone(tz))

        monkeypatch.setattr(account_fixtures, "datetime", FixtureDatetime)
    item = seed(workspace, monkeypatch)
    connection = workspace.connection()
    settings = Settings(
        database_url=SecretStr(database.url.render_as_string(hide_password=False)), static_dir=None
    )
    monkeypatch.setattr(
        account_routes,
        "Session",
        lambda engine: Session(
            connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ),
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8017") as client:
        yield client, item, workspace


def path(item):
    return f"/api/v1/simulations/accounts/{item.account_id}"


def test_real_list_never_exposes_fixture_and_explicit_fixture_detail_is_derived_only(api):
    client, item, _ = api
    actual = client.get("/api/v1/simulations/accounts").json()
    assert actual["items"] == [] and actual["data_mode"] == "real"
    response = client.get("/api/v1/simulations/accounts?scope=fixture")
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    row = next(row for row in response.json()["items"] if row["id"] == item.account_id)
    assert row["health"] == "ready" and row["cash"] == "100000"
    assert client.get(path(item)).status_code == 403
    detail = client.get(path(item) + "?scope=fixture").json()
    assert detail["valuation"] is None and detail["data_mode"] == "fixture"
    assert detail["checked_at"] and detail["events"] == [] and detail["orders"] == []
    assert "source_evidence" not in detail and "password" not in str(detail)


@pytest.mark.parametrize("confirmed", [False, 1, "true", None])
def test_http_lifecycle_requires_an_explicit_strict_confirmation(api, confirmed):
    client, item, session = api
    response = client.post(
        path(item) + "/state?scope=fixture",
        json={
            "state": "paused",
            "expected_revision": 0,
            "idempotency_key": key(),
            "confirmed": confirmed,
        },
    )
    assert response.status_code == 422 and counts(session, item.account_id) == (0, 1)


def test_http_actions_are_revision_checked_and_modes_cannot_be_bypassed(api):
    client, item, session = api
    body = {"state": "paused", "expected_revision": 0, "idempotency_key": key(), "confirmed": True}
    assert client.post(path(item) + "/state", json=body).status_code == 403
    accepted = client.post(path(item) + "/state?scope=fixture", json=body)
    assert accepted.status_code == 200 and accepted.json()["desired_state"] == "paused"
    assert client.post(path(item) + "/state?scope=fixture", json=body).status_code == 200
    stale = client.post(
        path(item) + "/state?scope=fixture",
        json={**body, "state": "stopped", "idempotency_key": key()},
    )
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "REVISION_CONFLICT"
    assert counts(session, item.account_id) == (1, 2)
    archived = client.put(
        path(item) + "/visibility?scope=fixture",
        json={
            "archived": True,
            "expected_revision": 1,
            "idempotency_key": key(),
            "confirmed": True,
        },
    )
    assert archived.status_code == 200 and archived.json()["archived"] is True
    hidden = client.get("/api/v1/simulations/accounts?scope=fixture").json()["items"]
    assert item.account_id not in [row["id"] for row in hidden]
    visible = client.get("/api/v1/simulations/accounts?scope=fixture&include_archived=true").json()[
        "items"
    ]
    assert item.account_id in [row["id"] for row in visible]


def test_http_cancel_releases_cash_but_cannot_supply_execution_price(api):
    client, item, session = api
    accepted = submit(session, item)
    order = accepted["orders"][0]
    body = {"expected_revision": 1, "idempotency_key": key(), "confirmed": True}
    url = path(item) + "/orders/" + order["id"] + "/cancel?scope=fixture"
    assert client.post(url, json={**body, "price": "1"}).status_code == 422
    detail = client.get(path(item) + "?scope=fixture").json()
    assert detail["orders"][0]["can_cancel"] is True
    cancelled = client.post(url, json=body)
    assert cancelled.status_code == 200 and cancelled.json()["frozen_cash"] == "0"
    assert cancelled.json()["orders"][0]["can_cancel"] is False


@pytest.mark.parametrize(
    "query", ["scope=fixture&now=2000", "scope=fixture&scope=real", "scope=fixture&approved=true"]
)
def test_extra_or_repeated_account_queries_cannot_change_authority(api, query):
    client, item, _ = api
    assert client.get(path(item) + "?" + query).status_code == 422


def test_browser_cross_origin_writes_and_public_order_creation_remain_forbidden(api):
    client, item, session = api
    body = {"state": "paused", "expected_revision": 0, "idempotency_key": key(), "confirmed": True}
    assert (
        client.post(
            path(item) + "/state?scope=fixture",
            json=body,
            headers={"Origin": "https://hostile.example"},
        ).status_code
        == 403
    )
    assert client.post("/api/v1/simulations", json={"scope": "fixture"}).status_code == 403
    assert client.post("/api/v1/simulations/accounts", json=body).status_code == 405
    assert client.post(path(item) + "/orders", json={"price": "1"}).status_code == 404
    assert counts(session, item.account_id) == (0, 1)


def test_corrupt_projection_is_unavailable_not_zero_in_the_list(api):
    client, item, session = api
    row = session.get(SimulationAccount, item.account_id)
    row.projection = {}
    session.flush()
    response = client.get("/api/v1/simulations/accounts?scope=fixture")
    record = next(row for row in response.json()["items"] if row["id"] == item.account_id)
    assert record["health"] == "invalid" and record["cash"] is None
    assert client.get(path(item) + "?scope=fixture").status_code == 409


def test_unknown_account_never_becomes_empty_cash(api):
    client, _, _ = api
    assert client.get(f"/api/v1/simulations/accounts/{uuid4()}?scope=fixture").status_code == 404
