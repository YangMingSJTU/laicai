"""One bounded display-only scan; persist scheduling before any external IO."""

from dataclasses import replace
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market.models import Instrument
from laicai.market.profile_contract import INSTRUMENT_ID
from laicai.market.profile_models import FundProfileSnapshot
from laicai.market.profile_refresh_contract import (
    KEYS,
    MAX_FAILURES,
    SUCCESS_INTERVAL,
    RefreshInvalid,
    RefreshRecord,
    RefreshStatus,
    decode_record,
    encode_record,
    project_record,
    retry_interval,
    utc_time,
)
from laicai.market.profiles import ProfileRejected, _batch, _identity, _validated, publish
from laicai.market.providers.sse_profiles import ProfileCollectionRejected
from laicai.market.providers.sse_profiles import collect_bounded as collect
from laicai.platform.health import database_health
from laicai.platform.models import PlatformMetadata

LOCK_KEY = (510300, 32)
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
            .on_conflict_do_update(index_elements=["key"], set_={"value": value})
        )


def _catalog(session, *, locked=False):
    statement = select(Instrument).where(Instrument.id == INSTRUMENT_ID)
    identity = session.scalar(statement.with_for_update() if locked else statement)
    _identity(identity)
    if identity.capabilities.get("profile", {}).get("status") == "disabled":
        raise ProfileRejected("PROFILE_DISABLED")


def _latest(session):
    row = session.scalar(
        select(FundProfileSnapshot)
        .where(FundProfileSnapshot.instrument_id == INSTRUMENT_ID)
        .order_by(FundProfileSnapshot.received_at.desc(), FundProfileSnapshot.id.desc())
        .limit(1)
    )
    return (row, _validated(row)) if row is not None else (None, None)


def _facts(batch):
    value = batch.model_dump(mode="json")
    del value["report"]["received_at"]
    return value


class _Lease:
    """Never reconnect a session lock, or return an uncertain lock to the pool."""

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
            raise RefreshInvalid("PROFILE_REFRESH_OWNERSHIP_LOST")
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
            raise RefreshInvalid("PROFILE_REFRESH_OWNERSHIP_LOST")
        row = self.connection.execute(_OWNED, {"classid": LOCK_KEY[0], "objid": LOCK_KEY[1]}).one()
        if tuple(row) != (self.pid, self.database, True) or type(row[2]) is not bool:
            raise RefreshInvalid("PROFILE_REFRESH_OWNERSHIP_LOST")

    def close(self):
        try:
            if self.uncertain:
                raise RefreshInvalid("PROFILE_REFRESH_OWNERSHIP_LOST")
            if self.connection.in_transaction():
                self.connection.rollback()
            if self.locked:
                self.assert_owned()
                released = self.connection.scalar(
                    text("SELECT pg_advisory_unlock(:a,:b)"), {"a": LOCK_KEY[0], "b": LOCK_KEY[1]}
                )
                if released is not True:
                    raise RefreshInvalid("PROFILE_REFRESH_OWNERSHIP_LOST")
                self.connection.commit()
        except BaseException:
            # Both operations must be attempted independently, even when the
            # pool wrapper fails. Never leak a driver's diagnostic or return a
            # possibly locked original session to a reusable pool connection.
            try:
                self.connection.invalidate()
            except BaseException:
                pass
            try:
                self.driver.close()
            except BaseException:
                pass
            raise RefreshInvalid("PROFILE_REFRESH_CLEANUP_FAILED") from None


def _failure(lease, record, reason, finished):
    connection = lease.connection
    with connection.begin():
        lease.assert_owned()
        with Session(connection) as session, session.begin():
            _write(
                session,
                replace(
                    record,
                    finished=finished,
                    outcome="failed",
                    reason=reason,
                    failures=min(record.failures + 1, MAX_FAILURES),
                ),
            )
        lease.assert_owned()
    return {"status": "failed", "reason_code": reason}


