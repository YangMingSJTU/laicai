"""Real SQL views over genuinely executed TEST-only registered observations."""

import os
from datetime import timedelta
from functools import partial
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from test_prediction_postgres import publish_snapshot, service_fixture
from test_prediction_postgres import workspace as workspace

from laicai.platform.config import Settings
from laicai.platform.models import ResearchRun
from laicai.platform.tasks import create_task_app
from laicai.research import strategy_routes
from laicai.research.strategies import observation_contract, observation_views, service
from laicai.research.strategies import registered_observation_jobs as jobs
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import (
    CopyRelease,
    InstanceCommand,
    RevisionCommand,
    VisibilityCommand,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def reader_env(workspace, monkeypatch):
    release, batch, clock = service_fixture(workspace, monkeypatch)
    monkeypatch.setattr(observation_views, "utc_now", lambda: clock[0])
    factory = partial(Session, join_transaction_mode="create_savepoint")
    monkeypatch.setattr(jobs, "Session", factory)
    app = create_task_app(
        Settings(database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"])), synchronous=True
    )
    task = app.tasks["research.observe_registered"]
    return workspace, release, batch, clock, task


def execute_day(env, count=30):
    session, release_info, batch, clock, task = env
    snapshot = publish_snapshot(session, batch, count=count)
    clock[0] = snapshot.cutoff + timedelta(seconds=2)
    release = session.get(StrategyRelease, release_info["id"])
    instance = session.get(StrategyInstance, release.id)
    request, reason = jobs._request_for(
        session, release, instance, service.StrategyConfig.model_validate(release.config), clock[0]
    )
    assert request is not None and reason is None
    run = jobs.create_run(session, request, task, now=clock[0])
    ticket = jobs.claim(session.connection(), run.id, run.attempt, run.attempt_token, now=clock[0])
    assert ticket is not None
    snapshot, origin, calendar, bars = jobs._load_inputs(session, request)
    clock[0] += timedelta(seconds=1)
    prepared = observation_contract.prepare_observation(
        release, snapshot, origin, calendar, bars, kind=request.kind, generated_at=clock[0]
    )
    clock[0] += timedelta(seconds=1)
    assert jobs.publish(session.connection(), ticket, prepared, now=clock[0])
    session.expire_all()
    fact = session.scalar(select(StrategyObservation).where(StrategyObservation.run_id == run.id))
    assert fact is not None
    return fact


def counts(session):
    return (
        session.scalar(select(func.count()).select_from(StrategyObservation)),
        session.scalar(select(func.count()).select_from(ResearchRun)),
        session.scalar(text("SELECT count(*) FROM procrastinate_jobs")),
    )


def test_actual_runtime_reads_bound_calendar_helper_and_dedicated_scan_without_writes(reader_env):
    session, release, _, clock, task = reader_env
    fact = execute_day(reader_env)
    jobs.scan(session.connection(), task, mode="fixture", now=clock[0])
    session.expire_all()
    before = counts(session)
    runtime = observation_views.runtime(session, release["id"])
    assert runtime["worker_status"] == "online" and runtime["registered"]
    assert runtime["instance"]["actual_state"] == "running"
    assert runtime["last_run"]["status"] == "succeeded"
    assert runtime["latest_observation"]["id"] == fact.id
    inputs = runtime["latest_observation"]["inputs"]
    assert inputs["source_observation_id"] == fact.source_observation_id
    assert inputs["calendar_snapshot_id"] == fact.input_refs["calendar_snapshot_id"]
    assert inputs["calendar_evidence_hash"] == fact.input_refs["calendar_evidence_hash"]
    assert inputs["sources"] == fact.input_refs["sources"]
    assert "bar_ids" not in inputs
    # Do not stub the import or window helper: this executes the real frozen
    # calendar branch against SQL-loaded evidence for this TEST instrument.
    assert runtime["next_window"]["decision_date"] == fact.decision_date.isoformat()
    assert counts(session) == before


def test_sql_context_keeps_old_cohort_and_cursor_is_bound_to_release(reader_env):
    session, release, _, _, _ = reader_env
    first = execute_day(reader_env, count=29)
    old = observation_views.page(session, release["id"], limit=1)
    second = execute_day(reader_env, count=30)
    before = counts(session)
    pinned = observation_views.page(session, release["id"], context=old["context"], limit=1)
    assert pinned["as_of"] == old["as_of"] and [row["id"] for row in pinned["items"]] == [first.id]
    current = observation_views.page(session, release["id"], limit=1)
    assert [row["id"] for row in current["items"]] == [second.id]
    next_page = observation_views.page(
        session, release["id"], context=current["context"], cursor=current["next_cursor"], limit=1
    )
    assert [row["id"] for row in next_page["items"]] == [first.id]
    assert next_page["context"] == current["context"] and next_page["next_cursor"] is None
    assert counts(session) == before
    with pytest.raises(service.StrategyConflict, match="CURSOR_CONTEXT_MISMATCH"):
        observation_views.page(
            session, release["id"], context=old["context"], cursor=current["next_cursor"]
        )


def test_archive_changes_visibility_not_runtime_and_pause_preserves_observation(reader_env):
    session, release, _, clock, task = reader_env
    fact = execute_day(reader_env)
    jobs.scan(session.connection(), task, mode="fixture", now=clock[0])
    service.change_visibility(
        session,
        release["id"],
        VisibilityCommand(expected_revision=1, archived=True, idempotency_key=str(uuid4())),
    )
    assert (
        observation_views.runtime(session, release["id"])["instance"]["actual_state"] == "running"
    )
    service.change_instance(
        session,
        release["id"],
        InstanceCommand(expected_revision=2, desired_state="paused", idempotency_key=str(uuid4())),
    )
    runtime = observation_views.runtime(session, release["id"])
    assert runtime["instance"]["actual_state"] == "paused"
    assert runtime["latest_observation"]["id"] == fact.id
    assert observation_views.page(session, release["id"])["items"][0]["id"] == fact.id


def test_context_and_runtime_isolate_another_release_with_same_instrument(reader_env):
    session, release, _, _, _ = reader_env
    execute_day(reader_env)
    page = observation_views.page(session, release["id"])
    draft = service.copy_release(session, release["id"], CopyRelease(idempotency_key=str(uuid4())))
    command = RevisionCommand(expected_revision=1, idempotency_key=str(uuid4()))
    service.validate_draft(session, draft["id"], command)
    other = service.publish_draft(
        session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=str(uuid4()))
    )
    assert observation_views.page(session, other["id"])["items"] == []
    assert observation_views.runtime(session, other["id"])["latest_observation"] is None
    with pytest.raises(service.StrategyConflict, match="OBSERVATION_CONTEXT_MISMATCH"):
        observation_views.page(session, other["id"], context=page["context"])


def test_http_actual_sql_reads_do_not_create_queue_or_observation_work(reader_env, monkeypatch):
    session, release, _, _, _ = reader_env
    execute_day(reader_env)
    app = FastAPI()
    app.state.engine = session.get_bind().engine
    app.include_router(strategy_routes.router, prefix="/api/v1")
    connection = session.connection()
    monkeypatch.setattr(
        strategy_routes,
        "Session",
        lambda _: Session(connection, join_transaction_mode="create_savepoint"),
    )
    before = counts(session)
    with TestClient(app) as api:
        path = f"/api/v1/strategies/releases/{release['id']}"
        runtime = api.get(path + "/runtime")
        page = api.get(path + "/observations")
        assert runtime.status_code == page.status_code == 200
        assert runtime.headers["cache-control"] == page.headers["cache-control"] == "no-store"
        assert page.json()["items"][0]["data_mode"] == "fixture"
    assert counts(session) == before
