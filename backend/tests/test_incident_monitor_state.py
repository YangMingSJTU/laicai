"""Pure process-lifetime monitoring evidence; never a worker, DB or source clock."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus, PublicationResult
from laicai.platform.incident_monitor_state import MonitorRuntime, MonitorStateInvalid

NOW = datetime(2026, 10, 16, 8, tzinfo=UTC)
DATABASE = "a" * 64


def fixture(*, enabled=True):
    clock = SimpleNamespace(now=NOW, tick=100.0)
    runtime = MonitorRuntime(
        object(), enabled=enabled, clock=lambda: clock.now, monotonic=lambda: clock.tick
    )
    return runtime, clock


def advance(clock, seconds):
    clock.now += timedelta(seconds=seconds)
    clock.tick += seconds


def result(clock, *, scopes=None, deliveries=None, observations=0):
    scopes = {"real": "sampled", "fixture": "sampled"} if scopes is None else scopes
    return {
        "contract": "platform-incident-publication/v2",
        "status": "recorded",
        "database_context": DATABASE,
        "source_checked_at": clock.now,
        "recorded_at": clock.now,
        "scope_results": scopes,
        "delivery_results": dict.fromkeys(scopes, "no_pending")
        if deliveries is None
        else deliveries,
        "observations": observations,
    }


def busy():
    return {
        "contract": "platform-incident-publication/v2",
        "status": "busy",
        "database_context": None,
        "source_checked_at": None,
        "recorded_at": None,
        "scope_results": {},
        "delivery_results": {},
        "observations": 0,
    }


def complete(runtime, clock, *, scopes=None, deliveries=None, observations=0):
    cycle = runtime.queue()
    advance(clock, 1)
    assert runtime.enter(cycle)
    receipt = result(clock, scopes=scopes, deliveries=deliveries, observations=observations)
    advance(clock, 1)
    assert runtime.finish(cycle, receipt)
    return cycle


def read(runtime, *, scope="real", database=DATABASE):
    return runtime.read(scope=scope, database=database)


def test_disabled_describes_only_this_api_and_has_no_inherited_source_evidence():
    runtime, clock = fixture(enabled=False)
    advance(clock, 10000)
    current = read(runtime)
    assert current.enabled is False and current.state == "disabled"
    assert current.authority == "serving_api" and current.history_complete is False
    assert current.attempt is None and current.last_commit is None
    assert current.valid_until == clock.now + timedelta(seconds=60)
    with pytest.raises(MonitorStateInvalid):
        runtime.queue()


def test_starting_and_queued_are_not_invented_executor_entry():
    runtime, clock = fixture()
    assert read(runtime).state == "starting"
    cycle = runtime.queue()
    queued = read(runtime)
    assert queued.state == "queued" and queued.attempt.cycle == cycle
    assert queued.attempt.started_at is None and queued.attempt.finished_at is None
    assert queued.last_commit is None
    advance(clock, 1)
    assert runtime.enter(cycle)
    current = read(runtime)
    assert current.state == "running" and current.attempt.started_at == clock.now
    assert current.attempt.finished_at is None


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_zero_added_events_still_proves_a_confirmed_valid_source_sample(scope):
    runtime, clock = fixture()
    complete(runtime, clock, observations=0)
    current = read(runtime, scope=scope)
    assert current.state == "recorded" and current.last_commit.source_outcome == "sampled"
    assert current.last_commit.delivery_outcome == "no_pending"
    assert current.last_commit.confirmed_at == current.attempt.finished_at == clock.now
    assert current.last_commit.source_checked_at < current.last_commit.confirmed_at
    assert "observations" not in current.model_dump()


@pytest.mark.parametrize("failed", ["real", "fixture"])
def test_scoped_partial_failure_never_borrows_other_scope_success(failed):
    runtime, clock = fixture()
    complete(
        runtime,
        clock,
        scopes={
            "real": "unavailable" if failed == "real" else "sampled",
            "fixture": "unavailable" if failed == "fixture" else "sampled",
        },
    )
    bad = read(runtime, scope=failed)
    good = read(runtime, scope="fixture" if failed == "real" else "real")
    assert bad.state == "source_unavailable" and bad.last_commit.source_outcome == "unavailable"
    assert good.state == "recorded" and good.last_commit.source_outcome == "sampled"
    assert bad.observer_context != good.observer_context
    assert "scope_results" not in bad.model_dump()  # No opposite-scope result leaks.


def test_all_sources_failed_can_be_a_committed_platform_failure_but_not_good_sampling():
    runtime, clock = fixture()
    complete(runtime, clock, scopes={"real": "unavailable", "fixture": "unavailable"})
    for scope in ("real", "fixture"):
        current = read(runtime, scope=scope)
        assert current.state == "source_unavailable"
        assert current.last_commit is not None and current.attempt.outcome == "source_unavailable"


@pytest.mark.parametrize("prior", [False, True])
def test_busy_does_not_advance_known_commit_or_claim_another_owner_succeeded(prior):
    runtime, clock = fixture()
    if prior:
        complete(runtime, clock)
    previous = read(runtime).last_commit
    cycle = runtime.queue()
    assert runtime.enter(cycle)
    advance(clock, 1)
    assert runtime.finish(cycle, busy())
    current = read(runtime)
    assert current.state == "busy" and current.last_commit == previous
    assert current.attempt.outcome == "busy"


@pytest.mark.parametrize("entry", [False, True])
def test_failure_does_not_assert_rollback_and_does_not_fabricate_executor_entry(entry):
    runtime, clock = fixture()
    complete(runtime, clock)
    previous = read(runtime).last_commit
    cycle = runtime.queue()
    if entry:
        assert runtime.enter(cycle)
    advance(clock, 1)
    runtime.fail(cycle)
    current = read(runtime)
    assert current.state == "failed" and current.last_commit == previous
    assert (current.attempt.started_at is not None) == entry
    assert current.attempt.finished_at == clock.now


def test_cancelled_queued_executor_still_enters_and_drains_before_stopped():
    runtime, clock = fixture()
    cycle = runtime.queue()
    runtime.stopping()
    assert read(runtime).state == "stopping"
    assert runtime.enter(cycle)
    assert read(runtime).state == "stopping"
    assert runtime.finish(cycle, result(clock))
    assert read(runtime).state == "stopping" and read(runtime).last_commit is not None
    runtime.stopped()
    assert read(runtime).state == "stopped"
    assert not runtime.enter(cycle) and not runtime.finish(cycle, result(clock))


def test_falsely_marking_stopped_while_executor_is_unfinished_fails_closed():
    runtime, _ = fixture()
    cycle = runtime.queue()
    assert runtime.enter(cycle)
    runtime.stopped()
    with pytest.raises(MonitorStateInvalid):
        read(runtime)


def test_no_overlapping_cycle_and_no_late_result_can_replace_current_attempt():
    runtime, clock = fixture()
    first = runtime.queue()
    assert runtime.enter(first) and not runtime.enter(first)
    with pytest.raises(MonitorStateInvalid):
        runtime.queue()
    assert runtime.finish(first, result(clock))
    second = runtime.queue()
    current = read(runtime)
    assert not runtime.enter(first) and not runtime.finish(first, result(clock))
    runtime.fail(first)
    assert read(runtime) == current and current.attempt.cycle == second


def test_new_api_incarnation_cannot_inherit_another_api_recent_commit():
    old, clock = fixture()
    complete(old, clock)
    new, _ = fixture()
    assert read(old).state == "recorded" and read(new).state == "starting"
    assert read(new).last_commit is None
    assert read(new).observer_context != read(old).observer_context


@pytest.mark.parametrize(
    "phase",
    [
        "starting",
        "queued",
        "running",
        "recorded",
        "source_unavailable",
        "delivery_pending",
        "busy",
        "failed",
    ],
)
def test_current_display_expires_at_original_180_second_boundary(phase):
    runtime, clock = fixture()
    if phase != "starting":
        cycle = runtime.queue()
        if phase not in {"queued", "failed"}:
            assert runtime.enter(cycle)
        if phase in {"recorded", "source_unavailable", "delivery_pending"}:
            assert runtime.finish(
                cycle,
                result(
                    clock,
                    scopes={"real": "unavailable" if phase == "source_unavailable" else "sampled"},
                    deliveries={"real": "pending" if phase == "delivery_pending" else "no_pending"},
                ),
            )
        if phase == "busy":
            assert runtime.finish(cycle, busy())
        if phase == "failed":
            runtime.fail(cycle)
    advance(clock, 170)
    current = read(runtime)
    assert current.state == phase and current.valid_until == clock.now + timedelta(seconds=10)
    advance(clock, 10)
    late = read(runtime)
    assert late.state == "late"
    if late.attempt:
        assert late.attempt.outcome == phase
    assert late.valid_until == clock.now + timedelta(seconds=60)


@pytest.mark.parametrize("axis", ["wall", "monotonic"])
def test_either_wall_or_monotonic_age_alone_can_withdraw_recent_state(axis):
    runtime, clock = fixture()
    complete(runtime, clock)
    if axis == "wall":
        clock.now += timedelta(seconds=180)
    else:
        clock.tick += 180
    assert read(runtime).state == "late"


@pytest.mark.parametrize("axis", ["wall", "monotonic"])
def test_backward_read_clock_is_unavailable_not_fresh(axis):
    runtime, clock = fixture()
    complete(runtime, clock)
    if axis == "wall":
        clock.now -= timedelta(microseconds=1)
    else:
        clock.tick -= 0.001
    with pytest.raises(MonitorStateInvalid):
        read(runtime)


@pytest.mark.parametrize(
    "change",
    [
        {"source_checked_at": NOW + timedelta(days=1)},
        {"recorded_at": NOW + timedelta(days=1)},
        {"database_context": "PRIVATE_URL"},
        {"scope_results": {}},
        {"scope_results": {"fixture": "sampled"}},
        {"scope_results": {"real": "healthy"}},
        {"observations": True},
        {"observations": -1},
        {"observations": 9007199254740992},
        {"unknown_private": "SECRET_PASSWORD"},
        {"source_checked_at": NOW.replace(tzinfo=None)},
        {"source_checked_at": NOW.astimezone(timezone(timedelta(hours=8)))},
    ],
)
def test_untrusted_publication_result_becomes_failed_without_exposing_it(change):
    runtime, clock = fixture()
    cycle = runtime.queue()
    assert runtime.enter(cycle)
    value = {**result(clock), **change}
    assert not runtime.finish(cycle, value)
    current = read(runtime)
    assert current.state == "failed" and current.last_commit is None
    assert "SECRET_PASSWORD" not in current.model_dump_json()
    advance(clock, 1)
    assert read(runtime).state == "failed"  # Time does not turn rejected input into confirmation.


def test_current_database_must_match_the_known_commit_even_after_busy_or_failure():
    runtime, clock = fixture()
    complete(runtime, clock)
    with pytest.raises(MonitorStateInvalid):
        read(runtime, database="b" * 64)
    cycle = runtime.queue()
    assert runtime.enter(cycle) and runtime.finish(cycle, busy())
    with pytest.raises(MonitorStateInvalid):
        read(runtime, database="b" * 64)


def test_fixture_scope_cannot_borrow_a_real_only_committed_result():
    runtime, clock = fixture()
    complete(runtime, clock, scopes={"real": "sampled"})
    assert read(runtime).state == "recorded"
    with pytest.raises(MonitorStateInvalid):
        read(runtime, scope="fixture")


@pytest.mark.parametrize("database", [None, "PRIVATE_DB", "A" * 64, "a" * 63, 1])
def test_even_empty_starting_state_requires_an_opaque_verified_database_context(database):
    runtime, _ = fixture()
    with pytest.raises(MonitorStateInvalid):
        read(runtime, database=database)


@pytest.mark.parametrize("tick", [float("inf"), float("nan"), -1, True, "100"])
def test_invalid_monotonic_clock_fails_closed(tick):
    runtime, clock = fixture()
    clock.tick = tick
    with pytest.raises(MonitorStateInvalid):
        read(runtime)


def test_receipt_dictionary_is_copied_so_caller_mutation_cannot_rewrite_known_commit():
    runtime, clock = fixture()
    cycle = runtime.queue()
    assert runtime.enter(cycle)
    value = result(clock)
    assert runtime.finish(cycle, value)
    previous = read(runtime)
    value["scope_results"]["real"] = "unavailable"
    value["delivery_results"]["real"] = "pending"
    value["database_context"] = "b" * 64
    assert read(runtime) == previous


@pytest.mark.parametrize(
    "field,value",
    [
        ("interval_seconds", True),
        ("interval_seconds", 60.0),
        ("interval_seconds", "60"),
        ("stale_after_seconds", 180.0),
        ("history_complete", 0),
        ("history_complete", True),
        ("enabled", 1),
        ("authority", "global"),
        ("observer_context", "PRIVATE_DB"),
        ("checked_at", NOW.replace(tzinfo=None)),
    ],
)
def test_public_contract_rejects_coercion_global_claims_and_unbounded_clocks(field, value):
    runtime, _ = fixture()
    payload = read(runtime).model_dump()
    payload[field] = value
    with pytest.raises(ValidationError):
        IncidentMonitorStatus.model_validate(payload)


def test_missing_nullable_field_and_private_extra_fields_are_not_legacy_defaults():
    runtime, _ = fixture()
    payload = read(runtime).model_dump()
    for key in ("attempt", "last_commit"):
        bad = deepcopy(payload)
        bad.pop(key)
        with pytest.raises(ValidationError):
            IncidentMonitorStatus.model_validate(bad)
    with pytest.raises(ValidationError):
        IncidentMonitorStatus.model_validate({**payload, "pid": 123})


def test_public_contract_cannot_extend_a_non_late_state_beyond_180_seconds():
    runtime, clock = fixture()
    complete(runtime, clock)
    payload = read(runtime).model_dump()
    payload["checked_at"] += timedelta(seconds=170)
    payload["valid_until"] = payload["checked_at"] + timedelta(seconds=11)
    with pytest.raises(ValidationError):
        IncidentMonitorStatus.model_validate(payload)


def test_busy_receipt_cannot_claim_a_sample_or_add_an_event():
    for change in (
        {"observations": 1},
        {"database_context": DATABASE},
        {"scope_results": {"real": "sampled"}},
        {"source_checked_at": NOW},
    ):
        with pytest.raises(ValidationError):
            PublicationResult.model_validate({**busy(), **change})


@pytest.mark.parametrize("pending_scope", ["real", "fixture"])
@pytest.mark.parametrize("source", ["sampled", "unavailable"])
def test_delivery_axis_is_scope_specific_and_never_borrows_the_other_scope(pending_scope, source):
    runtime, clock = fixture()
    other = "fixture" if pending_scope == "real" else "real"
    complete(
        runtime,
        clock,
        scopes={pending_scope: source, other: "sampled"},
        deliveries={pending_scope: "pending", other: "no_pending"},
    )
    pending, good = read(runtime, scope=pending_scope), read(runtime, scope=other)
    assert pending.state == (
        "source_unavailable" if source == "unavailable" else "delivery_pending"
    )
    assert pending.last_commit.source_outcome == source
    assert pending.last_commit.delivery_outcome == "pending"
    assert good.state == "recorded" and good.last_commit.delivery_outcome == "no_pending"
    assert "delivery_results" not in pending.model_dump()


@pytest.mark.parametrize("next_outcome", ["busy", "failed"])
def test_pending_commit_both_axes_survive_failed_or_busy_cycle_and_expire(next_outcome):
    runtime, clock = fixture()
    complete(runtime, clock, deliveries={"real": "pending", "fixture": "no_pending"})
    previous = read(runtime).last_commit
    cycle = runtime.queue()
    assert runtime.enter(cycle)
    advance(clock, 1)
    if next_outcome == "busy":
        assert runtime.finish(cycle, busy())
    else:
        runtime.fail(cycle)
    value = read(runtime)
    assert value.state == next_outcome and value.last_commit == previous
    assert value.last_commit.source_outcome == "sampled"
    assert value.last_commit.delivery_outcome == "pending"
    advance(clock, 180)
    stale = read(runtime)
    assert stale.state == "late" and stale.last_commit == previous


def test_new_confirmed_no_pending_replaces_old_backlog_without_changing_opaque_identity():
    runtime, clock = fixture()
    complete(runtime, clock, deliveries={"real": "pending", "fixture": "no_pending"})
    old = read(runtime)
    assert old.state == "delivery_pending"
    complete(runtime, clock)
    current = read(runtime)
    assert current.state == "recorded" and current.last_commit.delivery_outcome == "no_pending"
    assert current.last_commit.cycle == old.last_commit.cycle + 1
    assert current.observer_context == old.observer_context
