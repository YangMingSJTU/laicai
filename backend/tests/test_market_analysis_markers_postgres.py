"""Owned current-head PG reads for registered counts and the fixed MA marker.

Default collection skips without database, source, process or artifact IO. All
prices use normal writers under an explicit TEST identity. The final metadata
case publishes real ETF configurations without prices, source permission or a
Worker; the stock's normal publication restrictions remain intact.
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
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session
from test_snapshot_pipeline import make_batch

from laicai.market import catalog
from laicai.market.models import Instrument, Observation
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.strategies import service
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
    UpdateDraft,
    VisibilityCommand,
)

ROOT = Path(__file__).resolve().parents[2]
PATH = "/api/v1/market-analysis-markers"
QUOTE_PATH = "/api/v1/market-summaries"
FLAGS = ("LAICAI_MARKET_ANALYSIS_MARKERS_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_MARKET_ANALYSIS_MARKERS_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_market_analysis_markers_admin"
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
        "STRATEGY_RELEASES",
        "STRATEGY_RELEASE_VISIBILITY",
        "STRATEGY_INSTANCES",
        "STRATEGY_VERSIONS",
    }
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit analysis-markers PG and owned TEST isolation required",
    ),
]


def _bytes(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def _save(output, name, value):
    raw = value if isinstance(value, bytes) else _bytes(value)
    with (output / name).open("xb") as handle:
        assert handle.write(raw) == len(raw)
    return hashlib.sha256(raw).hexdigest()


def _settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        pytest.fail("ANALYSIS_MARKERS_ISOLATION_REQUIRED", pytrace=False)
    if any(key.upper().startswith("PG") for key in os.environ):
        pytest.fail("ANALYSIS_MARKERS_PG_OVERRIDE_REJECTED", pytrace=False)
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
        pytest.fail("ANALYSIS_MARKERS_ADMIN_TARGET_INVALID", pytrace=False)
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
def _safe_pg():
    try:
        yield
    except (psycopg.Error, SQLAlchemyError):
        pytest.fail("ANALYSIS_MARKERS_OWNED_DATABASE_OPERATION_FAILED", pytrace=False)


@pytest.fixture
def marker_env(monkeypatch):
    source = _settings()
    # Import new production code only inside the explicitly opted-in fixture.
    module = import_module("laicai.market.analysis_markers")
    quotes = import_module("laicai.market.summaries")
    for key in GATES:
        monkeypatch.setenv(key, "0")
    identifier = "TEST:MARKERS_" + uuid4().hex[:23].upper()
    identity = catalog.candidate_instrument().model_copy(
        update={
            "id": identifier,
            "symbol": identifier.removeprefix("TEST:"),
            "venue": "TEST",
            "name": "明确合成的注册发布与固定MA验收",
            "verification_status": "fixture",
        }
    )
    for key in ("daily_bars", "research"):
        identity.capabilities[key] = identity.capabilities[key].model_copy(
            update={
                "status": "available",
                "reason_code": "TEST_SAVED_DAILY_ONLY",
                "reason": "仅自有TEST数据库的合成历史，不是真实来源或用途许可。",
            }
        )
    stock_identifier = "TEST:MARKER_STOCK_" + uuid4().hex[:19].upper()
    stock = catalog.stock_candidate_instrument().model_copy(
        update={
            "id": stock_identifier,
            "symbol": stock_identifier.removeprefix("TEST:"),
            "venue": "TEST",
            "name": "明确合成的股票分析不适用验收",
            "verification_status": "fixture",
        }
    )
    stock.capabilities["daily_bars"] = stock.capabilities["daily_bars"].model_copy(
        update={
            "reason_code": "TEST_STOCK_DISPLAY_DISABLED",
            "reason": "不调用固定真实个股的日线存储；仅核对TEST股票分析不适用。",
        }
    )
    configured = lambda: [identity, stock]  # noqa: E731
    monkeypatch.setattr(module, "configured_instruments", configured)
    monkeypatch.setattr(quotes, "configured_instruments", configured)
    output = (
        ROOT
        / "artifacts"
        / (
            "market-analysis-markers-pg-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-")
            + uuid4().hex
        )
    )
    output.mkdir(parents=False, exist_ok=False)
    with _safe_pg(), isolated_process_database(source) as lease:
        engine = create_database_engine(lease.settings)
        env = SimpleNamespace(
            engine=engine,
            settings=lease.settings,
            module=module,
            quotes=quotes,
            identity=identity,
            stock=stock,
            output=output,
            requests=0,
        )
        try:
            initial = catalog_snapshot(engine)
            shape = initial["protection_and_sequences"]
            assert (
                shape["schema_revision"],
                shape["table_count"],
                shape["triggers"]["count"],
                shape["sequences"]["count"],
            ) == ("0046_forward_simulation", 69, 106, 13)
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
    app.include_router(env.module.router, prefix="/api/v1")
    app.include_router(env.quotes.router, prefix="/api/v1")
    app.add_middleware(HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    with TestClient(app) as client:
        yield client


@contextmanager
def _readonly(engine):
    statements, violations = [], []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        try:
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
            relations = set(
                re.findall(r'\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"?([A-Z_][A-Z0-9_]*)', normalized)
            )
            assert relations <= READ_TABLES
            health = (
                normalized == "SELECT 1"
                or normalized.startswith(
                    ("SELECT TO_REGCLASS(", "SELECT VERSION_NUM FROM ALEMBIC_VERSION")
                )
                or normalized
                == "SELECT VALUE FROM PLATFORM_METADATA WHERE KEY = 'QUEUE_SCHEMA_VERSION'"
            )
            if normalized.startswith("SELECT ") and not health:
                assert connection.get_isolation_level() == "REPEATABLE READ"
                assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
            statements.append(normalized)
        except BaseException:
            # An intentional domain 503 cannot conceal a swallowed guard error.
            violations.append("ANALYSIS_MARKERS_READONLY_SQL_VIOLATION")
            raise

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", guard)
        assert violations == []


def _get(env, client, *, path=PATH, query=None, status=200, code=None):
    before = catalog_snapshot(env.engine)
    attempts = []

    def forbidden(*_args, **_kwargs):
        attempts.append("SOURCE_OR_CHILD_IO")
        raise AssertionError("ANALYSIS_MARKERS_GET_MUST_NOT_START_SOURCE_IO")

    with (
        _readonly(env.engine) as statements,
        patch("subprocess.Popen", side_effect=forbidden),
        patch("socket.create_connection", side_effect=forbidden),
    ):
        response = client.get(path, params=query or {})
    assert attempts == []
    after = catalog_snapshot(env.engine)
    assert before == after
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    assert (
        env.engine.url.database not in response.text and "postgresql" not in response.text.lower()
    )
    body = response.json()
    if code is not None:
        assert body["detail"]["code"] == code
    env.requests += 1
    stem = f"http-{env.requests:03d}"
    digest = _save(env.output, stem + "-body.json", response.content)
    _save(env.output, stem + "-catalog-before.json", before)
    _save(env.output, stem + "-catalog-after.json", after)
    _save(
        env.output,
        stem + "-receipt.json",
        {
            "path": path,
            "query": query,
            "status": status,
            "body_sha256": digest,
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
        session.add(Instrument(**env.stock.model_dump(mode="json")))


def _config(identifier, *, algorithm="dual-ma", name="Explicit TEST release"):
    template = next(item for item in service.templates() if item["id"] == algorithm)
    return StrategyConfig.model_validate(
        {**template["default_config"], "instrument_ids": [identifier], "name": name}
    )


def _key():
    return "analysis-markers-" + uuid4().hex


def _publish(env, config, *, session=None):
    def create(target):
        draft = service.create_draft(target, CreateDraft(config=config, idempotency_key=_key()))
        command = lambda: RevisionCommand(expected_revision=1, idempotency_key=_key())  # noqa: E731
        service.validate_draft(target, draft["id"], command())
        return service.publish_draft(target, draft["id"], command())

    if session is not None:
        return create(session)
    with Session(env.engine) as target, target.begin():
        return create(target)


def _change_state(env, release, state):
    with Session(env.engine) as session, session.begin():
        return service.change_instance(
            session,
            release["id"],
            InstanceCommand(expected_revision=1, desired_state=state, idempotency_key=_key()),
        )


def _archive(env, release):
    with Session(env.engine) as session, session.begin():
        return service.change_visibility(
            session,
            release["id"],
            VisibilityCommand(expected_revision=1, archived=True, idempotency_key=_key()),
        )


def _source(env, *, count=30, kind="formal", later_twelve=False, future=False):
    batch = make_batch(env.identity.id, count=count)
    if later_twelve:
        assert count == 31
        batch = batch.model_copy(update={"bars": batch.bars[-12:]})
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
                    item.model_copy(
                        update={
                            "trading_date": item.trading_date + shift,
                            "completed_at": item.completed_at + shift,
                            "received_at": item.received_at + shift,
                        }
                    )
                    for item in batch.bars
                ),
            }
        )
    batch = batch.model_copy(update={"kind": kind})
    with Session(env.engine) as session, session.begin():
        published = commit_observation(
            session,
            prepare_batch(batch),
            run_id="analysis-markers-source-" + uuid4().hex,
            attempt=1,
            observed_at=batch.cutoff + timedelta(seconds=1),
        )
    return batch, published


def _items(body, *, scope="fixture"):
    assert set(body) == {"contract", "scope", "checked_at", "expires_at", "capacity", "items"}
    assert body["contract"] == "market-analysis-markers/v1" and body["scope"] == scope
    assert type(body["capacity"]) is int and body["capacity"] == 200
    checked, expires = map(datetime.fromisoformat, (body["checked_at"], body["expires_at"]))
    assert checked < expires <= checked + timedelta(seconds=60) and checked <= datetime.now(UTC)
    assert len(body["items"]) == 2
    for item in body["items"]:
        assert set(item) == {"instrument", "registered_release_count", "fixed_ma"}
        assert set(item["instrument"]) == {
            "id",
            "symbol",
            "venue",
            "name",
            "asset_type",
            "currency",
            "timezone",
        }
        assert type(item["registered_release_count"]) is int
        assert 0 <= item["registered_release_count"] <= 200
        marker = item["fixed_ma"]
        assert set(marker) == {"state", "observation", "quality"}
        assert (marker["observation"] is not None) is (marker["state"] == "recorded")
        assert (marker["quality"] is not None) is (marker["state"] == "recorded")
    assert sum(item["registered_release_count"] for item in body["items"]) <= 200
    return {item["instrument"]["id"]: item for item in body["items"]}


def _capture(env, body, record_testsuite_property, *, leaf):
    _save(env.output, leaf, body)
    record_testsuite_property(
        "market_analysis_markers_public_dto",
        _bytes({"fixture_only": True, "path": PATH, "payload": body}).decode("utf-8"),
    )


def test_unregistered_rejects_then_registered_empty_is_explicit(marker_env):
    env = marker_env
    with _client(env) as client:
        _get(env, client, status=503, code="MARKET_ANALYSIS_MARKERS_UNAVAILABLE")
        _register(env)
        body, _ = _get(env, client)
    items = _items(body)
    assert items[env.identity.id]["registered_release_count"] == 0
    assert items[env.identity.id]["fixed_ma"] == {
        "state": "not_collected",
        "observation": None,
        "quality": None,
    }
    assert items[env.stock.id]["fixed_ma"] == {
        "state": "not_applicable",
        "observation": None,
        "quality": None,
    }


def test_versions_are_counted_independently_without_calling_them_running(
    marker_env, record_testsuite_property
):
    env = marker_env
    _register(env)
    first = _publish(env, _config(env.identity.id, name="Dual MA v1"))
    with Session(env.engine) as session, session.begin():
        changed = _config(env.identity.id, name="Dual MA v2")
        service.update_draft(
            session,
            first["draft_id"],
            UpdateDraft(config=changed, expected_revision=1, idempotency_key=_key()),
        )
        command = lambda: RevisionCommand(expected_revision=2, idempotency_key=_key())  # noqa: E731
        service.validate_draft(session, first["draft_id"], command())
        second = service.publish_draft(session, first["draft_id"], command())
    assert first["draft_id"] == second["draft_id"] and [first["version"], second["version"]] == [
        1,
        2,
    ]
    _publish(env, _config(env.identity.id, algorithm="price-momentum", name="Momentum disabled"))
    paused = _publish(env, _config(env.identity.id, name="Paused still registered"))
    stopped = _publish(env, _config(env.identity.id, name="Stopped still registered"))
    archived = _publish(env, _config(env.identity.id, name="Archived excluded"))
    _change_state(env, paused, "paused")
    _change_state(env, stopped, "stopped")
    _archive(env, archived)
    with _client(env) as client:
        body, _ = _get(env, client)
    items = _items(body)
    assert items[env.identity.id]["registered_release_count"] == 5
    assert items[env.identity.id]["fixed_ma"]["state"] == "not_collected"
    assert items[env.stock.id]["registered_release_count"] == 0
    _capture(env, body, record_testsuite_property, leaf="public-analysis-markers-test.json")


def test_current_insufficient_backfill_never_revives_old_formal_ma(marker_env):
    env = marker_env
    _register(env)
    earlier, old = _source(env, count=30)
    latest, current = _source(env, count=31, kind="backfill", later_twelve=True)
    assert len(latest.bars) == 12 and latest.decision_date > earlier.decision_date
    with Session(env.engine) as session:
        historical = session.get(Observation, old.observation_id)
        assert historical.kind == "formal" and historical.status == "bullish"
        original_current = session.get(Observation, current.observation_id)
        assert original_current.status == "unavailable"
    with _client(env) as client:
        body, _ = _get(env, client)
        quotes, _ = _get(env, client, path=QUOTE_PATH)
    marker = _items(body)[env.identity.id]["fixed_ma"]
    assert marker["state"] == "recorded"
    assert marker["observation"] == {
        "id": current.observation_id,
        "kind": "backfill",
        "status": "unavailable",
        "reason_code": "INSUFFICIENT_SAMPLES",
        "decision_date": latest.decision_date.isoformat(),
        "observed_at": (latest.cutoff + timedelta(seconds=1)).isoformat().replace("+00:00", "Z"),
        "snapshot_id": current.snapshot_id,
        "input_hash": original_current.input_hash,
        "strategy_version_id": "ma-5-20/v1",
    }
    assert marker["quality"] == {
        "status": "older_snapshot",
        "reason_code": "CALENDAR_COVERAGE_ENDED",
    }
    assert quotes["items"][0]["availability"] == "ready"
    assert quotes["items"][0]["quote"]["price"] == "131"
    assert quotes["items"][0]["quote"]["anchors"]["observation_id"] == current.observation_id


def test_future_new_raw_head_fails_closed_without_formal_fallback(marker_env):
    env = marker_env
    _register(env)
    _source(env)
    with _client(env) as client:
        good, _ = _get(env, client)
        assert _items(good)[env.identity.id]["fixed_ma"]["observation"]["kind"] == "formal"
        _source(env, future=True)
        _get(env, client, status=503, code="MARKET_ANALYSIS_MARKERS_UNAVAILABLE")


def test_bad_archived_registration_only_withdraws_analysis_not_saved_quotes(marker_env):
    env = marker_env
    _register(env)
    _source(env)
    release = _publish(env, _config(env.identity.id))
    future = datetime.now(UTC) + timedelta(days=1)

    class FutureClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return future if tz is not None else future.replace(tzinfo=None)

    # Normal mutable metadata writer, explicitly synthetic future preparation;
    # neither immutable history nor the HTTP/current UTC clock is patched.
    with patch.object(service, "datetime", FutureClock):
        _archive(env, release)
    with _client(env) as client:
        _get(env, client, status=503, code="MARKET_ANALYSIS_MARKERS_UNAVAILABLE")
        quotes, _ = _get(env, client, path=QUOTE_PATH)
    assert quotes["items"][0]["availability"] == "ready"
    assert quotes["items"][0]["quote"]["price"] == "130"


def test_capacity_includes_archived_candidates_and_query_count_is_constant(marker_env):
    env = marker_env
    _register(env)

    def publish_range(start, end):
        with Session(env.engine) as session, session.begin():
            return [
                _publish(
                    env, _config(env.identity.id, name=f"Capacity {index:03d}"), session=session
                )
                for index in range(start, end)
            ]

    first = publish_range(0, 20)
    _archive(env, first[0])
    with _client(env) as client:
        small, sql20 = _get(env, client)
        assert _items(small)[env.identity.id]["registered_release_count"] == 19
        publish_range(20, 200)
        full, sql200 = _get(env, client)
        assert _items(full)[env.identity.id]["registered_release_count"] == 199
        assert len(sql200) == len(sql20)
        assert sum(sql.startswith("SELECT ") for sql in sql200) == sum(
            sql.startswith("SELECT ") for sql in sql20
        )
        publish_range(200, 201)
        _get(env, client, status=422, code="MARKET_ANALYSIS_MARKERS_CAPACITY_EXCEEDED")


def test_query_is_closed_before_business_sql(marker_env):
    env = marker_env
    _register(env)
    with _client(env) as client:
        for query in ({"symbol": "600519"}, [("scope", "real"), ("scope", "fixture")]):
            _, statements = _get(
                env, client, query=query, status=422, code="INVALID_MARKET_ANALYSIS_MARKERS_QUERY"
            )
            assert statements == []


def test_real_etf_metadata_can_be_nonempty_without_prices_or_stock_permission(
    marker_env, monkeypatch, record_testsuite_property
):
    env = marker_env
    monkeypatch.setattr(env.module, "configured_instruments", catalog.configured_instruments)
    monkeypatch.setattr(env.quotes, "configured_instruments", catalog.configured_instruments)
    first = _publish(env, _config(catalog.CANDIDATE_ID, name="Metadata only real ETF v1"))
    with Session(env.engine) as session, session.begin():
        changed = _config(catalog.CANDIDATE_ID, name="Metadata only real ETF v2")
        service.update_draft(
            session,
            first["draft_id"],
            UpdateDraft(config=changed, expected_revision=1, idempotency_key=_key()),
        )
        command = lambda: RevisionCommand(expected_revision=2, idempotency_key=_key())  # noqa: E731
        service.validate_draft(session, first["draft_id"], command())
        service.publish_draft(session, first["draft_id"], command())
        rejected = service.create_draft(
            session,
            CreateDraft(config=_config(catalog.STOCK_CANDIDATE_ID), idempotency_key=_key()),
        )
        validation = service.validate_draft(
            session, rejected["id"], RevisionCommand(expected_revision=1, idempotency_key=_key())
        )["validation"]
        assert validation["passed"] is False
        assert {row["code"] for row in validation["errors"]} >= {
            "ASSET_TYPE_UNSUPPORTED",
            "RESEARCH_DISABLED",
        }
    with _client(env) as client:
        body, _ = _get(env, client)
        quotes, _ = _get(env, client, path=QUOTE_PATH)
    items = _items(body, scope="real")
    assert items[catalog.CANDIDATE_ID]["registered_release_count"] == 2
    assert items[catalog.CANDIDATE_ID]["fixed_ma"]["state"] == "not_collected"
    assert items[catalog.STOCK_CANDIDATE_ID]["registered_release_count"] == 0
    assert items[catalog.STOCK_CANDIDATE_ID]["fixed_ma"]["state"] == "not_applicable"
    assert all(row["quote"] is None for row in quotes["items"])
    with Session(env.engine) as session:
        assert session.scalars(select(Observation)).all() == []
    _capture(
        env, body, record_testsuite_property, leaf="public-analysis-markers-real-metadata.json"
    )
