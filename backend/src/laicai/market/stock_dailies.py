"""Caller-owned stock display publication and fully checked immutable reads.

No source imports, queue writes or research permissions. Both paths verify the
database and stock identity; only publication takes the instrument row lock.
"""

import re
from datetime import UTC, date, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from laicai.market import coverage
from laicai.market.models import Instrument
from laicai.market.schemas import InstrumentSummary
from laicai.market.stock_daily_contract import (
    StockDailyCollection,
    StockDailyRejected,
    _calendar,
    admit,
    evidence_digest,
    fact_digest,
    fact_payload,
    receipt_digest,
)
from laicai.market.stock_daily_models import StockDailyReceipt as Receipt
from laicai.market.stock_daily_models import StockDailySnapshot as Snapshot

INSTRUMENT_ID = "XSHG:600519"
MAX_ORDINAL = 9_223_372_036_854_775_807
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
AVAILABLE_CODE = "STOCK_DAILY_DISPLAY_VERIFIED"


class StockDailyStorageRejected(ValueError):
    def __init__(self, suffix):
        self.code = "STOCK_DAILY_" + suffix
        super().__init__(self.code)


def _reject(suffix):
    raise StockDailyStorageRejected(suffix)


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


def _identity(row, *, allow_initial=False):
    try:
        identity = InstrumentSummary.model_validate(row, from_attributes=True)
        expected = {
            "id": INSTRUMENT_ID,
            "symbol": "600519",
            "venue": "XSHG",
            "name": "贵州茅台",
            "asset_type": "stock",
            "currency": "CNY",
            "timezone": "Asia/Shanghai",
        }
        if (
            any(getattr(identity, key) != value for key, value in expected.items())
            or identity.verification_status == "fixture"
            or set(identity.capabilities)
            != {"daily_bars", "profile", "distributions", "research", "simulation"}
        ):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        _reject("IDENTITY_MISMATCH")
    capability = identity.capabilities["daily_bars"]
    available = capability.status == "available" and capability.reason_code == AVAILABLE_CODE
    initial = (
        capability.status == "disabled"
        and capability.reason_code == "STOCK_DAILY_BARS_NOT_APPROVED"
    )
    if not available and not (allow_initial and initial):
        _reject("DISABLED")
    return identity


def _frozen(value):
    try:
        # Preserve the original model for admit's deep model_copy/extra checks.
        parsed = (
            value
            if isinstance(value, StockDailyCollection)
            else StockDailyCollection.model_validate(value)
        )
        return admit(value, now=parsed.completed_at)
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        _reject("PAYLOAD_INVALID")


def _receipt(row, *, now):
    try:
        recorded = _time(row.recorded_at)
        batch = admit(row.payload, now=recorded)
        if (
            row.id != receipt_digest(batch)
            or row.snapshot_id != fact_digest(fact_payload(batch))
            or row.instrument_id != INSTRUMENT_ID
            or row.started_at != batch.started_at
            or row.completed_at != batch.completed_at
            or recorded > now
            or row.payload != batch.model_dump(mode="json")
            or type(row.ordinal) is not int
            or not 1 <= row.ordinal <= MAX_ORDINAL
        ):
            raise ValueError
        return batch
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        _reject("RECEIPT_MISMATCH")


def _triplet(session, row, *, now):
    batch = _receipt(row, now=now)
    snapshot = session.get(Snapshot, row.snapshot_id)
    if snapshot is None:
        _reject("SNAPSHOT_MISMATCH")
    first = session.get(Receipt, snapshot.first_receipt_id)
    if first is None:
        _reject("RECEIPT_MISMATCH")
    original = _receipt(first, now=now)
    try:
        expected = fact_payload(original)
        if (
            snapshot.id != fact_digest(expected)
            or snapshot.id != first.snapshot_id
            or snapshot.instrument_id != INSTRUMENT_ID
            or snapshot.started_at != first.started_at
            or snapshot.completed_at != first.completed_at
            or snapshot.recorded_at != first.recorded_at
            or snapshot.payload != expected
            or fact_payload(batch) != expected
            or first.ordinal > row.ordinal
            or (first.ordinal == row.ordinal and first.id != row.id)
            or (first.id != row.id and not _advances(batch, original))
            or snapshot.recorded_at > row.recorded_at
        ):
            raise ValueError
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        _reject("SNAPSHOT_MISMATCH")
    return snapshot, batch


