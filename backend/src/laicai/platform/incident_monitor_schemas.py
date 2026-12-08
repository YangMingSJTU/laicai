"""Current serving-API sampling evidence, separate from source/incident history."""

from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictBool, StrictInt, field_validator, model_validator

from laicai.platform.alert_schemas import Identifier, PublicModel, Scope

Cycle = Annotated[StrictInt, Field(ge=1, le=9007199254740991)]
SourceOutcome = Literal["sampled", "unavailable"]
DeliveryOutcome = Literal["no_pending", "pending"]
AttemptOutcome = Literal[
    "queued", "running", "recorded", "source_unavailable", "delivery_pending", "busy", "failed"
]
MonitorState = Literal[
    "disabled",
    "starting",
    "queued",
    "running",
    "recorded",
    "source_unavailable",
    "delivery_pending",
    "busy",
    "failed",
    "stopping",
    "stopped",
    "late",
]
INTERVAL = timedelta(seconds=60)
STALE_AFTER = timedelta(seconds=180)


def committed_outcome(source: SourceOutcome, delivery: DeliveryOutcome):
    """A primary label never replaces either preserved, scope-specific axis."""
    if source == "unavailable":
        return "source_unavailable"
    return "delivery_pending" if delivery == "pending" else "recorded"


class MonitorModel(PublicModel):
    @field_validator("*", mode="after")
    @classmethod
    def utc_clocks(cls, value):
        if isinstance(value, datetime) and value.utcoffset() != timedelta(0):
            raise ValueError("Sampling clocks must be UTC")
        return value


class PublicationResult(MonitorModel):
    """Private return value; recorded means the transaction confirmed its commit."""

    contract: Literal["platform-incident-publication/v2"]
    status: Literal["busy", "recorded"]
    database_context: Identifier | None
    source_checked_at: AwareDatetime | None
    recorded_at: AwareDatetime | None
    scope_results: dict[Scope, SourceOutcome]
    delivery_results: dict[Scope, DeliveryOutcome]
    observations: Annotated[StrictInt, Field(ge=0, le=9007199254740991)]

    @model_validator(mode="after")
    def confirmed_result(self):
        if self.status == "busy":
            if (
                self.database_context is not None
                or self.source_checked_at is not None
                or self.recorded_at is not None
                or self.scope_results
                or self.delivery_results
                or self.observations != 0
            ):
                raise ValueError("Contention proves no source sample or confirmed publication")
        elif (
            self.database_context is None
            or self.source_checked_at is None
            or self.recorded_at is None
            or self.source_checked_at > self.recorded_at
            or set(self.scope_results) not in ({"real"}, {"real", "fixture"})
            or set(self.delivery_results) != set(self.scope_results)
        ):
            raise ValueError("A returned publication retains exact scoped collection outcomes")
        return self


class MonitorAttempt(MonitorModel):
    cycle: Cycle
    queued_at: AwareDatetime
    started_at: AwareDatetime | None
    finished_at: AwareDatetime | None
    outcome: AttemptOutcome

    @model_validator(mode="after")
    def actual_lifecycle(self):
        if self.started_at is not None and self.started_at < self.queued_at:
            raise ValueError("Executor entry cannot precede its actual enqueue")
        if self.outcome == "queued":
            if self.started_at is not None or self.finished_at is not None:
                raise ValueError("A queued call has not entered its executor")
        elif self.outcome == "running":
            if self.started_at is None or self.finished_at is not None:
                raise ValueError("Running requires actual executor entry")
        elif self.outcome == "failed":
            if self.finished_at is None or self.finished_at < (self.started_at or self.queued_at):
                raise ValueError("A rejected executor may fail without an invented entry")
        elif (
            self.started_at is None
            or self.finished_at is None
            or self.finished_at < self.started_at
        ):
            raise ValueError("A completed attempt needs actual ordered start/return clocks")
        return self


