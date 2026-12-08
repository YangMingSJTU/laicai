"""Opt-in real route/PG checks against a newly owned, normally migrated empty DB.

Published values are selected-key public source projections, not a fresh source
collection. No main lifespan, listening server, Worker, retained database or
financial TEST identity participates. Every GET is fingerprinted and SQL-guarded.
"""

import json
import os
import re
from contextlib import contextmanager
from copy import deepcopy

import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session
from test_stock_profile_contract import parse
from test_stock_profile_read_contract import later_batch, read_value
from test_stock_profiles_pg import FLAGS, INSTRUMENT_ID, _write
from test_stock_profiles_pg import stock_env as stock_env
from test_task_source_capture_pg import _safe_pg

from laicai.execution import readiness_routes, readiness_service
from laicai.market import categories, routes, source_policy, stock_profiles, watchlist_routes
from laicai.market.catalog import CANDIDATE_ID, empty_context_id
from laicai.market.models import Instrument
from laicai.market.stock_profile_facts import receipt_id, semantic_digest
from laicai.market.stock_profile_models import StockProfileReceipt
from laicai.market.stock_profile_read_contract import REAL_QUALITY, admit_read, empty_profile
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response
from laicai.research import routes as research_routes
from laicai.research import strategy_routes
from laicai.research.strategies.registry import algorithm_manifest

PATH = f"/api/v1/instruments/{INSTRUMENT_ID}/stock-profile"
PREFIX = f"/api/v1/instruments/{INSTRUMENT_ID}"
PRIVATE = "PRIVATE_STOCK_HTTP_SENTINEL"
FROM_TABLE = re.compile(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z_0-9]*)"?')
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit stock profile acceptance and isolation flags required",
    ),
]


