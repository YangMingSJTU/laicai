"""STR-01 real HTTP reads in fresh, ownership-checked TEST databases only.

Synthetic historical preparation uses normal publication/observation writers.
No Worker, network provider, listener, retained database or main lifespan runs.
The captured public DTO is replay material, not a live-market/UI claim.
"""

import hashlib
import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from account_matrix_fixtures import historical_clock
from benchmark_fixtures import seed as seed_benchmark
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
from test_market_strategy_selection_pg import _config, _inputs, _observe, _publish, _source

from laicai.execution import accounts
from laicai.execution.models import SimulationAccount
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response
from laicai.platform.tasks import create_task_app
from laicai.research import strategy_routes
from laicai.research.strategies import overview_views, service
from laicai.research.strategies import registered_observation_jobs as jobs
from laicai.research.strategies.schemas import (
    InstanceCommand,
    RevisionCommand,
    UpdateDraft,
    VisibilityCommand,
)

FLAGS = ("LAICAI_STRATEGY_OVERVIEW_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_STRATEGY_OVERVIEW_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_strategy_overview_admin"
ROOT = Path(__file__).resolve().parents[2]
PATH = "/api/v1/strategies/overview"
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
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit strategy-overview PG and isolated TEST flags required",
    ),
]


def _key():
    return "overview-pg-" + uuid4().hex


def _bytes(value):
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    ).encode("utf-8")


def _save(directory, filename, value):
    raw = _bytes(value)
    with (directory / filename).open("xb") as handle:
        handle.write(raw)
    return hashlib.sha256(raw).hexdigest()


def _admin_settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        pytest.fail("OVERVIEW_EXPLICIT_ISOLATION_REQUIRED", pytrace=False)
    try:
        url = make_url(os.environ.get(ADMIN_VARIABLE, ""))
        valid = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username) == ("127.0.0.1", 15432, "laicai")
            and url.database == ADMIN_PLACEHOLDER
            and not url.query
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("OVERVIEW_ADMIN_TARGET_INVALID", pytrace=False)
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
        pytest.fail("OVERVIEW_OWNED_POSTGRES_OPERATION_FAILED", pytrace=False)


