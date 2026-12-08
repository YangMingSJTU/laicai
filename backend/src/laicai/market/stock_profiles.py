"""Serial stock display publication and SELECT-only current projections.

The instrument row serializes publication before a per-instrument ordinal is
allocated. That ordinal is not a task-journal watermark or delivery receipt.
Callers own commit/rollback; this module never classifies an uncertain COMMIT.
"""

from datetime import UTC, datetime

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from laicai.market.stock_profile_contract import (
    INSTRUMENT_ID,
    StockProfileRejected,
)
from laicai.market.stock_profile_facts import (
    admit,
    evidence_digest,
    receipt_id,
    semantic_digest,
)
from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot
from laicai.market.stock_profile_read_contract import (
    REAL_QUALITY,
    SOURCE_IDS,
    admit_read,
    empty_profile,
    evidence_items,
    project_profile,
)
from laicai.market.stock_profile_v3_contract import CONTRACT
from laicai.market.stock_profile_v3_contract import admit as admit_current


class StockProfileStorageRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def utc_now():
    return datetime.now(UTC)


def _batch(value, *, now):
    try:
        return admit(value, now=now)
    except StockProfileRejected:
        raise StockProfileStorageRejected("STOCK_PROFILE_PAYLOAD_INVALID") from None


def _database(session):
    configured = session.get_bind().engine.url.database
    if not isinstance(configured, str) or session.scalar(text("SELECT current_database()")) != (
        configured
    ):
        raise StockProfileStorageRejected("DATABASE_IDENTITY_MISMATCH")


def _identity(value):
    # Import lazily: registering a new catalog identity and widening its public
    # type are coordinated by the current migration, never inferred from quotes.
    from laicai.market.schemas import InstrumentSummary

    try:
        identity = InstrumentSummary.model_validate(value, from_attributes=True)
        expected = {
            "id": INSTRUMENT_ID,
            "symbol": "600519",
            "venue": "XSHG",
            "asset_type": "stock",
            "currency": "CNY",
            "timezone": "Asia/Shanghai",
        }
        if (
            any(getattr(identity, key) != item for key, item in expected.items())
            or not identity.name.strip()
            or identity.verification_status == "fixture"
            or set(identity.capabilities)
            != {"profile", "daily_bars", "distributions", "research", "simulation"}
        ):
            raise ValueError
        return identity
    except (ValueError, TypeError, AttributeError):
        raise StockProfileStorageRejected("STOCK_PROFILE_IDENTITY_MISMATCH") from None


def _snapshot_batch(row, *, now):
    try:
        batch = _batch(row.payload, now=now)
        if (
            row.id != semantic_digest(batch)
            or row.instrument_id != batch.instrument_id
            or row.received_at != batch.received_at
            or row.payload != batch.model_dump(mode="json")
        ):
            raise ValueError
        return batch
    except (StockProfileStorageRejected, ValueError, TypeError, AttributeError):
        raise StockProfileStorageRejected("STOCK_PROFILE_SNAPSHOT_MISMATCH") from None


def _receipt_fields(row, *, now):
    try:
        batch = _batch(row.payload, now=now)
        if (
            row.id != receipt_id(batch)
            or row.snapshot_id != semantic_digest(batch)
            or row.instrument_id != batch.instrument_id
            or row.received_at != batch.received_at
            or row.payload != batch.model_dump(mode="json")
            or type(row.ordinal) is not int
            or not 1 <= row.ordinal <= 9_223_372_036_854_775_807
        ):
            raise ValueError
        return batch
    except (StockProfileStorageRejected, ValueError, TypeError, AttributeError):
        raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH") from None


def _validated_receipt(session, row, *, now):
    batch = _receipt_fields(row, now=now)
    snapshot = session.get(StockProfileSnapshot, row.snapshot_id)
    if snapshot is None:
        raise StockProfileStorageRejected("STOCK_PROFILE_SNAPSHOT_MISMATCH")
    original = _snapshot_batch(snapshot, now=now)
    current_evidence, original_evidence = evidence_items(batch), evidence_items(original)
    if (
        original.received_at > batch.received_at
        or tuple(item.source_id for item in current_evidence) != SOURCE_IDS
        or tuple(item.source_id for item in original_evidence) != SOURCE_IDS
        or any(
            current.received_at < first.received_at
            for current, first in zip(current_evidence, original_evidence, strict=True)
        )
    ):
        raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH")
    # The original snapshot must have its exact first collection receipt. A new
    # check cannot turn a detached or forged snapshot into valid history.
    first = session.get(StockProfileReceipt, receipt_id(original))
    if first is None:
        raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH")
    first_batch = _receipt_fields(first, now=now)
    if (
        first.snapshot_id != snapshot.id
        or first_batch.model_dump(mode="json") != snapshot.payload
        or first.ordinal > row.ordinal
    ):
        raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH")
    return snapshot, original, batch


def _latest(session):
    return session.scalar(
        select(StockProfileReceipt)
        .where(StockProfileReceipt.instrument_id == INSTRUMENT_ID)
        .order_by(StockProfileReceipt.ordinal.desc())
        .limit(1)
    )


