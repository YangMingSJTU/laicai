"""Caller-owned immutable stock cash evidence storage, without financial writes.

Only publication locks the instrument and allocates its ordinal. Reads admit the
physical latest receipt and original first payload, never repair or fall back.
An old registration is reproduced at that original DB clock, not a new TTL.
"""

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from laicai.market.models import Instrument
from laicai.market.stock_cash_evidence_contract import (
    INSTRUMENT_ID,
    StockCashEvidenceBatch,
    StockCashEvidenceRejected,
    admit,
    received_ticks,
    validate_frozen,
)
from laicai.market.stock_cash_evidence_models import MAX_ORDINAL
from laicai.market.stock_cash_evidence_models import StockCashEvidenceReceipt as Receipt
from laicai.market.stock_cash_evidence_models import StockCashEvidenceSnapshot as Snapshot
from laicai.market.stock_profiles import StockProfileStorageRejected
from laicai.market.stock_profiles import _identity as stock_identity

_REASONS = frozenset(
    {
        "TIME_INVALID",
        "DATABASE_IDENTITY_MISMATCH",
        "IDENTITY_MISMATCH",
        "DISABLED",
        "PAYLOAD_INVALID",
        "SNAPSHOT_MISMATCH",
        "RECEIPT_MISMATCH",
        "RECEIPT_ORDER_INVALID",
    }
)


class StockCashEvidenceStorageRejected(ValueError):
    def __init__(self, suffix="PAYLOAD_INVALID"):
        suffix = suffix if type(suffix) is str and suffix in _REASONS else "PAYLOAD_INVALID"
        self.code = "STOCK_CASH_EVIDENCE_" + suffix
        super().__init__(self.code)


def _reject(suffix):
    raise StockCashEvidenceStorageRejected(suffix)


def utc_now():
    return datetime.now(UTC)


def _time(value):
    if type(value) is not datetime or value.utcoffset() is None:
        _reject("TIME_INVALID")
    return value.astimezone(UTC)


def _database(session):
    configured = session.get_bind().engine.url.database
    if (
        type(configured) is not str
        or not configured
        or session.scalar(text("SELECT current_database()")) != configured
    ):
        _reject("DATABASE_IDENTITY_MISMATCH")


def _identity(row):
    # This independent display record grants no distribution/account permission
    # and never changes the existing capability map.
    try:
        stock_identity(row)
    except StockProfileStorageRejected:
        _reject("IDENTITY_MISMATCH")
    if row.capabilities.get("profile", {}).get("status") == "disabled":
        _reject("DISABLED")


def _frozen(value):
    try:
        return validate_frozen(value)
    except StockCashEvidenceRejected:
        _reject("PAYLOAD_INVALID")


def _fields(row, *, receipt, now):
    reason = "RECEIPT_MISMATCH" if receipt else "SNAPSHOT_MISMATCH"
    try:
        batch = validate_frozen(row.payload)
        recorded = _time(row.recorded_at)
        admit(batch, now=recorded)
        if (
            row.id != (batch.receipt_digest if receipt else batch.semantic_digest)
            or row.instrument_id != INSTRUMENT_ID
            or row.started_at != batch.bundle.started_at
            or row.completed_at != batch.bundle.completed_at
            or recorded > now
            or row.payload != batch.model_dump(mode="json")
            or (receipt and row.snapshot_id != batch.semantic_digest)
            or (not receipt and row.first_receipt_id != batch.receipt_digest)
            or (receipt and (type(row.ordinal) is not int or not 1 <= row.ordinal <= MAX_ORDINAL))
        ):
            raise ValueError
        return batch
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        _reject(reason)


def _advances(current, previous):
    return received_ticks(current.bundle.started_at) > received_ticks(previous.bundle.completed_at)


def _triplet(session, row, *, now):
    batch = _fields(row, receipt=True, now=now)
    snapshot = session.get(Snapshot, row.snapshot_id)
    if snapshot is None:
        _reject("SNAPSHOT_MISMATCH")
    original = _fields(snapshot, receipt=False, now=now)
    first = session.get(Receipt, snapshot.first_receipt_id)
    if first is None:
        _reject("RECEIPT_MISMATCH")
    first_batch = _fields(first, receipt=True, now=now)
    if (
        first.snapshot_id != snapshot.id
        or original != first_batch
        or first.payload != snapshot.payload
        or snapshot.started_at != first.started_at
        or snapshot.completed_at != first.completed_at
        or snapshot.recorded_at != first.recorded_at
        or first.ordinal > row.ordinal
        or (first.ordinal == row.ordinal and first.id != row.id)
        or snapshot.recorded_at > row.recorded_at
        or (first.id != row.id and not _advances(batch, original))
    ):
        _reject("RECEIPT_MISMATCH")
    return snapshot, batch


