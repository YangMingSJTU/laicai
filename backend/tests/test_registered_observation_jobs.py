"""Pure window, frozen request and sealed-member loader boundaries."""

from datetime import date, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError
from test_registered_observation_contract import sealed_values

from laicai.market.models import CalendarSnapshot, DataSnapshot, Observation
from laicai.research.pipeline import CalendarInput, utc_string
from laicai.research.strategies import registered_observation_jobs as jobs
from laicai.research.strategies.schemas import StrategyConfig


def request_for(values=None, *, now=None, revision=1):
    release, snapshot, origin, stored, bars = values or sealed_values()
    config = StrategyConfig.model_validate(release.config)
    calendar = CalendarInput.model_validate({**stored.evidence, "sessions": stored.sessions})
    now = now or snapshot.cutoff + timedelta(seconds=2)
    window = jobs._latest_window(config, calendar, now)
    return jobs.RegisteredObservationRequest(
        release_id=release.id,
        strategy_version_id=release.strategy_version_id,
        config_hash=release.config_hash,
        code_hash=release.code_hash,
        instance_revision=revision,
        instrument_id=snapshot.instrument_id,
        data_mode=snapshot.data_mode,
        snapshot_id=snapshot.id,
        source_observation_id=origin.id,
        calendar_snapshot_id=stored.id,
        calendar_id=calendar.calendar_id,
        calendar_evidence_hash=calendar.evidence_hash,
        source_id=bars[0].source_id,
        source_evidence_hash=bars[0].source_evidence["evidence_hash"],
        request_key="scheduled" if window["kind"] == "formal" else "latest-initialization",
        **window,
    )


def window_values():
    release, snapshot, _, stored, _ = sealed_values()
    return (
        StrategyConfig.model_validate(release.config),
        CalendarInput.model_validate({**stored.evidence, "sessions": stored.sessions}),
        snapshot.cutoff + timedelta(seconds=2),
    )


def test_next_window_preserves_published_timing_and_original_calendar_close():
    config, calendar, now = window_values()
    config = config.model_copy(
        update={
            "timing": config.timing.model_copy(
                update={"delay_minutes": 180, "deadline_minutes": 360}
            )
        }
    )
    result = jobs.next_window(config, calendar, now=now)
    close = next(item.close_at for item in calendar.sessions if item.trading_date == now.date())
    assert result == {
        "kind": "formal",
        "decision_date": now.date().isoformat(),
        "session_close": utc_string(close),
        "window_start": utc_string(close + timedelta(minutes=180)),
        "window_end": utc_string(close + timedelta(minutes=360)),
    }
    latest = jobs._latest_window(config, calendar, now)
    assert latest["kind"] == "formal" and latest["window_start"] > now


def test_initialization_only_after_deadline_and_expires_before_next_close():
    config, calendar, now = window_values()
    close = calendar.sessions[-2].close_at
    end = close + timedelta(minutes=config.timing.deadline_minutes)
    assert jobs._latest_window(config, calendar, end)["kind"] == "formal"
    result = jobs._latest_window(config, calendar, end + timedelta(microseconds=1))
    assert result["kind"] == "initialization"
    assert result["window_start"] == end + timedelta(microseconds=1)
    assert result["window_end"] == calendar.sessions[-1].close_at - timedelta(microseconds=1)
    assert jobs.next_window(config, calendar, now=end + timedelta(seconds=1))["decision_date"] == (
        calendar.sessions[-1].trading_date.isoformat()
    )


@pytest.mark.parametrize(
    "change",
    [
        {"verified": False},
        {"sessions": ()},
        {"covered_end": date(2026, 8, 29)},
    ],
)
def test_next_window_rejects_uncovered_or_unverified_calendar(change):
    config, calendar, now = window_values()
    with pytest.raises(jobs.RegisteredObservationRejected):
        jobs.next_window(config, calendar.model_copy(update=change), now=now)


def test_next_window_rejects_naive_clock_future_calendar_and_duplicate_sessions():
    config, calendar, now = window_values()
    for candidate, clock in (
        (calendar, now.replace(tzinfo=None)),
        (calendar.model_copy(update={"as_of": now + timedelta(seconds=1)}), now),
        (calendar.model_copy(update={"sessions": calendar.sessions + calendar.sessions[-1:]}), now),
    ):
        with pytest.raises(jobs.RegisteredObservationRejected):
            jobs.next_window(config, candidate, now=clock)


