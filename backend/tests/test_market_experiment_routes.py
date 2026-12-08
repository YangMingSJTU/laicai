"""HTTP framing and read-only transaction boundaries without a live database."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.execution import accounts
from laicai.market import experiment_routes as routes
from laicai.platform.health import DependencyHealth

PATH = "/api/v1/market-experiments"
ACCOUNT = "11111111-1111-1111-1111-111111111111"
RELEASE = "22222222-2222-2222-2222-222222222222"
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as result:
        yield result


def params(**other):
    return {"instrument_id": "TEST:COMPARISON", "scope": "fixture", **other}


def install(monkeypatch, client):
    events = []

    class Connection:
        readonly = False
        active = False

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

    class Session:
        def __init__(self, bind, *, autoflush):
            assert bind is connection and autoflush is False

        def __enter__(self):
            assert connection.active and connection.readonly
            events.append("session")
            return self

        def __exit__(self, *_):
            events.append("session-exit")

    client.app.state.engine = SimpleNamespace(connect=Mock(return_value=connection))
    monkeypatch.setattr(routes, "Session", Session)
    monkeypatch.setattr(
        routes, "database_health", Mock(return_value=DependencyHealth(status="ready"))
    )

    def read(_session, *identifiers, **query):
        assert connection.active and connection.readonly
        events.append("read")
        return {"ids": list(identifiers), "query": query}

    readers = {}
    for name in ("directory", "reports", "summary"):
        readers[name] = Mock(side_effect=read)
        monkeypatch.setattr(routes.experiment_views, name, readers[name])
    return SimpleNamespace(events=events, readers=readers)


def rejected(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == code
    assert PRIVATE not in response.text and "private-password" not in response.text


@pytest.mark.parametrize(
    "kind,suffix,extra",
    [
        ("directory", "", {}),
        ("reports", f"/{ACCOUNT}/reports", {"release_id": RELEASE}),
        ("summary", f"/{ACCOUNT}", {"release_id": RELEASE}),
    ],
)
def test_every_endpoint_runs_action_only_in_one_repeatable_read_readonly_transaction(
    monkeypatch, client, kind, suffix, extra
):
    state = install(monkeypatch, client)
    response = client.get(PATH + suffix, params=params(**extra))
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert state.events == [
        "RR",
        "begin",
        "RO",
        "session",
        "read",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]
    state.readers[kind].assert_called_once()
    query = response.json()["query"]
    assert query["include_archived"] is False and query["scope"] == "fixture"
    if kind != "summary":
        assert query["limit"] == 20


@pytest.mark.parametrize(
    "query",
    [
        "",
        "instrument_id=TEST:X",
        "scope=fixture",
        "scope=fixture&scope=fixture&instrument_id=TEST:X",
        "scope=fixture&instrument_id=TEST:X&private_token=SECRET",
        "scope=FIXTURE&instrument_id=TEST:X",
        "scope=fixture&instrument_id=TEST:X&include_archived=1",
        "scope=fixture&instrument_id=TEST:X&limit=0",
        "scope=fixture&instrument_id=TEST:X&limit=21",
        "scope=fixture&instrument_id=TEST:X&limit=01",
        "scope=fixture&instrument_id=TEST:X&cursor=",
        "scope=fixture&instrument_id=TEST:X&context=private%3Atoken",
        "scope=fixture&instrument_id=TEST:..%2Fsecret",
    ],
)
def test_closed_query_rejected_before_any_database_health_check(monkeypatch, client, query):
    forbidden = Mock(side_effect=AssertionError("Invalid query must not reach database"))
    monkeypatch.setattr(routes, "database_health", forbidden)
    rejected(client.get(PATH + "?" + query), 422, "INVALID_MARKET_EXPERIMENT_QUERY")
    forbidden.assert_not_called()


@pytest.mark.parametrize(
    "scope,instrument,code",
    [
        ("fixture", "XSHG:510300", "FIXTURE_TEST_INSTRUMENT_REQUIRED"),
        ("real", "TEST:X", "ACCOUNT_SCOPE_MISMATCH"),
    ],
)
def test_identity_namespace_cannot_cross_scope_before_storage(client, scope, instrument, code):
    rejected(client.get(PATH, params={"instrument_id": instrument, "scope": scope}), 403, code)


@pytest.mark.parametrize(
    "extra",
    [
        {},
        {"release_id": "latest"},
        {"release_id": RELEASE, "report_id": "latest"},
        {"release_id": RELEASE, "include_archived": "TRUE"},
    ],
)
def test_summary_requires_exact_canonical_release_and_report_references(client, extra):
    rejected(
        client.get(f"{PATH}/{ACCOUNT}", params=params(**extra)),
        422,
        "INVALID_MARKET_EXPERIMENT_QUERY",
    )


@pytest.mark.parametrize(
    "extra",
    [
        {"start_at": "2026-09-15T00:00:00+00:00"},
        {"start_at": "2026-09-15T00:00:00+00:00", "end_at": "2026-09-16T00:00:00+00:00"},
        {"report_id": "d" * 64, "start_at": "2026-09-15", "end_at": "2026-09-16T00:00:00+00:00"},
        {
            "report_id": "d" * 64,
            "start_at": "2026-09-15T00:00:00",
            "end_at": "2026-09-16T00:00:00+00:00",
        },
    ],
)
def test_range_must_have_both_precise_aware_endpoints_and_explicit_fixed_report(client, extra):
    rejected(
        client.get(f"{PATH}/{ACCOUNT}", params=params(release_id=RELEASE, **extra)),
        422,
        "INVALID_MARKET_EXPERIMENT_RANGE",
    )


def test_exact_microsecond_endpoints_are_not_changed_in_transit(monkeypatch, client):
    install(monkeypatch, client)
    values = {
        "report_id": "d" * 64,
        "start_at": "2026-09-15T00:00:00.123456+00:00",
        "end_at": "2026-09-16T00:00:00.654321+00:00",
    }
    response = client.get(f"{PATH}/{ACCOUNT}", params=params(release_id=RELEASE, **values))
    assert response.status_code == 200
    assert all(response.json()["query"][key] == value for key, value in values.items())


def test_unconfigured_storage_is_controlled_and_uncached(client):
    rejected(client.get(PATH, params=params()), 503, "DATABASE_NOT_CONFIGURED")


@pytest.mark.parametrize(
    "health,code",
    [("schema_pending", "MIGRATIONS_REQUIRED"), ("unavailable", "DATABASE_UNAVAILABLE")],
)
def test_unready_storage_cannot_be_reported_as_empty_directory(monkeypatch, client, health, code):
    install(monkeypatch, client)
    monkeypatch.setattr(
        routes, "database_health", Mock(return_value=SimpleNamespace(status=health))
    )
    rejected(client.get(PATH, params=params()), 503, code)
    client.app.state.engine.connect.assert_not_called()


@pytest.mark.parametrize(
    "exception,status,code",
    [
        (accounts.AccountConflict("FROZEN_BINDING_MISMATCH"), 409, "FROZEN_BINDING_MISMATCH"),
        (accounts.AccountConflict("ACCOUNT_SCOPE_MISMATCH", 403), 403, "ACCOUNT_SCOPE_MISMATCH"),
        (RuntimeError(PRIVATE), 503, "MARKET_EXPERIMENT_STORAGE_UNAVAILABLE"),
    ],
)
def test_failures_withdraw_payload_and_never_expose_arbitrary_private_error_text(
    monkeypatch, client, exception, status, code
):
    state = install(monkeypatch, client)
    state.readers["directory"].side_effect = exception
    rejected(client.get(PATH, params=params()), status, code)
    assert state.events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]


def test_get_registration_has_no_account_mutator_routes():
    assert {route.path for route in routes.router.routes} == {
        "/market-experiments",
        "/market-experiments/{account_id}",
        "/market-experiments/{account_id}/reports",
    }
    assert all(route.methods == {"GET"} for route in routes.router.routes)


def test_single_character_venue_prefix_matches_existing_instrument_contract(monkeypatch, client):
    state = install(monkeypatch, client)
    response = client.get(PATH, params={"instrument_id": "X:ABC", "scope": "real"})
    assert response.status_code == 200
    assert response.json()["query"]["instrument_id"] == "X:ABC"
    state.readers["directory"].assert_called_once()