@pytest.fixture
def overview_env(monkeypatch):
    for name in GATES:
        monkeypatch.setenv(name, "0")
    # PostgreSQL environment overrides may not redirect the explicit target.
    if any(name.upper().startswith("PG") for name in os.environ):
        pytest.fail("OVERVIEW_PG_OVERRIDE_REJECTED", pytrace=False)
    source = _admin_settings()
    output = (
        ROOT
        / "artifacts"
        / ("strategy-overview-pg-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    output.mkdir(parents=False, exist_ok=False)
    with _safe_pg(), isolated_process_database(source) as lease:
        engine = create_database_engine(lease.settings)
        task_app = create_task_app(lease.settings, synchronous=True)
        env = SimpleNamespace(
            engine=engine,
            settings=lease.settings,
            task=task_app.tasks["research.observe_registered"],
            clock=[datetime(2026, 8, 30, 8, 0, 5, tzinfo=UTC)],
            output=output,
            request_number=0,
        )
        monkeypatch.setattr(overview_views, "utc_now", lambda: env.clock[0])
        try:
            initial = catalog_snapshot(engine)
            assert initial["protection_and_sequences"]["schema_revision"] == (
                "0046_forward_simulation"
            )
            assert initial["protection_and_sequences"]["table_count"] == 69
            assert initial["protection_and_sequences"]["triggers"]["count"] == 106
            assert initial["protection_and_sequences"]["sequences"]["count"] == 13
            with engine.connect() as connection:
                identity = dict(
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
            assert identity["database"] == lease.name and identity["owner"] == "laicai"
            assert identity["marker"].startswith("laicai-process-smoke-owner:")
            _save(output, "owned-identity.json", identity)
            yield env
        finally:
            task_app.connector.close()
            engine.dispose()


@contextmanager
def _client(env):
    app = FastAPI()
    app.state.engine = env.engine
    app.state.settings = env.settings
    app.include_router(strategy_routes.router, prefix="/api/v1")
    app.add_middleware(HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    with TestClient(app) as client:
        yield client


@contextmanager
def _readonly(engine):
    statements = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(("SELECT ", "SHOW ")) or normalized == (
            "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized
            for marker in (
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
        health = (
            normalized == "SELECT 1"
            or normalized.startswith(
                ("SELECT TO_REGCLASS(", "SELECT VERSION_NUM FROM ALEMBIC_VERSION")
            )
            or normalized
            == ("SELECT VALUE FROM PLATFORM_METADATA WHERE KEY = 'QUEUE_SCHEMA_VERSION'")
        )
        if normalized.startswith("SELECT ") and not health:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        statements.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _get(client, env, query=None, *, status=200, code=None):
    before = catalog_snapshot(env.engine)
    with _readonly(env.engine) as statements:
        response = client.get(PATH, params=query or {"scope": "fixture"})
    after = catalog_snapshot(env.engine)
    assert before == after
    assert response.status_code == status, response.text
    assert response.headers["cache-control"] == "no-store"
    assert env.engine.url.database not in response.text
    assert "postgresql" not in response.text.lower()
    body = response.json()
    if code is not None:
        assert body["detail"]["code"] == code
    env.request_number += 1
    stem = f"http-{env.request_number:03d}"
    _save(env.output, stem + "-catalog-before.json", before)
    _save(env.output, stem + "-catalog-after.json", after)
    _save(env.output, stem + ".json", {"query": query, "status": status, "body": body})
    _save(env.output, stem + "-sql.json", {"count": len(statements), "statements": statements})
    return body, statements


def _state(env, release, state, at):
    with Session(env.engine) as session, session.begin(), historical_clock(at):
        return service.change_instance(
            session,
            release["id"],
            InstanceCommand(expected_revision=2, desired_state=state, idempotency_key=_key()),
        )


def _representative(env):
    batch = _inputs(env)
    early = batch.calendar.sessions[0].close_at - timedelta(days=1)
    config = _config(batch.instrument_id, name="Alpha dual-ma v1")
    first = _publish(env, config, at=early)
    with Session(env.engine) as session, session.begin(), historical_clock(early):
        second_config = config.model_copy(update={"name": "Alpha dual-ma v2"})
        service.update_draft(
            session,
            first["draft_id"],
            UpdateDraft(config=second_config, expected_revision=1, idempotency_key=_key()),
        )

        def command():
            return RevisionCommand(expected_revision=2, idempotency_key=_key())

        service.validate_draft(session, first["draft_id"], command())
        second = service.publish_draft(session, first["draft_id"], command())
        service.change_instance(
            session,
            second["id"],
            InstanceCommand(expected_revision=1, desired_state="running", idempotency_key=_key()),
        )
    momentum = _publish(
        env,
        _config(batch.instrument_id, algorithm="price-momentum", name="Beta momentum"),
        at=early,
    )
    blocked = _publish(
        env, _config(batch.instrument_id, minimum_history=5000, name="Gamma insufficient"), at=early
    )
    disabled = _publish(
        env, _config(batch.instrument_id, name="Delta disabled"), at=early, running=False
    )
    paused = _publish(env, _config(batch.instrument_id, name="Epsilon paused"), at=early)
    stopped = _publish(env, _config(batch.instrument_id, name="Zeta stopped"), at=early)
    archived = _publish(env, _config(batch.instrument_id, name="Eta archived running"), at=early)
    _state(env, paused, "paused", early)
    _state(env, stopped, "stopped", early)
    with Session(env.engine) as session, session.begin(), historical_clock(early):
        service.change_visibility(
            session,
            archived["id"],
            VisibilityCommand(expected_revision=1, archived=True, idempotency_key=_key()),
        )
    selected, _ = _source(env, batch, 30)
    now = selected.cutoff + timedelta(seconds=2)
    facts = {
        row["id"]: _observe(env, row["id"], now=now)
        for row in (first, second, momentum, blocked, archived)
    }
    jobs.scan(env.engine, env.task, mode="fixture", now=now, limit=100)
    env.clock[0] = now + timedelta(seconds=1)
    return SimpleNamespace(
        batch=batch,
        first=first,
        second=second,
        momentum=momentum,
        blocked=blocked,
        disabled=disabled,
        paused=paused,
        stopped=stopped,
        archived=archived,
        facts=facts,
    )


def test_actual_http_releases_filters_clocks_archive_and_public_capture(
    overview_env, record_testsuite_property
):
    env = overview_env
    seeded = _representative(env)
    with _client(env) as client:
        body, sql = _get(client, env, {"scope": "fixture", "include_archived": "true"})
        assert body["contract"] == "strategy-overview/v1"
        assert body["capacity"] == 200 and body["total"] == len(body["items"]) == 8
        by_id = {item["release"]["id"]: item for item in body["items"]}
        assert by_id[seeded.first["id"]]["release"]["version"] == 1
        assert by_id[seeded.second["id"]]["release"]["version"] == 2
        assert {item["instrument"]["id"] for item in body["items"]} == {seeded.batch.instrument_id}
        assert {item["release"]["config"]["algorithm_id"] for item in body["items"]} == {
            "dual-ma",
            "price-momentum",
        }
        assert {item["runtime"]["instance"]["actual_state"] for item in body["items"]} == {
            "running",
            "blocked",
            "disabled",
            "paused",
            "stopped",
        }
        for item in body["items"]:
            assert item["runtime"]["checked_at"] == body["checked_at"]
            assert item["runtime"]["instance"] == item["release"]["instance"]
            assert item["visible_account_count"] == 0
        assert by_id[seeded.archived["id"]]["release"]["archived"] is True
        assert by_id[seeded.archived["id"]]["runtime"]["instance"]["actual_state"] == "running"
        assert by_id[seeded.blocked["id"]]["runtime"]["latest_observation"]["direction"] is None
        assert 0 < (datetime.fromisoformat(body["expires_at"]) - env.clock[0]).total_seconds() <= 60
        public_hash = _save(env.output, "public-overview.json", body)
        record_testsuite_property(
            "strategy_overview_public_dto",
            _bytes(
                {
                    "path": PATH,
                    "query": {"scope": "fixture", "include_archived": "true"},
                    "payload": body,
                }
            ).decode(),
        )
        _save(
            env.output,
            "receipt.json",
            {
                "contract": "strategy-overview-http-pg/v1",
                "status": "public_dto_captured",
                "public_overview_sha256": public_hash,
                "public_overview_path": str(env.output / "public-overview.json"),
                "checked_at": body["checked_at"],
                "items": body["total"],
                "sql_count": len(sql),
                "scope": "normal TEST writers + TestClient HTTP; not Worker/live market/browser",
            },
        )
        default, _ = _get(client, env)
        assert default["total"] == 7 and seeded.archived["id"] not in {
            item["release"]["id"] for item in default["items"]
        }
        default_hash = _save(env.output, "public-overview-default.json", default)
        _save(
            env.output,
            "public-overview-default-receipt.json",
            {
                "contract": "strategy-overview-http-capture/v1",
                "status": "public_dto_captured",
                "sha256": default_hash,
                "checked_at": default["checked_at"],
                "query": {"scope": "fixture"},
                "items": default["total"],
                "scope": "actual TestClient GET from normal TEST writers; offline UI replay only",
            },
        )
        running, _ = _get(
            client,
            env,
            {
                "scope": "fixture",
                "desired_state": "running",
                "actual_state": "running",
                "algorithm_id": "dual-ma",
                "asset_type": "etf",
            },
        )
        assert running["total"] == 2
        assert {item["release"]["id"] for item in running["items"]} == {
            seeded.first["id"],
            seeded.second["id"],
        }
        blocked, _ = _get(client, env, {"scope": "fixture", "actual_state": "blocked"})
        assert (
            blocked["total"] == 1 and blocked["items"][0]["release"]["id"] == seeded.blocked["id"]
        )
        search, _ = _get(client, env, {"scope": "fixture", "q": " Alpha ", "sort": "name"})
        assert search["filters"]["q"] == "Alpha" and search["total"] == 2
        assert [item["release"]["config"]["name"] for item in search["items"]] == [
            "Alpha dual-ma v1",
            "Alpha dual-ma v2",
        ]
        real, _ = _get(client, env, {"scope": "real"})
        assert real["total"] == 0 and real["items"] == []
        env.clock[0] += timedelta(seconds=181)
        stale, _ = _get(client, env, {"scope": "fixture", "actual_state": "running"})
        assert stale["total"] == 0


def test_capacity_is_complete_and_bounded_query_count_does_not_scale_with_releases(overview_env):
    env = overview_env
    batch = _inputs(env)
    at = env.clock[0] - timedelta(days=1)

    def publish_range(start, end):
        with Session(env.engine) as session, session.begin():
            for index in range(start, end):
                _publish(
                    env,
                    _config(batch.instrument_id, name=f"Capacity item {index:03d}"),
                    at=at,
                    session=session,
                    running=False,
                )

    publish_range(0, 20)
    with _client(env) as client:
        twenty, twenty_sql = _get(client, env)
        assert twenty["total"] == len(twenty["items"]) == 20
        publish_range(20, 200)
        two_hundred, two_hundred_sql = _get(client, env)
        assert two_hundred["total"] == len(two_hundred["items"]) == 200
        assert len(two_hundred_sql) == len(twenty_sql)
        assert len(two_hundred_sql) < 50
        assert len({item["release"]["id"] for item in two_hundred["items"]}) == 200
        publish_range(200, 201)
        _get(client, env, status=422, code="OVERVIEW_CAPACITY_EXCEEDED")
        narrowed, _ = _get(client, env, {"scope": "fixture", "q": "Capacity item 00"})
        assert narrowed["total"] == len(narrowed["items"]) == 10
        _save(
            env.output,
            "query-budget.json",
            {
                "releases": [20, 200],
                "sql_statements": [len(twenty_sql), len(two_hundred_sql)],
                "capacity_plus_one": "explicit422_not_truncated",
            },
        )


def test_future_newest_normal_observation_cannot_fall_back_to_older_good_head(overview_env):
    env = overview_env
    batch = _inputs(env)
    release = _publish(
        env,
        _config(batch.instrument_id),
        at=batch.calendar.sessions[0].close_at - timedelta(days=1),
    )
    first_source, _ = _source(env, batch, 30)
    first_clock = first_source.cutoff + timedelta(seconds=2)
    original = _observe(env, release["id"], now=first_clock)
    env.clock[0] = first_clock + timedelta(seconds=1)
    with _client(env) as client:
        original_body, _ = _get(client, env)
        assert original_body["items"][0]["runtime"]["latest_observation"]["id"] == original["id"]
        next_source, _ = _source(env, batch, 31)
        next_clock = next_source.cutoff + timedelta(seconds=2)
        newest = _observe(env, release["id"], now=next_clock)
        assert newest["sequence"] > original["sequence"]
        assert newest["recorded_at"] > env.clock[0]
        _get(client, env, status=503, code="STRATEGY_OBSERVATION_STORAGE_INVALID")
        env.clock[0] = next_clock + timedelta(seconds=1)
        later, _ = _get(client, env)
        assert later["items"][0]["runtime"]["latest_observation"]["id"] == newest["id"]


def test_visible_account_count_excludes_hidden_benchmark_and_archived_strategy(
    overview_env, monkeypatch
):
    env = overview_env
    with Session(env.engine) as session, session.begin():
        pair = seed_benchmark(session, monkeypatch, now=env.clock[0])
    with Session(env.engine) as session:
        rows = list(session.scalars(select(SimulationAccount)))
        assert len(rows) == 2
        assert {row.role for row in rows} == {"strategy", "benchmark"}
        strategy = next(row for row in rows if row.role == "strategy")
        assert strategy.id == pair.strategy_account_id
    with _client(env) as client:
        body, sql = _get(client, env)
        assert body["total"] == 1 and body["items"][0]["visible_account_count"] == 1
        assert pair.benchmark_account_id not in _bytes(body).decode()
        assert pair.pair_id not in _bytes(body).decode()
        assert not any(
            marker in statement
            for statement in sql
            for marker in ("FROM SIMULATION_FACTS", "JOIN SIMULATION_FACTS")
        )
        with Session(env.engine) as session, session.begin():
            row = session.get(SimulationAccount, pair.strategy_account_id)
            revision = row.revision
            changed = accounts.set_state(
                session,
                row.id,
                state="paused",
                expected_revision=revision,
                key=_key(),
                test_scope=True,
            )
            revision = changed["revision"]
            accounts.set_archived(
                session,
                row.id,
                archived=True,
                expected_revision=revision,
                key=_key(),
                test_scope=True,
            )
        after, _ = _get(client, env)
        assert after["items"][0]["visible_account_count"] == 0
        with Session(env.engine) as session:
            benchmark = session.get(SimulationAccount, pair.benchmark_account_id)
            assert benchmark.role == "benchmark" and benchmark.archived is False


def test_http_query_rejections_are_closed_no_store_and_leave_every_table_unchanged(overview_env):
    env = overview_env
    with _client(env) as client:
        for query in (
            [("scope", "fixture"), ("scope", "real")],
            {"scope": "fixture", "page": "2"},
            {"scope": "fixture", "cursor": "unexpected"},
            {"scope": "fixture", "limit": "20"},
            {"scope": "fixture", "include_archived": "1"},
            {"scope": "fixture", "actual_state": "online"},
            {"scope": "fixture", "desired_state": "blocked"},
            {"scope": "fixture", "algorithm_id": "arbitrary-code"},
            {"scope": "fixture", "category_id": "unknown-category"},
            {"scope": "fixture", "q": "x" * 81},
        ):
            _get(client, env, query, status=422, code="INVALID_OVERVIEW_QUERY")