def _validated(session, row, *, now):
    result = _triplet(session, row, now=now)
    if row.ordinal > 1:
        previous = session.scalar(
            select(Receipt).where(
                Receipt.instrument_id == INSTRUMENT_ID, Receipt.ordinal == row.ordinal - 1
            )
        )
        if previous is None:
            _reject("RECEIPT_MISMATCH")
        _, older = _triplet(session, previous, now=now)
        if not _advances(result[1], older) or row.recorded_at <= previous.recorded_at:
            _reject("RECEIPT_ORDER_INVALID")
    return result


def _latest(session):
    return session.scalar(
        select(Receipt)
        .where(Receipt.instrument_id == INSTRUMENT_ID)
        .order_by(Receipt.ordinal.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )


def publish(session, value):
    """Append only; the caller owns commit/rollback and unknown-COMMIT handling."""
    observed = _time(utc_now())
    batch = _frozen(value)
    if received_ticks(batch.bundle.completed_at) > received_ticks(observed):
        _reject("PAYLOAD_INVALID")
    with session.no_autoflush:
        _database(session)
        _identity(
            session.scalar(
                select(Instrument).where(Instrument.id == INSTRUMENT_ID).with_for_update()
            )
        )
        # Another publisher may have committed while this caller waited for
        # the instrument lock. The pre-lock application sample is a source
        # completion bound, not a newer receipt's stored-history check clock.
        checked = _time(session.scalar(text("SELECT clock_timestamp()")))
        if checked < observed:
            _reject("TIME_INVALID")
        latest = _latest(session)
        previous = _validated(session, latest, now=checked)[1] if latest is not None else None
        if latest is None and session.scalar(select(Snapshot.id).limit(1)) is not None:
            _reject("RECEIPT_MISMATCH")
        existing = session.get(Receipt, batch.receipt_digest)
        if existing is not None:
            _validated(session, existing, now=checked)
            if existing.payload != batch.model_dump(mode="json"):
                _reject("RECEIPT_MISMATCH")
            return dict(
                snapshot_id=existing.snapshot_id,
                receipt_id=existing.id,
                snapshot_created=False,
                receipt_created=False,
            )
        recorded = _time(session.scalar(text("SELECT clock_timestamp()")))
        if recorded < checked:
            _reject("TIME_INVALID")
        try:
            admit(batch, now=observed)
            batch = admit(batch, now=recorded)
        except StockCashEvidenceRejected:
            _reject("PAYLOAD_INVALID")
        if latest is not None and (
            not _advances(batch, previous)
            or recorded <= latest.recorded_at
            or latest.ordinal >= MAX_ORDINAL
        ):
            _reject("RECEIPT_ORDER_INVALID")
        snapshot = session.get(Snapshot, batch.semantic_digest)
        created = snapshot is None
        common = dict(
            instrument_id=INSTRUMENT_ID,
            started_at=batch.bundle.started_at,
            completed_at=batch.bundle.completed_at,
            recorded_at=recorded,
            payload=batch.model_dump(mode="json"),
        )
        if created:
            session.execute(
                insert(Snapshot).values(
                    id=batch.semantic_digest, first_receipt_id=batch.receipt_digest, **common
                )
            )
        else:
            first = session.get(Receipt, snapshot.first_receipt_id)
            if first is None:
                _reject("RECEIPT_MISMATCH")
            _validated(session, first, now=recorded)
        session.execute(
            insert(Receipt).values(
                id=batch.receipt_digest,
                snapshot_id=batch.semantic_digest,
                ordinal=1 if latest is None else latest.ordinal + 1,
                **common,
            )
        )
        saved = session.get(Receipt, batch.receipt_digest)
        if saved is None:
            _reject("RECEIPT_MISMATCH")
        _validated(session, saved, now=recorded)
        return dict(
            snapshot_id=batch.semantic_digest,
            receipt_id=batch.receipt_digest,
            snapshot_created=created,
            receipt_created=True,
        )


@dataclass(frozen=True)
class LoadedStockCashEvidence:
    snapshot: Snapshot
    receipt: Receipt
    batch: StockCashEvidenceBatch


def load_evidence(session, instrument_id, *, now=None):
    """Latest physical receipt only; no lock, flush, source call or fallback."""
    if instrument_id != INSTRUMENT_ID:
        _reject("IDENTITY_MISMATCH")
    checked = _time(utc_now() if now is None else now)
    with session.no_autoflush:
        _database(session)
        _identity(session.get(Instrument, instrument_id))
        latest = _latest(session)
        if latest is None:
            if session.scalar(select(Snapshot.id).limit(1)) is not None:
                _reject("RECEIPT_MISMATCH")
            return None
        snapshot, batch = _validated(session, latest, now=checked)
        return LoadedStockCashEvidence(snapshot, latest, batch)
