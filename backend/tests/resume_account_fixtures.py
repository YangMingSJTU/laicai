"""Explicit future-clock TEST data shared by isolated T16C acceptance tests."""

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from pydantic import SecretStr
from resume_fixtures import approve_fixture, fixture_inputs, fixture_rules
from sqlalchemy import select
from test_snapshot_pipeline import make_batch

from laicai.execution import accounts, kernel, readiness, resume_gate
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument, Observation
from laicai.platform.config import Settings
from laicai.platform.models import ResearchAttempt, ResearchRun
from laicai.platform.tasks import create_task_app
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.strategies import registered_observation_jobs as observation_jobs
from laicai.research.strategies import service as strategies
from laicai.research.strategies.models import StrategyInstance, StrategyRelease
from laicai.research.strategies.observation_contract import prepare_observation
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
)


def key():
    return "resume-test-" + uuid4().hex


def seed(
    session,
    monkeypatch,
    *,
    decision_close=None,
    now=None,
    intraday=False,
    extra_sessions=0,
    initial_cash=Decimal("100000"),
):
    token = uuid4().hex.upper()
    identity = candidate_instrument().model_copy(
        update={
            "id": "TEST:" + token,
            "symbol": token,
            "venue": "TEST",
            "timezone": "UTC",
            "name": "恢复调度验收 ETF（合成数据）",
            "verification_status": "fixture",
        }
    )
    session.add(Instrument(**identity.model_dump(mode="json")))
    session.flush()
    config = StrategyConfig.model_validate(
        {
            **strategies.templates()[0]["default_config"],
            "name": "恢复调度 · 合成机制 " + token[-8:],
            "instrument_ids": [identity.id],
        }
    )
    draft = strategies.create_draft(session, CreateDraft(config=config, idempotency_key=key()))

    def command():
        return RevisionCommand(expected_revision=1, idempotency_key=key())

    strategies.validate_draft(session, draft["id"], command())
    release = strategies.publish_draft(session, draft["id"], command())
    strategies.change_instance(
        session,
        release["id"],
        InstanceCommand(expected_revision=1, idempotency_key=key(), desired_state="running"),
    )
    batch = make_batch(identity.id)
    if extra_sessions:
        last = batch.calendar.sessions[-1]
        following = tuple(
            last.model_copy(
                update={
                    "trading_date": last.trading_date + timedelta(days=offset),
                    "close_at": last.close_at + timedelta(days=offset),
                }
            )
            for offset in range(1, extra_sessions + 1)
        )
        batch = batch.model_copy(
            update={
                "calendar": batch.calendar.model_copy(
                    update={
                        "sessions": batch.calendar.sessions + following,
                        "covered_end": batch.calendar.covered_end + timedelta(days=extra_sessions),
                    }
                ),
                "source": batch.source.model_copy(
                    update={
                        "covered_end": batch.source.covered_end + timedelta(days=extra_sessions)
                    }
                ),
            }
        )
    close = decision_close or (datetime.now(UTC) + timedelta(days=2)).replace(
        hour=15, minute=0, second=0, microsecond=0
    )
    delta = close - batch.bars[-1].completed_at
    days = close.date() - batch.decision_date
    calendar = batch.calendar.model_copy(
        update={
            "timezone": "UTC",
            "covered_start": batch.calendar.covered_start + days,
            "covered_end": batch.calendar.covered_end + days,
            "as_of": batch.calendar.as_of + delta,
            "sessions": tuple(
                item.model_copy(
                    update={
                        "trading_date": item.trading_date + days,
                        "close_at": item.close_at + delta,
                    }
                )
                for item in batch.calendar.sessions
            ),
        }
    )
    batch = batch.model_copy(
        update={
            "cutoff": close + timedelta(hours=1),
            "decision_date": close.date(),
            "calendar": calendar,
            "source": batch.source.model_copy(
                update={
                    "reviewed_at": batch.source.reviewed_at + delta,
                    "covered_start": batch.source.covered_start + days,
                    "covered_end": batch.source.covered_end + days,
                }
            ),
            "bars": tuple(
                item.model_copy(
                    update={
                        "trading_date": item.trading_date + days,
                        "completed_at": item.completed_at + delta,
                        "received_at": item.completed_at + delta + timedelta(minutes=2),
                    }
                )
                for item in batch.bars
            ),
        }
    )
    supplied = kernel.Calendar(
        tuple(
            kernel.Session(
                max(
                    datetime.combine(item.close_at.date(), time.min, UTC),
                    item.close_at - timedelta(hours=1),
                )
                if intraday
                else item.close_at - timedelta(hours=6),
                item.close_at,
            )
            for item in calendar.sessions
        ),
        datetime.combine(calendar.covered_start, time.min, UTC),
        datetime.combine(calendar.covered_end, time(23, 59), UTC),
        calendar.as_of,
    )
    clock = SimpleNamespace(now=now if now is not None else close - timedelta(hours=3))
    monkeypatch.setattr(accounts, "utc_now", lambda: clock.now)
    opened = accounts.open_account(
        session,
        release_id=release["id"],
        initial_cash=initial_cash,
        rules=fixture_rules(),
        key=key(),
        test_scope=True,
    )
    clock.now += timedelta(minutes=1)
    accounts.set_state(
        session,
        opened["id"],
        state="paused",
        expected_revision=0,
        key=key(),
        test_scope=True,
    )
    item = SimpleNamespace(
        account_id=opened["id"],
        instrument_id=identity.id,
        release_id=release["id"],
        clock=clock,
        batch=batch,
        calendar=supplied,
        close=close,
    )
    approve(item, monkeypatch)
    return item


