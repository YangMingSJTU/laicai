"""One cash-source owner, durable unresolved-attempt hold, atomic receipt/schedule."""

import sys
from dataclasses import replace
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market import fund_cash_recovery as recovery
from laicai.market import fund_cash_recovery_store as recovery_store
from laicai.market import fund_cash_sources as storage
from laicai.market.fund_cash_refresh_contract import (
    KEYS,
    MAX_FAILURES,
    RefreshInvalid,
    RefreshRecord,
    RefreshStatusV2,
    decode_record,
    encode_record,
    next_check_at,
    project_record,
    project_status_v2,
    retry_interval,
    utc_time,
)
from laicai.market.fund_cash_source_contract import admit, assemble, received_ticks
from laicai.market.fund_cash_source_models import FundCashSourceReceipt
from laicai.market.fund_cash_sources import INSTRUMENT_ID
from laicai.market.models import Instrument
from laicai.platform.health import database_health
from laicai.platform.models import PlatformMetadata

LOCK_KEY = (510300, 41)
_OWNED = text(
    "SELECT pg_backend_pid(), current_database(), EXISTS (SELECT 1 FROM pg_locks "
    "WHERE locktype='advisory' AND pid=pg_backend_pid() AND classid=:classid "
    "AND objid=:objid AND objsubid=2 AND mode='ExclusiveLock' AND granted)"
)


def utc_now():
    return datetime.now(UTC)


def _values(session):
    rows = session.execute(
        select(PlatformMetadata.key, PlatformMetadata.value).where(PlatformMetadata.key.in_(KEYS))
    ).all()
    values = dict(rows)
    if len(rows) != len(values):
        raise RefreshInvalid()
    return values


def _write(session, record):
    for key, value in encode_record(record).items():
        session.execute(
            insert(PlatformMetadata)
            .values(key=key, value=value)
            .on_conflict_do_update(
                index_elements=["key"],
                set_={"value": value},
            )
        )


def _catalog(session, *, locked=False):
    storage._database(session)
    statement = select(Instrument).where(Instrument.id == INSTRUMENT_ID)
    identity = session.scalar(statement.with_for_update() if locked else statement)
    storage._identity(identity)


def _validated_state(session, *, checked_at):
    # Validate the current facts, including bad-latest/orphan protection, before
    # interpreting telemetry. No repair, network, autoflush or fallback occurs.
    storage.load_source(session, INSTRUMENT_ID, now=checked_at)
    record = decode_record(_values(session))
    if record is not None:
        project_record(record, checked_at=checked_at, enabled=True)
        if record.receipt_id is not None:
            row = session.get(FundCashSourceReceipt, record.receipt_id)
            if row is None:
                raise RefreshInvalid()
            _, batch = storage._validated(session, row, now=record.success)
            if row.snapshot_id != record.snapshot_id:
                raise RefreshInvalid()
            if record.outcome in {"published", "unchanged"} and not (
                received_ticks(record.attempt)
                <= received_ticks(batch.bundle.started_at)
                <= received_ticks(batch.bundle.completed_at)
                <= received_ticks(storage._time(row.recorded_at))
                <= received_ticks(record.success)
            ):
                raise RefreshInvalid()
    return record


