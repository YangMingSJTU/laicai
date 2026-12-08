"""Atomic official-disclosure snapshots and read-only fixed-snapshot pagination.

These facts are fund information only. They cannot approve financial action
coverage, payment confirmation, research, or simulation account creation.
"""

import base64
import binascii
import json
import re
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from laicai.market.catalog import candidate_instrument
from laicai.market.distribution_contract import DistributionBatch, digest
from laicai.market.distribution_models import FundDistributionSnapshot
from laicai.market.models import Instrument
from laicai.market.schemas import InstrumentSummary

_HASH = re.compile(r"[0-9a-f]{64}")
_CURSOR = re.compile(r"[A-Za-z0-9_-]{1,1000}")
_CAPABILITY = {
    "status": "available",
    "reason_code": "DISCLOSURE_RECORDS_ONLY",
    "reason": "已接入官方基金分配公告；仅展示资料，不代表完整行动覆盖或到账确认。",
}


class DistributionRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _batch(value) -> DistributionBatch:
    try:
        # Revalidate even frozen model instances: model_construct/model_copy must
        # not provide a bypass around the source contract at publication.
        payload = value.model_dump(mode="json") if isinstance(value, DistributionBatch) else value
        batch = DistributionBatch.model_validate(payload)
        if batch.received_at > utc_now():
            raise ValueError("future receipt")
        return batch
    except (ValueError, TypeError, AttributeError):
        raise DistributionRejected("DISTRIBUTION_PAYLOAD_INVALID") from None


def _identity(identity) -> None:
    configured = candidate_instrument()
    try:
        summary = InstrumentSummary.model_validate(identity, from_attributes=True)
        if (
            any(
                getattr(summary, name) != getattr(configured, name)
                for name in ("id", "symbol", "venue", "asset_type", "currency", "timezone")
            )
            or not summary.name.strip()
        ):
            raise ValueError("identity mismatch")
    except (ValueError, TypeError, AttributeError):
        raise DistributionRejected("DISTRIBUTION_IDENTITY_MISMATCH") from None


def _validated(row) -> DistributionBatch:
    batch = _batch(row.payload)
    canonical = batch.model_dump(mode="json")
    if (
        row.payload != canonical
        or row.id != digest(canonical)
        or row.instrument_id != batch.instrument_id
        or row.received_at != batch.received_at
        or row.coverage_start != batch.coverage_start
        or row.coverage_end != batch.coverage_end
    ):
        raise DistributionRejected("DISTRIBUTION_SNAPSHOT_MISMATCH")
    return batch


def publish(session, batch: DistributionBatch) -> dict:
    """Publish one complete parsed batch; the caller owns commit/rollback.

    No network is called and no other source registry or capability is changed.
    An absent/conflicting registered identity is rejected rather than invented.
    """
    batch = _batch(batch)
    identity = session.scalar(
        select(Instrument).where(Instrument.id == batch.instrument_id).with_for_update()
    )
    _identity(identity)
    payload = batch.model_dump(mode="json")
    identifier = digest(payload)
    created = (
        session.scalar(
            insert(FundDistributionSnapshot)
            .values(
                id=identifier,
                instrument_id=batch.instrument_id,
                received_at=batch.received_at,
                coverage_start=batch.coverage_start,
                coverage_end=batch.coverage_end,
                payload=payload,
            )
            .on_conflict_do_nothing(index_elements=[FundDistributionSnapshot.id])
            .returning(FundDistributionSnapshot.id)
        )
        is not None
    )
    stored = session.get(FundDistributionSnapshot, identifier)
    if stored is None:
        raise DistributionRejected("DISTRIBUTION_SNAPSHOT_NOT_FOUND")
    _validated(stored)
    # Do not override an independent explicit withdrawal of display access.
    existing = identity.capabilities.get("distributions", {})
    if existing.get("status") != "disabled":
        identity.capabilities = {**identity.capabilities, "distributions": dict(_CAPABILITY)}
    session.flush()
    return {"snapshot_id": identifier, "created": created}


