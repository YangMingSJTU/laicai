"""Immutable source facts and receipts; no price, rate, permission or account writes.

Caller owns publication commit. Reads use no locks/flush/source IO and validate
the selected receipt, its original snapshot/first receipt and its predecessor.
Source UTC strings retain all seven digits; PostgreSQL timestamps are not used
to order source clocks. Registration is a separate actual application clock.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from laicai.market.fund_cash_source_contract import (
    FundCashSourceBatch,
    FundCashSourceRejected,
    admit,
    received_ticks,
    validate_frozen,
)
from laicai.market.fund_cash_source_models import FundCashSourceReceipt as Receipt
from laicai.market.fund_cash_source_models import FundCashSourceSnapshot as Snapshot
from laicai.market.models import Instrument
from laicai.market.profiles import ProfileRejected
from laicai.market.profiles import _identity as profile_identity

INSTRUMENT_ID = "XSHG:510300"
MAX_ORDINAL = 9_223_372_036_854_775_807
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_REASONS = frozenset(
    {
        "TIME_INVALID",
        "DATABASE_IDENTITY_MISMATCH",
        "DATABASE_NOT_READY",
        "IDENTITY_MISMATCH",
        "DISABLED",
        "PAYLOAD_INVALID",
        "SNAPSHOT_MISMATCH",
        "RECEIPT_MISMATCH",
        "RECEIPT_ORDER_INVALID",
        "ANCHOR_INVALID",
        "ANCHOR_NOT_FOUND",
    }
)


class FundCashSourceStorageRejected(ValueError):
    def __init__(self, suffix="PAYLOAD_INVALID"):
        safe = suffix if type(suffix) is str and suffix in _REASONS else "PAYLOAD_INVALID"
        self.code = "FUND_CASH_SOURCE_" + safe
        super().__init__(self.code)


def _reject(suffix):
    raise FundCashSourceStorageRejected(suffix)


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
        or session.scalar(text("SELECT current_database()")) != configured
    ):
        _reject("DATABASE_IDENTITY_MISMATCH")


def _identity(row):
    # This is independent display evidence. Never use the financial distributions
    # gate or undo profile withdrawal just because new public facts were collected.
    try:
        profile_identity(row)
    except ProfileRejected:
        _reject("IDENTITY_MISMATCH")
    if row.capabilities.get("profile", {}).get("status") == "disabled":
        _reject("DISABLED")


def _frozen(value):
    try:
        return validate_frozen(value)
    except FundCashSourceRejected:
        _reject("PAYLOAD_INVALID")


def _fields(row, *, receipt, now):
    reason = "RECEIPT_MISMATCH" if receipt else "SNAPSHOT_MISMATCH"
    try:
        batch = validate_frozen(row.payload)
        recorded = _time(row.recorded_at)
        # Reproduce the original registration window, never now=completed_at.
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
    )


def publish(session, value):
    """Append under the catalog lock. Old exact retries do not need a new TTL."""
    batch = _frozen(value)
    with session.no_autoflush:
        _database(session)
        _identity(
            session.scalar(
                select(Instrument).where(Instrument.id == INSTRUMENT_ID).with_for_update()
            )
        )
        now = _time(utc_now())
        latest = _latest(session)
        previous = _validated(session, latest, now=now)[1] if latest is not None else None
        if latest is None and session.scalar(select(Snapshot.id).limit(1)) is not None:
            _reject("RECEIPT_MISMATCH")
        existing = session.get(Receipt, batch.receipt_digest)
        if existing is not None:
            _validated(session, existing, now=now)
            if existing.payload != batch.model_dump(mode="json"):
                _reject("RECEIPT_MISMATCH")
            return dict(
                snapshot_id=existing.snapshot_id,
                receipt_id=existing.id,
                snapshot_created=False,
                receipt_created=False,
            )
        now = _time(utc_now())  # After the lock and all stored-history checks.
        try:
            batch = admit(batch, now=now)
        except FundCashSourceRejected:
            _reject("PAYLOAD_INVALID")
        if latest is not None and (
            not _advances(batch, previous)
            or now <= latest.recorded_at
            or latest.ordinal >= MAX_ORDINAL
        ):
            _reject("RECEIPT_ORDER_INVALID")
        snapshot = session.get(Snapshot, batch.semantic_digest)
        created = snapshot is None
        common = dict(
            instrument_id=INSTRUMENT_ID,
            started_at=batch.bundle.started_at,
            completed_at=batch.bundle.completed_at,
            recorded_at=now,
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
            _validated(session, first, now=now)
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
        _validated(session, saved, now=now)
        return dict(
            snapshot_id=batch.semantic_digest,
            receipt_id=batch.receipt_digest,
            snapshot_created=created,
            receipt_created=True,
        )


@dataclass(frozen=True)
class LoadedFundCashSource:
    snapshot: Snapshot
    receipt: Receipt
    batch: FundCashSourceBatch


def load_source(session, instrument_id, *, snapshot_id=None, receipt_id=None, now=None):
    """SELECT-only; explicit dual anchors never select a replacement latest head."""
    if instrument_id != INSTRUMENT_ID:
        _reject("IDENTITY_MISMATCH")
    anchored = snapshot_id is not None or receipt_id is not None
    if anchored and any(
        type(value) is not str or _HASH.fullmatch(value) is None
        for value in (snapshot_id, receipt_id)
    ):
        _reject("ANCHOR_INVALID")
    checked = _time(utc_now() if now is None else now)
    with session.no_autoflush:
        _database(session)
        _identity(session.get(Instrument, instrument_id))
        row = session.get(Receipt, receipt_id) if anchored else _latest(session)
        if row is None:
            if anchored:
                _reject("ANCHOR_NOT_FOUND")
            if session.scalar(select(Snapshot.id).limit(1)) is not None:
                _reject("RECEIPT_MISMATCH")
            return None
        if anchored and (row.snapshot_id != snapshot_id or row.instrument_id != instrument_id):
            _reject("ANCHOR_NOT_FOUND")
        snapshot, batch = _validated(session, row, now=checked)
        return LoadedFundCashSource(snapshot, row, batch)


def collect_and_publish(engine, *, collect=None):
    """Normal finite workflow, not a schedule, CLI opt-in or HTTP collection hook."""
    from sqlalchemy.orm import Session

    from laicai.market.fund_cash_source_contract import assemble
    from laicai.platform.health import database_health

    if database_health(engine).status != "ready":
        _reject("DATABASE_NOT_READY")
    with Session(engine) as session, session.no_autoflush:
        _database(session)
        _identity(session.get(Instrument, INSTRUMENT_ID))
    if collect is None:
        from laicai.market.providers.sse_fund_cash_collection import collect_bounded

        collect = collect_bounded
    batch = assemble(collect())
    with Session(engine) as session, session.begin():
        result = publish(session, batch)
    return result