class _Lease:
    """A cash-source-specific physical connection lease.

    Matches the proven physical-session ownership protocol without changing the
    already accepted fund collector or introducing a generic job framework.
    """

    def __init__(self, connection, database):
        self.connection, self.database = connection, database
        self.driver = connection.connection.driver_connection
        self.pid = None
        self.locked = False
        self.uncertain = True

    def acquire(self):
        row = self.connection.execute(
            text("SELECT pg_backend_pid(), current_database(), pg_try_advisory_lock(:a,:b)"),
            {"a": LOCK_KEY[0], "b": LOCK_KEY[1]},
        ).one()
        self.connection.commit()
        if type(row[0]) is not int or row[1] != self.database or type(row[2]) is not bool:
            raise RefreshInvalid("FUND_CASH_REFRESH_OWNERSHIP_LOST")
        self.pid, self.locked = row[0], row[2]
        self.uncertain = False
        return self.locked

    def assert_owned(self):
        if (
            self.connection.invalidated
            or self.connection.closed
            or self.driver.closed
            or self.driver.broken
            or self.connection.connection.driver_connection is not self.driver
        ):
            raise RefreshInvalid("FUND_CASH_REFRESH_OWNERSHIP_LOST")
        row = self.connection.execute(_OWNED, {"classid": LOCK_KEY[0], "objid": LOCK_KEY[1]}).one()
        if tuple(row) != (self.pid, self.database, True) or type(row[2]) is not bool:
            raise RefreshInvalid("FUND_CASH_REFRESH_OWNERSHIP_LOST")

    def close(self):
        try:
            if self.uncertain:
                raise RefreshInvalid("FUND_CASH_REFRESH_OWNERSHIP_LOST")
            if self.connection.in_transaction():
                self.connection.rollback()
            if self.locked:
                self.assert_owned()
                released = self.connection.scalar(
                    text("SELECT pg_advisory_unlock(:a,:b)"),
                    {"a": LOCK_KEY[0], "b": LOCK_KEY[1]},
                )
                if released is not True:
                    raise RefreshInvalid("FUND_CASH_REFRESH_OWNERSHIP_LOST")
                self.connection.commit()
        except BaseException:
            try:
                self.connection.invalidate()
            except BaseException:
                pass
            try:
                self.driver.close()
            except BaseException:
                pass
            raise RefreshInvalid("FUND_CASH_REFRESH_CLEANUP_FAILED") from None


def _failure(lease, record, reason, finished):
    with lease.connection.begin():
        lease.assert_owned()
        with Session(lease.connection, autoflush=False) as session, session.begin():
            _write(
                session,
                replace(
                    record,
                    finished=finished,
                    outcome="failed",
                    reason=reason,
                    failures=min(record.failures + 1, MAX_FAILURES),
                    next_attempt=finished + retry_interval(min(record.failures + 1, MAX_FAILURES)),
                ),
            )
        lease.assert_owned()
    return {"status": "failed", "reason_code": reason}


