"""Offline HTTP framing for one bounded overview RR/read-only transaction."""

import http.client
import socket
import subprocess
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import psycopg
import pytest
import sqlalchemy
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import SQLAlchemyError

from laicai.platform import database
from laicai.platform.health import DependencyHealth
from laicai.research import strategy_routes as routes
from laicai.research.strategies.service import StrategyConflict

PATH = "/api/v1/strategies/overview"
PRIVATE = "postgresql://private-user:private-password@private-host/private-db"
DEFAULTS = {
    "scope": "real",
    "q": "",
    "category_id": None,
    "asset_type": None,
    "algorithm_id": None,
    "desired_state": None,
    "actual_state": None,
    "include_archived": False,
    "sort": "published",
}


@pytest.fixture(autouse=True)
def no_external_resources(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("STRATEGY_OVERVIEW_ROUTE_EXTERNAL_RESOURCE_FORBIDDEN", pytrace=False)

    for owner, names in (
        (database, ("create_database_engine",)),
        (sqlalchemy, ("create_engine",)),
        (socket, ("create_connection",)),
        # Windows' in-process ASGI event loop uses socket.connect for its own
        # self-pipe. Block application entry points, not that local wakeup pipe.
        (http.client, ("HTTPConnection", "HTTPSConnection")),
        (psycopg, ("connect",)),
        (subprocess, ("Popen", "run")),
        (routes, ("database_health",)),
    ):
        for name in names:
            monkeypatch.setattr(owner, name, forbidden)


@pytest.fixture
def client():
    # Deliberately avoid create_app: no lifespan, service resources or global
    # logging-hook initialization belongs to this in-process route unit.
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    with TestClient(app) as result:
        yield result


def _payload(filters):
    return {
        "contract": "strategy-overview/v1",
        "scope": filters["scope"],
        "checked_at": "2026-10-21T00:00:00+00:00",
        "expires_at": "2026-10-21T00:01:00+00:00",
        "filters": {key: value for key, value in filters.items() if key != "scope"},
        "categories": [],
        "capacity": 200,
        "total": 0,
        "items": [],
    }


def install(monkeypatch, client):
    events = []

    class Connection:
        active = readonly = False

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            assert self.active is False
            events.append("RR")
            return self

        def __enter__(self):
            events.append("connection-enter")
            return self

        def __exit__(self, *_):
            assert self.active is False
            events.append("connection-exit")

        @contextmanager
        def begin(self):
            assert self.active is False
            self.active = True
            events.append("begin")
            try:
                yield
            finally:
                self.active = False
                events.append("transaction-exit")

        def execute(self, statement):
            assert self.active and str(statement) == "SET TRANSACTION READ ONLY"
            assert self.readonly is False
            self.readonly = True
            events.append("RO")

    connection = Connection()

    class Session:
        def __init__(self, bind, *, autoflush):
            assert bind is connection and autoflush is False
            assert connection.active and connection.readonly
            self.bind, self.autoflush = bind, autoflush
            events.append("session-init")

        def __enter__(self):
            assert connection.active and connection.readonly
            events.append("session-enter")
            return self

        def __exit__(self, *_):
            assert connection.active and connection.readonly
            events.append("session-exit")

        def flush(self, *_args, **_kwargs):
            pytest.fail("STRATEGY_OVERVIEW_MUST_NOT_FLUSH", pytrace=False)

        def commit(self):
            pytest.fail("STRATEGY_OVERVIEW_MUST_NOT_COMMIT_SESSION", pytrace=False)

    def connect():
        events.append("connect")
        return connection

    engine = SimpleNamespace(connect=Mock(side_effect=connect))
    client.app.state.engine = engine
    monkeypatch.setattr(routes, "Session", Session)
    health = Mock(return_value=DependencyHealth(status="ready"))
    monkeypatch.setattr(routes, "database_health", health)

    def overview(session, filters):
        assert type(session) is Session and session.autoflush is False
        assert connection.active and connection.readonly
        assert type(filters) is dict and set(filters) == set(DEFAULTS)
        events.append("read")
        return _payload(filters)

    reader = Mock(side_effect=overview)
    monkeypatch.setattr(routes.overview_views, "overview", reader)
    return SimpleNamespace(
        events=events, reader=reader, engine=engine, health=health, connection=connection
    )


def rejected(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {"detail"}
    detail = response.json()["detail"]
    assert set(detail) == {"code", "message"}
    assert detail["code"] == code and type(detail["message"]) is str
    assert detail["message"]
    assert all(
        value not in response.text
        for value in (PRIVATE, "private-password", "private-host", "private-db")
    )


def test_default_overview_uses_one_readonly_repeatable_read_snapshot(monkeypatch, client):
    state = install(monkeypatch, client)
    response = client.get(PATH)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == _payload(DEFAULTS)
    assert "scope" not in response.json()["filters"]
    assert len(response.json()["filters"]) == 8
    state.health.assert_called_once_with(state.engine)
    state.engine.connect.assert_called_once_with()
    assert state.events == [
        "connect",
        "RR",
        "connection-enter",
        "begin",
        "RO",
        "session-init",
        "session-enter",
        "read",
        "session-exit",
        "transaction-exit",
        "connection-exit",
    ]
    state.reader.assert_called_once()
    assert state.reader.call_args.args[1] == DEFAULTS


@pytest.mark.parametrize("scope", ["real", "fixture"])
@pytest.mark.parametrize("sort", ["published", "name"])
def test_all_filters_are_normalized_and_forwarded_without_changing_scope(
    monkeypatch, client, scope, sort
):
    state = install(monkeypatch, client)
    query = {
        "scope": scope,
        "q": "  独立策略  ",
        "category_id": "a-shares",
        "asset_type": "stock",
        "algorithm_id": "price-momentum",
        "desired_state": "paused",
        "actual_state": "blocked",
        "include_archived": "true",
        "sort": sort,
    }
    expected = {**query, "q": "独立策略", "include_archived": True}
    response = client.get(PATH, params=query)
    assert response.status_code == 200 and response.json() == _payload(expected)
    assert response.headers["cache-control"] == "no-store"
    assert state.reader.call_args.args[1] == expected


@pytest.mark.parametrize(
    "field,values",
    [
        ("asset_type", ("etf", "stock")),
        ("algorithm_id", ("dual-ma", "price-momentum")),
        ("desired_state", ("disabled", "running", "paused", "stopped")),
        ("actual_state", ("disabled", "running", "paused", "stopped", "blocked")),
    ],
)
def test_each_declared_filter_choice_is_forwarded_unchanged(monkeypatch, client, field, values):
    state = install(monkeypatch, client)
    for value in values:
        response = client.get(PATH, params={field: value})
        assert response.status_code == 200
        assert response.json() == _payload({**DEFAULTS, field: value})
        assert state.reader.call_args.args[1] == {**DEFAULTS, field: value}
        # Each request still owns a fresh connection rather than an adopted RR.
        state.connection.readonly = False
    assert state.reader.call_count == state.engine.connect.call_count == len(values)


@pytest.mark.parametrize(
    "field", ["q", "category_id", "asset_type", "algorithm_id", "desired_state", "actual_state"]
)
def test_empty_optional_filters_mean_all_not_an_invalid_or_implicit_selection(
    monkeypatch, client, field
):
    state = install(monkeypatch, client)
    response = client.get(PATH, params={field: ""})
    assert response.status_code == 200 and response.json() == _payload(DEFAULTS)
    assert state.reader.call_args.args[1] == DEFAULTS


@pytest.mark.parametrize("q", ["字" * 80, "  " + "字" * 80 + "  ", "   "])
def test_q_limit_applies_after_trim_and_preserves_legal_unicode(monkeypatch, client, q):
    state = install(monkeypatch, client)
    response = client.get(PATH, params={"q": q})
    assert response.status_code == 200
    assert state.reader.call_args.args[1] == {**DEFAULTS, "q": q.strip()}


INVALID_QUERIES = [
    {"unknown": PRIVATE},
    {"release_id": "latest"},
    {"limit": "1"},
    {"cursor": "abc"},
    {"scope": ""},
    {"scope": "REAL"},
    {"scope": "Fixture"},
    {"scope": "demo"},
    {"scope": "fixture "},
    {"include_archived": ""},
    {"include_archived": "True"},
    {"include_archived": "FALSE"},
    {"include_archived": "1"},
    {"include_archived": "0"},
    {"sort": ""},
    {"sort": "NAME"},
    {"sort": "latest"},
    {"sort": "best"},
    {"q": "字" * 81},
    {"q": "  " + "字" * 81 + "  "},
    {"asset_type": "STOCK"},
    {"asset_type": "fund"},
    {"algorithm_id": "Dual-MA"},
    {"algorithm_id": "custom"},
    {"desired_state": "enabled"},
    {"desired_state": "Running"},
    {"actual_state": "online"},
    {"actual_state": "Running"},
]


@pytest.mark.parametrize("query", INVALID_QUERIES)
def test_invalid_query_is_rejected_before_any_storage(monkeypatch, client, query):
    state = install(monkeypatch, client)
    rejected(client.get(PATH, params=query), 422, "INVALID_OVERVIEW_QUERY")
    state.health.assert_not_called()
    state.engine.connect.assert_not_called()
    state.reader.assert_not_called()
    assert state.events == []


@pytest.mark.parametrize("field", list(DEFAULTS))
def test_duplicate_query_keys_are_never_silently_collapsed(monkeypatch, client, field):
    state = install(monkeypatch, client)
    value = (
        "real"
        if field == "scope"
        else "false"
        if field == "include_archived"
        else "published"
        if field == "sort"
        else ""
    )
    rejected(
        client.get(PATH, params=[(field, value), (field, value)]), 422, "INVALID_OVERVIEW_QUERY"
    )
    state.health.assert_not_called()
    state.engine.connect.assert_not_called()
    state.reader.assert_not_called()


def test_missing_database_is_unavailable_not_an_empty_success(client):
    rejected(client.get(PATH), 503, "DATABASE_NOT_CONFIGURED")


@pytest.mark.parametrize(
    "status,code",
    [
        ("schema_pending", "MIGRATIONS_REQUIRED"),
        ("unreachable", "DATABASE_UNAVAILABLE"),
        ("not_configured", "DATABASE_NOT_CONFIGURED"),
    ],
)
def test_failed_schema_preflight_never_opens_a_business_transaction(
    monkeypatch, client, status, code
):
    state = install(monkeypatch, client)
    state.health.return_value = DependencyHealth(status=status, reason_code=code)
    rejected(client.get(PATH), 503, code)
    state.engine.connect.assert_not_called()
    state.reader.assert_not_called()
    assert state.events == []


@pytest.mark.parametrize(
    "code,status",
    [
        ("FIXTURE_TEST_DATABASE_REQUIRED", 403),
        ("OVERVIEW_CAPACITY_EXCEEDED", 422),
        ("OVERVIEW_EVIDENCE_CAPACITY_EXCEEDED", 503),
        ("STRATEGY_STORAGE_INVALID", 503),
        ("STRATEGY_OBSERVATION_STORAGE_INVALID", 503),
    ],
)
def test_known_conflicts_are_static_no_store_without_partial_results(
    monkeypatch, client, code, status
):
    state = install(monkeypatch, client)
    state.reader.side_effect = StrategyConflict(code, status=status)
    rejected(client.get(PATH, params={"scope": "fixture"}), status, code)
    assert state.events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]
    assert state.connection.active is False


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError(PRIVATE),
        ValueError(PRIVATE),
        TypeError(PRIVATE),
        KeyError(PRIVATE),
        OSError(PRIVATE),
        SQLAlchemyError(PRIVATE),
    ],
)
def test_unexpected_storage_errors_are_closed_and_redacted(monkeypatch, client, error):
    state = install(monkeypatch, client)
    state.reader.side_effect = error
    rejected(client.get(PATH), 503, "STRATEGY_OVERVIEW_UNAVAILABLE")
    assert state.events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]
    assert state.connection.active is False


