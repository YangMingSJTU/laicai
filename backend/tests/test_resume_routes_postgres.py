"""Resume HTTP is a guarded lifecycle command, never an order/clock/evidence API."""

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from resume_account_fixtures import key, seed
from sqlalchemy.orm import Session
from test_execution_accounts_postgres import counts, database, workspace

from laicai.execution import account_routes, resume_gate
from laicai.main import create_app
from laicai.platform.config import Settings

pytestmark = pytest.mark.integration
__all__ = ["database", "workspace"]


@pytest.fixture
def api(workspace, database, monkeypatch):
    item = seed(workspace, monkeypatch)
    connection = workspace.connection()
    monkeypatch.setattr(
        account_routes,
        "Session",
        lambda engine: Session(
            connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ),
    )
    settings = Settings(
        database_url=SecretStr(database.url.render_as_string(hide_password=False)), static_dir=None
    )
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8018") as client:
        base = f"/api/v1/simulations/accounts/{item.account_id}"
        response = client.get(base + "/resume-check?scope=fixture")
        assert response.status_code == 200 and response.json()["status"] == "ready", response.text
        body = {
            "expected_revision": 1,
            "idempotency_key": key(),
            "confirmed": True,
            "check_id": response.json()["check_id"],
        }
        yield client, item, workspace, base, body


def test_get_is_nonmutating_and_post_returns_new_durable_schedule(api):
    client, item, session, base, body = api
    assert counts(session, item.account_id) == (1, 2)
    response = client.post(base + "/resume?scope=fixture", json=body)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    detail = response.json()
    assert detail["desired_state"] == "running" and detail["revision"] == 2
    assert detail["decision_schedule"]["status"] == "waiting" and detail["orders"] == []
    assert client.post(base + "/resume?scope=fixture", json=body).status_code == 200
    assert counts(session, item.account_id) == (2, 3)
    assert (
        client.post(
            base + "/resume?scope=fixture", json={**body, "idempotency_key": key()}
        ).status_code
        == 409
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("confirmed", False),
        ("confirmed", "true"),
        ("confirmed", 1),
        ("expected_revision", True),
        ("expected_revision", "1"),
        ("check_id", "bad"),
        ("check_id", None),
        ("price", "0"),
        ("clock", "2026-09-01"),
        ("proof", {}),
        ("calendar", {}),
    ],
)
def test_client_cannot_supply_prices_evidence_clock_or_coerced_authority(api, field, value):
    client, item, session, base, body = api
    response = client.post(base + "/resume?scope=fixture", json={**body, field: value})
    assert response.status_code == 422 and counts(session, item.account_id) == (1, 2)


@pytest.mark.parametrize(
    "query", ["scope=fixture&now=x", "scope=fixture&scope=fixture", "scope=fixture&price=10"]
)
def test_unknown_or_repeated_query_is_rejected(api, query):
    client, _, _, base, body = api
    assert client.get(base + "/resume-check?" + query).status_code == 422
    assert client.post(base + "/resume?" + query, json=body).status_code == 422


def test_mode_and_cross_origin_write_boundary(api):
    client, item, session, base, body = api
    assert client.get(base + "/resume-check").status_code == 403
    assert client.post(base + "/resume", json=body).status_code == 403
    assert (
        client.post(
            base + "/resume?scope=fixture",
            json=body,
            headers={"Origin": "https://untrusted.example"},
        ).status_code
        == 403
    )
    assert counts(session, item.account_id) == (1, 2)


def test_lost_provider_is_blocked_not_zero_and_old_check_cannot_resume(api, monkeypatch):
    client, item, session, base, body = api
    monkeypatch.setattr(resume_gate, "PROVIDERS", {})
    response = client.get(base + "/resume-check?scope=fixture")
    data = response.json()
    assert response.status_code == 200 and data["status"] == "blocked"
    assert data["check_id"] is data["valid_until"] is data["first_decision"] is None
    assert data["reasons"][0]["code"] == "RESUME_EVIDENCE_MISSING"
    assert client.post(base + "/resume?scope=fixture", json=body).status_code == 409
    assert counts(session, item.account_id) == (1, 2)
