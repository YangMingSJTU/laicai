"""Read one retained collection receipt and its complete original calendar.

No source request, latest selection, lock, autoflush, queue or financial approval.
The owned RR/read-only transaction, Session and engine must all finish first.
"""

import json
import logging
import re
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.market import calendar_receipt_contract as contract
from laicai.market import collection
from laicai.market.calendar_receipt_models import MarketCalendarCollectionReceipt as Receipt
from laicai.market.calendar_receipt_store import admit_stored_receipt
from laicai.market.calendar_receipt_target import TargetRejected, validate_target
from laicai.market.calendar_receipt_target import connection_identity as _identity
from laicai.market.models import CalendarSnapshot
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.local_control import dispose_checked

_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_TRANSACTION = text(
    "SELECT current_setting('transaction_read_only'),current_setting('transaction_isolation')"
)
_CODES = frozenset(
    "CALENDAR_RECEIPT_" + suffix
    for suffix in (
        "INPUT_REJECTED",
        "CONFIGURATION_REJECTED",
        "NOT_FOUND",
        "READ_UNCONFIRMED",
        "CLEANUP_UNCONFIRMED",
    )
)


class ReadRejected(ValueError):
    def __init__(self, code="CALENDAR_RECEIPT_READ_UNCONFIRMED"):
        self.code = (
            code if type(code) is str and code in _CODES else "CALENDAR_RECEIPT_READ_UNCONFIRMED"
        )
        super().__init__(self.code)


def _require(value, code="CALENDAR_RECEIPT_READ_UNCONFIRMED"):
    if not value:
        raise ReadRejected(code)


def _now():
    return datetime.now(UTC)


def _utc(value):
    _require(type(value) is datetime and value.utcoffset() is not None)
    return value.astimezone(UTC).isoformat(timespec="microseconds")


class _PoolFailureWitness(logging.Handler):
    """Observe only a boolean for this owned pool's complete lifecycle."""

    def __init__(self):
        super().__init__(level=logging.ERROR)
        self.failed = False
        self.logger = None
        self.attached = False

    def emit(self, _record):
        self.failed = True

    def attach(self, engine):
        logger = engine.pool.logger
        self.logger = getattr(logger, "logger", logger)
        _require(isinstance(self.logger, logging.Logger), "CALENDAR_RECEIPT_CLEANUP_UNCONFIRMED")
        # Removal remains mandatory even if an injected addHandler appends then raises.
        self.attached = True
        self.logger.addHandler(self)
        _require(self in self.logger.handlers, "CALENDAR_RECEIPT_CLEANUP_UNCONFIRMED")

    def finish(self):
        confirmed = self.attached and not self.failed
        try:
            if self.attached:
                self.logger.removeHandler(self)
                confirmed = confirmed and self not in self.logger.handlers
        except BaseException:
            confirmed = False
        finally:
            self.attached = False
            try:
                self.close()
            except BaseException:
                confirmed = False
        return confirmed and not self.failed


def _exact(session, receipt_id, identity):
    row = (
        session.execute(select(Receipt.__table__).where(Receipt.id == receipt_id))
        .mappings()
        .one_or_none()
    )
    _require(row is not None, "CALENDAR_RECEIPT_NOT_FOUND")
    _require(
        type(row["calendar_snapshot_id"]) is str and _HASH.fullmatch(row["calendar_snapshot_id"])
    )
    calendar_row = (
        session.execute(
            select(CalendarSnapshot.__table__).where(
                CalendarSnapshot.id == row["calendar_snapshot_id"]
            )
        )
        .mappings()
        .one_or_none()
    )
    checked = _now()
    capture = admit_stored_receipt(row, calendar_row, checked_at=checked)
    _require(row["id"] == receipt_id)
    calendar = dict(calendar_row)
    calendar["covered_start"] = calendar["covered_start"].isoformat()
    calendar["covered_end"] = calendar["covered_end"].isoformat()
    calendar["as_of"] = _utc(calendar["as_of"])
    # JSON-native copies detach all original nested columns from the driver.
    calendar = json.loads(contract.canonical_bytes(calendar))
    return {
        "contract": "calendar-collection-receipt-read/v1",
        "purpose": "retained_collection_evidence_only",
        "financial_use": "not_approved_by_receipt",
        "current_collection_approval_reason": collection._approval_reason(),
        "database_identity": identity,
        "checked_at": _utc(checked),
        "receipt": {
            "id": row["id"],
            "calendar_snapshot_id": row["calendar_snapshot_id"],
            "registered_at": _utc(row["registered_at"]),
            "registered_at_semantics": "database_insert_clock_not_commit_timestamp",
            "payload": contract.capture_payload(capture),
        },
        "calendar": calendar,
    }


def _owned_read(settings, receipt_id):
    try:
        target = validate_target(settings)
    except TargetRejected:
        raise ReadRejected("CALENDAR_RECEIPT_CONFIGURATION_REJECTED") from None
    started = _now()
    engine = value = primary = witness = None

    def retain(error):
        nonlocal primary
        if primary is None:
            primary = (
                error
                if isinstance(error, (ReadRejected, KeyboardInterrupt, SystemExit))
                else ReadRejected()
            )

    try:
        engine = create_database_engine(settings)
        witness = _PoolFailureWitness()
        witness.attach(engine)
        with engine.connect() as connection, connection.begin():
            try:
                connection.execute(
                    text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                )
                connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
                _require(tuple(connection.execute(_TRANSACTION).one()) == ("on", "repeatable read"))
                _require(
                    connection.execute(text("SELECT version_num FROM public.alembic_version"))
                    .scalars()
                    .all()
                    == [SCHEMA_REVISION]
                )
                present = connection.execute(
                    text(
                        "SELECT to_regclass('public.market_calendar_collection_receipts') "
                        "IS NOT NULL"
                    )
                ).scalar_one()
                _require(type(present) is bool and present)
                identity = _identity(connection, target)
                with Session(bind=connection, autoflush=False) as session, session.no_autoflush:
                    try:
                        value = (
                            {"database_identity": identity}
                            if receipt_id is None
                            else _exact(session, receipt_id, identity)
                        )
                    except BaseException as error:
                        retain(error)
                        raise
                _require(_identity(connection, target) == identity)
            except BaseException as error:
                retain(error)
                raise
    except BaseException as error:
        retain(error)
    finally:
        if engine is not None:
            try:
                cleaned = dispose_checked(engine) is True
            except BaseException:
                cleaned = False
            try:
                observed = witness is not None and witness.finish() is True
            except BaseException:
                observed = False
            cleaned = cleaned and observed
            if not cleaned and primary is None:
                primary = ReadRejected("CALENDAR_RECEIPT_CLEANUP_UNCONFIRMED")
    if primary is not None:
        raise primary from None
    _require(value is not None)
    value["read_started_at"], value["read_completed_at"] = _utc(started), _utc(_now())
    return value


def preflight_target(settings):
    """Confirm the current schema/table and actual target before source capture."""
    return _owned_read(settings, None)["database_identity"]


def read_receipt(settings, *, receipt_id):
    if type(receipt_id) is not str or _HASH.fullmatch(receipt_id) is None:
        raise ReadRejected("CALENDAR_RECEIPT_INPUT_REJECTED")
    return _owned_read(settings, receipt_id)
