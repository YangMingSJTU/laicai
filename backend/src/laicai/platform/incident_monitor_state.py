"""Serving-API lifetime evidence; not a persisted/global observer lease or health."""

import math
import re
import time
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from threading import RLock
from uuid import uuid4

from laicai.platform import alert_pages
from laicai.platform.incident_contract import digest
from laicai.platform.incident_monitor_schemas import (
    INTERVAL,
    STALE_AFTER,
    IncidentMonitorStatus,
    MonitorAttempt,
    MonitorCommit,
    PublicationResult,
    committed_outcome,
)


class MonitorStateInvalid(ValueError):
    def __init__(self):
        super().__init__("INCIDENT_MONITOR_STATE_UNAVAILABLE")


def utc_now():
    return datetime.now(UTC)


def database_context(session, *, scope="real"):
    if scope not in {"real", "fixture"}:
        raise MonitorStateInvalid()
    return digest(
        {
            "contract": "platform-incident-monitor-database/v1",
            "database": alert_pages.database_identity(session, scope=scope),
        }
    )


def _clock(value):
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise MonitorStateInvalid()
    return value


def _tick(value):
    if type(value) not in {int, float} or not math.isfinite(value) or value < 0:
        raise MonitorStateInvalid()
    return value


@dataclass(frozen=True)
class _Attempt:
    cycle: int
    queued_at: datetime
    queued_tick: float
    started_at: datetime | None = None
    started_tick: float | None = None
    finished_at: datetime | None = None
    finished_tick: float | None = None
    outcome: str = "queued"
    result: PublicationResult | None = None


@dataclass(frozen=True)
class _Publication:
    cycle: int
    confirmed_at: datetime
    result: PublicationResult