def approve(item, monkeypatch):
    request, bundle, registry = fixture_inputs(
        item.instrument_id,
        now=item.clock.now,
        rules=fixture_rules(),
        calendar=item.calendar,
    )
    opens = {s.closes_at: s.opens_at for s in item.calendar.sessions}
    bars = tuple(b for b in item.batch.bars if b.received_at <= item.clock.now)
    bundle = replace(
        bundle,
        market=replace(
            bundle.market,
            samples=tuple(
                readiness.MarketSample(
                    opens[b.completed_at],
                    b.completed_at,
                    b.open,
                    b.close,
                    b.volume,
                    b.source_published_at or b.received_at,
                    b.received_at,
                    "tradable",
                )
                for b in bars
            ),
        ),
    )
    monkeypatch.setattr(resume_gate, "TRUSTED_REGISTRY", approve_fixture(registry, bundle))
    monkeypatch.setattr(
        resume_gate, "PROVIDERS", {item.instrument_id: lambda *_: (request, bundle)}
    )
    item.request, item.bundle = request, bundle


def publish_market(session, item):
    """Seal the fixed market input only; it is not a registered account signal."""
    observation = commit_observation(
        session,
        prepare_batch(item.batch),
        run_id=key(),
        attempt=1,
        observed_at=item.batch.cutoff + timedelta(seconds=1),
    )
    item.snapshot_id = observation.snapshot_id
    return observation


class _BorrowedSession:
    """Run the ordinary publisher inside the caller-owned rollback transaction."""

    def __init__(self, session):
        self.session = session

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        pass

    def __getattr__(self, name):
        return getattr(self.session, name)

    def begin(self):
        return self.session.begin_nested()


def publish_registered(session, item, source, *, release_id=None, generated_at=None):
    """Publish through real registered jobs, without a Worker or alternate evidence."""
    release = session.get(StrategyRelease, release_id or item.release_id)
    instance = session.get(StrategyInstance, release.id)
    generated_at = generated_at or item.batch.cutoff + timedelta(seconds=1, microseconds=1)
    recorded_at = generated_at + timedelta(microseconds=1)
    from laicai.market.models import BarRevision, CalendarSnapshot, DataSnapshot, SnapshotBar
    from laicai.research.pipeline import CalendarInput

    snapshot = session.get(DataSnapshot, source.snapshot_id)
    source = session.get(Observation, source.observation_id)
    calendar = session.get(CalendarSnapshot, snapshot.calendar_id)
    bars = tuple(
        session.scalars(
            select(BarRevision)
            .join(SnapshotBar, SnapshotBar.bar_id == BarRevision.id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
        )
    )
    parsed = CalendarInput.model_validate({**calendar.evidence, "sessions": calendar.sessions})
    config = StrategyConfig.model_validate(release.config)
    window = observation_jobs._latest_window(config, parsed, generated_at)
    request = observation_jobs.RegisteredObservationRequest(
        release_id=release.id,
        strategy_version_id=release.strategy_version_id,
        config_hash=release.config_hash,
        code_hash=release.code_hash,
        instance_revision=instance.revision,
        instrument_id=snapshot.instrument_id,
        data_mode=snapshot.data_mode,
        snapshot_id=snapshot.id,
        source_observation_id=source.id,
        calendar_snapshot_id=calendar.id,
        calendar_id=parsed.calendar_id,
        calendar_evidence_hash=parsed.evidence_hash,
        source_id=bars[0].source_id,
        source_evidence_hash=bars[0].source_evidence["evidence_hash"],
        request_key="scheduled" if window["kind"] == "formal" else "latest-initialization",
        **window,
    )
    url = session.get_bind().engine.url.render_as_string(hide_password=False)
    task_app = create_task_app(Settings(database_url=SecretStr(url)), synchronous=True)
    run = observation_jobs.create_run(
        session, request, task_app.tasks["research.observe_registered"], now=generated_at
    )
    with patch.object(observation_jobs, "Session", lambda _: _BorrowedSession(session)):
        ticket = observation_jobs.claim(
            session.get_bind().engine,
            run.id,
            run.attempt,
            run.attempt_token,
            now=generated_at,
        )
        assert ticket is not None
        prepared = prepare_observation(
            release,
            snapshot,
            source,
            calendar,
            bars,
            kind=window["kind"],
            generated_at=generated_at,
        )
        assert observation_jobs.publish(
            session.get_bind().engine, ticket, prepared, now=recorded_at
        )
    observation = session.scalar(
        select(StrategyObservation).where(StrategyObservation.run_id == run.id)
    )
    session.refresh(run)
    attempt = session.get(ResearchAttempt, (run.id, run.attempt))
    assert session.get(ResearchRun, run.id).status == "succeeded"
    assert attempt.status == "succeeded" and attempt.finished_at == recorded_at
    assert observation is not None and observation.recorded_at == recorded_at
    item.registered_observation_id = observation.id
    return observation


def publish(session, item):
    """Seal market inputs and register their frozen strategy result as separate facts."""
    source = publish_market(session, item)
    publish_registered(session, item, source)
    return source