def sweep(engine, *, now):
    utc_time(now)
    if database_health(engine).status != "ready":
        raise RefreshInvalid("PROFILE_REFRESH_DATABASE_NOT_READY")
    with engine.connect() as connection:
        lease = _Lease(connection, engine.url.database)
        try:
            if not lease.acquire():
                return {"status": "busy"}
            with connection.begin():
                lease.assert_owned()
                with Session(connection) as session, session.begin():
                    _catalog(session)
                    previous = decode_record(_values(session))
                    if previous is not None:
                        project_record(previous, checked_at=now, enabled=True)
                        if now < previous.next_attempt:
                            return {"status": "not_due"}
                    failures = min(
                        (previous.failures + (previous.outcome == "in_progress"))
                        if previous
                        else 0,
                        MAX_FAILURES,
                    )
                    record = RefreshRecord(
                        now,
                        None,
                        previous.success if previous else None,
                        now + retry_interval(min(failures + 1, MAX_FAILURES)),
                        failures,
                        "in_progress",
                        "PROFILE_REFRESH_IN_PROGRESS",
                        previous.snapshot_id if previous else None,
                    )
                    _write(session, record)
                lease.assert_owned()
            # No transaction survives the bounded external collection. The same
            # physical DB session owns all later short publication transactions.
            try:
                batch = collect()
            except Exception as error:
                finished = utc_time(utc_now())
                if finished < now:
                    raise RefreshInvalid("PROFILE_REFRESH_CLOCK_INVALID") from None
                reason = (
                    "PROFILE_SOURCE_REJECTED"
                    if isinstance(error, ProfileCollectionRejected)
                    else "PROFILE_REFRESH_FAILED"
                )
                return _failure(lease, record, reason, finished)
            finished = utc_time(utc_now())
            if finished < now:
                raise RefreshInvalid("PROFILE_REFRESH_CLOCK_INVALID")
            transaction = connection.begin()
            try:
                lease.assert_owned()
                with Session(connection) as session, session.begin():
                    _catalog(session, locked=True)
                    batch = _batch(batch)
                    if not now <= batch.report.received_at <= finished:
                        raise RefreshInvalid("PROFILE_REFRESH_RECEIPT_INVALID")
                    row, latest = _latest(session)
                    if latest is not None and _facts(latest) == _facts(batch):
                        result, outcome = {"snapshot_id": row.id, "created": False}, "unchanged"
                    else:
                        if (
                            latest is not None
                            and batch.report.received_at <= latest.report.received_at
                        ):
                            raise RefreshInvalid("PROFILE_REFRESH_RECEIPT_INVALID")
                        result, outcome = publish(session, batch), "published"
                    completed_at = utc_time(utc_now())
                    if completed_at < finished or (
                        latest is not None and latest.report.received_at > completed_at
                    ):
                        raise RefreshInvalid("PROFILE_REFRESH_CLOCK_INVALID")
                    completed = RefreshRecord(
                        now,
                        completed_at,
                        completed_at,
                        completed_at + SUCCESS_INTERVAL,
                        0,
                        outcome,
                        "PROFILE_REFRESH_" + outcome.upper(),
                        result["snapshot_id"],
                    )
                    _write(session, completed)
                lease.assert_owned()
            except Exception as error:
                # Only a confirmed rollback permits a new failed-state write.
                # A COMMIT acknowledgement failure below is never overwritten.
                if transaction.is_active:
                    transaction.rollback()
                reason = (
                    "PROFILE_ACCESS_WITHDRAWN"
                    if isinstance(error, ProfileRejected) and error.code == "PROFILE_DISABLED"
                    else "PROFILE_REFRESH_FAILED"
                )
                return _failure(lease, record, reason, finished)
            transaction.commit()
            return {"status": outcome, **result}
        finally:
            lease.close()


def load_status(session, *, checked_at, enabled):
    with session.no_autoflush:
        configured = session.get_bind().engine.url.database
        if session.scalar(text("SELECT current_database()")) != configured:
            raise RefreshInvalid("PROFILE_REFRESH_DATABASE_MISMATCH")
        _catalog(session)
        record = decode_record(_values(session))
        _latest(session)
        if record is not None and record.snapshot_id is not None:
            row = session.get(FundProfileSnapshot, record.snapshot_id)
            if row is None or _validated(row).report.received_at > record.success:
                raise RefreshInvalid()
        return RefreshStatus.model_validate(
            project_record(record, checked_at=checked_at, enabled=enabled)
        )
