"""Caller-owned append-only publication and SELECT-only fixed query reads.

Neither the profile's seven-source history nor catalog/financial permissions
are changed. Frozen validation uses the original real registration timestamp;
only a genuinely new receipt is admitted with the actual clock after locking.
"""

import re
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from laicai.market.models import Instrument
from laicai.market.stock_distribution_query_contract import (
    INSTRUMENT_ID,
    StockDistributionQueryRejected,
    admit,
    validate_frozen,
)
from laicai.market.stock_distribution_query_models import (
    StockDistributionQueryReceipt,
    StockDistributionQuerySnapshot,
)

MAX_ORDINAL = 9_223_372_036_854_775_807
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)


class StockDistributionQueryStorageRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(reason):
    raise StockDistributionQueryStorageRejected("STOCK_DISTRIBUTION_QUERY_" + reason)


def utc_now():
    return datetime.now(UTC)


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        _reject("TIME_INVALID")
    return value.astimezone(UTC)


def _database(session):
    configured = session.get_bind().engine.url.database
    if (
        type(configured) is not str
        or session.scalar(text("SELECT current_database()")) != configured
    ):
        _reject("DATABASE_IDENTITY_MISMATCH")


def _identity(row):
    # Display access follows the existing profile withdrawal gate, never the
    # disabled financial distributions capability or an automatic Worker gate.
    from laicai.market.stock_profiles import (
        StockProfileStorageRejected,
    )
    from laicai.market.stock_profiles import (
        _identity as profile_identity,
    )

    try:
        checked = profile_identity(row)
    except StockProfileStorageRejected:
        _reject("IDENTITY_MISMATCH")
    if checked.capabilities["profile"].status == "disabled":
        _reject("DISABLED")
    return checked


def _frozen(value):
    try:
        return validate_frozen(value)
    except StockDistributionQueryRejected:
        _reject("PAYLOAD_INVALID")


def _fields(row, *, receipt, now):
    reason = "RECEIPT_MISMATCH" if receipt else "SNAPSHOT_MISMATCH"
    try:
        batch = _frozen(row.payload)
        recorded = _time(row.recorded_at)
        # Replay ORIGINAL admission, not now=completed_at and not current-time
        # freshness. This proves a stored fact was registered while admissible.
        admit(batch, now=recorded)
        if (
            row.id != (batch.receipt_digest if receipt else batch.semantic_digest)
            or row.instrument_id != batch.instrument_id
            or row.started_at != batch.started_at
            or row.completed_at != batch.completed_at
            or row.payload != batch.model_dump(mode="json")
            or recorded > now
            or (receipt and row.snapshot_id != batch.semantic_digest)
            or (receipt and (type(row.ordinal) is not int or not 1 <= row.ordinal <= MAX_ORDINAL))
        ):
            raise ValueError
        return batch
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        _reject(reason)


def _snapshot_batch(row, *, now):
    return _fields(row, receipt=False, now=_time(now))


def _receipt_batch(row, *, now):
    return _fields(row, receipt=True, now=_time(now))


def _pages(batch):
    return tuple(page for turn in batch.rounds for page in turn.pages)


def _advances(current, previous):
    return (
        current.started_at > previous.completed_at
        and current.completed_at > previous.completed_at
        and min(page.received_at for page in _pages(current))
        > max(page.received_at for page in _pages(previous))
    )


def _triplet(session, row, *, now):
    batch = _receipt_batch(row, now=now)
    snapshot = session.get(StockDistributionQuerySnapshot, row.snapshot_id)
    if snapshot is None:
        _reject("SNAPSHOT_MISMATCH")
    original = _snapshot_batch(snapshot, now=now)
    first = session.get(StockDistributionQueryReceipt, original.receipt_digest)
    if first is None:
        _reject("RECEIPT_MISMATCH")
    first_batch = _receipt_batch(first, now=now)
    if (
        first.snapshot_id != snapshot.id
        or first.payload != snapshot.payload
        or first_batch != original
        or first.started_at != snapshot.started_at
        or first.completed_at != snapshot.completed_at
        or first.recorded_at != snapshot.recorded_at
        or first.ordinal > row.ordinal
        or (first.ordinal == row.ordinal and first.id != row.id)
        or snapshot.recorded_at > row.recorded_at
        or (first.id != row.id and not _advances(batch, original))
    ):
        _reject("RECEIPT_MISMATCH")
    return snapshot, original, batch


def _validated_receipt(session, row, *, now):
    result = _triplet(session, row, now=now)
    if row.ordinal > 1:
        previous = session.scalar(
            select(StockDistributionQueryReceipt).where(
                StockDistributionQueryReceipt.instrument_id == INSTRUMENT_ID,
                StockDistributionQueryReceipt.ordinal == row.ordinal - 1,
            )
        )
        if previous is None:
            _reject("RECEIPT_MISMATCH")
        _, _, previous_batch = _triplet(session, previous, now=now)
        if not _advances(result[2], previous_batch) or row.recorded_at <= previous.recorded_at:
            _reject("RECEIPT_MISMATCH")
    return result