@pytest.fixture
def stock_client(stock_env, monkeypatch):
    app = FastAPI()
    app.state.engine = stock_env.engine
    app.add_middleware(HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    for router in (
        routes.router,
        categories.router,
        watchlist_routes.router,
        strategy_routes.router,
        research_routes.router,
        readiness_routes.router,
    ):
        app.include_router(router, prefix="/api/v1")

    def forbidden_history(*_args, **_kwargs):
        pytest.fail("UNREVIEWED_STOCK_HISTORY_READ", pytrace=False)

    monkeypatch.setattr(routes, "load_view", forbidden_history)
    # This app has the production routers, not the main lifespan that may launch
    # operational monitoring. TestClient's ASGI transport opens no listening port.
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        yield client


@pytest.fixture(scope="session")
def stock_public_dto_capture(record_testsuite_property):
    if os.environ.get("LAICAI_STOCK_PROFILE_DTO_CAPTURE") != "1":
        return None

    def record(payload, *, database):
        value = {"path": PATH, "query": {}, "payload": payload}
        encoded = json.dumps(value, ensure_ascii=True, sort_keys=True, allow_nan=False)
        if database in encoded or any(
            marker in encoded.lower()
            for marker in (
                PRIVATE.lower(),
                "postgresql://",
                "postgresql+psycopg://",
                '"password"',
                '"token"',
                '"attempt_token"',
            )
        ):
            pytest.fail("STOCK_PROFILE_PUBLIC_DTO_CAPTURE_INVALID", pytrace=False)
        record_testsuite_property("stock_profile_public_dto", encoded)

    return record


@contextmanager
def _readonly_sql(engine, *, profile=False):
    statements = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(("SELECT ", "SHOW ")) or normalized == (
            "SET TRANSACTION READ ONLY"
        )
        assert not any(
            word in normalized for word in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        if profile:
            assert set(FROM_TABLE.findall(normalized)) <= {
                "ALEMBIC_VERSION",
                "PLATFORM_METADATA",
                "INSTRUMENTS",
                "STOCK_PROFILE_SNAPSHOTS",
                "STOCK_PROFILE_RECEIPTS",
            }
            health = normalized == "SELECT 1" or normalized.startswith(
                (
                    "SELECT TO_REGCLASS(",
                    "SELECT VERSION_NUM FROM ALEMBIC_VERSION",
                    "SELECT VALUE FROM PLATFORM_METADATA",
                )
            )
            if normalized.startswith("SELECT ") and not health:
                assert connection.get_isolation_level() == "REPEATABLE READ"
                assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == (
                    "on"
                )
        statements.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _get(client, env, path, *, params=None, status=200, code=None, capture=None):
    before = fingerprint(env.engine)
    with _readonly_sql(env.engine, profile=path == PATH) as statements:
        response = client.get(path, params=params)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert env.engine.url.database not in response.text
    assert PRIVATE not in response.text
    assert "postgresql://" not in response.text and "postgresql+psycopg://" not in response.text
    assert fingerprint(env.engine) == before
    payload = response.json()
    if code is not None:
        assert payload["detail"]["code"] == code
    if path == PATH and status == 200:
        assert any("CURRENT_DATABASE()" in statement for statement in statements)
        admit_read(payload, now=stock_profiles.utc_now())
        if capture is not None:
            capture(payload, database=env.engine.url.database)
    return payload


def _identity(env):
    with Session(env.engine) as session:
        identity = session.get(Instrument, INSTRUMENT_ID)
        return identity.verification_status, deepcopy(identity.capabilities)


def _assert_non_profile_authority(env, original):
    verified, capabilities = _identity(env)
    assert verified == original[0] == "unverified"
    assert {key: value for key, value in capabilities.items() if key != "profile"} == {
        key: value for key, value in original[1].items() if key != "profile"
    }
    assert all(
        value["status"] == "disabled" for key, value in capabilities.items() if key != "profile"
    )
    saved = fingerprint(env.engine)
    for table in (
        "bar_revisions",
        "calendar_snapshots",
        "data_snapshots",
        "observations",
        "strategy_releases",
        "predictions",
        "simulation_accounts",
        "simulation_facts",
        "simulation_commands",
    ):
        assert saved[table]["count"] == 0


@_safe_pg()
def test_empty_normal_stock_api_catalog_and_fund_isolation_are_read_only(
    stock_env, stock_client, stock_public_dto_capture
):
    env, client = stock_env, stock_client
    assert _get(client, env, PATH, capture=stock_public_dto_capture) == empty_profile()
    catalog = _get(client, env, "/api/v1/instruments")
    assert catalog["catalog_source"] == "registered_catalog"
    assert {item["id"] for item in catalog["items"]} == {CANDIDATE_ID, INSTRUMENT_ID}
    stock = _get(client, env, "/api/v1/instruments", params={"asset_type": "stock"})
    assert [item["id"] for item in stock["items"]] == [INSTRUMENT_ID]
    groups = _get(client, env, "/api/v1/market-categories")["items"]
    assert next(item for item in groups if item["id"] == "a-shares")["instrument_ids"] == [
        CANDIDATE_ID,
        INSTRUMENT_ID,
    ]
    category = _get(client, env, "/api/v1/instruments", params={"category_id": "a-shares"})
    assert {item["id"] for item in category["items"]} == {CANDIDATE_ID, INSTRUMENT_ID}
    for section in ("profile", "profile-refresh", "distributions"):
        _get(client, env, f"{PREFIX}/{section}", status=404, code="INSTRUMENT_NOT_FOUND")
    _get(
        client,
        env,
        PATH.replace(INSTRUMENT_ID, CANDIDATE_ID),
        status=404,
        code="INSTRUMENT_NOT_FOUND",
    )
    fund = _get(client, env, f"/api/v1/instruments/{CANDIDATE_ID}/profile")
    assert fund["data_mode"] == "unavailable" and fund["summary"] is None
    _assert_non_profile_authority(env, _identity(env))


@_safe_pg()
def test_publication_preserves_watchlist_and_actual_readiness_stays_blocked(
    stock_env, stock_client, stock_public_dto_capture
):
    env, client, batch = stock_env, stock_client, parse()
    original = _identity(env)
    approvals = deepcopy(
        (source_policy.REAL_SOURCE_APPROVALS, source_policy.REAL_CALENDAR_APPROVALS)
    )
    assert _get(client, env, "/api/v1/watchlist") == {"items": [], "total": 0}
    watch_path = f"/api/v1/watchlist/{INSTRUMENT_ID}"
    first = client.put(watch_path)
    assert first.status_code == 200
    assert client.put(watch_path).json() == first.json()
    _write(env, batch)
    profile = _get(client, env, PATH, capture=stock_public_dto_capture)
    assert profile == read_value(batch)
    watchlist = _get(client, env, "/api/v1/watchlist")
    assert watchlist["total"] == 1
    assert watchlist["items"][0]["added_at"] == first.json()["added_at"]
    assert watchlist["items"][0]["instrument"]["id"] == INSTRUMENT_ID
    assert watchlist["items"][0]["instrument"]["capabilities"]["profile"]["status"] == "available"
    overview = _get(client, env, f"{PREFIX}/overview")
    assert overview["data_mode"] == "unavailable"
    assert overview["quote"] is None and overview["strategy"] is None
    assert overview["metrics"] == []
    assert overview["view_context"]["id"] == empty_context_id(INSTRUMENT_ID)
    for section in ("bars", "observations"):
        data = _get(
            client,
            env,
            f"{PREFIX}/{section}",
            params={"view_context": overview["view_context"]["id"]},
        )
        assert data["items"] == [] and data["data_mode"] == "unavailable"
        assert data["quality"]["reason_code"] == "STOCK_DAILY_BARS_NOT_APPROVED"
        _get(
            client,
            env,
            f"{PREFIX}/{section}",
            params={"view_context": "v1:unreviewed:other:1"},
            status=409,
            code="VIEW_CONTEXT_MISMATCH",
        )
    _get(
        client,
        env,
        f"{PREFIX}/observations",
        params={"cursor": "unreviewed"},
        status=400,
        code="CURSOR_NOT_AVAILABLE",
    )
    _get(
        client,
        env,
        f"{PREFIX}/bars",
        params={"interval": PRIVATE},
        status=422,
        code="REQUEST_VALIDATION_FAILED",
    )
    readiness = _get(
        client, env, "/api/v1/simulations/readiness", params={"instrument_id": INSTRUMENT_ID}
    )
    assert readiness["status"] == "blocked"
    assert readiness["simulation_enabled"] is False and readiness["formal_data_ready"] is False
    assert readiness["verification_status"] == "unverified"
    assert all(item["status"] == "blocked" for item in readiness["capabilities"])
    assert INSTRUMENT_ID not in readiness_service.READINESS_PROVIDERS
    templates = _get(client, env, "/api/v1/strategies/templates")["items"]
    assert {item["id"] for item in templates} == {"dual-ma", "price-momentum"}
    assert all(item["asset_types"] == ["etf"] for item in templates)
    assert all(algorithm_manifest(item["id"])["asset_types"] == ["etf"] for item in templates)
    assert approvals == (
        source_policy.REAL_SOURCE_APPROVALS,
        source_policy.REAL_CALENDAR_APPROVALS,
    )
    baseline = fingerprint(env.engine)
    with _readonly_sql(env.engine) as statements:
        rejection = client.post("/api/v1/simulations", json={"instrument_id": INSTRUMENT_ID})
    assert rejection.status_code == 403
    assert rejection.json()["detail"]["code"] == "SIMULATION_NOT_IMPLEMENTED"
    assert statements == [] and fingerprint(env.engine) == baseline
    _assert_non_profile_authority(env, original)


@_safe_pg()
def test_http_same_facts_refresh_preserves_first_profile_and_advances_only_receipt(
    stock_env, stock_client, stock_public_dto_capture
):
    env, client, original = stock_env, stock_client, parse()
    _write(env, original)
    first = _get(client, env, PATH)
    later = later_batch(original)
    _write(env, later)
    current = _get(client, env, PATH, capture=stock_public_dto_capture)
    assert current == read_value(original, later)
    assert current["profile"] == first["profile"]
    assert current["profile"]["snapshot_id"] == semantic_digest(original)
    assert current["latest_receipt"]["receipt_id"] == receipt_id(later)
    assert current["latest_receipt"]["received_at"] != first["latest_receipt"]["received_at"]
    assert current["profile"]["shares"]["market_cap_cny"] is None
    assert current["profile"]["distributions"]["ttm_yield"]["value"] is None


@_safe_pg()
def test_actual_stock_http_withdrawal_query_rejection_and_bad_latest_never_fall_back(
    stock_env, stock_client
):
    env, client, batch = stock_env, stock_client, parse()
    saved = _write(env, batch)
    _get(
        client,
        env,
        PATH,
        params={"refresh": PRIVATE},
        status=422,
        code="INVALID_STOCK_PROFILE_QUERY",
    )
    with Session(env.engine) as session, session.begin():
        identity = session.get(Instrument, INSTRUMENT_ID)
        identity.capabilities = {
            **identity.capabilities,
            "profile": {
                "status": "disabled",
                "reason_code": "TEST_WITHDRAWN",
                "reason": "Withdrawn",
            },
        }
    _get(client, env, PATH, status=403, code="STOCK_PROFILE_DISABLED")
    with Session(env.engine) as session, session.begin():
        identity = session.get(Instrument, INSTRUMENT_ID)
        identity.capabilities = {
            **identity.capabilities,
            "profile": {**REAL_QUALITY, "status": "available"},
        }
        later = later_batch(batch)
        session.add(
            StockProfileReceipt(
                id="a" * 64,
                instrument_id=INSTRUMENT_ID,
                snapshot_id=saved["snapshot_id"],
                ordinal=2,
                received_at=later.received_at,
                payload=later.model_dump(mode="json"),
            )
        )
    _get(client, env, PATH, status=503, code="STOCK_PROFILE_RECEIPT_MISMATCH")