def _advances(current, previous):
    return (
        current.started_at > previous.completed_at and current.completed_at > previous.completed_at
    )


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
    """Append atomically; caller commits. Exact registered retries are TTL-free."""
    batch = _frozen(value)
    with session.no_autoflush:
        _database(session)
        instrument = session.scalar(
            select(Instrument).where(Instrument.id == INSTRUMENT_ID).with_for_update()
        )
        identity = _identity(instrument, allow_initial=True)
        now = _time(utc_now())
        latest = _latest(session)
        if latest is not None and identity.capabilities["daily_bars"].status != "available":
            _reject("DISABLED")
        previous = _validated(session, latest, now=now)[1] if latest is not None else None
        if latest is None and session.scalar(select(Snapshot.id).limit(1)) is not None:
            _reject("RECEIPT_MISMATCH")
        receipt_id = receipt_digest(batch)
        existing = session.get(Receipt, receipt_id)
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
        # Re-sample after the row lock and stored-history checks.
        now = _time(utc_now())
        try:
            batch = admit(batch, now=now)
        except StockDailyRejected:
            _reject("PAYLOAD_INVALID")
        if latest is not None and (
            not _advances(batch, previous)
            or now <= latest.recorded_at
            or latest.ordinal >= MAX_ORDINAL
        ):
            _reject("RECEIPT_ORDER_INVALID")
        payload = fact_payload(batch)
        snapshot_id = fact_digest(payload)
        snapshot = session.get(Snapshot, snapshot_id)
        created = snapshot is None
        times = dict(started_at=batch.started_at, completed_at=batch.completed_at, recorded_at=now)
        if created:
            session.execute(
                insert(Snapshot).values(
                    id=snapshot_id,
                    instrument_id=INSTRUMENT_ID,
                    first_receipt_id=receipt_id,
                    payload=payload,
                    **times,
                )
            )
        else:
            first = session.get(Receipt, snapshot.first_receipt_id)
            if first is None:
                _reject("RECEIPT_MISMATCH")
            _validated(session, first, now=now)
            if snapshot.payload != payload:
                _reject("SNAPSHOT_MISMATCH")
        session.execute(
            insert(Receipt).values(
                id=receipt_id,
                instrument_id=INSTRUMENT_ID,
                snapshot_id=snapshot_id,
                ordinal=1 if latest is None else latest.ordinal + 1,
                payload=batch.model_dump(mode="json"),
                **times,
            )
        )
        _validated(session, session.get(Receipt, receipt_id), now=now)
        # Only this independent capability changes; profile/financial gates survive.
        instrument.capabilities = {
            **instrument.capabilities,
            "daily_bars": {
                "status": "available",
                "reason_code": AVAILABLE_CODE,
                "reason": "已独立核验的个股盘后日线展示；非实时，不授予研究、预测或模拟权限。",
            },
        }
        instrument.verification_status = "verified"
        session.flush()
        return dict(
            snapshot_id=snapshot_id,
            receipt_id=receipt_id,
            snapshot_created=created,
            receipt_created=True,
        )


def _stamp(value):
    return _time(value).isoformat().replace("+00:00", "Z")


def _metadata(row):
    return {
        "id": row.id,
        **{key: _stamp(getattr(row, key)) for key in ("started_at", "completed_at", "recorded_at")},
    }


def load_daily(session, instrument_id, *, snapshot_id=None, receipt_id=None, now=None):
    """SELECT-only, no autoflush; explicit dual anchors never fall back to latest."""
    if instrument_id != INSTRUMENT_ID:
        _reject("IDENTITY_MISMATCH")
    anchored = snapshot_id is not None or receipt_id is not None
    if anchored and any(
        type(value) is not str or not _HASH.fullmatch(value) for value in (snapshot_id, receipt_id)
    ):
        _reject("ANCHOR_INVALID")
    now = _time(now if now is not None else coverage.utc_now())
    with session.no_autoflush:
        _database(session)
        instrument = session.get(Instrument, instrument_id)
        _identity(instrument, allow_initial=True)
        row = session.get(Receipt, receipt_id) if anchored else _latest(session)
        empty = {
            "contract": "stock-daily-read/v1",
            "instrument_id": INSTRUMENT_ID,
            "availability": "not_collected",
            "reason_code": "STOCK_DAILY_NOT_COLLECTED",
            "snapshot": None,
            "receipt": None,
            "coverage": None,
            "session_projection": None,
        }
        if row is None:
            if anchored:
                _reject("ANCHOR_NOT_FOUND")
            if session.scalar(select(Snapshot.id).limit(1)) is not None:
                _reject("RECEIPT_MISMATCH")
            return empty
        _identity(instrument)
        if anchored and (row.snapshot_id != snapshot_id or row.instrument_id != instrument_id):
            _reject("ANCHOR_NOT_FOUND")
        snapshot, batch = _validated(session, row, now=now)
        calendar = _calendar(batch)
        if type(row.ordinal) is not int or not 1 <= row.ordinal <= 9_007_199_254_740_991:
            _reject("RECEIPT_ORDER_INVALID")
        covered = coverage.build_coverage(
            calendar,
            [date.fromisoformat(item["date"]) for item in snapshot.payload["rows"]],
            now,
            anchor={
                "kind": "stock",
                "instrument_id": instrument_id,
                "snapshot_id": snapshot.id,
                "receipt_id": row.id,
                "receipt_ordinal": row.ordinal,
            },
            sealed_hash=snapshot.payload["calendar"]["raw_hash"],
            delay=coverage.REAL_DELAY,
        )
        return {
            **empty,
            "availability": "ready",
            "reason_code": None,
            "coverage": covered,
            "session_projection": coverage.session_projection(calendar, covered),
            "snapshot": {**_metadata(snapshot), "fact": snapshot.payload},
            "receipt": {
                **_metadata(row),
                "ordinal": row.ordinal,
                "snapshot_id": row.snapshot_id,
                "evidence_digest": evidence_digest(batch),
            },
        }
