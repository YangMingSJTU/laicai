"""Strict v2 monitoring: scoped source sampling and delivery are independent axes."""

from copy import deepcopy

import pytest
from pydantic import ValidationError
from test_incident_monitor_state import busy, complete, fixture, read, result

from laicai.platform.incident_monitor_schemas import IncidentMonitorStatus, PublicationResult


@pytest.mark.parametrize("source", ["sampled", "unavailable"])
@pytest.mark.parametrize("delivery", ["no_pending", "pending"])
def test_each_independent_axis_combination_has_exact_primary_state(source, delivery):
    runtime, clock = fixture()
    complete(runtime, clock, scopes={"real": source}, deliveries={"real": delivery})
    value = read(runtime)
    expected = (
        "source_unavailable"
        if source == "unavailable"
        else ("delivery_pending" if delivery == "pending" else "recorded")
    )
    assert value.contract == "platform-incident-monitor/v2"
    assert value.state == value.attempt.outcome == expected
    assert value.last_commit.source_outcome == source
    assert value.last_commit.delivery_outcome == delivery


@pytest.mark.parametrize(
    "bad",
    [
        None,
        {},
        {"real": "no_pending"},
        {"fixture": "pending"},
        {"real": "no_pending", "fixture": "pending", "shared": "no_pending"},
        {"real": "healthy", "fixture": "no_pending"},
        {"real": True, "fixture": "no_pending"},
    ],
)
def test_publication_needs_exact_two_scope_delivery_keys_and_closed_values(bad):
    _, clock = fixture()
    value = result(clock)
    value["delivery_results"] = bad
    with pytest.raises(ValidationError):
        PublicationResult.model_validate(value)


def test_publication_v1_or_absent_delivery_is_not_a_legacy_default():
    _, clock = fixture()
    for mode in ("v1", "missing"):
        value = result(clock)
        if mode == "v1":
            value["contract"] = "platform-incident-publication/v1"
        else:
            value.pop("delivery_results")
        with pytest.raises(ValidationError):
            PublicationResult.model_validate(value)


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_busy_must_not_publish_either_delivery_axis(scope):
    value = busy()
    value["delivery_results"] = {scope: "pending"}
    with pytest.raises(ValidationError):
        PublicationResult.model_validate(value)


@pytest.mark.parametrize("source", ["sampled", "unavailable"])
@pytest.mark.parametrize("delivery", ["no_pending", "pending"])
def test_same_cycle_rejects_all_primary_states_inconsistent_with_either_axis(source, delivery):
    runtime, clock = fixture()
    complete(runtime, clock, scopes={"real": source}, deliveries={"real": delivery})
    valid = read(runtime).model_dump()
    for impossible in {"recorded", "delivery_pending", "source_unavailable"} - {valid["state"]}:
        bad = deepcopy(valid)
        bad["state"] = bad["attempt"]["outcome"] = impossible
        with pytest.raises(ValidationError):
            IncidentMonitorStatus.model_validate(bad)


@pytest.mark.parametrize("change", ["v1", "missing_delivery", "bad_delivery", "opposite_extra"])
def test_monitor_v2_needs_one_exact_scope_commit_and_no_old_fallback(change):
    runtime, clock = fixture()
    complete(runtime, clock)
    value = read(runtime).model_dump()
    if change == "v1":
        value["contract"] = "platform-incident-monitor/v1"
    elif change == "missing_delivery":
        value["last_commit"].pop("delivery_outcome")
    elif change == "bad_delivery":
        value["last_commit"]["delivery_outcome"] = "caught_up_forever"
    else:
        value["last_commit"]["delivery_results"] = {"fixture": "pending"}
    with pytest.raises(ValidationError):
        IncidentMonitorStatus.model_validate(value)


def test_delivery_pending_is_completed_not_an_unentered_or_unfinished_attempt():
    runtime, clock = fixture()
    complete(runtime, clock, deliveries={"real": "pending", "fixture": "no_pending"})
    value = read(runtime).model_dump()
    for field in ("started_at", "finished_at"):
        bad = deepcopy(value)
        bad["attempt"][field] = None
        with pytest.raises(ValidationError):
            IncidentMonitorStatus.model_validate(bad)
