"""MKT-03A normal-writer HTTP reads in fresh owned TEST databases only.

The ETF is an explicit TEST identity configured only in this TestClient process.
The fixed stock display protocol is synthesized in the owned database; neither
its prices nor its source labels constitute a real collection. No Worker, source,
listener, main lifespan, retained database or API-clock patch is used.
"""

import hashlib
import json
import os
import re
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import psycopg
import pytest
from current_worker_restore_checks import snapshot as catalog_snapshot
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from stock_daily_test_support import collection
from test_snapshot_pipeline import make_batch

from laicai.market import catalog, routes, stock_dailies, watchlist, watchlist_routes
from laicai.market.models import Instrument, Observation
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response
from laicai.research.pipeline import commit_observation, prepare_batch

FLAGS = ("LAICAI_MARKET_SUMMARIES_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_MARKET_SUMMARIES_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_market_summaries_admin"
PATH = "/api/v1/market-summaries"
ROOT = Path(__file__).resolve().parents[2]
GATES = (
    "LAICAI_MARKET_COLLECTION_ENABLED",
    "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
    "LAICAI_FUND_PROFILES_ENABLED",
    "LAICAI_FUND_CASH_SOURCES_ENABLED",
    "LAICAI_STOCK_PROFILES_ENABLED",
    "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
    "LAICAI_INCIDENT_MONITOR_ENABLED",
    "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
)
READ_TABLES = frozenset(
    {
        "ALEMBIC_VERSION",
        "PLATFORM_METADATA",
        "INSTRUMENTS",
        "OBSERVATIONS",
        "DATA_SNAPSHOTS",
        "CALENDAR_SNAPSHOTS",
        "SNAPSHOT_BARS",
        "BAR_REVISIONS",
        "STOCK_DAILY_SNAPSHOTS",
        "STOCK_DAILY_RECEIPTS",
        "WATCHLIST_ITEMS",
    }
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit market-summaries PG and owned TEST isolation required",
    ),
]


