"""Atomic reported-profile snapshots and SELECT-only display projections."""

from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from laicai.market.catalog import candidate_instrument
from laicai.market.models import Instrument
from laicai.market.profile_contract import (
    INSTRUMENT_ID,
    SOURCE_QUALITY_REASON,
    FundProfileBatch,
    snapshot_id,
)
from laicai.market.profile_models import FundProfileSnapshot
from laicai.market.schemas import InstrumentSummary

QUALITY = {
    "status": "partial",
    "reason_code": "FUND_REPORTED_PROFILE",
    "reason": SOURCE_QUALITY_REASON,
}


class ProfileRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def utc_now():
    return datetime.now(UTC)


def _batch(value):
    try:
        # Revalidate frozen instances too: construct/copy cannot bypass admission.
        payload = value.model_dump(mode="json") if isinstance(value, FundProfileBatch) else value
        batch = FundProfileBatch.model_validate(payload)
        if batch.report.received_at > utc_now():
            raise ValueError
        return batch
    except (ValueError, TypeError, AttributeError):
        raise ProfileRejected("PROFILE_PAYLOAD_INVALID") from None


def _identity(value):
    try:
        identity = InstrumentSummary.model_validate(value, from_attributes=True)
        configured = candidate_instrument()
        if (
            any(
                getattr(identity, key) != getattr(configured, key)
                for key in ("id", "symbol", "venue", "asset_type", "currency", "timezone")
            )
            or not identity.name.strip()
            or identity.verification_status == "fixture"
        ):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise ProfileRejected("PROFILE_IDENTITY_MISMATCH") from None


def _validated(row):
    batch = _batch(row.payload)
    if (
        row.payload != batch.model_dump(mode="json")
        or row.id != snapshot_id(batch)
        or row.instrument_id != batch.instrument_id
        or row.received_at != batch.report.received_at
        or row.period_start != batch.report.period_start
        or row.period_end != batch.report.period_end
    ):
        raise ProfileRejected("PROFILE_SNAPSHOT_MISMATCH")
    return batch


def publish(session, batch):
    """Caller owns commit/rollback; only profile display capability can change."""
    batch = _batch(batch)
    identity = session.scalar(
        select(Instrument).where(Instrument.id == batch.instrument_id).with_for_update()
    )
    _identity(identity)
    identifier = snapshot_id(batch)
    created = (
        session.scalar(
            insert(FundProfileSnapshot)
            .values(
                id=identifier,
                instrument_id=batch.instrument_id,
                received_at=batch.report.received_at,
                period_start=batch.report.period_start,
                period_end=batch.report.period_end,
                payload=batch.model_dump(mode="json"),
            )
            .on_conflict_do_nothing(index_elements=[FundProfileSnapshot.id])
            .returning(FundProfileSnapshot.id)
        )
        is not None
    )
    stored = session.get(FundProfileSnapshot, identifier)
    if stored is None:
        raise ProfileRejected("PROFILE_SNAPSHOT_NOT_FOUND")
    _validated(stored)
    # Collection is not authority to undo an independent display withdrawal.
    if identity.capabilities.get("profile", {}).get("status") != "disabled":
        identity.capabilities = {
            **identity.capabilities,
            "profile": {**QUALITY, "status": "available"},
        }
    session.flush()
    return {"snapshot_id": identifier, "created": created}


def load_profile(session, instrument_id):
    """No networking, financial reads, latest-good fallback, or autoflush."""
    if instrument_id != INSTRUMENT_ID:
        raise ProfileRejected("PROFILE_IDENTITY_MISMATCH")
    with session.no_autoflush:
        configured = session.get_bind().engine.url.database
        actual = session.scalar(text("SELECT current_database()"))
        if not isinstance(actual, str) or actual != configured:
            raise ProfileRejected("DATABASE_IDENTITY_MISMATCH")
        identity = session.get(Instrument, instrument_id)
        _identity(identity)
        if identity.capabilities.get("profile", {}).get("status") == "disabled":
            raise ProfileRejected("PROFILE_DISABLED")
        row = session.scalar(
            select(FundProfileSnapshot)
            .where(FundProfileSnapshot.instrument_id == instrument_id)
            .order_by(FundProfileSnapshot.received_at.desc(), FundProfileSnapshot.id.desc())
            .limit(1)
        )
        if row is None:
            return None
        batch = _validated(row)
        return {
            "instrument_id": instrument_id,
            "data_mode": "real",
            "quality": dict(QUALITY),
            "items": [],
            "summary": {"snapshot_id": row.id, **batch.model_dump(mode="json")},
            "next_cursor": None,
            "as_of": batch.report.period_end.isoformat(),
        }
