"""Read-only inventory of stored research receipts, never a simulation permission."""

from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from laicai.market.baostock_review import SOURCE_ID
from laicai.market.calendar_receipt_contract import capture_payload
from laicai.market.calendar_receipt_models import MarketCalendarCollectionReceipt
from laicai.market.calendar_receipt_store import (
    CalendarReceiptStorageRejected,
    admit_stored_receipt,
)
from laicai.market.catalog import CatalogIdentityUnavailable, registered_instrument
from laicai.market.history import load_view
from laicai.market.models import BarRevision, CalendarSnapshot, Observation, SnapshotBar
from laicai.market.providers.baostock_provider import completed_at
from laicai.market.schemas import InstrumentSummary
from laicai.platform.health import database_health
from laicai.research.pipeline import STRATEGY_ID, SourceEvidence
from laicai.research.predictions import input_contract

CONTRACT = "simulation-source-inventory/v2"
CATEGORIES = ("market", "calendar", "opening", "actions", "rules")
MISSING = {
    "market": "MARKET_EVIDENCE_MISSING",
    "calendar": "CALENDAR_EVIDENCE_MISSING",
    "opening": "OPENING_EVIDENCE_MISSING",
    "actions": "ACTION_COVERAGE_MISSING",
    "rules": "RULE_EVIDENCE_MISSING",
}