def encode_cursor(instrument_id: str, snapshot_id: str, offset: int) -> str:
    body = {"v": 1, "instrument_id": instrument_id, "snapshot_id": snapshot_id, "offset": offset}
    payload = {**body, "checksum": digest(body)}
    return (
        base64.urlsafe_b64encode(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )


def decode_cursor(cursor: str, instrument_id: str) -> tuple[str, int]:
    """Validate an opaque page position, not a security/authorization token."""
    try:
        if not isinstance(cursor, str) or _CURSOR.fullmatch(cursor) is None:
            raise ValueError("invalid encoding")
        decoded = base64.b64decode(cursor + "=" * (-len(cursor) % 4), altchars=b"-_", validate=True)
        payload = json.loads(decoded)
        if type(payload) is not dict or set(payload) != {
            "v",
            "instrument_id",
            "snapshot_id",
            "offset",
            "checksum",
        }:
            raise ValueError("invalid shape")
        snapshot, offset = payload["snapshot_id"], payload["offset"]
        if (
            type(payload["v"]) is not int
            or payload["v"] != 1
            or payload["instrument_id"] != instrument_id
            or type(snapshot) is not str
            or _HASH.fullmatch(snapshot) is None
            or type(offset) is not int
            or not 0 < offset < 200
            or payload["checksum"]
            != digest({key: value for key, value in payload.items() if key != "checksum"})
            or encode_cursor(instrument_id, snapshot, offset) != cursor
        ):
            raise ValueError("invalid values")
        return snapshot, offset
    except (ValueError, TypeError, UnicodeError, binascii.Error, RecursionError):
        raise DistributionRejected("DISTRIBUTION_CURSOR_INVALID") from None


def load_page(session, instrument_id: str, *, cursor: str | None = None, limit: int = 20):
    """SELECT-only display DTO, with independent source time and no yield inference."""
    with session.no_autoflush:
        return _load_page(session, instrument_id, cursor=cursor, limit=limit)


def _load_page(session, instrument_id: str, *, cursor: str | None, limit: int):
    if type(limit) is not int or not 1 <= limit <= 20:
        raise DistributionRejected("DISTRIBUTION_LIMIT_INVALID")
    snapshot, offset = decode_cursor(cursor, instrument_id) if cursor is not None else (None, 0)
    identity = session.get(Instrument, instrument_id)
    _identity(identity)
    if identity.capabilities.get("distributions", {}).get("status") == "disabled":
        raise DistributionRejected("DISTRIBUTIONS_DISABLED")
    if snapshot is None:
        row = session.scalar(
            select(FundDistributionSnapshot)
            .where(FundDistributionSnapshot.instrument_id == instrument_id)
            .order_by(
                FundDistributionSnapshot.received_at.desc(), FundDistributionSnapshot.id.desc()
            )
            .limit(1)
        )
    else:
        row = session.get(FundDistributionSnapshot, snapshot)
        if row is None or row.instrument_id != instrument_id:
            raise DistributionRejected("DISTRIBUTION_CURSOR_NOT_FOUND")
    if row is None:
        return None
    batch = _validated(row)
    if offset and offset >= len(batch.records):
        raise DistributionRejected("DISTRIBUTION_CURSOR_INVALID")
    end = min(offset + limit, len(batch.records))
    return {
        "instrument_id": instrument_id,
        "data_mode": "real",
        "quality": {
            "status": "partial",
            "reason_code": "DISCLOSURE_RECORDS_ONLY",
            "reason": (
                "仅包含查询区间内可解析的官方现金分配公告；不代表完整分红历史、行动覆盖或到账确认。"
            ),
        },
        "snapshot_id": row.id,
        "items": [record.model_dump(mode="json") for record in batch.records[offset:end]],
        "summary": {
            "record_count": len(batch.records),
            "coverage_start": batch.coverage_start.isoformat(),
            "coverage_end": batch.coverage_end.isoformat(),
            "history_complete": False,
            "ttm_cash_per_unit": None,
            "distribution_yield_ttm": None,
        },
        "as_of": batch.model_dump(mode="json")["received_at"],
        "next_cursor": encode_cursor(instrument_id, row.id, end)
        if end < len(batch.records)
        else None,
    }