class MonitorCommit(MonitorModel):
    cycle: Cycle
    source_checked_at: AwareDatetime
    confirmed_at: AwareDatetime
    source_outcome: SourceOutcome
    delivery_outcome: DeliveryOutcome

    @model_validator(mode="after")
    def ordered_commit(self):
        if self.source_checked_at > self.confirmed_at:
            raise ValueError("Source sampling precedes observed commit confirmation")
        return self


class IncidentMonitorStatus(MonitorModel):
    contract: Literal["platform-incident-monitor/v2"]
    scope: Scope
    authority: Literal["serving_api"]
    observer_context: Identifier
    history_complete: Literal[False]
    checked_at: AwareDatetime
    valid_until: AwareDatetime
    interval_seconds: Literal[60]
    stale_after_seconds: Literal[180]
    process_started_at: AwareDatetime
    enabled: StrictBool
    state: MonitorState
    attempt: MonitorAttempt | None
    last_commit: MonitorCommit | None

    @field_validator("interval_seconds", "stale_after_seconds", mode="before")
    @classmethod
    def integer_constants(cls, value):
        if type(value) is not int:
            raise ValueError("Sampling intervals are exact integer seconds")
        return value

    @field_validator("history_complete", mode="before")
    @classmethod
    def incomplete_history(cls, value):
        if value is not False:
            raise ValueError("Process-local operational state is not complete history")
        return value

    @model_validator(mode="after")
    def truthful_current_scope(self):
        if (
            self.process_started_at > self.checked_at
            or not self.checked_at < self.valid_until <= self.checked_at + INTERVAL
            or (not self.enabled and (self.state != "disabled" or self.attempt or self.last_commit))
            or (self.enabled and self.state == "disabled")
        ):
            raise ValueError("API-local sampling state requires a bounded current observation")
        attempt, commit = self.attempt, self.last_commit
        if attempt is not None and (
            attempt.queued_at < self.process_started_at
            or any(
                moment > self.checked_at
                for moment in (
                    attempt.queued_at,
                    *([attempt.started_at] if attempt.started_at is not None else []),
                    *([attempt.finished_at] if attempt.finished_at is not None else []),
                )
            )
        ):
            raise ValueError("Attempt clocks cannot be future observations")
        if commit is not None and (
            attempt is None
            or commit.cycle > attempt.cycle
            or commit.source_checked_at < self.process_started_at
            or commit.confirmed_at > self.checked_at
            or (
                commit.cycle == attempt.cycle
                and (
                    attempt.outcome not in {"recorded", "source_unavailable", "delivery_pending"}
                    or commit.confirmed_at != attempt.finished_at
                    or commit.source_checked_at < attempt.started_at
                )
            )
        ):
            raise ValueError("Confirmed publication is scoped and cannot borrow a later cycle")
        if (
            attempt is not None
            and attempt.outcome in {"recorded", "source_unavailable", "delivery_pending"}
            and (
                commit is None
                or commit.cycle != attempt.cycle
                or attempt.outcome
                != committed_outcome(commit.source_outcome, commit.delivery_outcome)
            )
        ):
            raise ValueError("Returned publication and source outcome are different evidence")
        if self.enabled:
            if self.state == "starting" and (attempt is not None or commit is not None):
                raise ValueError("A newly started observer has no inherited samples")
            if self.state not in {"starting", "late", "stopping", "stopped"} and (
                attempt is None or self.state != attempt.outcome
            ):
                raise ValueError("Current state must describe this API's actual latest attempt")
            if (
                self.state == "stopped"
                and attempt is not None
                and attempt.outcome in {"queued", "running"}
            ):
                raise ValueError("Stopping an await does not prove its executor stopped")
            if self.state not in {"late", "stopping", "stopped"}:
                anchor = (
                    (attempt.finished_at or attempt.started_at or attempt.queued_at)
                    if attempt is not None
                    else self.process_started_at
                )
                if (
                    self.checked_at >= anchor + STALE_AFTER
                    or self.valid_until > anchor + STALE_AFTER
                ):
                    raise ValueError("A current display cannot extend the stale boundary")
        return self
