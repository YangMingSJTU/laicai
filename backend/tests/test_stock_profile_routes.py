"""Stock display HTTP isolation; never widen the ETF market-data paths."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session
from test_stock_profile_read_contract import read_value

from laicai.market import routes, stock_profile_read, stock_profiles
from laicai.market.catalog import STOCK_CANDIDATE_ID, stock_candidate_instrument
from laicai.market.models import Instrument
from laicai.market.stock_profile_read_contract import empty_profile

PATH = f"/api/v1/instruments/{STOCK_CANDIDATE_ID}/stock-profile"


@pytest.fixture
def client():
    app = FastAPI()
    app.state.engine = None
    app.include_router(routes.router, prefix="/api/v1")
    return TestClient(app)


def test_configured_stock_is_searchable_but_all_non_profile_permissions_are_disabled(client):
    for query in ("600519", "贵州", " xshg:600519 "):
        payload = client.get("/api/v1/instruments", params={"q": query}).json()
        assert [item["id"] for item in payload["items"]] == [STOCK_CANDIDATE_ID]
    items = client.get("/api/v1/instruments", params={"asset_type": "stock"}).json()["items"]
    assert len(items) == 1 and items[0]["asset_type"] == "stock"
    assert items[0]["verification_status"] == "unverified"
    assert items[0]["capabilities"]["profile"]["status"] == "not_connected"
    assert all(
        value["status"] == "disabled"
        for key, value in items[0]["capabilities"].items()
        if key != "profile"
    )


def test_new_profile_route_without_db_is_honest_closed_empty_and_no_store(client):
    response = client.get(PATH)
    assert response.status_code == 200 and response.json() == empty_profile()
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "identity", ["XSHG:510300", "XSHE:600519", "600519", "TEST:600519", "unknown"]
)
def test_profile_identity_is_exact_before_database_access(client, monkeypatch, identity):
    monkeypatch.setattr(routes, "history_engine", lambda _: pytest.fail("unexpected DB access"))
    response = client.get(PATH.replace(STOCK_CANDIDATE_ID, identity))
    assert response.status_code == 404
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("query", ["?cursor=1", "?limit=20", "?refresh=1", "?x=PRIVATE_CANARY"])
def test_profile_queries_cannot_enqueue_or_select_other_inputs(client, monkeypatch, query):
    monkeypatch.setattr(routes, "history_engine", lambda _: pytest.fail("unexpected DB access"))
    response = client.get(PATH + query)
    assert response.status_code == 422
    assert response.headers["Cache-Control"] == "no-store"
    assert "PRIVATE_CANARY" not in response.text


@pytest.fixture
def boundary(client, monkeypatch):
    events = []

    class Connection:
        def execution_options(self, **options):
            events.append(("isolation", options))
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            events.append("connection_closed")

        @contextmanager
        def begin(self):
            events.append("begin")
            yield
            events.append("end")

        def execute(self, statement):
            events.append(str(statement))

    session = MagicMock(spec=Session)
    session.__enter__.return_value = session
    engine = SimpleNamespace(connect=lambda: Connection())
    monkeypatch.setattr(routes, "history_engine", lambda _: engine)

    def create_session(connection, **options):
        assert options == {"autoflush": False}
        events.append("session")
        return session

    monkeypatch.setattr(stock_profile_read, "Session", create_session)
    monkeypatch.setattr(stock_profiles, "load_profile", lambda *_: read_value())
    return events


def test_source_reads_are_local_one_rr_ro_transaction(client, boundary):
    response = client.get(PATH)
    assert response.status_code == 200 and response.json() == read_value()
    assert boundary == [
        ("isolation", {"isolation_level": "REPEATABLE READ"}),
        "begin",
        "SET TRANSACTION READ ONLY",
        "session",
        "end",
        "connection_closed",
    ]
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize(
    "code,status",
    [
        ("STOCK_PROFILE_DISABLED", 403),
        ("STOCK_PROFILE_RECEIPT_MISMATCH", 503),
        ("PRIVATE_CANARY", 503),
    ],
)
def test_storage_errors_are_static_and_withdrawal_is_forbidden(
    client, boundary, monkeypatch, code, status
):
    def fail(*_):
        raise stock_profiles.StockProfileStorageRejected(code)

    monkeypatch.setattr(stock_profiles, "load_profile", fail)
    response = client.get(PATH)
    assert response.status_code == status and "PRIVATE_CANARY" not in response.text
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("where", ["preflight", "projection"])
def test_unexpected_failure_never_returns_cached_or_empty_success(
    client, boundary, monkeypatch, where
):
    def fail(*_):
        raise RuntimeError("PRIVATE_CANARY")

    if where == "preflight":
        monkeypatch.setattr(routes, "history_engine", fail)
    else:
        monkeypatch.setattr(stock_profiles, "load_profile", fail)
    response = client.get(PATH)
    assert response.status_code == 503 and "PRIVATE_CANARY" not in response.text


def test_schema_gate_is_propagated_without_source_io(client, monkeypatch):
    def fail(*_):
        raise HTTPException(503, detail={"code": "MIGRATIONS_REQUIRED"})

    monkeypatch.setattr(routes, "history_engine", fail)
    response = client.get(PATH)
    assert (
        response.status_code == 503 and response.json()["detail"]["code"] == "MIGRATIONS_REQUIRED"
    )
    assert response.headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("section", ["overview", "bars", "observations"])
def test_stock_never_reaches_etf_history_even_if_storage_contains_a_view(
    client, monkeypatch, section
):
    monkeypatch.setattr(
        routes, "load_view", lambda *_: pytest.fail("unreviewed stock history exposed")
    )
    response = client.get(f"/api/v1/instruments/{STOCK_CANDIDATE_ID}/{section}")
    assert response.status_code == 200 and response.json()["data_mode"] == "unavailable"
    assert response.json()["quality"]["reason_code"] == "STOCK_DAILY_BARS_NOT_APPROVED"


@pytest.mark.parametrize("section", ["bars", "observations"])
def test_stock_cannot_supply_a_nonempty_history_context(client, monkeypatch, section):
    monkeypatch.setattr(routes, "history_engine", lambda _: pytest.fail("unexpected DB access"))
    response = client.get(
        f"/api/v1/instruments/{STOCK_CANDIDATE_ID}/{section}",
        params={"view_context": "v1:fake:other:1"},
    )
    assert response.status_code == 409


def test_stock_observation_cursor_cannot_be_reused_from_etf(client, monkeypatch):
    monkeypatch.setattr(routes, "history_engine", lambda _: pytest.fail("unexpected DB access"))
    response = client.get(f"/api/v1/instruments/{STOCK_CANDIDATE_ID}/observations?cursor=fake")
    assert response.status_code == 400


@pytest.mark.parametrize("section", ["profile", "profile-refresh", "distributions"])
def test_stock_does_not_enter_fund_specific_endpoints_even_without_database(
    client, monkeypatch, section
):
    monkeypatch.setattr(routes, "history_engine", lambda _: pytest.fail("unexpected DB access"))
    response = client.get(f"/api/v1/instruments/{STOCK_CANDIDATE_ID}/{section}")
    assert response.status_code == 404


@pytest.mark.parametrize("section", ["overview", "bars", "observations"])
def test_stock_history_checks_registered_identity_before_empty_success(
    client, monkeypatch, section
):
    monkeypatch.setattr(routes, "history_engine", lambda _: object())
    session = MagicMock(spec=Session)
    session.__enter__.return_value = session
    session.get.return_value = Instrument(**stock_candidate_instrument().model_dump(mode="json"))
    session.get.return_value.currency = "USD"
    monkeypatch.setattr(routes, "Session", lambda *_: session)
    response = client.get(f"/api/v1/instruments/{STOCK_CANDIDATE_ID}/{section}")
    assert (
        response.status_code == 503 and response.json()["detail"]["code"] == "CATALOG_UNAVAILABLE"
    )
