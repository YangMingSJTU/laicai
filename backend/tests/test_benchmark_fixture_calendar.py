"""Pure arbitrary-UTC-anchor regression for the TEST-only benchmark fixture."""

from copy import deepcopy
from datetime import UTC, datetime, time, timedelta

import benchmark_fixtures
import pytest
from resume_fixtures import fixture_inputs
from test_snapshot_pipeline import make_batch

from laicai.execution import kernel, replay


def shifted(anchor):
    batch = make_batch("TEST:calendar-bounds")
    delta = anchor - timedelta(hours=1) - batch.bars[-1].completed_at
    days = (anchor - timedelta(hours=1)).date() - batch.decision_date
    return batch.calendar.model_copy(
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


@pytest.mark.parametrize("hour", [0, 1, 6, 16])
def test_real_utc_anchor_keeps_sealed_closes_and_same_day_execution_sessions(hour):
    anchor = datetime(2026, 10, 25, hour, 16, 29, 123456, tzinfo=UTC)
    source = shifted(anchor)
    before = deepcopy(source.model_dump(mode="json"))
    calendar = benchmark_fixtures.execution_calendar(source)
    assert [(session.opens_at, session.closes_at) for session in calendar.sessions] == [
        (
            max(
                item.close_at - timedelta(hours=6),
                datetime.combine(item.close_at.date(), time.min, UTC),
            ),
            item.close_at,
        )
        for item in source.sessions
    ]
    assert calendar.covers_from == min(
        datetime.combine(source.covered_start, time.min, UTC),
        calendar.sessions[0].opens_at,
    )
    assert calendar.covers_through == max(
        datetime.combine(source.covered_end, time(23, 59), UTC),
        calendar.sessions[-1].closes_at,
    )
    assert calendar.available_at == source.as_of
    assert all(
        calendar.covers_from <= item.opens_at < item.closes_at <= calendar.covers_through
        for item in calendar.sessions
    )
    request, bundle, _registry = fixture_inputs(
        "TEST:calendar-bounds", now=anchor, calendar=calendar
    )
    assert bundle.calendar.calendar == calendar
    assert request.checked_at == anchor
    assert source.model_dump(mode="json") == before


def test_normal_sixteen_utc_fixture_has_byte_identical_old_calendar():
    source = shifted(datetime(2026, 10, 25, 16, tzinfo=UTC))
    original = kernel.Calendar(
        tuple(
            kernel.Session(item.close_at - timedelta(hours=6), item.close_at)
            for item in source.sessions
        ),
        datetime.combine(source.covered_start, time.min, UTC),
        datetime.combine(source.covered_end, time(23, 59), UTC),
        source.as_of,
    )
    actual = benchmark_fixtures.execution_calendar(source)
    assert actual == original
    assert replay.encode(actual) == replay.encode(original)
    assert replay.digest(actual) == replay.digest(original)


def test_last_close_after_the_old_twenty_three_fifty_nine_bound_is_not_truncated():
    source = shifted(datetime(2026, 10, 25, 0, 59, 30, 123456, tzinfo=UTC))
    actual = benchmark_fixtures.execution_calendar(source)
    assert actual.covers_through == source.sessions[-1].close_at
    assert actual.covers_through > datetime.combine(source.covered_end, time(23, 59), UTC)
    assert actual.available_at == source.as_of


def test_calendar_still_rejects_reordered_or_overlapping_generated_sessions():
    source = shifted(datetime(2026, 10, 25, 6, tzinfo=UTC))
    source = source.model_copy(update={"sessions": tuple(reversed(source.sessions))})
    with pytest.raises(ValueError):
        benchmark_fixtures.execution_calendar(source)


def pure_prepared(anchor, monkeypatch):
    from types import SimpleNamespace

    class Session:
        def add(self, _item):
            pass

        def flush(self):
            pass

    with monkeypatch.context() as patch:
        patch.setattr(
            benchmark_fixtures.strategies, "create_draft", lambda *_a, **_k: {"id": "TEST:draft"}
        )
        patch.setattr(benchmark_fixtures.strategies, "validate_draft", lambda *_a, **_k: None)
        patch.setattr(
            benchmark_fixtures.strategies, "publish_draft", lambda *_a, **_k: {"id": "TEST:release"}
        )
        patch.setattr(
            benchmark_fixtures,
            "commit_observation",
            lambda *_a, **_k: SimpleNamespace(snapshot_id="a" * 64),
        )
        return benchmark_fixtures.prepare(Session(), patch, now=anchor)


@pytest.mark.parametrize("hour", [0, 1, 6, 16])
def test_real_prepare_has_four_fixture_ready_categories_at_original_utc_anchor(hour, monkeypatch):
    from laicai.execution import accounts, readiness

    anchor = datetime(2026, 10, 25, hour, 20, 24, 754208, tzinfo=UTC)
    clock = accounts.utc_now
    item = pure_prepared(anchor, monkeypatch)
    assert accounts.utc_now is clock  # setup patches have already ended
    report = readiness.check_readiness(item.request, item.bundle, item.registry)
    assert report.status == "fixture_ready" and report.fixture_data_ready is True
    assert report.formal_data_ready is False and report.reasons == ()
    assert report.checked_at == item.request.checked_at == anchor
    assert report.valid_until > anchor
    assert len(report.capabilities) == 4
    assert {entry.category for entry in report.capabilities} == set(readiness.CATEGORIES)
    assert all(entry.status == "ready" for entry in report.capabilities)
    assert all(
        session.opens_at.date() == session.closes_at.date()
        for session in item.bundle.calendar.calendar.sessions
    )
    assert all(
        sample.opens_at
        == next(
            session.opens_at
            for session in item.calendar.sessions
            if session.closes_at == sample.closes_at
        )
        for sample in item.bundle.market.samples
    )


def test_production_readiness_still_rejects_the_old_overnight_test_calendar(monkeypatch):
    from laicai.execution import readiness

    def overnight(source):
        sessions = tuple(
            kernel.Session(item.close_at - timedelta(hours=6), item.close_at)
            for item in source.sessions
        )
        return kernel.Calendar(
            sessions,
            min(datetime.combine(source.covered_start, time.min, UTC), sessions[0].opens_at),
            max(datetime.combine(source.covered_end, time(23, 59), UTC), sessions[-1].closes_at),
            source.as_of,
        )

    monkeypatch.setattr(benchmark_fixtures, "execution_calendar", overnight)
    item = pure_prepared(datetime(2026, 10, 25, 6, 20, tzinfo=UTC), monkeypatch)
    report = readiness.check_readiness(item.request, item.bundle, item.registry)
    assert report.status == "blocked" and report.fixture_data_ready is False
    assert any(
        reason.category == "calendar" and reason.code == "UNSUPPORTED_OVERNIGHT_SESSION"
        for reason in report.reasons
    )


def test_exact_midnight_close_cannot_be_relabelled_as_an_approved_same_day_session():
    source = shifted(datetime(2026, 10, 25, 1, tzinfo=UTC))
    with pytest.raises(ValueError):
        benchmark_fixtures.execution_calendar(source)