def _bytes(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _save(output, name, value):
    raw = value if isinstance(value, bytes) else _bytes(value)
    with (output / name).open("xb") as handle:
        handle.write(raw)
    return hashlib.sha256(raw).hexdigest()


def _settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        pytest.fail("MARKET_SUMMARIES_EXPLICIT_ISOLATION_REQUIRED", pytrace=False)
    if any(key.upper().startswith("PG") for key in os.environ):
        pytest.fail("MARKET_SUMMARIES_PG_OVERRIDE_REJECTED", pytrace=False)
    try:
        url = make_url(os.environ.get(ADMIN_VARIABLE, ""))
        valid = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", ADMIN_PLACEHOLDER)
            and bool(url.password)
            and not url.query
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("MARKET_SUMMARIES_ADMIN_TARGET_INVALID", pytrace=False)
    return Settings(
        database_url=SecretStr(os.environ[ADMIN_VARIABLE]),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
        db_connect_timeout=3,
    )


@contextmanager
def _safe_database():
    try:
        yield
    except (psycopg.Error, SQLAlchemyError):
        pytest.fail("MARKET_SUMMARIES_OWNED_DATABASE_OPERATION_FAILED", pytrace=False)


@pytest.fixture
def summary_env(monkeypatch):
    # The module import is inside the skipped fixture, so default collection has
    # no DB, source, artifact, process or service work, even during implementation.
    source = _settings()
    summaries = import_module("laicai.market.summaries")
    try:
        summary_routes = import_module("laicai.market.summaries_routes")
    except ModuleNotFoundError as error:
        if error.name != "laicai.market.summaries_routes":
            raise
        summary_routes = summaries
    for key in GATES:
        monkeypatch.setenv(key, "0")
    output = (
        ROOT
        / "artifacts"
        / ("market-summaries-pg-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    output.mkdir(parents=False, exist_ok=False)
    identity = catalog.candidate_instrument().model_copy(
        update={
            "id": "TEST:LIST_" + uuid4().hex[:24].upper(),
            "symbol": "LIST_FIXTURE",
            "venue": "TEST",
            "name": "离线合成 ETF 报价验收",
            "verification_status": "fixture",
        }
    )
    identity = identity.model_copy(update={"symbol": identity.id.removeprefix("TEST:")})
    identity.capabilities["daily_bars"] = identity.capabilities["daily_bars"].model_copy(
        update={
            "status": "available",
            "reason_code": "TEST_SAVED_DAILY_ONLY",
            "reason": "仅自有TEST数据库合成日线，不是真实源或使用授权。",
        }
    )
    monkeypatch.setattr(
        summaries,
        "configured_instruments",
        lambda: [identity, catalog.stock_candidate_instrument()],
    )
    with _safe_database(), isolated_process_database(source) as lease:
        engine = create_database_engine(lease.settings)
        env = SimpleNamespace(
            engine=engine,
            settings=lease.settings,
            module=summaries,
            routes=summary_routes,
            identity=identity,
            output=output,
            requests=0,
        )
        try:
            initial = catalog_snapshot(engine)
            shape = initial["protection_and_sequences"]
            assert shape["schema_revision"] == "0046_forward_simulation"
            assert (
                shape["table_count"],
                shape["triggers"]["count"],
                shape["sequences"]["count"],
            ) == (
                69,
                106,
                13,
            )
            with engine.connect() as connection:
                owned = dict(
                    connection.execute(
                        text(
                            "SELECT current_database() AS database,d.oid,"
                            "pg_get_userbyid(d.datdba) AS owner,"
                            "shobj_description(d.oid,'pg_database') AS marker "
                            "FROM pg_database d WHERE d.datname=current_database()"
                        )
                    )
                    .mappings()
                    .one()
                )
            assert owned["database"] == lease.name and owned["owner"] == "laicai"
            assert re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", owned["marker"])
            _save(output, "owned-identity.json", owned)
            yield env
        finally:
            engine.dispose()


@contextmanager
def _client(env):
    app = FastAPI()
    app.state.engine = env.engine
    app.state.settings = env.settings
    app.include_router(env.routes.router, prefix="/api/v1")
    app.include_router(routes.router, prefix="/api/v1")
    app.include_router(watchlist_routes.router, prefix="/api/v1")
    app.add_middleware(HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    with TestClient(app) as client:
        yield client


@contextmanager
def _readonly(engine, *, require_rr):
    statements = []
    violations = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(("SELECT ", "SHOW ")) or normalized == (
            "SET TRANSACTION READ ONLY"
        )
        assert not any(
            forbidden in normalized
            for forbidden in (
                "FOR UPDATE",
                "FOR SHARE",
                "PG_ADVISORY",
                "SKIP LOCKED",
                "NEXTVAL(",
                "SETVAL(",
                "PG_NOTIFY(",
                "PG_SLEEP(",
            )
        )
        # Entire-catalog fingerprints run outside this guard. The actual GET
        # itself may not query accounts, finance, predictions, tasks or providers.
        relations = re.findall(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z0-9_]*)', normalized)
        assert set(relations) <= READ_TABLES
        health = (
            normalized == "SELECT 1"
            or normalized.startswith(
                ("SELECT TO_REGCLASS(", "SELECT VERSION_NUM FROM ALEMBIC_VERSION")
            )
            or normalized
            == "SELECT VALUE FROM PLATFORM_METADATA WHERE KEY = 'QUEUE_SCHEMA_VERSION'"
        )
        if require_rr and normalized.startswith("SELECT ") and not health:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(normalized)

    def checked_guard(*args):
        try:
            guard(*args)
        except BaseException:
            # The production route deliberately closes arbitrary exceptions as
            # 503. A negative-response test must not mistake a swallowed guard
            # assertion for its intended domain rejection.
            violations.append("READONLY_SQL_GUARD_VIOLATION")
            raise

    event.listen(engine, "before_cursor_execute", checked_guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", checked_guard)
        assert violations == []


def _get(env, client, *, path=PATH, query=None, status=200, code=None):
    before = catalog_snapshot(env.engine)
    attempts = []

    def forbidden(*_args, **_kwargs):
        attempts.append("SOURCE_OR_CHILD_IO")
        raise AssertionError("MARKET_SUMMARY_GET_MUST_NOT_START_SOURCE_IO")

    with (
        _readonly(env.engine, require_rr=path == PATH) as statements,
        patch("subprocess.Popen", side_effect=forbidden),
        patch("socket.create_connection", side_effect=forbidden),
    ):
        response = client.get(path, params=query or {})
    assert attempts == []
    after = catalog_snapshot(env.engine)
    assert before == after
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    assert env.engine.url.database not in response.text
    assert "postgresql" not in response.text.lower()
    body = response.json()
    if code is not None:
        assert body["detail"]["code"] == code
    env.requests += 1
    stem = f"http-{env.requests:03d}"
    raw_hash = _save(env.output, stem + "-body.json", response.content)
    _save(env.output, stem + "-catalog-before.json", before)
    _save(env.output, stem + "-catalog-after.json", after)
    _save(
        env.output,
        stem + "-receipt.json",
        {
            "path": path,
            "query": query,
            "status": status,
            "body_sha256": raw_hash,
            "bytes": len(response.content),
            "sql_count": len(statements),
            "sql": statements,
            "fixture_only": True,
        },
    )
    return body, statements


def _register(env):
    with Session(env.engine) as session, session.begin():
        session.add(Instrument(**env.identity.model_dump(mode="json")))
        # Metadata-only registration keeps the independent production catalog
        # readable; no real ETF prices are inserted under this identity.
        candidate = catalog.candidate_instrument()
        if session.get(Instrument, candidate.id) is None:
            session.add(Instrument(**candidate.model_dump(mode="json")))


def _etf(env, *, count=12, future=False):
    batch = make_batch(env.identity.id, count=count).model_copy(update={"kind": "backfill"})
    if future:
        shift = datetime.now(UTC).date() + timedelta(days=5) - batch.decision_date
        batch = batch.model_copy(
            update={
                "decision_date": batch.decision_date + shift,
                "cutoff": batch.cutoff + shift,
                "source": batch.source.model_copy(
                    update={
                        "covered_start": batch.source.covered_start + shift,
                        "covered_end": batch.source.covered_end + shift,
                    }
                ),
                "calendar": batch.calendar.model_copy(
                    update={
                        "covered_start": batch.calendar.covered_start + shift,
                        "covered_end": batch.calendar.covered_end + shift,
                        "sessions": tuple(
                            item.model_copy(
                                update={
                                    "trading_date": item.trading_date + shift,
                                    "close_at": item.close_at + shift,
                                }
                            )
                            for item in batch.calendar.sessions
                        ),
                    }
                ),
                "bars": tuple(
                    row.model_copy(
                        update={
                            "trading_date": row.trading_date + shift,
                            "completed_at": row.completed_at + shift,
                            "received_at": row.received_at + shift,
                        }
                    )
                    for row in batch.bars
                ),
            }
        )
    prepared = prepare_batch(batch)
    observed_at = max(datetime.now(UTC), batch.cutoff + timedelta(seconds=1))
    with Session(env.engine) as session, session.begin():
        result = commit_observation(
            session,
            prepared,
            run_id="market-summary-test-" + uuid4().hex,
            attempt=1,
            observed_at=observed_at,
        )
    return batch, result


def _stock(env):
    # The original fixture default is future relative to some real runs. Build
    # with actual parent UTC instead; the normal API clock is never patched.
    raw = collection(started_at=datetime.now(UTC) - timedelta(seconds=5))
    with Session(env.engine) as session, session.begin():
        original = dict(session.get(Instrument, stock_dailies.INSTRUMENT_ID).capabilities)
        result = stock_dailies.publish(session, raw)
    with Session(env.engine) as session:
        actual = session.get(Instrument, stock_dailies.INSTRUMENT_ID).capabilities
        assert {key: value for key, value in actual.items() if key != "daily_bars"} == {
            key: value for key, value in original.items() if key != "daily_bars"
        }
    return raw, result


def _items(value):
    assert value["contract"] == "market-summaries/v1"
    assert len(value["items"]) == 2
    checked = datetime.fromisoformat(value["checked_at"])
    expires = datetime.fromisoformat(value["expires_at"])
    assert checked <= expires <= checked + timedelta(seconds=60)
    assert checked <= datetime.now(UTC)
    return {row["instrument"]["id"]: row for row in value["items"]}


def test_unregistered_is_not_successful_empty_but_registered_empty_is_explicit(summary_env):
    env = summary_env
    with _client(env) as client:
        _get(env, client, status=503, code="MARKET_SUMMARIES_UNAVAILABLE")
        _register(env)
        body, _ = _get(env, client)
    rows = _items(body)
    for row in rows.values():
        assert row["availability"] == "not_collected"
        assert row["reason_code"] == "MARKET_SUMMARY_NOT_COLLECTED"
        assert row["quote"] is None
        assert row["quality"] == {"status": "unavailable", "reason_code": "NOT_COLLECTED"}


def test_normal_unavailable_ma_does_not_hide_saved_price_and_captures_real_http(
    summary_env, record_testsuite_property
):
    env = summary_env
    _register(env)
    batch, publication = _etf(env, count=12)
    raw, stock = _stock(env)
    with Session(env.engine) as session:
        source = session.get(Observation, publication.observation_id)
        assert source.status == "unavailable" and source.reason_code == "INSUFFICIENT_SAMPLES"
    with _client(env) as client:
        body, statements = _get(env, client)
    rows = _items(body)
    etf = rows[env.identity.id]
    assert etf["availability"] == "ready"
    quote = etf["quote"]
    assert quote["price"] == "112" and quote["unit"] == "fund_unit"
    assert quote["comparison"] == {
        "basis": "prior_completed_close",
        "reference_price": "111",
        "reference_date": batch.bars[-2].trading_date.isoformat(),
        "change": "1",
        "change_percent": "0.90",
        "direction": "up",
    }
    assert quote["anchors"]["snapshot_id"] == publication.snapshot_id
    assert quote["anchors"]["observation_id"] == publication.observation_id
    assert quote["source_published_at"] is quote["recorded_at"] is None
    assert etf["quality"]["reason_code"] == "CALENDAR_COVERAGE_ENDED"
    stock_quote = rows[stock_dailies.INSTRUMENT_ID]["quote"]
    assert stock_quote["price"] == "101" and stock_quote["unit"] == "share"
    assert stock_quote["comparison"] == {
        "basis": "source_preclose",
        "reference_price": "100",
        "reference_date": None,
        "change": "1",
        "change_percent": "1.00",
        "direction": "up",
    }
    assert stock_quote["trading_date"] == raw["rows"][-1]["date"]
    assert stock_quote["anchors"]["receipt_id"] == stock["receipt_id"]
    assert stock_quote["anchors"]["snapshot_id"] == stock["snapshot_id"]
    assert stock_quote["completed_at"] is stock_quote["source_published_at"] is None
    assert stock_quote["trade_status"] == "trading"
    assert datetime.fromisoformat(stock_quote["received_at"]) == datetime.fromisoformat(
        raw["completed_at"]
    )
    assert (
        datetime.fromisoformat(stock_quote["received_at"])
        <= datetime.fromisoformat(stock_quote["recorded_at"])
        <= datetime.fromisoformat(body["checked_at"])
    )
    assert len(statements) < 80
    capture = {
        "fixture_only": True,
        "path": PATH,
        "payload": body,
        "test_configured_etf": env.identity.model_dump(mode="json"),
    }
    encoded = _bytes(capture)
    assert env.engine.url.database.encode() not in encoded
    assert b"postgresql" not in encoded.lower()
    record_testsuite_property("market_summaries_public_dto", encoded.decode("utf-8"))
    _save(env.output, "public-market-summaries.json", body)


def test_one_bar_is_a_price_without_invented_previous_close(summary_env):
    env = summary_env
    _register(env)
    _etf(env, count=1)
    with _client(env) as client:
        body, _ = _get(env, client)
    row = _items(body)[env.identity.id]
    assert row["availability"] == "ready"
    assert row["quote"]["price"] == "101"
    assert row["quote"]["comparison"] is None
    assert row["quote"]["anchors"]["previous_bar_id"] is None


def test_future_normal_new_head_is_not_replaced_by_old_price_or_breaks_directory(summary_env):
    env = summary_env
    _register(env)
    _etf(env, count=12)
    watchlist.add_watchlist(env.engine, catalog.candidate_instrument())
    with _client(env) as client:
        old, _ = _get(env, client)
        assert _items(old)[env.identity.id]["quote"]["price"] == "112"
        _, later = _etf(env, count=12, future=True)
        with Session(env.engine) as session:
            assert session.get(Observation, later.observation_id).observed_at > datetime.now(UTC)
        _get(env, client, status=503, code="MARKET_SUMMARIES_UNAVAILABLE")
        directory, _ = _get(env, client, path="/api/v1/instruments")
        assert {row["id"] for row in directory["items"]} == {
            catalog.CANDIDATE_ID,
            catalog.STOCK_CANDIDATE_ID,
        }
        saved, _ = _get(env, client, path="/api/v1/watchlist")
        assert saved["total"] == 1
        assert saved["items"][0]["instrument"]["id"] == catalog.CANDIDATE_ID


def test_changed_registered_currency_fails_closed_without_mutating_saved_facts(summary_env):
    env = summary_env
    _register(env)
    _etf(env)
    with Session(env.engine) as session, session.begin():
        # Mutable identity metadata, not an UPDATE to immutable market history.
        session.get(Instrument, env.identity.id).currency = "USD"
    with _client(env) as client:
        _get(env, client, status=503, code="MARKET_SUMMARIES_UNAVAILABLE")


def test_display_withdrawal_is_per_item_and_query_is_closed(summary_env):
    env = summary_env
    _register(env)
    _etf(env)
    _stock(env)
    with Session(env.engine) as session, session.begin():
        instrument = session.get(Instrument, stock_dailies.INSTRUMENT_ID)
        instrument.capabilities = {
            **instrument.capabilities,
            "daily_bars": {
                "status": "disabled",
                "reason_code": "OPERATOR_WITHDRAWN",
                "reason": "明确TEST操作员撤回展示，不删除已存事实。",
            },
        }
    with _client(env) as client:
        body, _ = _get(env, client)
        for query in ({"symbol": "600519"}, [("scope", "real"), ("scope", "fixture")]):
            _get(env, client, query=query, status=422, code="INVALID_MARKET_SUMMARIES_QUERY")
    rows = _items(body)
    assert rows[env.identity.id]["availability"] == "ready"
    withdrawn = rows[stock_dailies.INSTRUMENT_ID]
    assert withdrawn["availability"] == "not_permitted"
    assert withdrawn["quote"] is None
    assert withdrawn["quality"] == {"status": "unavailable", "reason_code": "NOT_PERMITTED"}
