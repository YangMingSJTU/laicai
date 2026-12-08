"""Independent PG races, atomic expiry, and read-only corporate-action HTTP.

Committed concurrency/API cases retain only UUID-owned TEST histories. Clocks
are controlled synthetic fixtures; no public clock or evidence endpoint exists.
"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from decimal import Decimal
from threading import Barrier, local
from uuid import uuid4

import pytest
from corporate_fixtures import drain, seed
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import counts, database, workspace

from laicai.execution import (
    accounts,
    corporate_actions,
    corporate_jobs,
    corporate_service,
    corporate_sources,
)
from laicai.execution.corporate_models import CorporateActionJob, SimulationActionEvidence
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.main import create_app
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


def action_facts(session, account_id):
    return list(
        session.scalars(
            select(SimulationFact)
            .where(SimulationFact.account_id == account_id, SimulationFact.operation == "action")
            .order_by(SimulationFact.sequence)
        )
    )


def financial_snapshot(session, account_id):
    row = session.get(SimulationAccount, account_id)
    return deepcopy((row.revision, row.state_hash, row.projection, counts(session, account_id)))


def receipt_count(session, account_id):
    return session.scalar(
        select(func.count())
        .select_from(SimulationActionEvidence)
        .where(SimulationActionEvidence.account_id == account_id)
    )


def settings_for(database):
    return Settings(
        database_url=SecretStr(database.url.render_as_string(hide_password=False)), static_dir=None
    )


@pytest.mark.parametrize("phase,previous", [("record", 0), ("accrue", 1), ("pay", 2), ("split", 3)])
def test_two_sessions_competing_for_same_phase_publish_one_fact_and_command(
    database, monkeypatch, phase, previous
):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch, split=True)
        for _ in range(previous):
            corporate_service.refresh(session, item.account_id, test_scope=True)
        before = financial_snapshot(session, item.account_id)

    # Both unlocked discovery reads see the same candidate before either takes
    # the command/account locks. Later locked rechecks must not meet this barrier.
    barrier = Barrier(2)
    per_thread = local()
    supplied = deepcopy(item.corporate_input)

    def provider(*_):
        if not getattr(per_thread, "discovered", False):
            per_thread.discovered = True
            barrier.wait(timeout=15)
        return supplied

    monkeypatch.setattr(corporate_sources, "PROVIDERS", {item.instrument_id: provider})

    def publish(_):
        # Separate worker-style pools leave each read-only provider its own
        # connection; a barrier must not exhaust the application's tiny pool.
        engine = create_database_engine(settings_for(database))
        try:
            with Session(engine) as session, session.begin():
                session.execute(text("SET LOCAL statement_timeout = '20s'"))
                return corporate_service.refresh(session, item.account_id, test_scope=True)
        finally:
            engine.dispose()

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(publish, range(2)))
    assert results[0] == results[1]
    with Session(database) as session:
        facts = action_facts(session, item.account_id)
        assert len(facts) == previous + 1
        assert facts[-1].payload["phase"] == phase
        assert session.get(SimulationAccount, item.account_id).revision == before[0] + 1
        commands = list(
            session.scalars(
                select(SimulationCommand).where(
                    SimulationCommand.account_id == item.account_id,
                    SimulationCommand.operation == "action",
                )
            )
        )
        assert len(commands) == previous + 1
        assert sum(command.key == facts[-1].command_key for command in commands) == 1
        assert accounts.read_account(session, item.account_id, test_scope=True) == {
            key: value for key, value in results[0].items() if key != "more_due"
        }
        assert receipt_count(session, item.account_id) == 1


@pytest.mark.parametrize("paid", [True, False])
def test_repeated_independent_dispatches_preserve_single_phase_history(database, monkeypatch, paid):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch, paid=paid, split=paid)
        before = accounts.read_account(session, item.account_id, test_scope=True)
    for _ in range(4):
        assert corporate_jobs.dispatch(database, item.account_id) is True
    with Session(database) as session:
        facts = action_facts(session, item.account_id)
        expected = ["record", "accrue", "pay", "split"] if paid else ["record", "accrue"]
        assert [fact.payload["phase"] for fact in facts] == expected
        current = accounts.read_account(session, item.account_id, test_scope=True)
        assert current["revision"] == before["revision"] + len(expected)
        assert Decimal(current["cash"]) == Decimal(before["cash"]) + (180 if paid else 0)
        assert current["fees"] == before["fees"]
        assert receipt_count(session, item.account_id) == 1
        cursor = session.get(CorporateActionJob, item.account_id)
        assert cursor.status == ("ready" if paid else "blocked")
        assert cursor.reason_code == (None if paid else "ACTION_PAYMENT_UNCONFIRMED")


@pytest.mark.parametrize("slow_stage", ["replay", "head", "job"])
def test_policy_expiring_during_financial_publish_rolls_back_whole_transaction(
    workspace, monkeypatch, slow_stage
):
    item = seed(workspace, monkeypatch)
    before = financial_snapshot(workspace, item.account_id)
    original_clock = item.clock.now
    deadline = original_clock + timedelta(seconds=1)
    monkeypatch.setattr(
        corporate_sources,
        "FINALIZATION_APPROVALS",
        tuple(replace(entry, valid_through=deadline) for entry in item.corporate_final_approvals),
    )
    target, name = {
        "replay": (corporate_actions, "apply"),
        "head": (accounts, "_append"),
        "job": (corporate_service, "_job"),
    }[slow_stage]
    original = getattr(target, name)
    calls = 0

    def slow(*args, **kwargs):
        nonlocal calls
        result = original(*args, **kwargs)
        calls += 1
        # First pure apply is the preparation check; second is actual _append.
        if slow_stage != "replay" or calls == 2:
            item.clock.now = deadline
        return result

    monkeypatch.setattr(target, name, slow)
    try:
        with (
            pytest.raises(corporate_actions.ActionRejected, match="CORPORATE_APPROVAL_EXPIRED"),
            workspace.begin_nested(),
        ):
            corporate_service.refresh(workspace, item.account_id, test_scope=True)
    finally:
        item.clock.now = original_clock
    assert calls == (2 if slow_stage == "replay" else 1)
    assert financial_snapshot(workspace, item.account_id) == before
    assert receipt_count(workspace, item.account_id) == 0
    assert workspace.get(CorporateActionJob, item.account_id) is None
    assert action_facts(workspace, item.account_id) == []


@pytest.fixture
def api_case(database, monkeypatch):
    with Session(database) as session, session.begin():
        item = seed(session, monkeypatch, split=True)
        drain(session, item)
    with TestClient(create_app(settings_for(database))) as client:
        yield client, item, f"/api/v1/simulations/accounts/{item.account_id}/corporate-actions"


def test_get_api_reads_saved_facts_without_provider_refresh_or_any_write(
    database, monkeypatch, api_case
):
    client, item, path = api_case
    with Session(database) as session:
        before = financial_snapshot(session, item.account_id)
        receipts = receipt_count(session, item.account_id)

    def forbidden(*_, **__):
        pytest.fail("a read API must not run a provider or accounting refresh")

    monkeypatch.setattr(corporate_service, "refresh", forbidden)
    monkeypatch.setattr(corporate_sources, "PROVIDERS", {item.instrument_id: forbidden})
    statements = []

    def capture(_connection, _cursor, statement, _parameters, _context, _many):
        statements.append(statement.strip().split()[0].upper())

    event.listen(client.app.state.engine, "before_cursor_execute", capture)
    try:
        responses = [client.get(path, params={"scope": "fixture"}) for _ in range(3)]
    finally:
        event.remove(client.app.state.engine, "before_cursor_execute", capture)
    assert all(response.status_code == 200 for response in responses)
    assert all(response.headers["cache-control"] == "no-store" for response in responses)
    payload = responses[0].json()
    assert all(response.json() == payload for response in responses)
    assert payload["data_mode"] == "fixture" and payload["account_id"] == item.account_id
    assert payload["totals"]["net_dividend_paid"] == "180"
    assert [entry["financial_stage"] for entry in payload["items"]] == ["applied", "paid"]
    assert all(
        set(entry["source"])
        == {"source_id", "receipt_id", "input_hash", "available_at", "recorded_at"}
        for entry in payload["items"]
    )
    assert not set(statements) & {"INSERT", "UPDATE", "DELETE"}
    with Session(database) as session:
        assert financial_snapshot(session, item.account_id) == before
        assert receipt_count(session, item.account_id) == receipts


@pytest.mark.parametrize("scope,status", [(None, 403), ("real", 403), ("invalid", 422)])
def test_get_requires_explicit_fixture_scope(api_case, scope, status):
    client, _, path = api_case
    response = client.get(path, params={} if scope is None else {"scope": scope})
    assert response.status_code == status
    if status == 403:
        assert response.json()["detail"]["code"] == "ACCOUNT_SCOPE_MISMATCH"


@pytest.mark.parametrize(
    "query",
    [
        "now=2030-01-01T00:00:00Z",
        "as_of=2030-01-01T00:00:00Z",
        "known_at=2030-01-01T00:00:00Z",
        "recorded_at=2030-01-01T00:00:00Z",
        "payment_confirmed_at=2030-01-01T00:00:00Z",
        "price=0",
        "account_id=another-account",
        "receipt_id=another-receipt",
        "scope=fixture",
    ],
)
def test_get_rejects_client_clocks_inputs_and_ambiguous_or_cross_account_query(api_case, query):
    client, _, path = api_case
    response = client.get(path + "?scope=fixture&" + query)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "INVALID_ACCOUNT_QUERY"


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
def test_no_public_evidence_clock_or_accounting_write_route(database, api_case, method):
    client, item, path = api_case
    with Session(database) as session:
        before = financial_snapshot(session, item.account_id)
    response = client.request(
        method,
        path + "?scope=fixture",
        json={"now": "2030-01-01T00:00:00Z", "payment_confirmed_at": "2030-01-01T00:00:00Z"},
    )
    assert response.status_code == 405
    with Session(database) as session:
        assert financial_snapshot(session, item.account_id) == before


def test_cross_origin_read_has_no_cors_permission_and_preflight_cannot_enable_writes(api_case):
    client, _, path = api_case
    origin = "https://untrusted.example"
    response = client.get(path + "?scope=fixture", headers={"Origin": origin})
    assert response.status_code == 200
    assert "access-control-allow-origin" not in response.headers
    response = client.options(
        path,
        headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
    )
    assert response.status_code == 405
    assert "access-control-allow-origin" not in response.headers


def test_read_of_unknown_account_cannot_fall_back_to_another_account(api_case):
    client, _, _ = api_case
    response = client.get(f"/api/v1/simulations/accounts/{uuid4()}/corporate-actions?scope=fixture")
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "ACCOUNT_NOT_FOUND"


def test_same_source_action_identifier_remains_strictly_scoped_to_each_account(
    database, monkeypatch
):
    with Session(database) as session, session.begin():
        paid = seed(session, monkeypatch)
        drain(session, paid)
        pending = seed(session, monkeypatch, paid=False)
        drain(session, pending)
    with TestClient(create_app(settings_for(database))) as client:
        views = []
        for item in (paid, pending):
            response = client.get(
                f"/api/v1/simulations/accounts/{item.account_id}/corporate-actions?scope=fixture"
            )
            assert response.status_code == 200, response.text
            payload = response.json()
            assert payload["account_id"] == item.account_id
            assert payload["instrument_id"] == item.instrument_id
            assert payload["items"][0]["action_id"] == "dividend-one"
            views.append(payload)
    assert views[0]["totals"]["net_dividend_paid"] == "180"
    assert views[1]["totals"]["net_dividend_paid"] == "0"
    assert views[1]["totals"]["receivables"] == "200"
    assert views[1]["totals"]["payables"] == "20"
    assert (
        views[0]["items"][0]["source"]["receipt_id"] != views[1]["items"][0]["source"]["receipt_id"]
    )
    with Session(database) as session:
        for item, view in zip((paid, pending), views, strict=True):
            evidence = session.get(
                SimulationActionEvidence, view["items"][0]["source"]["receipt_id"]
            )
            assert evidence.account_id == item.account_id
