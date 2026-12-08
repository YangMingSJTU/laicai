"""The existing unique profile GET, using only in-process fake SQL boundaries."""

from contextlib import contextmanager
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from test_profile_storage import RECEIVED, identity, read_session, snapshot

from laicai.market import profile_read, profiles, routes
from laicai.market.profile_contract import SOURCE_QUALITY_REASON
from laicai.platform.health import DependencyHealth

PATH = "/api/v1/instruments/XSHG:510300/profile"
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(profiles, "utc_now", lambda: RECEIVED + timedelta(seconds=1))
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as result:
        yield result


def install(monkeypatch, client, row=None, registered=None):
    events = []

    class Connection:
        active = False
        readonly = False

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            events.append("RR")
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            events.append("connection-exit")

        @contextmanager
        def begin(self):
            self.active = True
            events.append("begin")
            try:
                yield
            finally:
                self.active = False
                events.append("transaction-exit")

        def execute(self, statement):
            assert self.active and str(statement) == "SET TRANSACTION READ ONLY"
            self.readonly = True
            events.append("RO")

    connection = Connection()
    client.app.state.engine = SimpleNamespace(connect=Mock(return_value=connection))
    monkeypatch.setattr(
        routes, "database_health", Mock(return_value=DependencyHealth(status="ready"))
    )
    session = read_session(row, registered)

    def enter():
        assert connection.active and connection.readonly
        events.append("session")
        return session

    session.__enter__.side_effect = enter
    session.__exit__.side_effect = lambda *_: events.append("session-exit")

    def factory(bind, *, autoflush):
        assert bind is connection and autoflush is False
        return session

    monkeypatch.setattr(profile_read, "Session", factory)
    return session, events


def rejected(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == code
    assert "summary" not in response.json() and PRIVATE not in response.text


def test_unconfigured_profile_is_honest_empty_not_zero_or_sample(client):
    response = client.get(PATH)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert (
        body["data_mode"] == "unavailable"
        and body["quality"]["reason_code"] == "PROFILE_NOT_COLLECTED"
    )
    assert body["summary"] is None and body["as_of"] is None and body["items"] == []


def test_profile_uses_one_rr_ro_snapshot_and_preserves_exact_report_period(monkeypatch, client):
    row = snapshot()
    session, events = install(monkeypatch, client, row)
    response = client.get(PATH)
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["summary"]["snapshot_id"] == row.id
    assert body["summary"]["net_assets_cny"] == "94872183996.40"
    assert body["summary"]["management_fee_annual_rate"] == "0.0015"
    assert body["summary"]["custody_fee_annual_rate"] == "0.0005"
    assert body["summary"]["fee_effective_from"] is None
    assert body["as_of"] == "2026-06-30" and body["quality"]["reason"] == SOURCE_QUALITY_REASON
    assert events == [
        "RR",
        "begin",
        "RO",
        "session",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]
    assert session.no_autoflush.__enter__.call_count == 1
    session.flush.assert_not_called()
    session.commit.assert_not_called()


def test_empty_database_stays_unavailable(monkeypatch, client):
    session, _ = install(monkeypatch, client)
    response = client.get(PATH)
    assert response.status_code == 200 and response.json()["summary"] is None
    assert response.json()["quality"]["reason_code"] == "PROFILE_NOT_COLLECTED"
    assert session.scalar.call_count == 2


def test_quote_only_does_not_block_profile_and_profile_withdrawal_does(monkeypatch, client):
    registered = identity()
    registered.capabilities["research"] = {
        "status": "disabled",
        "reason_code": "QUOTE_ONLY",
        "reason": "Quotes only.",
    }
    session, _ = install(monkeypatch, client, snapshot(), registered)
    assert client.get(PATH).status_code == 200
    registered.capabilities["profile"] = {
        "status": "disabled",
        "reason_code": "WITHDRAWN",
        "reason": "Withdrawn.",
    }
    session.scalar.side_effect = ["laicai_test_profile"]
    rejected(client.get(PATH), 403, "PROFILE_DISABLED")


@pytest.mark.parametrize("query", ["scope=real", "as_of=2026-06-30", "cursor=any", "x=1&x=2"])
def test_profile_has_no_refresh_url_or_unknown_query_parameter(monkeypatch, client, query):
    health = Mock(side_effect=AssertionError("bad query reached health"))
    monkeypatch.setattr(routes, "database_health", health)
    rejected(client.get(PATH + "?" + query), 422, "INVALID_PROFILE_QUERY")
    health.assert_not_called()


@pytest.mark.parametrize("instrument", ["TEST:UNKNOWN", "510300", "XSHE:510300", "XSHG:510500"])
def test_unreviewed_or_synthetic_identity_is_rejected_before_database(
    monkeypatch, client, instrument
):
    health = Mock(side_effect=AssertionError("bad identity reached health"))
    monkeypatch.setattr(routes, "database_health", health)
    rejected(client.get(f"/api/v1/instruments/{instrument}/profile"), 404, "INSTRUMENT_NOT_FOUND")
    health.assert_not_called()


@pytest.mark.parametrize(
    "state,code",
    [("schema_pending", "MIGRATIONS_REQUIRED"), ("unreachable", "DATABASE_UNAVAILABLE")],
)
def test_schema_preflight_is_separate_and_rejects_before_business_connection(
    monkeypatch, client, state, code
):
    install(monkeypatch, client)
    monkeypatch.setattr(
        routes, "database_health", lambda _: DependencyHealth(status=state, reason_code=code)
    )
    rejected(client.get(PATH), 503, code)
    client.app.state.engine.connect.assert_not_called()


@pytest.mark.parametrize(
    "code",
    [
        "PROFILE_IDENTITY_MISMATCH",
        "PROFILE_PAYLOAD_INVALID",
        "PROFILE_SNAPSHOT_MISMATCH",
        "DATABASE_IDENTITY_MISMATCH",
    ],
)
def test_controlled_storage_failures_are_not_empty_success(monkeypatch, client, code):
    install(monkeypatch, client, snapshot())
    monkeypatch.setattr(profiles, "load_profile", Mock(side_effect=profiles.ProfileRejected(code)))
    rejected(client.get(PATH), 503, code)


def test_bad_latest_snapshot_is_not_replaced_with_older_data(monkeypatch, client):
    row = snapshot()
    row.payload = {**row.payload, "manager": "changed behind immutable hash"}
    session, _ = install(monkeypatch, client, row)
    rejected(client.get(PATH), 503, "PROFILE_SNAPSHOT_MISMATCH")
    assert session.scalar.call_count == 2


@pytest.mark.parametrize(
    "error", [RuntimeError(PRIVATE), OperationalError("secret SQL", {}, Exception(PRIVATE))]
)
def test_unexpected_failures_never_expose_sql_or_private_connection_data(
    monkeypatch, client, error
):
    session, events = install(monkeypatch, client)
    session.scalar.side_effect = error
    rejected(client.get(PATH), 503, "PROFILE_STORAGE_UNAVAILABLE")
    assert events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]


def test_profile_registration_is_unique_and_get_only(client):
    matched = [
        route
        for route in routes.router.routes
        if route.path == "/instruments/{instrument_id}/profile"
    ]
    assert len(matched) == 1 and matched[0].methods == {"GET"}
    assert client.post(PATH).status_code == 405
