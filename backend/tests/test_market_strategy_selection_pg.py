"""Finite MKT-05 HTTP/PG acceptance in new ownership-checked TEST DBs only.

The shared capture fixture checks both opt-in flags and the private logical
admin placeholder, then connects only to postgres and its new random database.
Every release, input and observation below uses normal business functions.
Historical clocks are explicit synthetic preparation, never real-market proof.
No Worker, listener, main lifespan, retained DB, manifest or baseline is used.
"""

import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib import import_module
from types import SimpleNamespace
from uuid import uuid4

import accept_current_account_chain as chain
import pytest
from accept_account_matrix import fingerprint
from account_matrix_fixtures import historical_clock
from fastapi import FastAPI
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from sqlalchemy import event, select
from sqlalchemy.orm import Session
from test_snapshot_pipeline import make_batch
from test_task_source_capture_pg import FLAGS, PRIVATE, PRIVATE_SENTINELS, _admin_settings, _safe_pg
from test_task_source_capture_pg import captured as captured

from laicai.market import experiment_routes
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.platform.database import create_database_engine
from laicai.platform.models import ResearchRun
from laicai.research.pipeline import commit_observation, digest, prepare_batch
from laicai.research.strategies import registered_observation_jobs as jobs
from laicai.research.strategies import service
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
    UpdateDraft,
    VisibilityCommand,
)

PATH = "/api/v1/market-strategies"
CONTRACT = "market-strategies/v1"
CHOICE_KEYS = {
    "release_id",
    "draft_id",
    "name",
    "version",
    "strategy_version_id",
    "algorithm_id",
    "config_hash",
    "code_hash",
    "published_at",
    "archived",
}
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source acceptance and isolated TEST flags required",
    ),
]


def _key():
    return "market-selection-" + uuid4().hex


@pytest.fixture(scope="session")
def public_dto_capture(record_testsuite_property):
    """Opt-in public DTOs in JUnit properties; never overwrite an artifact file."""
    if os.environ.get("LAICAI_MARKET_STRATEGY_DTO_CAPTURE") != "1":
        return None

    def capture(path, query, payload, *, database):
        def private_key(value):
            if isinstance(value, dict):
                return any(
                    key in {"token", "attempt_token", "queue_job_id", "password", "database_url"}
                    or key.endswith("_token")
                    or private_key(item)
                    for key, item in value.items()
                )
            return isinstance(value, list) and any(private_key(item) for item in value)

        record = {"path": path, "query": query, "payload": payload}
        encoded = json.dumps(record, ensure_ascii=False, sort_keys=True, allow_nan=False)
        if (
            database in encoded
            or private_key(record)
            or any(
                scheme in encoded.lower()
                for scheme in ("postgresql://", "postgresql+psycopg://", "private://")
            )
            or any(marker in encoded for marker in PRIVATE_SENTINELS)
        ):
            pytest.fail("MARKET_STRATEGY_PUBLIC_DTO_CAPTURE_INVALID", pytrace=False)
        # Public pagination context/cursor references are part of the actual
        # parser contract, not access credentials or private task queue tokens.
        record_testsuite_property("market_strategy_public_dto", encoded)

    return capture


@pytest.fixture
def selected_env(captured, monkeypatch, public_dto_capture):
    views = import_module("laicai.market.strategy_views")
    routes = import_module("laicai.market.strategy_routes")
    clock = [datetime.now(UTC)]
    monkeypatch.setattr(views, "utc_now", lambda: clock[0])
    return SimpleNamespace(
        engine=captured.engine,
        settings=captured.market[5],
        task=captured.registered.task,
        other_instrument=captured.market[1].instrument_id,
        routes=routes,
        clock=clock,
        public_dto_capture=public_dto_capture,
    )


