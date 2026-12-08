"""Registered delivery/storage tests on an explicitly isolated PostgreSQL database."""

import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import Decimal
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import delete, func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_registered_observation_contract import sealed_values
from test_registered_observation_jobs import request_for
from test_snapshot_pipeline import make_batch

from laicai.market.models import (
    CalendarSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.models import PlatformMetadata, ResearchRun
from laicai.platform.tasks import create_task_app
from laicai.research.pipeline import STRATEGY_CODE_HASH, STRATEGY_ID, STRATEGY_PARAMETERS, digest
from laicai.research.strategies import registered_observation_jobs as jobs
from laicai.research.strategies.models import (
    StrategyDraft,
    StrategyInstance,
    StrategyRelease,
    StrategyReleaseVisibility,
)
from laicai.research.strategies.observation_contract import prepare_observation
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

pytestmark = pytest.mark.integration


@pytest.fixture
def env():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("A migrated dedicated PostgreSQL test database is required")
    settings = Settings(database_url=SecretStr(url))
    engine = create_database_engine(settings)
    with engine.connect() as connection:
        database = connection.scalar(text("SELECT current_database()"))
        assert database == engine.url.database and "test" in database.lower().split("_")
    assert database_health(engine).status == "ready"
    shared_keys = ("registered_observation_scan.fixture", "registered_observation_cursor.fixture")
    with Session(engine) as session:
        original_shared = dict(
            session.execute(
                select(PlatformMetadata.key, PlatformMetadata.value).where(
                    PlatformMetadata.key.in_(shared_keys)
                )
            ).all()
        )
    identity = "TEST:job-" + uuid4().hex[:24]
    with patch(
        "test_registered_observation_contract.make_batch", return_value=make_batch(identity)
    ):
        values = sealed_values()
    release, snapshot, origin, calendar, bars = values
    with Session(engine, expire_on_commit=False) as session, session.begin():
        session.add(
            Instrument(
                id=identity,
                symbol=identity[5:],
                venue="TEST",
                name="Registered job fixture",
                asset_type="etf",
                currency="CNY",
                timezone=calendar.timezone,
                verification_status="fixture",
                capabilities={},
            )
        )
        session.execute(
            insert(CalendarSnapshot)
            .values(
                **{
                    column.name: getattr(calendar, column.name)
                    for column in CalendarSnapshot.__table__.columns
                }
            )
            .on_conflict_do_nothing()
        )
        session.execute(
            insert(StrategyVersion)
            .values(
                id=STRATEGY_ID,
                code_hash=STRATEGY_CODE_HASH,
                parameters=STRATEGY_PARAMETERS,
                output_type="trend_observation",
            )
            .on_conflict_do_nothing()
        )
        session.flush()
        session.add_all(bars)
        session.add(
            StrategyDraft(
                id=release.draft_id,
                revision=1,
                status="validated",
                config=release.config,
                validation=None,
                created_at=release.published_at,
                updated_at=release.published_at,
            )
        )
        session.add(
            StrategyVersion(
                id=release.strategy_version_id,
                code_hash=release.code_hash,
                parameters=release.config["parameters"],
                output_type="direction_and_target_weight",
            )
        )
        session.flush()
        session.add(snapshot)
        session.add(release)
        session.flush()
        session.add_all(
            SnapshotBar(snapshot_id=snapshot.id, position=index, bar_id=bar.id)
            for index, bar in enumerate(bars)
        )
        session.flush()
        session.add(origin)
        session.add(
            StrategyInstance(
                release_id=release.id,
                revision=1,
                desired_state="running",
                updated_at=release.published_at,
            )
        )
        session.add(
            StrategyReleaseVisibility(
                release_id=release.id,
                revision=1,
                archived=False,
                updated_at=release.published_at,
            )
        )
    # Committed ORM objects are expired: reload the exact immutable inputs for pure preparation.
    with Session(engine) as session:
        from laicai.market.models import BarRevision, DataSnapshot, Observation
        from laicai.research.strategies.models import StrategyRelease

        release = session.get(StrategyRelease, release.id)
        snapshot = session.get(DataSnapshot, snapshot.id)
        origin = session.get(Observation, origin.id)
        calendar = session.get(CalendarSnapshot, calendar.id)
        bars = list(
            session.scalars(
                select(BarRevision)
                .join(SnapshotBar)
                .where(SnapshotBar.snapshot_id == snapshot.id)
                .order_by(SnapshotBar.position)
            )
        )
    values = (release, snapshot, origin, calendar, bars)
    now = snapshot.cutoff + timedelta(seconds=2)
    app = create_task_app(settings, synchronous=True)
    result = SimpleNamespace(
        engine=engine,
        values=values,
        now=now,
        request=request_for(values),
        task=app.tasks["research.observe_registered"],
        release_id=release.id,
        owned_releases=[release.id],
    )
    try:
        yield result
    finally:
        # Only this test-owned mutable intent is cleaned up; immutable history stays intact.
        with Session(engine) as session, session.begin():
            for owned_id in result.owned_releases:
                instance = session.get(StrategyInstance, owned_id)
                instance.desired_state = "paused"
                instance.revision += 1
            for run in session.scalars(
                select(ResearchRun).where(
                    ResearchRun.request["job_type"].astext == jobs.JOB_TYPE,
                    ResearchRun.request["release_id"].astext.in_(result.owned_releases),
                    ResearchRun.status.in_(jobs.ACTIVE),
                )
            ):
                jobs.end_attempt(session, run, now, "blocked", "TEST_COMPLETE")
            # A TEST scan must not leave a shared-mode heartbeat/cursor for later tests.
            for shared_key in shared_keys:
                if shared_key in original_shared:
                    statement = insert(PlatformMetadata).values(
                        key=shared_key, value=original_shared[shared_key]
                    )
                    session.execute(
                        statement.on_conflict_do_update(
                            index_elements=[PlatformMetadata.key],
                            set_={"value": original_shared[shared_key]},
                        )
                    )
                else:
                    session.execute(
                        delete(PlatformMetadata).where(PlatformMetadata.key == shared_key)
                    )
        engine.dispose()


def enqueue(env, request=None, *, now=None):
    with Session(env.engine) as session, session.begin():
        run = jobs.create_run(session, request or env.request, env.task, now=now or env.now)
        return run.id, run.attempt, run.attempt_token


def add_peer_release(env):
    base = env.values[0]
    release = StrategyRelease(
        **{
            column.name: getattr(base, column.name)
            for column in StrategyRelease.__table__.columns
            if column.name not in ("id", "draft_id", "strategy_version_id")
        },
        id=str(uuid4()),
        draft_id=str(uuid4()),
        strategy_version_id="strategy:" + str(uuid4()) + ":v1",
    )
    with Session(env.engine) as session, session.begin():
        session.add(
            StrategyDraft(
                id=release.draft_id,
                revision=1,
                status="validated",
                config=release.config,
                created_at=release.published_at,
                updated_at=release.published_at,
            )
        )
        session.add(
            StrategyVersion(
                id=release.strategy_version_id,
                code_hash=release.code_hash,
                parameters=release.config["parameters"],
                output_type="direction_and_target_weight",
            )
        )
        session.flush()
        session.add(release)
        session.flush()
        session.add(
            StrategyInstance(
                release_id=release.id,
                revision=1,
                desired_state="running",
                updated_at=release.published_at,
            )
        )
        session.add(
            StrategyReleaseVisibility(
                release_id=release.id,
                revision=1,
                archived=False,
                updated_at=release.published_at,
            )
        )
        identity, version_id = release.id, release.strategy_version_id
    env.owned_releases.append(identity)
    return env.request.model_copy(
        update={"release_id": identity, "strategy_version_id": version_id}
    )


def fact_count(env):
    with Session(env.engine) as session:
        return session.scalar(
            select(func.count())
            .select_from(StrategyObservation)
            .where(StrategyObservation.release_id == env.release_id)
        )


def run_state(env, run_id):
    with Session(env.engine) as session:
        run = session.get(ResearchRun, run_id)
        return SimpleNamespace(
            **{
                name: getattr(run, name)
                for name in (
                    "status",
                    "attempt",
                    "attempt_token",
                    "reason_code",
                    "snapshot_id",
                    "observation_id",
                )
            }
        )


def prepared(env, *, kind="formal", now=None):
    return prepare_observation(*env.values, kind=kind, generated_at=now or env.now)


def claimed(env):
    args = enqueue(env)
    return args, jobs.claim(env.engine, *args, now=env.now)


def test_run_and_real_queue_delivery_rollback_together(env):
    with Session(env.engine) as session:
        run = jobs.create_run(session, env.request, env.task, now=env.now)
        identity = run.id
        assert (
            session.scalar(
                text("SELECT count(*) FROM procrastinate_jobs WHERE args->>'run_id'=:id"),
                {"id": identity},
            )
            == 1
        )
        session.rollback()
    with Session(env.engine) as session:
        assert session.get(ResearchRun, identity) is None
        assert (
            session.scalar(
                text("SELECT count(*) FROM procrastinate_jobs WHERE args->>'run_id'=:id"),
                {"id": identity},
            )
            == 0
        )


def test_concurrent_enqueue_and_duplicate_delivery_produce_one_observation(env):
    with ThreadPoolExecutor(max_workers=2) as pool:
        deliveries = list(pool.map(lambda _: enqueue(env), range(2)))
    assert deliveries[0] == deliveries[1]
    jobs.execute_run(env.engine, *deliveries[0], clock=lambda: env.now)
    jobs.execute_run(env.engine, *deliveries[0], clock=lambda: env.now)
    assert fact_count(env) == 1
    state = run_state(env, deliveries[0][0])
    assert state.status == "succeeded" and state.snapshot_id == env.request.snapshot_id
    assert state.observation_id is None


def test_discovery_ignores_newer_other_strategy_source_observation(env):
    origin = env.values[2]
    other_version = "TEST:source-" + uuid4().hex
    with Session(env.engine) as session, session.begin():
        session.add(
            StrategyVersion(
                id=other_version,
                code_hash="e" * 64,
                parameters={},
                output_type="trend_observation",
            )
        )
        session.flush()
        session.add(
            Observation(
                **{
                    column.name: getattr(origin, column.name)
                    for column in Observation.__table__.columns
                    if column.name not in ("id", "sequence", "strategy_version_id")
                },
                id=digest({"other": uuid4().hex}),
                strategy_version_id=other_version,
            )
        )
    with Session(env.engine) as session:
        instance = session.get(StrategyInstance, env.release_id)
        request, reason = jobs._request_for(
            session,
            env.values[0],
            instance,
            StrategyConfig.model_validate(env.values[0].config),
            env.now,
        )
    assert reason is None and request.source_observation_id == origin.id


def test_scanner_reenable_same_day_has_current_epoch_proof_without_duplicate_fact(env):
    def scan_run():
        with Session(env.engine) as session:
            count = session.scalar(
                select(func.count()).select_from(fixture_candidates().subquery())
            )
            revision = session.get(StrategyInstance, env.release_id).revision
        # A bounded scan is a page, not a promise to visit this randomly located UUID.
        # At most ceil(candidate_count / page_size) + 1 sweeps cover a complete rotation.
        limit = 2
        for _ in range((count + limit - 1) // limit + 1):
            with Session(env.engine) as session:
                cursor = session.get(PlatformMetadata, "registered_observation_cursor.fixture")
                after = cursor.value if cursor is not None else ""
                candidates = list(session.scalars(fixture_candidates()))
                page = [identity for identity in candidates if identity > after]
                page.extend(identity for identity in candidates if identity <= after)
                visited = env.release_id in page[:limit]
            jobs.scan(env.engine, env.task, mode="fixture", now=env.now, limit=limit)
            if visited:
                with Session(env.engine) as session:
                    keys = jobs.metadata_keys(env.release_id)
                    scanned_revision = session.get(PlatformMetadata, keys["revision"])
                    metadata = session.get(PlatformMetadata, keys["run"])
                    assert scanned_revision is not None and scanned_revision.value == str(revision)
                    assert metadata is not None and metadata.value
                    run = session.get(ResearchRun, metadata.value)
                    assert run is not None and run.request["instance_revision"] == revision
                    return run.id, run.attempt, run.attempt_token
        raise AssertionError("The bounded complete rotation never visited this running release")

    first = scan_run()
    jobs.execute_run(env.engine, *first, clock=lambda: env.now)
    with Session(env.engine) as session, session.begin():
        instance = session.get(StrategyInstance, env.release_id)
        instance.desired_state, instance.revision = "paused", 2
    with Session(env.engine) as session, session.begin():
        instance = session.get(StrategyInstance, env.release_id)
        instance.desired_state, instance.revision = "running", 3
    second = scan_run()
    assert second[0] != first[0] and second[2] != first[2]
    jobs.execute_run(env.engine, *second, clock=lambda: env.now)
    jobs.execute_run(env.engine, *second, clock=lambda: env.now)
    assert scan_run() == second
    assert fact_count(env) == 1
    assert run_state(env, second[0]).status == "succeeded"
    assert run_state(env, second[0]).reason_code == "OBSERVATION_ALREADY_EFFECTIVE"
    with Session(env.engine) as session:
        keys = jobs.metadata_keys(env.release_id)
        assert session.get(PlatformMetadata, keys["revision"]).value == "3"
        assert (
            session.get(PlatformMetadata, keys["reason"]).value == "OBSERVATION_ALREADY_EFFECTIVE"
        )


def fixture_candidates():
    return (
        select(StrategyRelease.id)
        .join(StrategyInstance)
        .where(
            StrategyInstance.desired_state == "running",
            StrategyRelease.config["instrument_ids"][0].astext.startswith("TEST:"),
        )
        .order_by(StrategyRelease.id)
    )


def set_fixture_cursor(env, value):
    with Session(env.engine) as session, session.begin():
        statement = insert(PlatformMetadata).values(
            key="registered_observation_cursor.fixture", value=value
        )
        session.execute(
            statement.on_conflict_do_update(
                index_elements=[PlatformMetadata.key], set_={"value": value}
            )
        )


def test_scanner_fills_tail_page_by_wrapping_without_duplicate_visits(env):
    add_peer_release(env)
    add_peer_release(env)
    with Session(env.engine) as session:
        candidates = list(session.scalars(fixture_candidates()))
    set_fixture_cursor(env, candidates[-2])
    counts = jobs.scan(env.engine, env.task, mode="fixture", now=env.now, limit=3)
    assert counts["visited"] == 3
    with Session(env.engine) as session:
        cursor = session.get(PlatformMetadata, "registered_observation_cursor.fixture")
        assert cursor.value == candidates[1]
        for identity in (candidates[-1], candidates[0], candidates[1]):
            assert session.get(PlatformMetadata, jobs.metadata_keys(identity)["scan"]) is not None


def test_scanner_limit_one_visits_every_candidate_within_one_complete_rotation(env):
    add_peer_release(env)
    with Session(env.engine) as session:
        candidates = list(session.scalars(fixture_candidates()))
    set_fixture_cursor(env, candidates[-1])
    visited = []
    for _ in candidates:
        counts = jobs.scan(env.engine, env.task, mode="fixture", now=env.now, limit=1)
        assert counts["visited"] == 1
        with Session(env.engine) as session:
            visited.append(
                session.get(PlatformMetadata, "registered_observation_cursor.fixture").value
            )
    assert visited == candidates
    with Session(env.engine) as session:
        for identity in env.owned_releases:
            run_metadata = session.get(PlatformMetadata, jobs.metadata_keys(identity)["run"])
            assert run_metadata is not None and run_metadata.value


def test_recovery_due_delivery_is_not_starved_by_older_unexpired_active_run(env):
    healthy = enqueue(env, now=env.now - timedelta(seconds=1))
    overdue = enqueue(env, add_peer_release(env))
    with Session(env.engine) as session, session.begin():
        session.get(ResearchRun, overdue[0]).lease_until = env.now - timedelta(seconds=1)
        bound = session.scalar(
            select(func.count())
            .select_from(ResearchRun)
            .where(
                ResearchRun.status.in_(jobs.ACTIVE),
                ResearchRun.data_mode == "fixture",
                ResearchRun.request["job_type"].astext == jobs.JOB_TYPE,
            )
        )
    for _ in range(bound):
        jobs._recover(env.engine, env.task, mode="fixture", now=env.now, limit=1)
        if run_state(env, overdue[0]).status != "queued":
            break
    assert run_state(env, healthy[0]).status == "queued"
    assert run_state(env, healthy[0]).attempt == 1
    assert run_state(env, overdue[0]).status == "retry_wait"
    assert run_state(env, overdue[0]).reason_code == "WORKER_LEASE_EXPIRED"


def test_frozen_request_conflict_never_rewrites_existing_run(env):
    first = enqueue(env)
    changed = env.request.model_copy(update={"source_evidence_hash": "c" * 64})
    with (
        pytest.raises(jobs.RegisteredObservationRejected),
        Session(env.engine) as session,
        session.begin(),
    ):
        jobs.create_run(session, changed, env.task, now=env.now)
    assert run_state(env, first[0]).attempt_token == first[2]


def test_final_publication_failure_rolls_back_fact_and_success_together(env, monkeypatch):
    args, ticket = claimed(env)
    actual = jobs.end_attempt

    def broken(session, run, now, status, reason):
        actual(session, run, now, status, reason)
        raise RuntimeError("injected transaction interruption")

    with monkeypatch.context() as scoped:
        scoped.setattr(jobs, "end_attempt", broken)
        with pytest.raises(RuntimeError, match="injected transaction interruption"):
            jobs.publish(env.engine, ticket, prepared(env), now=env.now)
    assert fact_count(env) == 0 and run_state(env, args[0]).status == "running"
    assert jobs.publish(env.engine, ticket, prepared(env), now=env.now)
    assert fact_count(env) == 1


@pytest.mark.parametrize("state", ["paused", "stopped"])
def test_state_change_after_claim_fences_old_publication(env, state):
    args, ticket = claimed(env)
    with Session(env.engine) as session, session.begin():
        session.execute(
            update(StrategyInstance)
            .where(StrategyInstance.release_id == env.release_id)
            .values(desired_state=state, revision=2, updated_at=env.now)
        )
    assert not jobs.publish(env.engine, ticket, prepared(env), now=env.now)
    assert fact_count(env) == 0 and run_state(env, args[0]).reason_code == "STRATEGY_NOT_RUNNING"


def test_pause_and_reenable_requires_new_epoch_and_never_reuses_old_token(env):
    old, ticket = claimed(env)
    with Session(env.engine) as session, session.begin():
        instance = session.get(StrategyInstance, env.release_id)
        instance.desired_state, instance.revision = "paused", 2
    with Session(env.engine) as session, session.begin():
        instance = session.get(StrategyInstance, env.release_id)
        instance.desired_state, instance.revision = "running", 3
    assert not jobs.publish(env.engine, ticket, prepared(env), now=env.now)
    assert run_state(env, old[0]).reason_code == "INSTANCE_REVISION_CHANGED"
    current = enqueue(env, env.request.model_copy(update={"instance_revision": 3}))
    assert current[0] != old[0] and current[2] != old[2]
    jobs.execute_run(env.engine, *old, clock=lambda: env.now)
    jobs.execute_run(env.engine, *current, clock=lambda: env.now)
    assert fact_count(env) == 1 and run_state(env, current[0]).status == "succeeded"


@pytest.mark.parametrize("operation", ["update", "delete"])
def test_registered_observation_history_cannot_be_rewritten(env, operation):
    args = enqueue(env)
    jobs.execute_run(env.engine, *args, clock=lambda: env.now)
    with Session(env.engine) as session, session.begin():
        statement = (
            "UPDATE strategy_observations SET explanation='rewritten' WHERE release_id=:id"
            if operation == "update"
            else "DELETE FROM strategy_observations WHERE release_id=:id"
        )
        with pytest.raises(DBAPIError, match="immutable research history"), session.begin_nested():
            session.execute(text(statement), {"id": env.release_id})
    assert fact_count(env) == 1


@pytest.mark.parametrize("fault", ["release", "snapshot", "epoch", "members", "cutoff", "risk"])
def test_database_rejects_wrong_frozen_bindings_and_input_references(env, fault):
    _, ticket = claimed(env)
    result = prepared(env).values()
    if fault == "release":
        result["release_id"] = str(uuid4())
    elif fault == "snapshot":
        result["snapshot_id"] = "0" * 64
    elif fault == "members":
        result["input_refs"] = result["input_refs"] | {"bar_ids": []}
    elif fault == "cutoff":
        result["input_refs"] = result["input_refs"] | {"cutoff": env.now.isoformat()}
    elif fault == "risk":
        result["target_weight"], result["cash_weight"] = Decimal("0.95"), Decimal("0.05")
    revision = 2 if fault == "epoch" else 1
    with Session(env.engine) as session, session.begin():
        with pytest.raises(DBAPIError), session.begin_nested():
            session.add(
                StrategyObservation(
                    id=digest({"test": uuid4().hex}),
                    run_id=ticket.run_id,
                    attempt=ticket.attempt,
                    instance_revision=revision,
                    recorded_at=env.now,
                    **result,
                )
            )
            session.flush()
    assert fact_count(env) == 0


def test_valid_effective_slot_is_shared_across_formal_and_initialization(env):
    first = enqueue(env)
    jobs.execute_run(env.engine, *first, clock=lambda: env.now)
    late = env.request.window_end + timedelta(seconds=1)
    request = request_for(env.values, now=late, revision=2)
    with Session(env.engine) as session, session.begin():
        instance = session.get(StrategyInstance, env.release_id)
        instance.revision, instance.updated_at = 2, late
    second = enqueue(env, request, now=late)
    ticket = jobs.claim(env.engine, *second, now=late)
    result = prepared(env, kind="initialization", now=late)
    with Session(env.engine) as session, session.begin():
        with (
            pytest.raises(DBAPIError, match="uq_strategy_observations_effective_day"),
            session.begin_nested(),
        ):
            session.add(
                StrategyObservation(
                    id=digest({"test": uuid4().hex}),
                    run_id=ticket.run_id,
                    attempt=1,
                    instance_revision=2,
                    recorded_at=late,
                    **result.values(),
                )
            )
            session.flush()
    assert jobs.publish(env.engine, ticket, result, now=late)
    assert fact_count(env) == 1
    assert run_state(env, second[0]).reason_code == "OBSERVATION_ALREADY_EFFECTIVE"


def test_insufficient_row_does_not_reserve_effective_slot(env):
    # This verifies only the storage predicate, not an algorithm claiming sufficient samples.
    _, ticket = claimed(env)
    values = prepared(env).values()
    insufficient = values | {
        "status": "insufficient",
        "direction": None,
        "target_weight": None,
        "cash_weight": None,
        "reason_code": "INSUFFICIENT_SAMPLES",
        "metrics": [],
    }
    with Session(env.engine) as session, session.begin():
        session.add(
            StrategyObservation(
                id=digest({"test": uuid4().hex}),
                run_id=ticket.run_id,
                attempt=1,
                instance_revision=1,
                recorded_at=env.now,
                **insufficient,
            )
        )
    with Session(env.engine) as session, session.begin():
        instance = session.get(StrategyInstance, env.release_id)
        instance.revision = 2
    args = enqueue(env, env.request.model_copy(update={"instance_revision": 2}))
    jobs.execute_run(env.engine, *args, clock=lambda: env.now)
    assert fact_count(env) == 2
    with Session(env.engine) as session:
        assert sorted(
            session.scalars(
                select(StrategyObservation.status).where(
                    StrategyObservation.release_id == env.release_id
                )
            )
        ) == ["insufficient", "valid"]


def wait_for_database_lock(engine):
    probe = Event()
    for _ in range(200):
        with engine.connect() as connection:
            waiting = connection.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_stat_activity "
                    "WHERE datname=current_database() "
                    "AND pid<>pg_backend_pid() AND wait_event_type='Lock')"
                )
            )
        if waiting:
            return
        probe.wait(0.01)
    raise AssertionError("The independent connection never reached the database row lock")


