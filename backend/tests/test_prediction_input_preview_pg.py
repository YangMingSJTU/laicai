"""Owned current-schema HTTP checks; TEST facts, normal writers, no Worker.

Only the logical admin placeholder and a fresh ownership-marked database are
used. Reads run at system UTC; preparation clocks are explicitly synthetic.
"""

import json
import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
import pytest
from accept_account_matrix import fingerprint
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from prediction_preview_outcome_support import retained_preview_case
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_market_strategy_selection_pg import _config, _observe, _publish, _source
from test_snapshot_pipeline import make_batch

from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response
from laicai.platform.tasks import create_task_app
from laicai.research.pipeline import digest
from laicai.research.strategies import observation_views
from laicai.research.strategies import service as strategies
from laicai.research.strategies.models import StrategyInstance, StrategyRelease

FLAGS = ("LAICAI_PREDICTION_INPUT_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_VARIABLE = "LAICAI_PREDICTION_INPUT_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_prediction_input_admin"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit prediction-input acceptance and isolated TEST flags required",
    ),
]


def _admin_settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        pytest.fail("PREDICTION_INPUT_EXPLICIT_ISOLATION_REQUIRED", pytrace=False)
    try:
        value = make_url(os.environ.get(ADMIN_VARIABLE, ""))
        valid = (
            value.drivername == "postgresql+psycopg"
            and (value.host, value.port, value.username) == ("127.0.0.1", 15432, "laicai")
            and value.database == ADMIN_PLACEHOLDER
            and not value.query
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("PREDICTION_INPUT_ADMIN_TARGET_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_VARIABLE]))


@contextmanager
def _safe_database():
    try:
        yield
    except (DBAPIError, psycopg.Error):
        pytest.fail("PREDICTION_INPUT_DATABASE_OPERATION_FAILED", pytrace=False)


@pytest.fixture
def owned(request):
    with (
        _safe_database(),
        retained_preview_case(
            request,
            _admin_settings(),
            lease_factory=isolated_process_database,
            engine_factory=create_database_engine,
            task_factory=create_task_app,
        ) as value,
    ):
        yield value


def _current_batch(env, *, count=30):
    identity = candidate_instrument().model_copy(
        update={
            "id": "TEST:INPUT_" + uuid4().hex[:24],
            "venue": "TEST",
            "timezone": "UTC",
            "name": "封存输入核对（明确合成数据）",
            "verification_status": "fixture",
        }
    )
    identity = identity.model_copy(update={"symbol": identity.id.removeprefix("TEST:")})
    with Session(env.engine) as session, session.begin():
        session.add(Instrument(**identity.model_dump(mode="json")))
    original = make_batch(identity.id)
    now = datetime.now(UTC)
    close = now - timedelta(minutes=65)
    first = close - timedelta(days=count - 1)
    sessions = tuple(
        original.calendar.sessions[0].model_copy(
            update={
                "trading_date": (first + timedelta(days=index)).date(),
                "close_at": first + timedelta(days=index),
            }
        )
        for index in range(count + 2)
    )
    bars = tuple(
        original.bars[index].model_copy(
            update={
                "trading_date": item.trading_date,
                "completed_at": item.close_at,
                "received_at": item.close_at + timedelta(minutes=1),
                "raw_hash": digest(["TEST:prediction-input-preview", identity.id, index]),
            }
        )
        for index, item in enumerate(sessions[:count])
    )
    return original.model_copy(
        update={
            "bars": bars,
            "decision_date": bars[-1].trading_date,
            "cutoff": close + timedelta(hours=1),
            "calendar": original.calendar.model_copy(
                update={
                    "timezone": "UTC",
                    "sessions": sessions,
                    "covered_start": sessions[0].trading_date,
                    "covered_end": sessions[-1].trading_date,
                    "as_of": first - timedelta(days=1),
                }
            ),
            "source": original.source.model_copy(
                update={
                    "reviewed_at": first - timedelta(days=1),
                    "covered_start": sessions[0].trading_date,
                    "covered_end": sessions[-1].trading_date,
                }
            ),
        }
    )


def _seed(env, *, target=True, minimum_history=20):
    batch = _current_batch(env)
    config = _config(
        batch.instrument_id,
        minimum_history=minimum_history,
        prediction_target=(
            {"horizon_sessions": 1, "up_threshold": "0.01", "down_threshold": "-0.01"}
            if target
            else None
        ),
    )
    release = _publish(env, config, at=batch.calendar.sessions[0].close_at - timedelta(days=1))
    _source(env, batch, len(batch.bars))
    fact = _observe(env, release["id"], now=datetime.now(UTC))
    return release, fact, batch


@contextmanager
def _readonly(engine):
    statements = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(("SELECT ", "SHOW ")) or normalized in {
            "SET TRANSACTION READ ONLY",
            "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        }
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


@contextmanager
def _client(env):
    from laicai.research.predictions import input_preview_routes

    app = FastAPI()
    app.add_middleware(HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    app.state.engine, app.state.settings = env.engine, env.settings
    app.include_router(input_preview_routes.router, prefix="/api/v1")
    with TestClient(app) as client:
        yield client


def _get(env, client, release_id, observation_id, *, status=200):
    before = fingerprint(env.engine)
    with _readonly(env.engine) as statements:
        response = client.get(
            f"/api/v1/predictions/releases/{release_id}/input-preview",
            params={"strategy_observation_id": observation_id},
        )
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert fingerprint(env.engine) == before
    assert statements
    assert env.engine.url.database not in response.text
    assert "postgresql" not in response.text.lower()
    return response.json()


def test_exact_current_input_http_reads_full_seals_without_issuance_or_writes(
    owned, monkeypatch, record_testsuite_property
):
    from laicai.research.predictions import service

    release, fact, batch = _seed(owned)

    def unexpected(*_args, **_kwargs):
        pytest.fail("INPUT_PREVIEW_MUST_NOT_ISSUE_OR_EVALUATE", pytrace=False)

    monkeypatch.setattr(service, "issue_prediction", unexpected)
    monkeypatch.setattr(service, "evaluate_record", unexpected)
    with _client(owned) as client:
        body = _get(owned, client, release["id"], fact["id"])
    assert body["contract"] == "prediction-input-preview/v1"
    assert body["data_mode"] == "fixture" and body["status"] == "not_checked"
    assert body["reason_code"] == "ISSUANCE_TRANSACTION_NOT_RUN"
    assert body["market"]["record_status"] == "verified"
    assert body["market"]["sample_count"] == len(batch.bars)
    assert body["market"]["coverage_end"] == batch.decision_date.isoformat()
    assert body["target"]["status"] == "resolved"
    assert body["target"]["end_date"] == batch.calendar.sessions[-2].trading_date.isoformat()
    assert [item["category"] for item in body["checks"]] == [
        "target",
        "sealed_input",
        "registered_observation",
        "calendar_target",
        "formal_window",
        "prediction_use",
        "strategy_intent",
    ]
    assert [item["status"] for item in body["checks"]] == [
        "verified",
        "verified",
        "verified",
        "verified",
        "verified",
        "not_checked",
        "verified",
    ]
    checked, expires = map(datetime.fromisoformat, (body["checked_at"], body["expires_at"]))
    assert timedelta(0) < expires - checked <= timedelta(seconds=60)
    assert fact["recorded_at"] <= checked <= datetime.now(UTC)
    with Session(owned.engine, autoflush=False) as session, session.begin():
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        published = session.get(StrategyRelease, release["id"])
        captured = {
            "release": strategies.release_dict(session, published),
            "runtime": observation_views.runtime_for_release(session, published),
            "preview": body,
        }
    encoded = json.dumps(captured)
    assert owned.engine.url.database not in encoded
    assert not any(
        key in encoded.lower()
        for key in ('"password"', '"attempt_token"', '"queue_job_id"', "postgresql")
    )
    record_testsuite_property("prediction_input_public_dto", encoded)


@pytest.mark.parametrize("target,minimum_history", [(False, 20), (True, 5000)])
def test_known_missing_requirements_keep_available_input_facts(owned, target, minimum_history):
    release, fact, _ = _seed(owned, target=target, minimum_history=minimum_history)
    with _client(owned) as client:
        body = _get(owned, client, release["id"], fact["id"])
    assert body["status"] == "blocked"
    assert body["market"]["record_status"] == "verified"
    assert body["calendar"]["record_status"] == "verified"
    category = "target" if not target else "registered_observation"
    assert next(item for item in body["checks"] if item["category"] == category)["status"] == (
        "blocked"
    )
    if not target:
        assert body["target"]["horizon_sessions"] is None
        assert body["target"]["start_date"] is None


def test_wrong_release_missing_record_and_changed_instance_do_not_select_another_fact(owned):
    release, fact, _ = _seed(owned)
    other, other_fact, _ = _seed(owned)
    with _client(owned) as client:
        _get(owned, client, release["id"], other_fact["id"], status=404)
        _get(owned, client, other["id"], "e" * 64, status=404)
        with Session(owned.engine) as session, session.begin():
            instance = session.scalar(
                select(StrategyInstance).where(StrategyInstance.release_id == release["id"])
            )
            instance.revision += 1
        body = _get(owned, client, release["id"], fact["id"])
    checks = {item["category"]: item for item in body["checks"]}
    assert body["status"] == "blocked"
    assert checks["registered_observation"]["reason_code"] == "INSTANCE_REVISION_MISMATCH"


def test_future_new_head_cannot_be_hidden_by_old_successful_observation(owned):
    release, fact, batch = _seed(owned)
    next_session = batch.calendar.sessions[-2]
    next_bar = batch.bars[-1].model_copy(
        update={
            "trading_date": next_session.trading_date,
            "completed_at": next_session.close_at,
            "received_at": next_session.close_at + timedelta(minutes=1),
            "raw_hash": digest(["TEST:future-head", release["id"]]),
        }
    )
    future = batch.model_copy(update={"bars": (*batch.bars, next_bar)})
    # Normal writers prepare a deliberately future TEST publication. No Worker
    # or OS clock is changed; the HTTP below still uses actual system UTC.
    selected, _ = _source(owned, future, len(future.bars))
    future_fact = _observe(owned, release["id"], now=selected.cutoff + timedelta(seconds=2))
    assert future_fact["recorded_at"] > datetime.now(UTC)
    with _client(owned) as client:
        old = _get(owned, client, release["id"], fact["id"], status=409)
        assert old["detail"]["code"] == "INPUT_SELECTION_CHANGED"
        result = _get(owned, client, release["id"], future_fact["id"], status=503)
        assert result["detail"]["code"] == "INPUT_PREVIEW_STORAGE_INVALID"
