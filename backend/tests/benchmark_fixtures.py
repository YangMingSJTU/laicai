"""Explicitly approved synthetic benchmark inputs; no application provider is installed."""

from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from resume_fixtures import approve_fixture, fixture_inputs, fixture_rules
from test_snapshot_pipeline import make_batch

from laicai.execution import accounts, benchmark_service, benchmark_sources, kernel, readiness
from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig


def key():
    return "benchmark-test-" + uuid4().hex


def execution_calendar(calendar_input):
    """Construct only the synthetic execution sessions, without moving clocks."""
    sessions = tuple(
        kernel.Session(
            max(
                item.close_at - timedelta(hours=6),
                datetime.combine(item.close_at.astimezone(UTC).date(), time.min, UTC),
            ),
            item.close_at,
        )
        for item in calendar_input.sessions
    )
    covered_from = datetime.combine(calendar_input.covered_start, time.min, UTC)
    covered_through = datetime.combine(calendar_input.covered_end, time(23, 59), UTC)
    if sessions:
        covered_from = min(covered_from, sessions[0].opens_at)
        covered_through = max(covered_through, sessions[-1].closes_at)
    return kernel.Calendar(
        sessions,
        covered_from,
        covered_through,
        calendar_input.as_of,
    )


def prepare(session, monkeypatch, *, now=None, bearish=True, extra_sessions=0):
    token = uuid4().hex.upper()
    identity = candidate_instrument().model_copy(
        update={
            "id": "TEST:" + token,
            "symbol": token,
            "venue": "TEST",
            "timezone": "UTC",
            "name": "独立基准合成验收",
            "verification_status": "fixture",
        }
    )
    session.add(Instrument(**identity.model_dump(mode="json")))
    session.flush()
    config = StrategyConfig.model_validate(
        {
            **strategies.templates()[0]["default_config"],
            "instrument_ids": [identity.id],
        }
    )
    current = now or (datetime.now(UTC) + timedelta(days=2)).replace(
        hour=16, minute=0, second=0, microsecond=0
    )

    class FixtureDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return (current - timedelta(minutes=5)).astimezone(tz)

    with monkeypatch.context() as patch:
        patch.setattr(strategies, "datetime", FixtureDateTime)
        draft = strategies.create_draft(session, CreateDraft(config=config, idempotency_key=key()))
        strategies.validate_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
        )
        release = strategies.publish_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=key())
        )
    batch = make_batch(identity.id)
    if extra_sessions:
        last = batch.calendar.sessions[-1]
        batch = batch.model_copy(
            update={
                "calendar": batch.calendar.model_copy(
                    update={
                        "sessions": batch.calendar.sessions
                        + tuple(
                            last.model_copy(
                                update={
                                    "trading_date": last.trading_date + timedelta(days=offset),
                                    "close_at": last.close_at + timedelta(days=offset),
                                }
                            )
                            for offset in range(1, extra_sessions + 1)
                        ),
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
    delta = current - timedelta(hours=1) - batch.bars[-1].completed_at
    decision_date = (current - timedelta(hours=1)).date()
    days = decision_date - batch.decision_date
    calendar_input = batch.calendar.model_copy(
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
    bars = tuple(
        item.model_copy(
            update={
                "trading_date": item.trading_date + days,
                "completed_at": item.completed_at + delta,
                "received_at": item.completed_at + delta + timedelta(minutes=2),
                **(
                    {
                        "open": Decimal(200 - i),
                        "close": Decimal(199 - i),
                        "high": Decimal(201 - i),
                        "low": Decimal(198 - i),
                    }
                    if bearish
                    else {}
                ),
            }
        )
        for i, item in enumerate(batch.bars)
    )
    batch = batch.model_copy(
        update={
            "calendar": calendar_input,
            "bars": bars,
            "decision_date": decision_date,
            "cutoff": current - timedelta(minutes=30),
            "source": batch.source.model_copy(
                update={
                    "reviewed_at": batch.source.reviewed_at + delta,
                    "covered_start": batch.source.covered_start + days,
                    "covered_end": batch.source.covered_end + days,
                }
            ),
        }
    )
    publication = commit_observation(
        session,
        prepare_batch(batch),
        run_id=key(),
        attempt=1,
        observed_at=batch.cutoff + timedelta(seconds=1),
    )
    calendar = execution_calendar(calendar_input)
    request, bundle, registry = fixture_inputs(identity.id, now=current, calendar=calendar)
    openings = {item.closes_at: item.opens_at for item in calendar.sessions}
    bundle = replace(
        bundle,
        market=replace(
            bundle.market,
            samples=tuple(
                readiness.MarketSample(
                    openings[bar.completed_at],
                    bar.completed_at,
                    bar.open,
                    bar.close,
                    bar.volume,
                    bar.source_published_at or bar.received_at,
                    bar.received_at,
                    "tradable",
                )
                for bar in bars
            ),
        ),
    )
    registry = approve_fixture(registry, bundle)
    clock = SimpleNamespace(now=current)
    monkeypatch.setattr(accounts, "utc_now", lambda: clock.now)
    monkeypatch.setattr(benchmark_sources, "TRUSTED_REGISTRY", registry)
    monkeypatch.setattr(
        benchmark_sources,
        "PROVIDERS",
        {
            identity.id: lambda *_: (request, bundle, publication.snapshot_id),
        },
    )
    return SimpleNamespace(
        instrument_id=identity.id,
        release_id=release["id"],
        identity=identity,
        clock=clock,
        calendar=calendar,
        snapshot_id=publication.snapshot_id,
        request=request,
        bundle=bundle,
        registry=registry,
        batch=batch,
        rules=fixture_rules(),
        initial_cash=Decimal("100000"),
        key=key(),
    )


def seed(session, monkeypatch, **options):
    item = prepare(session, monkeypatch, **options)
    result = benchmark_service.open_experiment(
        session,
        release_id=item.release_id,
        initial_cash=item.initial_cash,
        rules=item.rules,
        key=item.key,
        test_scope=True,
    )
    item.strategy_account_id = result["strategy_account"]["id"]
    item.benchmark_account_id = result["benchmark_account"]["id"]
    item.pair_id = result["pair_id"]
    item.result = result
    item.opens_at = datetime.fromisoformat(result["benchmark_account"]["orders"][0]["opens_at"])
    item.closes_at = datetime.fromisoformat(
        result["benchmark_account"]["orders"][0]["confirmation_due_at"]
    )
    return item