def _latest(session):
    return session.scalar(
        select(StockDistributionQueryReceipt)
        .where(StockDistributionQueryReceipt.instrument_id == INSTRUMENT_ID)
        .order_by(StockDistributionQueryReceipt.ordinal.desc())
        .limit(1)
    )


def publish(session, batch):
    """No commit, permission update or source IO; exact old retry is TTL-free."""
    batch = _frozen(batch)
    with session.no_autoflush:
        _database(session)
        _identity(
            session.scalar(
                select(Instrument).where(Instrument.id == INSTRUMENT_ID).with_for_update()
            )
        )
        now = _time(utc_now())
        latest = _latest(session)
        previous_batch = None
        if latest is not None:
            _, _, previous_batch = _validated_receipt(session, latest, now=now)
        elif (
            session.scalar(
                select(StockDistributionQuerySnapshot.id)
                .where(StockDistributionQuerySnapshot.instrument_id == INSTRUMENT_ID)
                .limit(1)
            )
            is not None
        ):
            _reject("RECEIPT_MISMATCH")
        previous = session.get(StockDistributionQueryReceipt, batch.receipt_digest)
        if previous is not None:
            _validated_receipt(session, previous, now=now)
            if previous.payload != batch.model_dump(mode="json"):
                _reject("RECEIPT_MISMATCH")
            return {
                "snapshot_id": previous.snapshot_id,
                "receipt_id": previous.id,
                "snapshot_created": False,
                "receipt_created": False,
            }
        # UTC is sampled after the row lock, not before a potentially long wait.
        now = _time(utc_now())
        try:
            batch = admit(batch, now=now)
        except StockDistributionQueryRejected:
            _reject("PAYLOAD_INVALID")
        if latest is not None and (
            not _advances(batch, previous_batch) or now <= latest.recorded_at
        ):
            _reject("RECEIPT_ORDER_INVALID")
        ordinal = 1 if latest is None else latest.ordinal + 1
        if ordinal > MAX_ORDINAL:
            _reject("RECEIPT_ORDER_INVALID")
        snapshot = session.get(StockDistributionQuerySnapshot, batch.semantic_digest)
        created = snapshot is None
        values = {
            "instrument_id": INSTRUMENT_ID,
            "started_at": batch.started_at,
            "completed_at": batch.completed_at,
            "recorded_at": now,
            "payload": batch.model_dump(mode="json"),
        }
        if created:
            session.execute(
                insert(StockDistributionQuerySnapshot).values(id=batch.semantic_digest, **values)
            )
        else:
            original = _snapshot_batch(snapshot, now=now)
            first = session.get(StockDistributionQueryReceipt, original.receipt_digest)
            if first is None:
                _reject("RECEIPT_MISMATCH")
            _validated_receipt(session, first, now=now)
        session.execute(
            insert(StockDistributionQueryReceipt).values(
                id=batch.receipt_digest,
                snapshot_id=batch.semantic_digest,
                ordinal=ordinal,
                **values,
            )
        )
        saved = session.get(StockDistributionQueryReceipt, batch.receipt_digest)
        if saved is None:
            _reject("RECEIPT_MISMATCH")
        _validated_receipt(session, saved, now=now)
        return {
            "snapshot_id": batch.semantic_digest,
            "receipt_id": batch.receipt_digest,
            "snapshot_created": created,
            "receipt_created": True,
        }


def _metadata(row, *, receipt=False):
    names = ("id", "instrument_id", "started_at", "completed_at", "recorded_at")
    if receipt:
        names += ("snapshot_id", "ordinal")
    return {name: getattr(row, name) for name in names}


def load_query(session, instrument_id, *, snapshot_id=None, receipt_id=None, now):
    """Complete frozen validation before slicing; SELECT-only/no-autoflush."""
    if instrument_id != INSTRUMENT_ID:
        _reject("IDENTITY_MISMATCH")
    anchored = snapshot_id is not None or receipt_id is not None
    if anchored and any(
        type(value) is not str or _HASH.fullmatch(value) is None
        for value in (snapshot_id, receipt_id)
    ):
        _reject("ANCHOR_INVALID")
    now = _time(now)
    with session.no_autoflush:
        _database(session)
        _identity(session.get(Instrument, instrument_id))
        row = (
            session.get(StockDistributionQueryReceipt, receipt_id) if anchored else _latest(session)
        )
        if row is None:
            if anchored:
                _reject("ANCHOR_NOT_FOUND")
            if (
                session.scalar(
                    select(StockDistributionQuerySnapshot.id)
                    .where(StockDistributionQuerySnapshot.instrument_id == instrument_id)
                    .limit(1)
                )
                is not None
            ):
                _reject("RECEIPT_MISMATCH")
            return None
        if anchored and (row.snapshot_id != snapshot_id or row.instrument_id != instrument_id):
            _reject("ANCHOR_NOT_FOUND")
        snapshot, original, batch = _validated_receipt(session, row, now=now)
        return {
            "snapshot": _metadata(snapshot),
            "receipt": _metadata(row, receipt=True),
            "batch": batch,
            "original_batch": original,
        }