def test_publish_rechecks_real_clock_after_waiting_for_run_lock(env):
    args, ticket = claimed(env)
    clock_called = Event()

    def after_deadline():
        clock_called.set()
        return env.request.window_end + timedelta(seconds=1)

    with env.engine.connect() as blocker, ThreadPoolExecutor(max_workers=1) as pool:
        transaction = blocker.begin()
        blocker.execute(select(ResearchRun).where(ResearchRun.id == args[0]).with_for_update())
        future = pool.submit(
            jobs.publish, env.engine, ticket, prepared(env), now=env.now, clock=after_deadline
        )
        try:
            wait_for_database_lock(env.engine)
            assert not clock_called.is_set()
        finally:
            transaction.commit()
        assert not future.result(timeout=10)
    assert clock_called.is_set() and fact_count(env) == 0
    assert run_state(env, args[0]).status == "missed"


def test_preloaded_instance_is_refreshed_after_pause_lock_wait(env):
    loaded, proceed = Event(), Event()

    def check_binding():
        with Session(env.engine) as session, session.begin():
            cached = session.get(StrategyInstance, env.release_id)
            assert cached.desired_state == "running"
            loaded.set()
            assert proceed.wait(5)
            with pytest.raises(jobs.RegisteredObservationRejected, match="STRATEGY_NOT_RUNNING"):
                jobs._lock_binding(session, env.request, env.now)
            assert cached.desired_state == "paused" and cached.revision == 2

    with ThreadPoolExecutor(max_workers=1) as pool, env.engine.connect() as blocker:
        future = pool.submit(check_binding)
        assert loaded.wait(5)
        transaction = blocker.begin()
        blocker.execute(
            update(StrategyInstance)
            .where(StrategyInstance.release_id == env.release_id)
            .values(desired_state="paused", revision=2)
        )
        proceed.set()
        try:
            wait_for_database_lock(env.engine)
        finally:
            transaction.commit()
        future.result(timeout=10)