@pytest.mark.parametrize(
    "stage",
    ["health", "connect", "RR", "begin", "RO", "session-init", "session-exit", "connection-exit"],
)
def test_preflight_and_transaction_failures_never_emit_raw_driver_details(
    monkeypatch, client, stage
):
    state = install(monkeypatch, client)

    def fail(*_args, **_kwargs):
        raise RuntimeError(PRIVATE)

    if stage == "health":
        state.health.side_effect = fail
    elif stage == "connect":
        state.engine.connect.side_effect = fail
    elif stage == "RR":
        monkeypatch.setattr(state.connection, "execution_options", fail)
    elif stage == "begin":
        monkeypatch.setattr(state.connection, "begin", fail)
    elif stage == "RO":
        monkeypatch.setattr(state.connection, "execute", fail)
    elif stage == "session-init":
        monkeypatch.setattr(routes, "Session", fail)
    elif stage == "session-exit":
        monkeypatch.setattr(routes.Session, "__exit__", fail)
    else:
        monkeypatch.setattr(type(state.connection), "__exit__", fail)
    rejected(client.get(PATH), 503, "STRATEGY_OVERVIEW_UNAVAILABLE")
    if stage not in {"session-exit", "connection-exit"}:
        state.reader.assert_not_called()


def test_overview_is_an_exact_get_not_a_mutator_or_release_alias(monkeypatch, client):
    state = install(monkeypatch, client)
    registered = [route for route in routes.router.routes if route.path == "/strategies/overview"]
    assert len(registered) == 1 and registered[0].methods == {"GET"}
    for method in ("POST", "PUT", "PATCH", "DELETE"):
        assert client.request(method, PATH).status_code == 405
    state.health.assert_not_called()
    state.engine.connect.assert_not_called()
    state.reader.assert_not_called()