@pytest.mark.parametrize(
    "change",
    [
        {"instance_revision": True},
        {"instance_revision": 0},
        {"snapshot_id": "bad"},
        {"release_id": "not-a-uuid"},
        {"release_id": str(uuid4()).upper()},
        {"extra_client_clock": "ignored?"},
        {"request_key": "latest-initialization"},
        {"data_mode": "real"},
        {"source_evidence_hash": "A" * 64},
    ],
)
def test_request_rejects_malformed_or_inconsistent_frozen_values(change):
    with pytest.raises(ValidationError):
        jobs.RegisteredObservationRequest.model_validate(request_for().model_dump() | change)


def test_request_window_is_aware_ordered_and_strictly_after_close():
    request = request_for()
    for change in (
        {"window_start": request.session_close},
        {"window_end": request.window_start - timedelta(seconds=1)},
        {"session_close": request.session_close.replace(tzinfo=None)},
    ):
        with pytest.raises(ValidationError):
            jobs.RegisteredObservationRequest.model_validate(request.model_dump() | change)
    with pytest.raises(ValidationError):
        request.instance_revision = 2


def test_identity_separates_release_and_activation_but_does_not_hide_source_conflicts():
    request = request_for()
    assert len(request.identity()) == 64
    assert request.identity() != request.model_copy(update={"instance_revision": 2}).identity()
    assert request.identity() != request.model_copy(update={"release_id": str(uuid4())}).identity()
    assert (
        request.identity()
        == request.model_copy(update={"source_evidence_hash": "c" * 64}).identity()
    )


def test_metadata_keys_are_scoped_canonical_and_fit_existing_storage():
    one, two = str(uuid4()), str(uuid4())
    keys = jobs.metadata_keys(one)
    assert set(keys) == {"scan", "revision", "reason", "retry", "run"}
    assert all(len(value) <= 64 and one in value for value in keys.values())
    assert not set(keys.values()) & set(jobs.metadata_keys(two).values())
    with pytest.raises(jobs.RegisteredObservationRejected, match="REGISTERED_RELEASE_INVALID"):
        jobs.metadata_keys("bad")


class InputSession:
    def __init__(self, values):
        _, snapshot, source, calendar, bars = values
        self.rows = {DataSnapshot: snapshot, Observation: source, CalendarSnapshot: calendar}
        self.members = list(enumerate(bars))

    def get(self, model, identity):
        row = self.rows.get(model)
        return row if row is not None and row.id == identity else None

    def execute(self, _statement):
        return self.members


def test_loader_requires_exact_sealed_snapshot_members():
    values = sealed_values()
    request = request_for(values)
    assert jobs._load_inputs(InputSession(values), request) == (*values[1:4], tuple(values[4]))


@pytest.mark.parametrize("fault", ["missing", "gap", "duplicate", "count", "source", "origin"])
def test_loader_rejects_member_substitution_and_unsealed_origin(fault):
    values = sealed_values()
    request = request_for(values)
    session = InputSession(values)
    if fault == "missing":
        session.members.pop()
    elif fault == "gap":
        session.members[-1] = (100, session.members[-1][1])
    elif fault == "duplicate":
        session.members[-1] = (len(session.members) - 1, session.members[0][1])
    elif fault == "count":
        values[1].quality = values[1].quality | {"sample_count": True}
    elif fault == "source":
        values[-1][0].source_id = "other-source"
    else:
        values[2].snapshot_id = "0" * 64
    with pytest.raises(jobs.RegisteredObservationRejected, match="SNAPSHOT_MEMBERSHIP_MISMATCH"):
        jobs._load_inputs(session, request)


@pytest.mark.parametrize(
    "configured,connected",
    [
        ("laicai_preview", "laicai_preview"),
        ("laicai_latest", "laicai_latest"),
        ("laicai_test_jobs", "laicai_preview"),
    ],
)
def test_fixture_mode_requires_exact_test_database_segment_and_connection_identity(
    configured, connected
):
    session = SimpleNamespace(
        get_bind=lambda: SimpleNamespace(url=SimpleNamespace(database=configured)),
        scalar=lambda _: connected,
    )
    with pytest.raises(jobs.RegisteredObservationRejected, match="FIXTURE_TEST_DATABASE_REQUIRED"):
        jobs._mode_gate(session, "fixture")


def test_fixture_mode_supports_session_bound_to_connection():
    connection = SimpleNamespace(
        engine=SimpleNamespace(url=SimpleNamespace(database="laicai_test_jobs"))
    )
    session = SimpleNamespace(get_bind=lambda: connection, scalar=lambda _: "laicai_test_jobs")
    jobs._mode_gate(session, "fixture")
