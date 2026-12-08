"""Closed captured-row shapes, not reconstructed mutable task aggregates."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from laicai.platform.task_source_contract import (
    CONTRACT,
    TaskSourceCapture,
    validate_source_event,
)

RUN = "11111111-1111-4111-8111-111111111111"
OTHER = "22222222-2222-4222-8222-222222222222"
NOW = datetime(2026, 10, 19, 8, tzinfo=UTC)
STAMP = "2026-10-19T07:00:00.000001Z"
PRIVATE = "PRIVATE_TASK_SOURCE_ERROR_DO_NOT_PERSIST"


def research_identity():
    return {
        "job_type": "market_research",
        "instrument_id": "TEST:SOURCE_CAPTURE",
        "data_mode": "fixture",
        "kind": "formal",
        "decision_date": "2026-10-19",
        "window_start": STAMP,
        "window_end": "2026-10-19T12:30:00.000001Z",
        "release_id": None,
        "instance_revision": None,
    }


def backtest_identity():
    return {
        "release_id": OTHER,
        "dataset_id": "a" * 64,
        "instrument_id": "TEST:SOURCE_CAPTURE",
        "data_mode": "fixture",
    }


def source_event(relation="research_runs", operation="insert"):
    after = {
        "id": RUN,
        "status": "retry_wait",
        "reason_code": None,
        "attempt": 0,
        "created_at": STAMP,
        "updated_at": STAMP,
        "next_attempt_at": STAMP,
        "lease_until": None,
    }
    context = None
    if relation == "research_runs":
        after.update(research_identity(), observation_id=None, snapshot_id=None)
    elif relation == "backtest_runs":
        after.update(backtest_identity(), report_id=None)
    else:
        after = {
            "run_id": RUN,
            "number": 1,
            "status": "queued",
            "reason_code": None,
            "queued_at": STAMP,
            "started_at": None,
            "finished_at": None,
        }
        context = research_identity() if relation == "research_attempts" else backtest_identity()
    before = None if operation == "insert" else deepcopy(after)
    if before is not None:
        after["status"] = "running"
        if relation.endswith("attempts"):
            after["started_at"] = STAMP
    return {
        "id": 1,
        "contract": CONTRACT,
        "source_relation": relation,
        "run_id": RUN,
        "captured_at": NOW,
        "operation": operation,
        "before": before,
        "after": after,
        "context": context,
    }


@pytest.mark.parametrize(
    "relation", ["research_runs", "research_attempts", "backtest_runs", "backtest_attempts"]
)
@pytest.mark.parametrize("operation", ["insert", "update"])
def test_own_row_and_separate_parent_context(relation, operation):
    value = source_event(relation, operation)
    original = deepcopy(value)
    parsed = validate_source_event(value, capture_started_at=NOW - timedelta(seconds=1))
    assert parsed.source_relation == relation and parsed.operation == operation
    assert value == original
    if relation.endswith("attempts"):
        assert set(value["after"]) == {
            "run_id",
            "number",
            "status",
            "reason_code",
            "queued_at",
            "started_at",
            "finished_at",
        }
        assert not {"status", "reason_code", "attempt", "token"} & set(value["context"])
    else:
        assert parsed.context is None


@pytest.mark.parametrize(
    "reason",
    [
        "INSUFFICIENT_SAMPLES",
        "OBSERVATION_ALREADY_EFFECTIVE",
        "USER_CANCELLED",
        "TASK_REASON_UNRECOGNIZED",
        "SOURCE_TEMPORARILY_UNAVAILABLE",
        None,
    ],
)
def test_reason_is_evidence_not_automatic_failure_or_recovery(reason):
    value = source_event()
    value["after"].update(status="succeeded", reason_code=reason)
    parsed = validate_source_event(value)
    assert parsed.after.reason_code == reason
    assert not hasattr(parsed, "incident_state")


@pytest.mark.parametrize("field", ["request", "environment", "token", "attempt_token", "raw_error"])
@pytest.mark.parametrize("relation", ["research_runs", "research_attempts", "backtest_runs"])
def test_no_arbitrary_payload_is_accepted(field, relation):
    value = source_event(relation)
    value["after"][field] = PRIVATE
    with pytest.raises(ValidationError) as caught:
        validate_source_event(value)
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize("field", ["status", "reason_code", "data_mode", "kind", "job_type"])
def test_unknown_stored_text_is_not_a_closed_value(field):
    value = source_event()
    value["after"][field] = PRIVATE
    with pytest.raises(ValidationError) as caught:
        validate_source_event(value)
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize("field", ["attempt", "number"])
@pytest.mark.parametrize("number", [True, "1", 1.2, -1, 9007199254740992])
def test_counters_do_not_coerce(field, number):
    value = source_event("research_runs" if field == "attempt" else "research_attempts")
    value["after"][field] = number
    with pytest.raises(ValidationError):
        validate_source_event(value)


def test_attempt_zero_is_a_real_run_without_a_fabricated_attempt():
    value = source_event()
    value["after"].update(status="blocked", reason_code="SOURCE_NOT_VERIFIED")
    assert validate_source_event(value).after.attempt == 0
    attempt = source_event("research_attempts")
    attempt["after"]["number"] = 0
    with pytest.raises(ValidationError):
        validate_source_event(attempt)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda x: x.update(contract="platform-task-source/v2"),
        lambda x: x.update(operation="delete"),
        lambda x: x.update(source_relation="simulation_accounts"),
        lambda x: x.update(run_id=OTHER),
        lambda x: x.update(before=deepcopy(x["after"])),
        lambda x: x.update(context=research_identity()),
        lambda x: x["after"].update(updated_at="2026-10-18T08:00:00.000001Z"),
        lambda x: x["after"].update(created_at="2026-10-19T15:00:00+08:00"),
        lambda x: x["after"].update(release_id=OTHER),
    ],
)
def test_invalid_relation_identity_chronology_and_version(mutate):
    value = source_event()
    mutate(value)
    with pytest.raises(ValidationError):
        validate_source_event(value)


def test_update_needs_actual_prior_row_and_change_not_a_noop():
    value = source_event(operation="update")
    value["before"] = None
    with pytest.raises(ValidationError):
        validate_source_event(value)
    value["before"] = deepcopy(value["after"])
    with pytest.raises(ValidationError):
        validate_source_event(value)


def test_parent_is_only_current_capture_identity_not_the_old_run_state():
    value = source_event("research_attempts", "update")
    value["context"].update(status="succeeded")
    with pytest.raises(ValidationError):
        validate_source_event(value)
    value["context"].pop("status")
    value["before"]["number"] = 2
    with pytest.raises(ValidationError):
        validate_source_event(value)


def test_actual_capture_instant_normalizes_postgres_session_zone_without_mutation():
    value = source_event()
    shifted = NOW.astimezone(timezone(timedelta(hours=8)))
    value["captured_at"] = shifted
    assert validate_source_event(value).captured_at == NOW
    assert value["captured_at"] is shifted
    with pytest.raises(ValueError):
        validate_source_event(value, capture_started_at=NOW + timedelta(microseconds=1))


@pytest.mark.parametrize("value", [1, False, "true", None])
def test_capture_singleton_requires_actual_bool(value):
    with pytest.raises(ValidationError):
        TaskSourceCapture(singleton=value, contract=CONTRACT, started_at=NOW)


def test_installation_does_not_claim_a_commit_clock_or_old_history():
    marker = TaskSourceCapture(singleton=True, contract=CONTRACT, started_at=NOW)
    assert set(marker.model_dump()) == {"singleton", "contract", "started_at"}
    assert not hasattr(marker, "committed_at") and not hasattr(marker, "history_complete")
