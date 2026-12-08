"""One stock collection owner; schedule first, source IO outside transactions."""

from dataclasses import replace
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from laicai.market import stock_profile_refresh_v1_contract as previous_refresh
from laicai.market import stock_profiles as storage
from laicai.market.models import Instrument
from laicai.market.providers.stock_profile_transport import StockProfileTransportError
from laicai.market.providers.stock_profile_transport import collect_bounded as collect
from laicai.market.stock_profile_models import StockProfileReceipt
from laicai.market.stock_profile_read_contract import evidence_items
from laicai.market.stock_profile_refresh_contract import (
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
from laicai.market.stock_profile_v3_contract import CONTRACT, INSTRUMENT_ID, admit
from laicai.platform.health import database_health
from laicai.platform.models import PlatformMetadata

LOCK_KEY = (600519, 33)
_OWNED = text(
    "SELECT pg_backend_pid(), current_database(), EXISTS (SELECT 1 FROM pg_locks "
    "WHERE locktype='advisory' AND pid=pg_backend_pid() AND classid=:classid "
    "AND objid=:objid AND objsubid=2 AND mode='ExclusiveLock' AND granted)"
)


def utc_now():
    return datetime.now(UTC)


def _metadata_values(session, keys):
    rows = session.execute(
        select(PlatformMetadata.key, PlatformMetadata.value).where(PlatformMetadata.key.in_(keys))
    ).all()
    values = dict(rows)
    if len(rows) != len(values):
        raise RefreshInvalid()
    return values


def _values(session):
    return _metadata_values(session, KEYS)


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
    admitted = storage._identity(identity)
    if admitted.capabilities["profile"].status == "disabled":
        raise storage.StockProfileStorageRejected("STOCK_PROFILE_DISABLED")


def _record_reference(session, record, *, checked_at, source_contracts):
    if record.receipt_id is None:
        return
    row = session.get(StockProfileReceipt, record.receipt_id)
    if row is None:
        raise RefreshInvalid()
    _, _, batch = storage._validated_receipt(session, row, now=checked_at)
    if (
        batch.contract not in source_contracts
        or row.snapshot_id != record.snapshot_id
        or batch.received_at > record.success
    ):
        raise RefreshInvalid()
    if record.outcome in {"published", "unchanged"} and (
        not record.attempt <= batch.received_at <= record.success
        or any(
            not record.attempt <= item.received_at <= record.success
            for item in evidence_items(batch)
        )
    ):
        raise RefreshInvalid()


def _previous_terminal(session, *, checked_at):
    """Old metadata is immutable evidence, never an excuse to reset unknown work."""
    try:
        record = previous_refresh.decode_record(_metadata_values(session, previous_refresh.KEYS))
        if record is None:
            return
        previous_refresh.project_record(record, checked_at=checked_at, enabled=True)
    except previous_refresh.RefreshInvalid:
        raise RefreshInvalid() from None
    if record.outcome == "in_progress":
        raise RefreshInvalid("STOCK_PROFILE_REFRESH_PREVIOUS_UNCONFIRMED")
    _record_reference(
        session,
        record,
        checked_at=checked_at,
        source_contracts={"stock-profile/v1", "stock-profile/v2"},
    )
    return record


def _validated_state(session, *, checked_at, preparing=False):
    # Validate the current facts, including bad-latest/orphan protection, before
    # interpreting telemetry. No repair, network, autoflush or fallback occurs.
    storage.load_profile(session, INSTRUMENT_ID)
    previous = _previous_terminal(session, checked_at=checked_at)
    if preparing and previous is None:
        latest = storage._latest(session)
        if latest is not None and latest.payload.get("contract") == "stock-profile/v2":
            # A physical old writer without any control record has no proven
            # terminal outcome. GET may remain empty, but never infer success
            # merely to create the new namespace and start source work.
            raise RefreshInvalid("STOCK_PROFILE_REFRESH_PREVIOUS_UNCONFIRMED")
    record = decode_record(_values(session))
    if record is not None:
        project_record(record, checked_at=checked_at, enabled=True)
        _record_reference(session, record, checked_at=checked_at, source_contracts={CONTRACT})
    return record


class _Lease:
    """A stock-specific connection lease, never the ETF collector's lock/state.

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
            raise RefreshInvalid("STOCK_PROFILE_REFRESH_OWNERSHIP_LOST")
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
            raise RefreshInvalid("STOCK_PROFILE_REFRESH_OWNERSHIP_LOST")
        row = self.connection.execute(_OWNED, {"classid": LOCK_KEY[0], "objid": LOCK_KEY[1]}).one()
        if tuple(row) != (self.pid, self.database, True) or type(row[2]) is not bool:
            raise RefreshInvalid("STOCK_PROFILE_REFRESH_OWNERSHIP_LOST")

    def close(self):
        try:
            if self.uncertain:
                raise RefreshInvalid("STOCK_PROFILE_REFRESH_OWNERSHIP_LOST")
            if self.connection.in_transaction():
                self.connection.rollback()
            if self.locked:
                self.assert_owned()
                released = self.connection.scalar(
                    text("SELECT pg_advisory_unlock(:a,:b)"),
                    {"a": LOCK_KEY[0], "b": LOCK_KEY[1]},
                )
                if released is not True:
                    raise RefreshInvalid("STOCK_PROFILE_REFRESH_OWNERSHIP_LOST")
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
            raise RefreshInvalid("STOCK_PROFILE_REFRESH_CLEANUP_FAILED") from None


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
                ),
            )
        lease.assert_owned()
    return {"status": "failed", "reason_code": reason}


def sweep(engine, *, now):
    """One due check shared by the Worker and finite CLI; never an HTTP action."""
    utc_time(now)
    if database_health(engine).status != "ready":
        raise RefreshInvalid("STOCK_PROFILE_REFRESH_DATABASE_NOT_READY")
    with engine.connect() as connection:
        lease = _Lease(connection, engine.url.database)
        source_cleanup_error = None
        try:
            if not lease.acquire():
                return {"status": "busy"}
            with connection.begin():
                lease.assert_owned()
                with Session(connection, autoflush=False) as session, session.begin():
                    previous = _validated_state(session, checked_at=now, preparing=True)
                    if previous is not None and now < previous.next_attempt:
                        return {"status": "not_due"}
                    failures = min(
                        previous.failures + (previous.outcome == "in_progress") if previous else 0,
                        MAX_FAILURES,
                    )
                    record = RefreshRecord(
                        now,
                        None,
                        previous.success if previous else None,
                        now + retry_interval(min(failures + 1, MAX_FAILURES)),
                        failures,
                        "in_progress",
                        "STOCK_PROFILE_REFRESH_IN_PROGRESS",
                        previous.snapshot_id if previous else None,
                        previous.receipt_id if previous else None,
                    )
                    _write(session, record)
                lease.assert_owned()
            try:
                batch = collect()
            except Exception as error:
                if isinstance(error, StockProfileTransportError) and (
                    vars(error).get("code") == "STOCK_PROFILE_CLEANUP_UNCONFIRMED"
                ):
                    source_cleanup_error = error
                    raise
                finished = utc_time(utc_now())
                if finished < now:
                    raise RefreshInvalid("STOCK_PROFILE_REFRESH_CLOCK_INVALID") from None
                reason = (
                    "STOCK_PROFILE_REFRESH_SOURCE_REJECTED"
                    if isinstance(error, StockProfileTransportError)
                    else "STOCK_PROFILE_REFRESH_FAILED"
                )
                return _failure(lease, record, reason, finished)
            finished = utc_time(utc_now())
            if finished < now:
                raise RefreshInvalid("STOCK_PROFILE_REFRESH_CLOCK_INVALID")
            transaction = connection.begin()
            try:
                lease.assert_owned()
                with Session(connection, autoflush=False) as session, session.begin():
                    _catalog(session, locked=True)
                    batch = admit(batch, now=finished)
                    if not now <= batch.received_at <= finished or any(
                        not now <= item.received_at <= finished for item in evidence_items(batch)
                    ):
                        raise RefreshInvalid("STOCK_PROFILE_REFRESH_RECEIPT_INVALID")
                    current = storage.load_profile(session, INSTRUMENT_ID)
                    previous_id = current["profile"]["snapshot_id"] if current["profile"] else None
                    result = storage.publish(session, batch)
                    if result["receipt_created"] is not True:
                        raise RefreshInvalid("STOCK_PROFILE_REFRESH_RECEIPT_INVALID")
                    outcome = "unchanged" if result["snapshot_id"] == previous_id else "published"
                    completed_at = utc_time(utc_now())
                    if completed_at < finished:
                        raise RefreshInvalid("STOCK_PROFILE_REFRESH_CLOCK_INVALID")
                    _write(
                        session,
                        RefreshRecord(
                            now,
                            completed_at,
                            completed_at,
                            completed_at + SUCCESS_INTERVAL,
                            0,
                            outcome,
                            "STOCK_PROFILE_REFRESH_" + outcome.upper(),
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
                    "STOCK_PROFILE_REFRESH_ACCESS_WITHDRAWN"
                    if isinstance(error, storage.StockProfileStorageRejected)
                    and error.code == "STOCK_PROFILE_DISABLED"
                    else "STOCK_PROFILE_REFRESH_FAILED"
                )
                failure_finished = utc_time(utc_now())
                if failure_finished < finished:
                    raise RefreshInvalid("STOCK_PROFILE_REFRESH_CLOCK_INVALID") from None
                return _failure(lease, record, reason, failure_finished)
            transaction.commit()
            return {"status": outcome, **result}
        finally:
            try:
                lease.close()
            except BaseException:
                # A physical-lease cleanup failure cannot erase the original
                # unknown source-child exit. Never follow it with another read.
                if source_cleanup_error is not None:
                    raise source_cleanup_error from None
                raise


def load_status(session, *, checked_at, enabled):
    utc_time(checked_at)
    with session.no_autoflush:
        record = _validated_state(session, checked_at=checked_at)
        return RefreshStatus.model_validate(
            project_record(record, checked_at=checked_at, enabled=enabled)
        )