def sweep(engine, *, now, collect=None):
    """One due check shared by the Worker and finite CLI; never an HTTP action."""
    utc_time(now)
    if database_health(engine).status != "ready":
        raise RefreshInvalid("FUND_CASH_REFRESH_DATABASE_NOT_READY")
    connection = engine.connect()
    lease = None
    prepared = None
    source_cleanup_error = None
    try:
        lease = _Lease(connection, engine.url.database)
        if not lease.acquire():
            return {"status": "busy"}
        with connection.begin():
            lease.assert_owned()
            with Session(connection, autoflush=False) as session, session.begin():
                _catalog(session, locked=True)
                previous = _validated_state(session, checked_at=now)
                if previous is not None:
                    if previous.outcome != "in_progress" and now < previous.next_attempt:
                        return {"status": "not_due"}
                failures = previous.failures if previous else 0
                record = RefreshRecord(
                    now,
                    None,
                    previous.success if previous else None,
                    None,
                    failures,
                    "in_progress",
                    "FUND_CASH_REFRESH_IN_PROGRESS",
                    previous.snapshot_id if previous else None,
                    previous.receipt_id if previous else None,
                )
                prepared = recovery.prepare_attempt(session, previous, record, now=now)
                if prepared.status is not None:
                    return {"status": prepared.status}
                _write(session, record)
            lease.assert_owned()
        # The committed in_progress record has no automatic retry time. A
        # parent crash/unknown child exit remains blocked across restarts.
        # Runtime-only dispatch: GET never calls a provider or launches a child.
        try:
            if collect is None:
                from laicai.market.providers.sse_fund_cash_collection import collect_bounded

                bundle = collect_bounded(guard=prepared.guard)
            else:
                bundle = collect()
        except Exception as error:
            from laicai.market.providers.sse_fund_cash_collection import (
                CollectionCleanupUnconfirmed,
                CollectionRejected,
            )

            if isinstance(error, CollectionCleanupUnconfirmed):
                source_cleanup_error = error
                raise
            finished = utc_time(utc_now())
            if finished < now:
                raise RefreshInvalid("FUND_CASH_REFRESH_CLOCK_INVALID") from None
            reason = (
                "FUND_CASH_REFRESH_SOURCE_REJECTED"
                if isinstance(error, CollectionRejected)
                else "FUND_CASH_REFRESH_FAILED"
            )
            return _failure(lease, record, reason, finished)
        finished = utc_time(utc_now())
        if finished < now:
            raise RefreshInvalid("FUND_CASH_REFRESH_CLOCK_INVALID")
        transaction = connection.begin()
        try:
            lease.assert_owned()
            with Session(connection, autoflush=False) as session, session.begin():
                _catalog(session, locked=True)
                batch = admit(assemble(bundle), now=finished)
                if not (
                    received_ticks(now)
                    <= received_ticks(batch.bundle.started_at)
                    <= received_ticks(batch.bundle.completed_at)
                    <= received_ticks(finished)
                ):
                    raise RefreshInvalid("FUND_CASH_REFRESH_RECEIPT_INVALID")
                current = storage.load_source(session, INSTRUMENT_ID, now=finished)
                previous_id = current.snapshot.id if current is not None else None
                result = storage.publish(session, batch)
                if result["receipt_created"] is not True:
                    raise RefreshInvalid("FUND_CASH_REFRESH_RECEIPT_INVALID")
                outcome = "unchanged" if result["snapshot_id"] == previous_id else "published"
                completed_at = utc_time(utc_now())
                registered = session.get(FundCashSourceReceipt, result["receipt_id"])
                if (
                    completed_at < finished
                    or registered is None
                    or storage._time(registered.recorded_at) > completed_at
                ):
                    raise RefreshInvalid("FUND_CASH_REFRESH_CLOCK_INVALID")
                _write(
                    session,
                    RefreshRecord(
                        now,
                        completed_at,
                        completed_at,
                        next_check_at(completed_at),
                        0,
                        outcome,
                        "FUND_CASH_REFRESH_" + outcome.upper(),
                        result["snapshot_id"],
                        result["receipt_id"],
                    ),
                )
            lease.assert_owned()
        except Exception as error:
            # Only a confirmed rollback allows a new failure write. Never
            # overwrite a COMMIT whose acknowledgement is unknown below.
            if transaction.is_active:
                transaction.rollback()
            reason = (
                "FUND_CASH_REFRESH_ACCESS_WITHDRAWN"
                if isinstance(error, storage.FundCashSourceStorageRejected)
                and error.code == "FUND_CASH_SOURCE_DISABLED"
                else "FUND_CASH_REFRESH_FAILED"
            )
            failure_finished = utc_time(utc_now())
            if failure_finished < finished:
                raise RefreshInvalid("FUND_CASH_REFRESH_CLOCK_INVALID") from None
            return _failure(lease, record, reason, failure_finished)
        transaction.commit()
        return {"status": outcome, **result}
    finally:
        original_error = sys.exception()
        cleanup_error = None
        try:
            if prepared is not None:
                prepared.close()
        except BaseException as error:
            cleanup_error = error
        try:
            if lease is not None:
                lease.close()
        except BaseException as error:
            if cleanup_error is None:
                cleanup_error = error
        try:
            connection.close()
        except BaseException as error:
            if cleanup_error is None:
                cleanup_error = error
        if source_cleanup_error is not None:
            # Neither lease nor SQLAlchemy connection cleanup may replace the
            # same original unconfirmed source handle/exception.
            raise source_cleanup_error from None
        if cleanup_error is not None:
            if original_error is not None:
                raise original_error from None
            raise cleanup_error from None


def load_status(session, *, checked_at, enabled):
    utc_time(checked_at)
    with session.no_autoflush:
        record = _validated_state(session, checked_at=checked_at)
        projection = recovery_store.load_read_projection(session, now=checked_at)
        return RefreshStatusV2.model_validate(
            project_status_v2(
                record,
                checked_at=checked_at,
                enabled=enabled,
                current_started=projection.current.started,
                last_request=projection.last_request,
            )
        )