def _admitted_tail(session, row, *, now):
    """Inspect the physical tail before any current-version interpretation."""
    validated = _validated_receipt(session, row, now=now)
    batch = validated[2]
    if batch.contract == CONTRACT:
        return validated
    if batch.contract != "stock-profile/v2":
        raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH")
    # A valid v2-only history is an empty current epoch. Once v3 exists, an
    # older writer at the physical tail is corruption, never a fallback target.
    for model in (StockProfileReceipt, StockProfileSnapshot):
        if (
            session.scalar(
                select(model.id)
                .where(
                    model.instrument_id == INSTRUMENT_ID,
                    model.payload["contract"].astext == CONTRACT,
                )
                .limit(1)
            )
            is not None
        ):
            raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH")
    return validated


def publish(session, batch):
    """Only display-profile authority changes; caller must commit or roll back."""
    from laicai.market.models import Instrument

    now = utc_now()
    try:
        batch = admit_current(batch, now=now)
    except StockProfileRejected:
        raise StockProfileStorageRejected("STOCK_PROFILE_PAYLOAD_INVALID") from None
    with session.no_autoflush:
        _database(session)
        identity = session.scalar(
            select(Instrument).where(Instrument.id == INSTRUMENT_ID).with_for_update()
        )
        admitted_identity = _identity(identity)
        if admitted_identity.capabilities["profile"].status == "disabled":
            raise StockProfileStorageRejected("STOCK_PROFILE_DISABLED")
        latest = _latest(session)
        latest_batch = None
        if latest is not None:
            _, _, latest_batch = _admitted_tail(session, latest, now=now)
        exact_id = receipt_id(batch)
        previous = session.get(StockProfileReceipt, exact_id)
        if previous is not None:
            _validated_receipt(session, previous, now=now)
            return {
                "snapshot_id": previous.snapshot_id,
                "receipt_id": exact_id,
                "snapshot_created": False,
                "receipt_created": False,
            }
        if latest is not None and batch.received_at <= latest.received_at:
            raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_ORDER_INVALID")
        if latest_batch is not None:
            current_evidence, previous_evidence = (
                evidence_items(batch),
                evidence_items(latest_batch),
            )
            if (
                tuple(item.source_id for item in current_evidence) != SOURCE_IDS
                or tuple(item.source_id for item in previous_evidence) != SOURCE_IDS
                or any(
                    current.received_at <= previous.received_at
                    for current, previous in zip(current_evidence, previous_evidence, strict=True)
                )
            ):
                # Every collection currently re-fetches all seven sources. A
                # newer assembly timestamp cannot repackage old cached inputs.
                raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_ORDER_INVALID")
        identifier = semantic_digest(batch)
        snapshot = session.get(StockProfileSnapshot, identifier)
        created = snapshot is None
        if created:
            session.execute(
                insert(StockProfileSnapshot).values(
                    id=identifier,
                    instrument_id=INSTRUMENT_ID,
                    received_at=batch.received_at,
                    payload=batch.model_dump(mode="json"),
                )
            )
        else:
            _snapshot_batch(snapshot, now=now)
        ordinal = 1 if latest is None else latest.ordinal + 1
        if ordinal > 9_223_372_036_854_775_807:
            raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_ORDER_INVALID")
        session.execute(
            insert(StockProfileReceipt).values(
                id=exact_id,
                instrument_id=INSTRUMENT_ID,
                snapshot_id=identifier,
                ordinal=ordinal,
                received_at=batch.received_at,
                payload=batch.model_dump(mode="json"),
            )
        )
        saved = session.get(StockProfileReceipt, exact_id)
        if saved is None:
            raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH")
        _validated_receipt(session, saved, now=now)
        identity.capabilities = {
            **identity.capabilities,
            "profile": {**REAL_QUALITY, "status": "available"},
        }
        session.flush([identity])
        return {
            "snapshot_id": identifier,
            "receipt_id": exact_id,
            "snapshot_created": created,
            "receipt_created": True,
        }


def load_profile(session, instrument_id):
    """Current receipt only: never repair, autoflush, contact a source or fall back."""
    from laicai.market.models import Instrument

    if instrument_id != INSTRUMENT_ID:
        raise StockProfileStorageRejected("STOCK_PROFILE_IDENTITY_MISMATCH")
    now = utc_now()
    with session.no_autoflush:
        _database(session)
        identity = _identity(session.get(Instrument, instrument_id))
        if identity.capabilities["profile"].status == "disabled":
            raise StockProfileStorageRejected("STOCK_PROFILE_DISABLED")
        latest = _latest(session)
        if latest is None:
            # A detached snapshot is corruption, not an empty successful view.
            if (
                session.scalar(
                    select(StockProfileSnapshot.id)
                    .where(StockProfileSnapshot.instrument_id == instrument_id)
                    .limit(1)
                )
                is not None
            ):
                raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH")
            return empty_profile()
        snapshot, original, batch = _admitted_tail(session, latest, now=now)
        if batch.contract != CONTRACT:
            return empty_profile()
        value = {
            "contract": "stock-profile-read/v3",
            "current_source_contract": CONTRACT,
            "instrument_id": instrument_id,
            "data_mode": "real",
            "quality": dict(REAL_QUALITY),
            "profile": project_profile(original, snapshot.id),
            "latest_receipt": {
                "receipt_id": latest.id,
                "received_at": batch.received_at,
                "evidence_digest": evidence_digest(batch),
                "evidence": [item.model_dump(mode="json") for item in evidence_items(batch)],
            },
        }
        try:
            return admit_read(value, now=now).model_dump(mode="json")
        except (StockProfileRejected, ValidationError):
            raise StockProfileStorageRejected("STOCK_PROFILE_RECEIPT_MISMATCH") from None