class MonitorRuntime:
    """One local controller and immutable replacement snapshots guarded for GET threads.

    Only the controller/executor lifecycle mutates this object. Reading never
    collects sources, publishes incidents, repairs state or inherits another API.
    """

    def __init__(self, engine, *, enabled, clock=utc_now, monotonic=time.monotonic):
        if type(enabled) is not bool:
            raise MonitorStateInvalid()
        self._engine = engine
        self._enabled = enabled
        self._clock = clock
        self._monotonic = monotonic
        self._lock = RLock()
        self._process_started_at = _clock(clock())
        self._process_started_tick = _tick(monotonic())
        self._last_at = self._process_started_at
        self._last_tick = self._process_started_tick
        self._incarnation = digest({"nonce": uuid4().hex})
        self._attempt = None
        self._publication = None
        self._stopping = False
        self._stopped = False
        self._invalid = False

    @property
    def engine(self):
        return self._engine

    @property
    def enabled(self):
        return self._enabled

    def _stamp(self):
        try:
            moment, tick = _clock(self._clock()), _tick(self._monotonic())
            if moment < self._last_at or tick < self._last_tick:
                raise MonitorStateInvalid()
            self._last_at, self._last_tick = moment, tick
            return moment, tick
        except Exception:
            self._invalid = True
            raise MonitorStateInvalid() from None

    def queue(self):
        with self._lock:
            previous = self._attempt
            if (
                not self.enabled
                or self._stopping
                or self._stopped
                or (previous is not None and previous.outcome in {"queued", "running"})
            ):
                raise MonitorStateInvalid()
            cycle = 1 if previous is None else previous.cycle + 1
            if cycle > 9007199254740991:
                self._invalid = True
                raise MonitorStateInvalid()
            moment, tick = self._stamp()
            self._attempt = _Attempt(cycle, moment, tick)
            self._invalid = False  # Only a new valid attempt can replace invalid input.
            return cycle

    def enter(self, cycle):
        with self._lock:
            attempt = self._attempt
            if (
                type(cycle) is not int
                or attempt is None
                or attempt.cycle != cycle
                or attempt.outcome != "queued"
                or self._stopped
            ):
                return False
            try:
                moment, tick = self._stamp()
            except MonitorStateInvalid:
                return False
            # A cancelled queued executor still enters/drains its exact cycle.
            self._attempt = replace(
                attempt, started_at=moment, started_tick=tick, outcome="running"
            )
            return True

    def fail(self, cycle):
        with self._lock:
            attempt = self._attempt
            if (
                type(cycle) is not int
                or attempt is None
                or attempt.cycle != cycle
                or attempt.outcome not in {"queued", "running"}
                or self._stopped
            ):
                return
            try:
                moment, tick = self._stamp()
            except MonitorStateInvalid:
                # The executor is known terminal, but no trustworthy finish clock
                # exists. Keep reads unavailable; never fabricate an entry/finish.
                self._attempt = replace(attempt, outcome="failed")
                return
            self._attempt = replace(
                attempt, finished_at=moment, finished_tick=tick, outcome="failed"
            )

    def finish(self, cycle, result):
        with self._lock:
            attempt = self._attempt
            if (
                type(cycle) is not int
                or attempt is None
                or attempt.cycle != cycle
                or attempt.outcome != "running"
                or self._stopped
            ):
                return False
            try:
                if isinstance(result, PublicationResult):
                    result = result.model_dump()
                receipt = PublicationResult.model_validate(result).model_copy(deep=True)
                moment, tick = self._stamp()
                if receipt.status == "recorded" and not (
                    attempt.started_at <= receipt.source_checked_at <= receipt.recorded_at <= moment
                ):
                    raise MonitorStateInvalid()
            except Exception:
                self.fail(cycle)
                return False
            self._attempt = replace(
                attempt,
                finished_at=moment,
                finished_tick=tick,
                outcome=receipt.status,
                result=receipt,
            )
            if receipt.status == "recorded":
                self._publication = _Publication(cycle, moment, receipt)
            return True

    def stopping(self):
        with self._lock:
            if self.enabled and not self._stopped:
                self._stopping = True

    def stopped(self):
        with self._lock:
            if self._attempt is not None and self._attempt.outcome in {"queued", "running"}:
                self._invalid = True  # An await cancellation is not executor termination.
            self._stopping, self._stopped = False, True

    def read(self, *, scope, database, checked_at=None, monotonic_now=None):
        with self._lock:
            try:
                if (
                    scope not in {"real", "fixture"}
                    or self._invalid
                    or type(database) is not str
                    or re.fullmatch(r"[0-9a-f]{64}", database) is None
                ):
                    raise MonitorStateInvalid()
                now = _clock(self._clock() if checked_at is None else checked_at)
                tick = _tick(self._monotonic() if monotonic_now is None else monotonic_now)
                if now < self._last_at or tick < self._last_tick:
                    raise MonitorStateInvalid()
                attempt, publication = self._attempt, self._publication
                commit = None
                if publication is not None:
                    receipt = publication.result
                    if (
                        receipt.database_context != database
                        or scope not in receipt.scope_results
                        or scope not in receipt.delivery_results
                    ):
                        raise MonitorStateInvalid()
                    commit = MonitorCommit(
                        cycle=publication.cycle,
                        source_checked_at=receipt.source_checked_at,
                        confirmed_at=publication.confirmed_at,
                        source_outcome=receipt.scope_results[scope],
                        delivery_outcome=receipt.delivery_results[scope],
                    )
                projected = None
                anchor, anchor_tick = self._process_started_at, self._process_started_tick
                if attempt is not None:
                    outcome = attempt.outcome
                    if outcome == "recorded":
                        if (
                            attempt.result is None
                            or scope not in attempt.result.scope_results
                            or scope not in attempt.result.delivery_results
                        ):
                            raise MonitorStateInvalid()
                        outcome = committed_outcome(
                            attempt.result.scope_results[scope],
                            attempt.result.delivery_results[scope],
                        )
                    projected = MonitorAttempt(
                        cycle=attempt.cycle,
                        queued_at=attempt.queued_at,
                        started_at=attempt.started_at,
                        finished_at=attempt.finished_at,
                        outcome=outcome,
                    )
                    if attempt.finished_at is not None:
                        anchor, anchor_tick = attempt.finished_at, attempt.finished_tick
                    elif attempt.started_at is not None:
                        anchor, anchor_tick = attempt.started_at, attempt.started_tick
                    else:
                        anchor, anchor_tick = attempt.queued_at, attempt.queued_tick
                age = max((now - anchor).total_seconds(), tick - anchor_tick)
                if age < 0:
                    raise MonitorStateInvalid()
                if not self.enabled:
                    state = "disabled"
                elif self._stopped:
                    state = "stopped"
                elif self._stopping:
                    state = "stopping"
                else:
                    state = projected.outcome if projected else "starting"
                ttl_micros = int(INTERVAL.total_seconds() * 1_000_000)
                if state not in {"disabled", "stopped", "stopping"}:
                    remaining = math.floor((STALE_AFTER.total_seconds() - age) * 1_000_000)
                    if remaining <= 0:
                        state = "late"
                    else:
                        ttl_micros = min(ttl_micros, remaining)
                return IncidentMonitorStatus(
                    contract="platform-incident-monitor/v2",
                    scope=scope,
                    authority="serving_api",
                    observer_context=digest(
                        {
                            "contract": "platform-incident-monitor-observer/v1",
                            "incarnation": self._incarnation,
                            "database": database,
                            "scope": scope,
                        }
                    ),
                    history_complete=False,
                    checked_at=now,
                    valid_until=now + timedelta(microseconds=ttl_micros),
                    interval_seconds=60,
                    stale_after_seconds=180,
                    process_started_at=self._process_started_at,
                    enabled=self.enabled,
                    state=state,
                    attempt=projected,
                    last_commit=commit,
                )
            except Exception:
                raise MonitorStateInvalid() from None
