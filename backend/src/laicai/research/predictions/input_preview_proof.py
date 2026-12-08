"""Pure replay of one original registered publication; no account or writer API."""

from datetime import datetime
from uuid import UUID

from laicai.research.pipeline import CalendarInput, digest
from laicai.research.strategies import observation_contract
from laicai.research.strategies.registered_observation_jobs import (
    RegisteredObservationRequest,
    _latest_window,
)


class ProofRejected(ValueError):
    pass


def _require(condition):
    if not condition:
        raise ProofRejected("REGISTERED_PROOF_INVALID")


def _uuid(value):
    return type(value) is str and str(UUID(value)) == value


def validate(fact, release, snapshot, source, calendar, bars, run, attempt, *, checked_at):
    """Reproduce original generated_at, not a new issuance or current-clock result."""
    try:
        _require(run is not None and attempt is not None)
        request = RegisteredObservationRequest.model_validate(run.request)
        _require(run.request == request.model_dump(mode="json"))
        _require(_uuid(run.id) and _uuid(run.attempt_token) and _uuid(attempt.token))
        _require(
            fact.run_id == run.id == attempt.run_id
            and type(fact.attempt) is int
            and type(run.attempt) is int
            and type(attempt.number) is int
            and type(fact.instance_revision) is int
            and fact.instance_revision > 0
            and fact.attempt >= 1
            and fact.attempt == run.attempt == attempt.number
            and attempt.token == run.attempt_token
            and type(attempt.queue_job_id) is int
            and attempt.queue_job_id > 0
            and run.idempotency_key == request.identity()
            and run.status == attempt.status == "succeeded"
            and run.reason_code == attempt.reason_code == fact.reason_code
            and run.snapshot_id == snapshot.id
            and run.observation_id is None
            and run.lease_until is None
            and run.next_attempt_at is None
        )
        stamps = (
            run.created_at,
            attempt.queued_at,
            attempt.started_at,
            fact.generated_at,
            fact.recorded_at,
            attempt.finished_at,
            run.updated_at,
            checked_at,
        )
        _require(all(isinstance(t, datetime) and t.utcoffset() is not None for t in stamps))
        _require(
            run.created_at
            <= attempt.queued_at
            <= attempt.started_at
            <= fact.generated_at
            <= fact.recorded_at
            == attempt.finished_at
            == run.updated_at
            <= checked_at
        )
        _require(fact.generated_at <= fact.recorded_at < fact.valid_until)
        _require(run.window_start == request.window_start and run.window_end == request.window_end)
        _require(
            request.window_start <= attempt.queued_at <= fact.recorded_at <= request.window_end
        )
        _require(
            run.instrument_id == request.instrument_id == snapshot.instrument_id
            and run.source_id == request.source_id
            and run.decision_date == request.decision_date == snapshot.decision_date
            and run.kind == request.kind == fact.kind
            and run.data_mode == request.data_mode == snapshot.data_mode
        )
        fields = {
            "release_id": release.id,
            "strategy_version_id": release.strategy_version_id,
            "config_hash": release.config_hash,
            "code_hash": release.code_hash,
            "instance_revision": fact.instance_revision,
            "snapshot_id": snapshot.id,
            "source_observation_id": source.id,
            "calendar_snapshot_id": calendar.id,
        }
        _require(all(getattr(request, name) == value for name, value in fields.items()))
        parsed = CalendarInput.model_validate({**calendar.evidence, "sessions": calendar.sessions})
        _require(
            request.calendar_id == parsed.calendar_id
            and request.calendar_evidence_hash == parsed.evidence_hash
            and bars
            and all(
                bar.source_id == request.source_id
                and bar.source_evidence["evidence_hash"] == request.source_evidence_hash
                for bar in bars
            )
        )
        from laicai.research.strategies.schemas import StrategyConfig

        window = _latest_window(
            StrategyConfig.model_validate(release.config), parsed, fact.generated_at
        )
        _require(
            window is not None and all(getattr(request, key) == val for key, val in window.items())
        )
        repeated = observation_contract.prepare_observation(
            release,
            snapshot,
            source,
            calendar,
            bars,
            kind=fact.kind,
            generated_at=fact.generated_at,
        ).values()
        _require(all(getattr(fact, key) == val for key, val in repeated.items()))
        _require(fact.id == digest({"run": run.id, "input": repeated["input_hash"]}))
        return True
    except ProofRejected:
        raise
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        raise ProofRejected("REGISTERED_PROOF_INVALID") from None