class InventoryUnavailable(Exception):
    def __init__(self, code: str, status: int = 503):
        self.code = code
        self.status = status
        super().__init__(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


def stamp(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def empty_item(category: str, *, invalid: bool = False) -> dict:
    return {
        "category": category,
        "record_status": "invalid" if invalid else "missing",
        "evidence_id": None,
        "coverage_start": None,
        "coverage_end": None,
        "record_count": None,
        "received_at": None,
        "as_of": None,
        "source_published_at": None,
        "source_ids": [],
        "blockers": ["SEALED_INPUT_INVALID" if invalid else MISSING[category]],
        "collection_receipt": None,
    }


def _calendar_collection_receipt(session, calendar_snapshot_id, checked_at):
    """Project only the newest receipt paired to this exact original calendar.

    Select before validation: a bad newest row cannot revive an older success.
    This independent receipt never authorizes execution or changes a calendar.
    """
    with session.no_autoflush:
        row = (
            session.execute(
                select(MarketCalendarCollectionReceipt.__table__)
                .where(MarketCalendarCollectionReceipt.calendar_snapshot_id == calendar_snapshot_id)
                .order_by(
                    MarketCalendarCollectionReceipt.registered_at.desc(),
                    MarketCalendarCollectionReceipt.id.desc(),
                )
                .limit(1)
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            return None, ["CALENDAR_COLLECTION_RECEIPT_MISSING"]
        calendar = (
            session.execute(
                select(CalendarSnapshot.__table__).where(
                    CalendarSnapshot.id == calendar_snapshot_id
                )
            )
            .mappings()
            .one_or_none()
        )
        try:
            if row["calendar_snapshot_id"] != calendar_snapshot_id:
                raise CalendarReceiptStorageRejected()
            capture = admit_stored_receipt(row, calendar, checked_at=checked_at)
            payload = capture_payload(capture)
            return {
                "id": row["id"],
                "calendar_snapshot_id": row["calendar_snapshot_id"],
                "request_start": capture.request_start.isoformat(),
                "request_end": capture.request_end.isoformat(),
                "request_started_at": stamp(capture.request_started_at),
                "received_at": stamp(capture.received_at),
                "registered_at": stamp(row["registered_at"]),
                "stdout_bytes": payload["stdout_bytes"],
                "stdout_sha256": payload["stdout_sha256"],
                "metadata_sha256": payload["metadata_sha256"],
                "evidence_level": "sdk_decoded_stdout_json",
            }, []
        except (
            CalendarReceiptStorageRejected,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            ArithmeticError,
        ):
            return None, ["CALENDAR_COLLECTION_RECEIPT_INVALID"]


def _inventory(session: Session, instrument: InstrumentSummary) -> dict:
    # The first real data SELECT establishes the RR snapshot. Sample the single
    # server check clock afterwards so a concurrent, already-visible receipt is
    # not falsely rejected because health checks preceded snapshot creation.
    # load_view deliberately retains the newest unavailable/revised snapshot.
    view = load_view(session, instrument.id)
    checked_at = utc_now()
    result = {
        "contract": CONTRACT,
        "instrument_id": instrument.id,
        "venue": instrument.venue,
        "currency": instrument.currency,
        "timezone": instrument.timezone,
        "checked_at": stamp(checked_at),
        "simulation_enabled": False,
        "formal_data_ready": False,
        "view_context": None,
        "items": [empty_item(category) for category in CATEGORIES],
    }
    if view is None:
        return result
    result["view_context"] = view.id
    result["items"][0] = empty_item("market", invalid=True)
    stored = session.get(CalendarSnapshot, view.snapshot.calendar_id)
    if stored is not None:
        result["items"][1] = empty_item("calendar", invalid=True)
    try:
        identity = registered_instrument(session, instrument)
        if (
            identity.verification_status != "verified"
            or view.snapshot.data_mode != "real"
            or view.snapshot.cutoff.utcoffset() is None
            or view.snapshot.cutoff > checked_at
        ):
            return result
        if stored is None:
            return result
        calendar = input_contract.validate_calendar_seal(
            stored,
            identity=identity,
            mode="real",
            evidence_cutoff=view.snapshot.cutoff,
        )
        if calendar.as_of.utcoffset() is None or calendar.as_of > checked_at:
            return result
    except (CatalogIdentityUnavailable, ValueError, TypeError, AttributeError, ArithmeticError):
        return result

    calendar_blockers = ["OPEN_TIMES_NOT_CAPTURED", "SIMULATION_USE_NOT_APPROVED"]
    collection_receipt, receipt_blockers = _calendar_collection_receipt(
        session, view.snapshot.calendar_id, checked_at
    )
    calendar_blockers.extend(receipt_blockers)
    if checked_at - calendar.as_of > timedelta(hours=36):
        calendar_blockers.append("CALENDAR_REFRESH_REQUIRED")
    if checked_at.astimezone(ZoneInfo(calendar.timezone)).date() > calendar.covered_end:
        calendar_blockers.append("CALENDAR_COVERAGE_ENDED")
    result["items"][1] = {
        **empty_item("calendar"),
        "record_status": "present",
        "evidence_id": stored.id,
        "coverage_start": calendar.covered_start.isoformat(),
        "coverage_end": calendar.covered_end.isoformat(),
        "record_count": len(calendar.sessions),
        "as_of": stamp(calendar.as_of),
        "received_at": collection_receipt["received_at"] if collection_receipt else None,
        "source_ids": [calendar.calendar_id],
        "blockers": calendar_blockers,
        "collection_receipt": collection_receipt,
    }
    source = session.scalar(
        select(Observation)
        .where(
            Observation.instrument_id == instrument.id,
            Observation.snapshot_id == view.snapshot.id,
            Observation.strategy_version_id == STRATEGY_ID,
            Observation.sequence <= view.watermark,
        )
        .order_by(Observation.sequence.desc())
        .limit(1)
    )
    members = list(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .join(BarRevision, SnapshotBar.bar_id == BarRevision.id)
            .where(SnapshotBar.snapshot_id == view.snapshot.id)
            .order_by(SnapshotBar.position)
            .limit(5001)
        )
    )
    try:
        # view.strategy can belong to an older snapshot or be None. The source
        # seal must belong to this snapshot and its captured publication watermark.
        bars = input_contract.validate_snapshot_seal(
            view.snapshot,
            source,
            members,
            identity=identity,
            calendar=calendar,
            known_at=checked_at,
        )
    except (ValueError, TypeError, AttributeError, ArithmeticError):
        return result
    blockers = ["SIMULATION_USE_NOT_APPROVED", "OPENING_LIQUIDITY_UNPROVEN"]
    source_ids = sorted({bar.source_id for bar in bars})
    # The sole reviewed source publishes daily bars at 17:30 local time, not
    # at the exchange's 15:00 close. Do not call normal publication delay stale.
    latest_closed = (
        max(
            (
                item.trading_date
                for item in calendar.sessions
                if completed_at(item.trading_date) <= checked_at
            ),
            default=None,
        )
        if source_ids == [SOURCE_ID]
        else None
    )
    if latest_closed is not None and bars[-1].trading_date < latest_closed:
        blockers.append("LATEST_MARKET_DATA_STALE")
    today = checked_at.astimezone(ZoneInfo(identity.timezone)).date()
    if any(today > SourceEvidence.model_validate(bar.source_evidence).covered_end for bar in bars):
        blockers.append("SOURCE_COVERAGE_ENDED")
    published = {bar.source_published_at for bar in bars}
    result["items"][0] = {
        **empty_item("market"),
        "record_status": "present",
        "evidence_id": view.snapshot.id,
        "coverage_start": bars[0].trading_date.isoformat(),
        "coverage_end": bars[-1].trading_date.isoformat(),
        "record_count": len(bars),
        "received_at": stamp(max(bar.received_at for bar in bars)),
        "as_of": stamp(view.snapshot.cutoff),
        "source_published_at": stamp(next(iter(published))) if len(published) == 1 else None,
        "source_ids": source_ids,
        "blockers": blockers,
    }
    return result


def get_inventory(instrument: InstrumentSummary, engine: Engine | None) -> dict:
    if instrument.id.startswith("TEST:") or instrument.verification_status == "fixture":
        raise InventoryUnavailable("FIXTURE_NOT_ALLOWED", 403)
    try:
        if engine is None or database_health(engine).status != "ready":
            raise InventoryUnavailable("SOURCE_INVENTORY_STORAGE_UNAVAILABLE")
        with Session(engine) as session, session.begin():
            # This must be the first statement; all subsequent reads share one
            # immutable database snapshot and GET cannot persist side effects.
            session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            return _inventory(session, instrument)
    except InventoryUnavailable:
        raise
    except SQLAlchemyError:
        raise InventoryUnavailable("SOURCE_INVENTORY_STORAGE_UNAVAILABLE") from None
    except Exception:
        # Provider/raw evidence, connection details and exception text are private.
        raise InventoryUnavailable("SOURCE_INVENTORY_UNAVAILABLE") from None
