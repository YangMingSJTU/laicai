"""Caller-owned atomic calendar receipt storage; no commit, refresh or permission."""

from collections.abc import Mapping
from datetime import UTC, date, datetime

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from laicai.market import calendar_receipt_contract as contract
from laicai.market.calendar_receipt_models import MarketCalendarCollectionReceipt as Receipt
from laicai.market.collection import calendar_for_capture
from laicai.market.models import CalendarSnapshot
from laicai.research.pipeline import CalendarInput, CalendarSession, digest


class CalendarReceiptStorageRejected(ValueError):
    def __init__(self):
        self.code = "CALENDAR_RECEIPT_STORAGE_INVALID"
        super().__init__(self.code)


def utc_now():
    return datetime.now(UTC)


def _require(value):
    if not value:
        raise CalendarReceiptStorageRejected()


def _clock(value):
    _require(type(value) is datetime and value.utcoffset() is not None)
    return value.astimezone(UTC)


def _validated_calendar(value):
    # model_copy/update and object.__setattr__ can bypass frozen-model checks;
    # model_dump would omit undeclared __dict__ keys instead of rejecting them.
    _require(type(value) is CalendarInput and value.__pydantic_extra__ is None)
    _require(type(value.__dict__) is dict)
    raw = dict(value.__dict__)
    _require(set(raw) == set(CalendarInput.model_fields))
    for name in ("calendar_id", "evidence_hash", "venue", "timezone"):
        _require(type(raw[name]) is str)
    _require(type(raw["verified"]) is bool)
    _require(type(raw["covered_start"]) is type(raw["covered_end"]) is date)
    _clock(raw["as_of"])
    _require(type(raw["evidence_refs"]) is tuple)
    _require(all(type(item) is str for item in raw["evidence_refs"]))
    _require(type(raw["sessions"]) is tuple)
    sessions = []
    for session in raw["sessions"]:
        _require(type(session) is CalendarSession and session.__pydantic_extra__ is None)
        _require(type(session.__dict__) is dict)
        item = dict(session.__dict__)
        _require(set(item) == set(CalendarSession.model_fields))
        _require(type(item["trading_date"]) is date)
        _clock(item["close_at"])
        sessions.append(item)
    raw["sessions"] = tuple(sessions)
    return CalendarInput.model_validate(raw)


def _checked(capture, calendar=None):
    """Rebuild the original calendar recipe; frozen or copied models are untrusted."""
    try:
        capture = contract.admit_capture(capture)
        expected = calendar_for_capture(capture)
        expected = _validated_calendar(expected)
        if calendar is not None:
            calendar = _validated_calendar(calendar)
            _require(
                contract.canonical_bytes(calendar.model_dump(mode="json"))
                == contract.canonical_bytes(expected.model_dump(mode="json"))
            )
        _require(_clock(expected.as_of) == capture.received_at)
        payload = contract.capture_payload(capture)
        identity = contract.capture_id(capture)
        snapshot_id = digest({"mode": "real", **expected.model_dump(mode="json")})
        return capture, expected, identity, snapshot_id, payload
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        raise CalendarReceiptStorageRejected() from None


def _calendar_row(row, calendar, snapshot_id):
    """Check actual columns, avoiding ORM identity-map refresh of unrelated dirt."""
    try:
        expected = {
            "id": snapshot_id,
            "venue": calendar.venue,
            "timezone": calendar.timezone,
            "data_mode": "real",
            "covered_start": calendar.covered_start,
            "covered_end": calendar.covered_end,
            "as_of": _clock(calendar.as_of),
            "verified": True,
            "sessions": [item.model_dump(mode="json") for item in calendar.sessions],
            "evidence": calendar.model_dump(mode="json", exclude={"sessions"}),
        }
        _require(isinstance(row, Mapping) and set(row) == set(expected))
        actual = dict(row)
        _require(type(actual["covered_start"]) is type(actual["covered_end"]) is date)
        _require(type(actual["verified"]) is bool)
        actual["as_of"] = _clock(actual["as_of"])
        for key in ("id", "venue", "timezone", "data_mode"):
            _require(type(actual[key]) is str and actual[key] == expected[key])
        for key in ("covered_start", "covered_end", "as_of", "verified"):
            _require(actual[key] == expected[key])
        for key in ("sessions", "evidence"):
            _require(type(actual[key]) is type(expected[key]))
            _require(
                contract.canonical_bytes(actual[key]) == contract.canonical_bytes(expected[key])
            )
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        raise CalendarReceiptStorageRejected() from None


def admit_stored_receipt(row, calendar_row, *, checked_at):
    """Pure exact-row admission for a caller's fixed read-only database snapshot."""
    try:
        _require(
            isinstance(row, Mapping)
            and set(row) == {"id", "calendar_snapshot_id", "registered_at", "payload"}
        )
        capture = contract.capture_from_payload(row["payload"])
        capture, calendar, identity, snapshot_id, payload = _checked(capture)
        _require(type(row["id"]) is str and row["id"] == identity)
        _require(type(row["calendar_snapshot_id"]) is str)
        _require(row["calendar_snapshot_id"] == snapshot_id)
        _require(contract.canonical_bytes(row["payload"]) == contract.canonical_bytes(payload))
        _require(capture.received_at <= _clock(row["registered_at"]) <= _clock(checked_at))
        _calendar_row(calendar_row, calendar, snapshot_id)
        return capture
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError):
        raise CalendarReceiptStorageRejected() from None


def store_calendar_receipt(session, capture, calendar) -> str:
    """Append in the metadata publisher's transaction; the returned ID is not commit proof."""
    _require(type(calendar) is CalendarInput)
    capture, calendar, identity, snapshot_id, payload = _checked(capture, calendar)
    # This check precedes all database work; the registration clock is still
    # supplied only by the INSERT default and validated after actual readback.
    _require(capture.received_at <= _clock(utc_now()))
    with session.no_autoflush:
        calendar_row = (
            session.execute(
                select(CalendarSnapshot.__table__).where(CalendarSnapshot.id == snapshot_id)
            )
            .mappings()
            .one_or_none()
        )
        _calendar_row(calendar_row, calendar, snapshot_id)
        session.execute(
            insert(Receipt)
            .values(id=identity, calendar_snapshot_id=snapshot_id, payload=payload)
            .on_conflict_do_nothing(index_elements=[Receipt.id])
        )
        row = (
            session.execute(select(Receipt.__table__).where(Receipt.id == identity))
            .mappings()
            .one_or_none()
        )
        admit_stored_receipt(row, calendar_row, checked_at=utc_now())
        return identity
