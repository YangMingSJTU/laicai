"""Closed HTTP framing and RR/RO ownership without a listener or live database."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from laicai.market import strategy_routes as routes
from laicai.platform.health import DependencyHealth
from laicai.research.strategies.service import StrategyConflict

PATH = "/api/v1/market-strategies"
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
    return {"instrument_id": "TEST:STRATEGY", "scope": "fixture", **other}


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
    for name in ("directory", "history", "summary"):
        readers[name] = Mock(side_effect=read)
        monkeypatch.setattr(routes.views, name, readers[name])
    return SimpleNamespace(events=events, readers=readers)


def rejected(response, status, code):
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["detail"]["code"] == code
    assert PRIVATE not in response.text and "private-password" not in response.text


@pytest.mark.parametrize(
    "name,suffix",
    [("directory", ""), ("summary", f"/{RELEASE}"), ("history", f"/{RELEASE}/observations")],
)
def test_gets_use_one_readonly_repeatable_read_snapshot(monkeypatch, client, name, suffix):
    state = install(monkeypatch, client)
    result = client.get(PATH + suffix, params=params())
    assert result.status_code == 200 and result.headers["cache-control"] == "no-store"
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
    state.readers[name].assert_called_once()
    assert result.json()["ids"] == ([] if name == "directory" else [RELEASE])
    assert result.json()["query"] == params(
        include_archived=False, **({} if name == "summary" else {"limit": 20})
    )


@pytest.mark.parametrize(
    "query",
    [
        "",
        "instrument_id=TEST:X",
        "scope=fixture",
        "instrument_id=TEST:X&scope=fixture&scope=fixture",
        "instrument_id=TEST:X&scope=fixture&private_token=secret",
        "instrument_id=TEST:X&scope=FIXTURE",
        "instrument_id=TEST:X&scope=fixture&include_archived=1",
        "instrument_id=TEST:X&scope=fixture&include_archived=True",
        "instrument_id=TEST:X&scope=fixture&limit=0",
        "instrument_id=TEST:X&scope=fixture&limit=21",
        "instrument_id=TEST:X&scope=fixture&limit=01",
        "instrument_id=TEST:X&scope=fixture&limit=true",
        "instrument_id=TEST:X&scope=fixture&context=raw:private",
        "instrument_id=TEST:X&scope=fixture&context=",
        "instrument_id=TEST:X&scope=fixture&cursor=AbC",
        "instrument_id=TEST:../private&scope=fixture",
        "instrument_id=TEST:X&scope=fixture&context=" + "A" * 2049,
    ],
)
def test_bad_query_never_reaches_storage(monkeypatch, client, query):
    health = Mock(side_effect=AssertionError("invalid query reached storage"))
    monkeypatch.setattr(routes, "database_health", health)
    rejected(client.get(PATH + "?" + query), 422, "INVALID_MARKET_STRATEGY_QUERY")
    health.assert_not_called()


@pytest.mark.parametrize(
    "scope,instrument,code",
    [
        ("fixture", "XSHG:510300", "FIXTURE_TEST_INSTRUMENT_REQUIRED"),
        ("real", "TEST:X", "STRATEGY_SCOPE_MISMATCH"),
    ],
)
def test_scope_namespace_is_explicit_not_inferred_from_available_records(
    monkeypatch, client, scope, instrument, code
):
    health = Mock(side_effect=AssertionError("invalid scope reached storage"))
    monkeypatch.setattr(routes, "database_health", health)
    rejected(client.get(PATH, params={"scope": scope, "instrument_id": instrument}), 403, code)
    health.assert_not_called()


@pytest.mark.parametrize(
    "suffix,extra",
    [
        ("/latest", {}),
        ("/best/observations", {}),
        (f"/{RELEASE}", {"limit": "1"}),
        (f"/{RELEASE}", {"context": "AbC"}),
        (f"/{RELEASE}", {"report_id": "a" * 64}),
        (f"/{RELEASE}/observations", {"observation_id": "a" * 64}),
    ],
)
def test_exact_selection_has_no_latest_alias_or_financial_selection(
    monkeypatch, client, suffix, extra
):
    health = Mock(side_effect=AssertionError("invalid selection reached storage"))
    monkeypatch.setattr(routes, "database_health", health)
    rejected(
        client.get(PATH + suffix, params=params(**extra)), 422, "INVALID_MARKET_STRATEGY_QUERY"
    )
    health.assert_not_called()


def test_page_parameters_and_archive_intent_are_passed_without_changing_selection(
    monkeypatch, client
):
    state = install(monkeypatch, client)
    response = client.get(
        PATH + f"/{RELEASE}/observations",
        params=params(limit="1", context="AbC", cursor="DeF", include_archived="true"),
    )
    assert response.status_code == 200
    state.readers["history"].assert_called_once()
    assert response.json()["query"] == params(
        limit=1, context="AbC", cursor="DeF", include_archived=True
    )


def test_single_character_venue_is_consistent_with_existing_instrument_identity(
    monkeypatch, client
):
    install(monkeypatch, client)
    assert (
        client.get(PATH, params={"scope": "real", "instrument_id": "X:SYMBOL"}).status_code == 200
    )


def test_unconfigured_database_is_not_an_empty_directory(client):
    rejected(client.get(PATH, params=params()), 503, "DATABASE_NOT_CONFIGURED")


@pytest.mark.parametrize(
    "status,code",
    [("schema_pending", "MIGRATIONS_REQUIRED"), ("unreachable", "DATABASE_UNAVAILABLE")],
)
def test_schema_preflight_failure_never_opens_business_transaction(
    monkeypatch, client, status, code
):
    install(monkeypatch, client)
    monkeypatch.setattr(routes, "database_health", lambda _: SimpleNamespace(status=status))
    rejected(client.get(PATH, params=params()), 503, code)
    client.app.state.engine.connect.assert_not_called()


@pytest.mark.parametrize(
    "error,status,code",
    [
        (
            StrategyConflict("STRATEGY_RELEASE_NOT_FOUND", status=404),
            404,
            "STRATEGY_RELEASE_NOT_FOUND",
        ),
        (
            StrategyConflict("STRATEGY_RELEASE_ARCHIVED", status=403),
            403,
            "STRATEGY_RELEASE_ARCHIVED",
        ),
        (
            StrategyConflict("MARKET_STRATEGY_CONTEXT_CHANGED", status=409),
            409,
            "MARKET_STRATEGY_CONTEXT_CHANGED",
        ),
        (
            StrategyConflict("INVALID_MARKET_STRATEGY_CONTEXT", status=422),
            422,
            "INVALID_MARKET_STRATEGY_CONTEXT",
        ),
        (RuntimeError(PRIVATE), 503, "MARKET_STRATEGY_STORAGE_UNAVAILABLE"),
    ],
)
def test_failures_are_static_no_store_without_partial_results(
    monkeypatch, client, error, status, code
):
    state = install(monkeypatch, client)
    state.readers["directory"].side_effect = error
    response = client.get(PATH, params=params())
    rejected(response, status, code)
    assert set(response.json()) == {"detail"}
    assert state.events[-3:] == ["session-exit", "transaction-exit", "connection-exit"]


def test_preflight_exception_never_leaks_raw_exception(monkeypatch, client):
    install(monkeypatch, client)
    monkeypatch.setattr(routes, "database_health", Mock(side_effect=RuntimeError(PRIVATE)))
    rejected(client.get(PATH, params=params()), 503, "MARKET_STRATEGY_STORAGE_UNAVAILABLE")


def test_registered_routes_are_get_only_and_do_not_include_old_page_or_mutators():
    assert {route.path for route in routes.router.routes} == {
        "/market-strategies",
        "/market-strategies/{release_id}",
        "/market-strategies/{release_id}/observations",
    }
    assert all(route.methods == {"GET"} for route in routes.router.routes)
