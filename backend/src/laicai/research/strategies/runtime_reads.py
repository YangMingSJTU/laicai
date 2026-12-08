"""Bounded, lock-free preloads for the existing registered runtime projection."""

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import aliased

from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    Observation,
    SnapshotBar,
    StrategyVersion,
)
from laicai.platform.models import PlatformMetadata, ResearchRun
from laicai.research.pipeline import STRATEGY_ID
from laicai.research.strategies import observation_views as views
from laicai.research.strategies.models import StrategyInstance, StrategyReleaseVisibility
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.service import StrategyConflict

MAX_RELEASES = 200
MAX_EVIDENCE_ROWS = 100_000


def _reject():
    raise StrategyConflict("OVERVIEW_EVIDENCE_CAPACITY_EXCEEDED", status=503)


def _bounded(session, query, limit):
    rows = list(session.scalars(query.limit(limit + 1)))
    if len(rows) > limit:
        _reject()
    return rows


def _indexed(rows, key="id"):
    result = {getattr(row, key): row for row in rows}
    if len(result) != len(rows):
        raise StrategyConflict("STRATEGY_STORAGE_INVALID", status=503)
    return result


def _reference_ids(refs, key):
    return {
        value
        for ref in refs
        if isinstance(ref, dict)
        and isinstance(value := ref.get(key), str)
        and 1 <= len(value) <= 64
    }


@dataclass(frozen=True)
class RuntimeReadSet:
    """Absent entries are final absences in this snapshot, never SQL fallbacks."""

    checked_at: datetime
    release_ids: frozenset[str]
    scope: str
    instances: dict
    visibility: dict
    versions: dict
    instruments: dict
    values: dict
    latest: dict
    runs: dict
    snapshots: dict
    calendars: dict
    evidence: dict
    next_calendars: dict

    def check(self, release_id, now):
        if release_id not in self.release_ids or now != self.checked_at:
            raise StrategyConflict("STRATEGY_STORAGE_INVALID", status=503)

    def next_calendar(self, instrument_id):
        return self.next_calendars.get(instrument_id)


def load_runtime_reads(session, releases, *, scope, checked_at):
    """All queries have bounded output; no account rows, locks or source calls."""
    ids = frozenset(row.id for row in releases)
    if len(ids) != len(releases) or len(ids) > MAX_RELEASES:
        _reject()
    if not ids:
        return RuntimeReadSet(checked_at, ids, scope, {}, {}, {}, {}, {}, {}, {}, {}, {}, {}, {})
    identities = {row.id: views.identity(row) for row in releases}
    instruments = {value["instrument_id"] for value in identities.values()}
    instances = _indexed(
        _bounded(
            session, select(StrategyInstance).where(StrategyInstance.release_id.in_(ids)), 200
        ),
        "release_id",
    )
    visibility = _indexed(
        _bounded(
            session,
            select(StrategyReleaseVisibility).where(StrategyReleaseVisibility.release_id.in_(ids)),
            200,
        ),
        "release_id",
    )
    versions = _indexed(
        _bounded(
            session,
            select(StrategyVersion).where(
                StrategyVersion.id.in_({row.strategy_version_id for row in releases})
            ),
            200,
        )
    )
    instrument_rows = _indexed(
        _bounded(session, select(Instrument).where(Instrument.id.in_(instruments)), 200)
    )
    keys = {f"registered_observation_scan.{scope}"}
    for release_id in ids:
        keys.update(views.metadata_keys(release_id).values())
    metadata = list(
        session.execute(
            select(PlatformMetadata.key, PlatformMetadata.value).where(
                PlatformMetadata.key.in_(keys)
            )
        ).all()
    )
    if len(metadata) > 5 * MAX_RELEASES + 1:
        _reject()
    values = dict(metadata)
    ranked = (
        select(
            StrategyObservation,
            func.row_number()
            .over(
                partition_by=StrategyObservation.release_id,
                order_by=(
                    StrategyObservation.decision_date.desc(),
                    StrategyObservation.sequence.desc(),
                ),
            )
            .label("position"),
        )
        .where(StrategyObservation.release_id.in_(ids))
        .subquery()
    )
    latest_alias = aliased(StrategyObservation, ranked)
    latest = _indexed(
        _bounded(session, select(latest_alias).where(ranked.c.position == 1), 200), "release_id"
    )
    run_ids = {
        values[key]
        for release_id in ids
        if isinstance(values.get(key := views.metadata_keys(release_id)["run"]), str)
    }
    runs = _indexed(_bounded(session, select(ResearchRun).where(ResearchRun.id.in_(run_ids)), 200))
    # Read both possibilities. The original runtime decides whether a pointer is
    # admissible and therefore whether the run or latest observation owns refs.
    refs = [row.request for row in runs.values()] + [row.input_refs for row in latest.values()]
    snapshots = _indexed(
        _bounded(
            session,
            select(DataSnapshot).where(DataSnapshot.id.in_(_reference_ids(refs, "snapshot_id"))),
            400,
        )
    )
    calendar_ids = {row.calendar_id for row in snapshots.values()}
    calendars = _indexed(
        _bounded(
            session, select(CalendarSnapshot).where(CalendarSnapshot.id.in_(calendar_ids)), 400
        )
    )
    evidence_rows = list(
        session.execute(
            select(SnapshotBar.snapshot_id, BarRevision.source_evidence)
            .join(BarRevision, SnapshotBar.bar_id == BarRevision.id)
            .where(SnapshotBar.snapshot_id.in_(snapshots), BarRevision.data_mode == "real")
            .limit(MAX_EVIDENCE_ROWS + 1)
        ).all()
    )
    if len(evidence_rows) > MAX_EVIDENCE_ROWS:
        _reject()
    evidence = {}
    for snapshot_id, source in evidence_rows:
        evidence.setdefault(snapshot_id, []).append(source)
    ranked_calendars = (
        select(
            CalendarSnapshot,
            DataSnapshot.instrument_id.label("runtime_instrument_id"),
            func.row_number()
            .over(
                partition_by=DataSnapshot.instrument_id,
                order_by=(Observation.decision_date.desc(), Observation.sequence.desc()),
            )
            .label("position"),
        )
        .join(DataSnapshot, DataSnapshot.calendar_id == CalendarSnapshot.id)
        .join(Observation, Observation.snapshot_id == DataSnapshot.id)
        .join(Instrument, Instrument.id == DataSnapshot.instrument_id)
        .where(
            DataSnapshot.instrument_id.in_(instruments),
            DataSnapshot.data_mode == scope,
            Observation.strategy_version_id == STRATEGY_ID,
            Observation.kind.in_(("formal", "initialization")),
            CalendarSnapshot.venue == Instrument.venue,
            CalendarSnapshot.timezone == Instrument.timezone,
            CalendarSnapshot.data_mode == scope,
            CalendarSnapshot.verified.is_(True),
            CalendarSnapshot.as_of <= checked_at,
        )
        .subquery()
    )
    calendar_alias = aliased(CalendarSnapshot, ranked_calendars)
    calendar_rows = list(
        session.execute(
            select(ranked_calendars.c.runtime_instrument_id, calendar_alias)
            .where(ranked_calendars.c.position == 1)
            .limit(MAX_RELEASES + 1)
        ).all()
    )
    if len(calendar_rows) > MAX_RELEASES:
        _reject()
    return RuntimeReadSet(
        checked_at,
        ids,
        scope,
        instances,
        visibility,
        versions,
        instrument_rows,
        values,
        latest,
        runs,
        snapshots,
        calendars,
        evidence,
        dict(calendar_rows),
    )
