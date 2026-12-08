"""Quote-only research fencing on an explicitly dedicated migrated TEST database."""

from uuid import uuid4

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.orm import Session
from test_registered_observation_jobs_postgres import (
    claimed,
    enqueue,
    fact_count,
    prepared,
    run_state,
)
from test_registered_observation_jobs_postgres import env as env

from laicai.market.models import Instrument
from laicai.platform.models import PlatformMetadata, ResearchRun
from laicai.research.strategies import observation_views, service
from laicai.research.strategies import registered_observation_jobs as jobs
from laicai.research.strategies.models import StrategyCommand, StrategyInstance, StrategyRelease
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
)

pytestmark = pytest.mark.integration
DISABLED = {"research": {"status": "disabled"}}


def disable(env):
    with Session(env.engine) as session, session.begin():
        session.execute(
            update(Instrument)
            .where(Instrument.id == env.request.instrument_id)
            .values(capabilities=DISABLED)
        )


def test_publication_revalidates_a_cached_instrument_after_explicit_disable(env):
    with Session(env.engine, expire_on_commit=False) as session:
        cached = session.get(Instrument, env.request.instrument_id)
        draft = service.create_draft(
            session,
            CreateDraft(
                config=StrategyConfig.model_validate(env.values[0].config),
                idempotency_key="capability-draft-" + uuid4().hex,
            ),
        )
        checked = service.validate_draft(
            session,
            draft["id"],
            RevisionCommand(expected_revision=1, idempotency_key="validate-" + uuid4().hex),
        )
        assert checked["validation"]["passed"]
        session.commit()
        disable(env)
        assert cached.capabilities == {}
        with pytest.raises(service.StrategyConflict, match="DRAFT_INVALID"):
            with session.begin_nested():
                service.publish_draft(
                    session,
                    draft["id"],
                    RevisionCommand(expected_revision=1, idempotency_key="publish-" + uuid4().hex),
                )
        result = service.validation_result(
            session, StrategyConfig.model_validate(env.values[0].config)
        )
        assert not result["passed"]
        assert "RESEARCH_DISABLED" in [row["code"] for row in result["errors"]]
        assert (
            session.scalar(
                select(func.count())
                .select_from(StrategyRelease)
                .where(StrategyRelease.draft_id == draft["id"])
            )
            == 0
        )


def test_disabled_running_request_is_403_before_receipt_but_pause_and_stop_still_work(env):
    disable(env)
    key = "disabled-start-" + uuid4().hex
    with Session(env.engine) as session, session.begin():
        with pytest.raises(service.StrategyConflict, match="RESEARCH_DISABLED") as error:
            with session.begin_nested():
                service.change_instance(
                    session,
                    env.release_id,
                    InstanceCommand(
                        expected_revision=1, desired_state="running", idempotency_key=key
                    ),
                )
        assert error.value.status == 403
        assert session.get(StrategyCommand, key) is None
        for revision, state in ((1, "paused"), (2, "stopped")):
            result = service.change_instance(
                session,
                env.release_id,
                InstanceCommand(
                    expected_revision=revision,
                    desired_state=state,
                    idempotency_key=state + "-" + uuid4().hex,
                ),
            )
            assert result["actual_state"] == result["desired_state"] == state


def test_disabled_start_receipt_cannot_be_replayed_as_running(env):
    key = "start-replay-" + uuid4().hex
    request = InstanceCommand(expected_revision=1, desired_state="running", idempotency_key=key)
    with Session(env.engine) as session, session.begin():
        service.change_instance(session, env.release_id, request)
        assert session.get(StrategyCommand, key) is not None
    disable(env)
    with Session(env.engine) as session, session.begin():
        with pytest.raises(service.StrategyConflict, match="RESEARCH_DISABLED") as error:
            service.change_instance(session, env.release_id, request)
        assert error.value.status == 403


def test_disabled_instrument_cannot_register_or_be_discovered_as_a_fresh_task(env):
    disable(env)
    with pytest.raises(jobs.RegisteredObservationRejected, match="RESEARCH_DISABLED"):
        enqueue(env)
    with Session(env.engine) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(ResearchRun)
                .where(ResearchRun.request["release_id"].astext == env.release_id)
            )
            == 0
        )
        candidates = session.scalar(
            select(func.count())
            .select_from(StrategyRelease)
            .join(StrategyInstance)
            .where(
                StrategyInstance.desired_state == "running",
                StrategyRelease.config["instrument_ids"][0].astext.startswith("TEST:"),
            )
        )
    for _ in range((candidates + 99) // 100 + 1):
        jobs.scan(env.engine, env.task, mode="fixture", now=env.now)
        with Session(env.engine) as session:
            reason = session.get(PlatformMetadata, jobs.metadata_keys(env.release_id)["reason"])
            if reason is not None:
                assert reason.value == "RESEARCH_DISABLED"
                break
    else:
        raise AssertionError("A complete bounded rotation did not report the disabled release")
    assert fact_count(env) == 0


def test_disabling_after_enqueue_prevents_claim(env):
    args = enqueue(env)
    disable(env)
    assert jobs.claim(env.engine, *args, now=env.now) is None
    assert run_state(env, args[0]).status == "blocked"
    assert run_state(env, args[0]).reason_code == "RESEARCH_DISABLED"
    assert fact_count(env) == 0


def test_disable_after_claim_fences_publication_and_refreshes_preloaded_instrument(env):
    args, ticket = claimed(env)
    result = prepared(env)
    with Session(env.engine, expire_on_commit=False) as session:
        cached = session.get(Instrument, env.request.instrument_id)
        session.commit()
        disable(env)
        assert cached.capabilities == {}
        with pytest.raises(jobs.RegisteredObservationRejected, match="RESEARCH_DISABLED"):
            jobs._research_gate(session, env.request.instrument_id)
        assert cached.capabilities == DISABLED
    assert not jobs.publish(env.engine, ticket, result, now=env.now)
    assert run_state(env, args[0]).reason_code == "RESEARCH_DISABLED"
    assert fact_count(env) == 0


def test_disabled_runtime_preserves_immutable_latest_and_history(env):
    args = enqueue(env)
    jobs.execute_run(env.engine, *args, clock=lambda: env.now)
    assert fact_count(env) == 1
    with Session(env.engine, expire_on_commit=False) as session:
        cached = session.get(Instrument, env.request.instrument_id)
        session.commit()
        disable(env)
        assert cached.capabilities == {}
        runtime = observation_views.runtime(session, env.release_id, now=env.now)
        assert runtime["instance"]["actual_state"] == "blocked"
        assert runtime["instance"]["reason_code"] == "RESEARCH_DISABLED"
        assert runtime["latest_observation"] is not None
        assert runtime["next_window"] is None and runtime["next_retry_at"] is None
        history = observation_views.page(session, env.release_id)
        assert len(history["items"]) == 1
        assert history["items"][0]["id"] == runtime["latest_observation"]["id"]
        assert cached.capabilities == DISABLED