@contextmanager
def _client(env, *, engine=None):
    app = FastAPI()
    app.state.engine = engine if engine is not None else env.engine
    app.state.settings = env.settings
    app.state.market_strategy_public_dto_capture = env.public_dto_capture
    app.include_router(env.routes.router, prefix="/api/v1")
    app.include_router(experiment_routes.router, prefix="/api/v1")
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
            for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        health = normalized == "SELECT 1" or normalized.startswith(
            (
                "SELECT TO_REGCLASS(",
                "SELECT VERSION_NUM FROM ALEMBIC_VERSION",
                "SELECT VALUE FROM PLATFORM_METADATA",
            )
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


def _query(instrument_id, **extra):
    return {"scope": "fixture", "instrument_id": instrument_id, **extra}


def _get(client, engine, path, query, *, status=200, code=None):
    before = fingerprint(engine)
    with _readonly(engine):
        response = client.get(path, params=query)
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text and engine.url.database not in response.text
    assert fingerprint(engine) == before
    result = response.json()
    if code is not None:
        assert result["detail"]["code"] == code
    if status == 200 and path.startswith(PATH):
        assert result["contract"] == CONTRACT
        assert result["scope"] == "fixture" and result["instrument_id"] == query["instrument_id"]
        assert result["include_archived"] is (query.get("include_archived", "false") == "true")
        capture = client.app.state.market_strategy_public_dto_capture
        if capture is not None:
            capture(path, query, result, database=engine.url.database)
    return result


def _inputs(env, *, count=44):
    identity = candidate_instrument().model_copy(
        update={
            "id": "TEST:SELECT_" + uuid4().hex[:24],
            "symbol": "unused",
            "name": "市场策略选择验收（明确合成数据）",
            "venue": "TEST",
            "timezone": "UTC",
            "verification_status": "fixture",
        }
    )
    identity = identity.model_copy(update={"symbol": identity.id.removeprefix("TEST:")})
    with Session(env.engine) as session, session.begin():
        session.add(Instrument(**identity.model_dump(mode="json")))
    original = make_batch(identity.id)
    start = original.calendar.sessions[0]
    sessions = tuple(
        start.model_copy(
            update={
                "trading_date": start.trading_date + timedelta(days=index),
                "close_at": start.close_at + timedelta(days=index),
            }
        )
        for index in range(count + 1)
    )
    bars = tuple(
        original.bars[0].model_copy(
            update={
                "trading_date": item.trading_date,
                "completed_at": item.close_at,
                "received_at": item.close_at + timedelta(minutes=1),
                "open": Decimal(100 + index),
                "close": Decimal(101 + index),
                "low": Decimal(99 + index),
                "high": Decimal(102 + index),
                "raw_hash": digest(["TEST:market-strategy-selection", identity.id, index]),
            }
        )
        for index, item in enumerate(sessions[:count])
    )
    return original.model_copy(
        update={
            "bars": bars,
            "decision_date": bars[-1].trading_date,
            "cutoff": bars[-1].completed_at + timedelta(hours=1),
            "calendar": original.calendar.model_copy(
                update={
                    "timezone": "UTC",
                    "sessions": sessions,
                    "covered_end": sessions[-1].trading_date,
                }
            ),
            "source": original.source.model_copy(update={"covered_end": sessions[-1].trading_date}),
        }
    )


def _config(instrument_id, *, algorithm="dual-ma", **extra):
    template = next(item for item in service.templates() if item["id"] == algorithm)
    return StrategyConfig.model_validate(
        {
            **template["default_config"],
            "instrument_ids": [instrument_id],
            "name": "TEST market " + algorithm + " " + uuid4().hex[:8],
            **extra,
        }
    )


def _publish(env, config, *, at, session=None, running=True):
    def create(target):
        with historical_clock(at):
            draft = service.create_draft(target, CreateDraft(config=config, idempotency_key=_key()))

            def command():
                return RevisionCommand(expected_revision=1, idempotency_key=_key())

            service.validate_draft(target, draft["id"], command())
            result = service.publish_draft(target, draft["id"], command())
            if running:
                service.change_instance(
                    target,
                    result["id"],
                    InstanceCommand(
                        expected_revision=1, desired_state="running", idempotency_key=_key()
                    ),
                )
            return result

    if session is not None:
        return create(session)
    with Session(env.engine) as target, target.begin():
        return create(target)


def _source(env, batch, count, *, kind="formal"):
    bars = batch.bars[:count]
    selected = batch.model_copy(
        update={
            "bars": bars,
            "kind": kind,
            "decision_date": bars[-1].trading_date,
            "cutoff": bars[-1].completed_at + timedelta(hours=1),
        }
    )
    with Session(env.engine) as session, session.begin():
        result = commit_observation(
            session,
            prepare_batch(selected),
            run_id=str(uuid4()),
            attempt=1,
            observed_at=selected.cutoff + timedelta(seconds=1),
        )
    return selected, result


def _observe(env, release_id, *, now):
    with Session(env.engine) as session, session.begin():
        release = session.get(StrategyRelease, release_id)
        instance = session.get(StrategyInstance, release_id)
        request, reason = jobs._request_for(
            session, release, instance, StrategyConfig.model_validate(release.config), now
        )
        assert reason is None and request is not None
        run = jobs.create_run(session, request, env.task, now=now)
        arguments = run.id, run.attempt, run.attempt_token
    jobs.execute_run(env.engine, *arguments, clock=lambda: now)
    with Session(env.engine) as session:
        assert session.get(ResearchRun, arguments[0]).status == "succeeded"
        fact = session.scalar(
            select(StrategyObservation).where(StrategyObservation.run_id == arguments[0])
        )
        assert fact is not None
        return {
            column.name: getattr(fact, column.name)
            for column in StrategyObservation.__table__.columns
        }


def _summary(client, env, instrument_id, release_id, **extra):
    result = _get(client, env.engine, PATH + "/" + release_id, _query(instrument_id, **extra))
    assert result["release"]["id"] == result["runtime"]["release_id"] == release_id
    assert result["release"]["instance"] == result["runtime"]["instance"]
    assert result["runtime"]["checked_at"] == result["as_of"]
    assert result["runtime"]["instrument_id"] == instrument_id
    return result


@_safe_pg()
def test_normal_dual_rules_version_two_and_typed_outputs_never_replace_old_facts(selected_env):
    env = selected_env
    batch = _inputs(env)
    early = batch.calendar.sessions[0].close_at - timedelta(days=1)
    dual = _publish(env, _config(batch.instrument_id), at=early)
    momentum = _publish(env, _config(batch.instrument_id, algorithm="price-momentum"), at=early)
    insufficient = _publish(env, _config(batch.instrument_id, minimum_history=5000), at=early)
    selected, source = _source(env, batch, 30)
    formal_at = selected.cutoff + timedelta(seconds=2)
    late = selected.bars[-1].completed_at + timedelta(hours=7)
    dual_fact = _observe(env, dual["id"], now=formal_at)
    empty_fact = _observe(env, insufficient["id"], now=formal_at)
    momentum_fact = _observe(env, momentum["id"], now=late)
    assert dual_fact["kind"] == "formal" and dual_fact["status"] == "valid"
    assert momentum_fact["kind"] == "initialization" and momentum_fact["status"] == "valid"
    assert empty_fact["status"] == "insufficient"
    assert (
        empty_fact["direction"] is empty_fact["target_weight"] is empty_fact["cash_weight"] is None
    )
    assert empty_fact["metrics"] == []
    assert (
        dual_fact["source_observation_id"]
        == momentum_fact["source_observation_id"]
        == source.observation_id
    )

    with Session(env.engine) as session, session.begin(), historical_clock(late):
        changed = _config(batch.instrument_id, parameters={"fast_period": 3, "slow_period": 15})
        service.update_draft(
            session,
            dual["draft_id"],
            UpdateDraft(config=changed, expected_revision=1, idempotency_key=_key()),
        )
        service.validate_draft(
            session,
            dual["draft_id"],
            RevisionCommand(expected_revision=2, idempotency_key=_key()),
        )
        second = service.publish_draft(
            session,
            dual["draft_id"],
            RevisionCommand(expected_revision=2, idempotency_key=_key()),
        )
    assert second["version"] == 2 and second["config_hash"] != dual["config_hash"]
    _source(env, batch, 31, kind="backfill")
    _source(env, batch, 31, kind="revision")
    env.clock[0] = late + timedelta(seconds=1)
    with _client(env) as client:
        old = _summary(client, env, batch.instrument_id, dual["id"])
        another = _summary(client, env, batch.instrument_id, momentum["id"])
        null = _summary(client, env, batch.instrument_id, insufficient["id"])
        new = _summary(client, env, batch.instrument_id, second["id"])
        assert old["release"]["config"] == dual["config"]
        assert old["runtime"]["latest_observation"]["id"] == dual_fact["id"]
        assert another["runtime"]["latest_observation"]["id"] == momentum_fact["id"]
        assert another["runtime"]["latest_observation"]["kind"] == "initialization"
        assert {item["key"] for item in old["runtime"]["latest_observation"]["metrics"]} == {
            "fast_ma",
            "slow_ma",
        }
        assert {item["unit"] for item in another["runtime"]["latest_observation"]["metrics"]} == {
            "ratio"
        }
        assert null["runtime"]["latest_observation"]["direction"] is None
        assert new["runtime"]["latest_observation"] is None
        empty_history = _get(
            client,
            env.engine,
            PATH + "/" + second["id"] + "/observations",
            _query(batch.instrument_id),
        )
        assert empty_history["total_count"] == 0 and empty_history["items"] == []
        assert empty_history["next_cursor"] is None
        assert old["runtime"]["worker_status"] == "unknown"
        assert old["runtime"]["instance"]["actual_state"] != "running"

        with Session(env.engine) as session, session.begin():
            instrument = session.get(Instrument, batch.instrument_id)
            instrument.capabilities = {"research": {"status": "disabled"}}
        quote_only = _summary(client, env, batch.instrument_id, dual["id"])
        assert quote_only["instrument_research_enabled"] is False
        assert quote_only["runtime"]["instance"]["reason_code"] == "RESEARCH_DISABLED"
        assert quote_only["runtime"]["latest_observation"]["id"] == dual_fact["id"]
        env.clock[0] = dual_fact["valid_until"] + timedelta(seconds=1)
        expired = _summary(client, env, batch.instrument_id, dual["id"])
        assert expired["runtime"]["latest_observation"]["id"] == dual_fact["id"]
        assert datetime.fromisoformat(expired["as_of"]) >= dual_fact["valid_until"]


@_safe_pg()
def test_complete_release_and_observation_pages_freeze_members_and_recheck_archive(selected_env):
    env = selected_env
    batch = _inputs(env)
    early = batch.calendar.sessions[0].close_at - timedelta(days=1)
    releases = [
        _publish(env, _config(batch.instrument_id, algorithm="price-momentum"), at=early)
        for _ in range(23)
    ]
    chosen = releases[0]
    facts = []
    for count in range(20, 43):
        selected, _ = _source(env, batch, count)
        facts.append(_observe(env, chosen["id"], now=selected.cutoff + timedelta(seconds=2)))
    assert len(facts) == 23 and facts[0]["status"] == "insufficient"
    assert all(row["status"] == "valid" for row in facts[1:])
    env.clock[0] = facts[-1]["recorded_at"] + timedelta(seconds=1)
    base_query = _query(batch.instrument_id)
    history_path = PATH + "/" + chosen["id"] + "/observations"
    with _client(env) as client:
        first = _get(client, env.engine, PATH, base_query)
        assert first["total_count"] == 23 and len(first["items"]) == 20
        assert all(set(item) == CHOICE_KEYS for item in first["items"])
        second = _get(
            client,
            env.engine,
            PATH,
            {**base_query, "context": first["context"], "cursor": first["next_cursor"]},
        )
        assert second["context"] == first["context"] and second["as_of"] == first["as_of"]
        assert second["total_count"] == 23 and second["next_cursor"] is None
        ordered = first["items"] + second["items"]
        assert {item["release_id"] for item in ordered} == {item["id"] for item in releases}
        assert [(item["published_at"], item["release_id"]) for item in ordered] == sorted(
            ((item["published_at"], item["release_id"]) for item in ordered), reverse=True
        )
        initial = _get(client, env.engine, history_path, base_query)
        assert initial["total_count"] == 23 and len(initial["items"]) == 20
        next_query = {
            **base_query,
            "context": initial["context"],
            "cursor": initial["next_cursor"],
        }
        tail = _get(client, env.engine, history_path, next_query)
        assert tail["total_count"] == 23 and tail["next_cursor"] is None
        assert tail["context"] == initial["context"] and tail["as_of"] == initial["as_of"]
        assert [item["id"] for item in initial["items"] + tail["items"]] == [
            row["id"] for row in reversed(facts)
        ]
        _get(
            client,
            env.engine,
            PATH + "/" + releases[1]["id"] + "/observations",
            {**base_query, "context": initial["context"]},
            status=422,
            code="INVALID_MARKET_STRATEGY_CONTEXT",
        )
        _get(
            client,
            env.engine,
            history_path,
            {**base_query, "context": first["context"]},
            status=422,
            code="INVALID_MARKET_STRATEGY_CONTEXT",
        )

        selected, _ = _source(env, batch, 43)
        newest = _observe(env, chosen["id"], now=selected.cutoff + timedelta(seconds=2))
        env.clock[0] = newest["recorded_at"] + timedelta(seconds=1)
        assert _get(client, env.engine, history_path, next_query) == tail
        refreshed = _get(client, env.engine, history_path, base_query)
        assert refreshed["total_count"] == 24 and refreshed["items"][0]["id"] == newest["id"]

        with Session(env.engine) as session, session.begin(), historical_clock(env.clock[0]):
            service.change_visibility(
                session,
                chosen["id"],
                VisibilityCommand(expected_revision=1, archived=True, idempotency_key=_key()),
            )
        _get(
            client,
            env.engine,
            PATH,
            {**base_query, "context": first["context"], "cursor": first["next_cursor"]},
            status=409,
            code="MARKET_STRATEGY_CONTEXT_CHANGED",
        )
        for path in (PATH + "/" + chosen["id"], history_path):
            _get(
                client,
                env.engine,
                path,
                base_query,
                status=403,
                code="STRATEGY_RELEASE_ARCHIVED",
            )
        archived = _summary(client, env, batch.instrument_id, chosen["id"], include_archived="true")
        assert archived["release"]["archived"] is True
        archived_history = _get(
            client,
            env.engine,
            history_path,
            {**base_query, "include_archived": "true"},
        )
        assert archived_history["total_count"] == 24
        assert archived_history["items"][0]["id"] == newest["id"]
        included = _get(client, env.engine, PATH, {**base_query, "include_archived": "true"})
        assert included["total_count"] == 23


@_safe_pg()
def test_late_committed_other_draft_invalidates_directory_and_contexts_do_not_cross_db(
    selected_env,
):
    env = selected_env
    batch = _inputs(env)
    early = batch.calendar.sessions[0].close_at - timedelta(days=1)
    release = _publish(env, _config(batch.instrument_id), at=early)
    env.clock[0] = early + timedelta(hours=2)
    query = _query(batch.instrument_id)
    with _client(env) as client:
        # Different draft locks permit this real publication to remain
        # uncommitted while a read-only directory takes its own snapshot.
        with Session(env.engine) as pending, pending.begin():
            later = _publish(env, _config(batch.instrument_id), at=early, session=pending)
            initial = _get(client, env.engine, PATH, query)
            assert initial["total_count"] == 1
            assert initial["items"][0]["release_id"] == release["id"]
        _get(
            client,
            env.engine,
            PATH,
            {**query, "context": initial["context"]},
            status=409,
            code="MARKET_STRATEGY_CONTEXT_CHANGED",
        )
        current = _get(client, env.engine, PATH, query)
        assert {row["release_id"] for row in current["items"]} == {release["id"], later["id"]}
        for path in (
            PATH,
            PATH + "/" + release["id"],
            PATH + "/" + release["id"] + "/observations",
        ):
            _get(
                client,
                env.engine,
                path,
                {**query, "scope": "real"},
                status=403,
                code="STRATEGY_SCOPE_MISMATCH",
            )
            _get(
                client,
                env.engine,
                path,
                {**query, "unknown": PRIVATE},
                status=422,
                code="INVALID_MARKET_STRATEGY_QUERY",
            )
        _get(
            client,
            env.engine,
            PATH,
            [("instrument_id", batch.instrument_id), ("scope", "fixture"), ("scope", "real")],
            status=422,
            code="INVALID_MARKET_STRATEGY_QUERY",
        )
        _get(
            client,
            env.engine,
            PATH + "/" + str(uuid4()),
            query,
            status=404,
            code="STRATEGY_RELEASE_NOT_FOUND",
        )
        _get(
            client,
            env.engine,
            PATH + "/" + release["id"],
            _query(env.other_instrument),
            status=409,
            code="STRATEGY_RELEASE_IDENTITY_MISMATCH",
        )
        _get(
            client,
            env.engine,
            PATH,
            _query("XSHG:510300"),
            status=403,
            code="FIXTURE_TEST_INSTRUMENT_REQUIRED",
        )
        _get(
            client,
            env.engine,
            PATH,
            {**query, "limit": 21},
            status=422,
            code="INVALID_MARKET_STRATEGY_QUERY",
        )

    # A second newly owned DB, not a source/retained DB. The same TEST catalog
    # identity is legitimate, but a context from the first physical DB is not.
    with isolated_process_database(_admin_settings()) as lease:
        other = create_database_engine(lease.settings)
        try:
            with Session(env.engine) as source:
                original = source.get(Instrument, batch.instrument_id)
                values = {
                    column.name: getattr(original, column.name)
                    for column in Instrument.__table__.columns
                }
            with Session(other) as session, session.begin():
                session.add(Instrument(**values))
            with _client(env, engine=other) as client:
                _get(
                    client,
                    other,
                    PATH,
                    {**query, "context": current["context"]},
                    status=422,
                    code="INVALID_MARKET_STRATEGY_CONTEXT",
                )
        finally:
            other.dispose()


@_safe_pg()
def test_switching_market_strategy_gets_preserves_nonempty_fixed_report_and_financial_history(
    selected_env,
):
    env = selected_env
    # Only these finite scenario functions are reused; never seed/check_target,
    # retained manifests, baseline files, Worker, provider or listener entrypoints.
    chain.provider_free()
    data = chain.scenario(datetime.now(UTC), token=uuid4().hex.upper())
    with env.engine.begin() as connection:
        item = chain.prepare_history(connection, data)
    with env.engine.begin() as connection:
        chain.finish(connection, data, item)
    chain.provider_free()
    another = _publish(
        env,
        _config(item["instrument_id"]),
        at=datetime.now(UTC),
        running=False,
    )
    env.clock[0] = datetime.now(UTC)
    experiment_path = "/api/v1/market-experiments/" + item["strategy_account_id"]
    fixed_query = _query(
        item["instrument_id"],
        release_id=item["release_id"],
        report_id=item["current_report_id"],
    )
    before = fingerprint(env.engine)
    with _client(env) as client:
        fixed = _get(client, env.engine, experiment_path, fixed_query)
        assert fixed["report_selection"] == "fixed"
        assert fixed["report"]["report_id"] == item["current_report_id"]
        assert fixed["report"]["summary"]["point_count"] == 8
        assert fixed["account"]["account_id"] == item["strategy_account_id"]
        assert Decimal(fixed["report"]["summary"]["strategy"]["end_nav"]) == Decimal("1.0324")
        selected = _summary(client, env, item["instrument_id"], another["id"])
        original = _summary(client, env, item["instrument_id"], item["release_id"])
        assert selected["release"]["config"]["algorithm_id"] == "dual-ma"
        assert original["release"]["config"]["algorithm_id"] == "price-momentum"
        assert selected["runtime"]["latest_observation"] is None
        assert original["runtime"]["latest_observation"]["id"] == item["registered_observation_id"]
        after = _get(client, env.engine, experiment_path, fixed_query)
        assert after["report"] == fixed["report"] and after["account"] == fixed["account"]
        assert after["pair_id"] == fixed["pair_id"] == item["pair_id"]
        assert after["current_report_id"] == fixed["current_report_id"]
    assert fingerprint(env.engine) == before
    chain.provider_free()
