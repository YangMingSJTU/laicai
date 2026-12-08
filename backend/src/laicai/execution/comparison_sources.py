"""Capture independently approved, complete calendars for fixed comparison reports.

The approved receipt asserts an exhaustive session list over its coverage; this
module never infers trading days. Offline validation checks frozen evidence at
the report's knowledge time, not against today's provider or policy registry.
The caller must bind the proof into its immutable report hash: validation alone
is not a signature or permission to accept client-supplied approvals.
"""

from copy import deepcopy
from dataclasses import fields
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from laicai.execution import kernel, replay, subjects, valuation_sources
from laicai.execution.resume_gate import registry_payload

MAX_SESSIONS = 10000
_PROOF_FIELDS = {
    "contract",
    "identity",
    "receipt",
    "receipt_hash",
    "approval",
    "created_at",
    "as_of",
}


class SourceRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def _hash(value):
    if type(value) is not str or replay._HASH.fullmatch(value) is None:
        raise ValueError("invalid hash")
    return value


def _identity(value):
    value = replay._object(
        value, {"instrument_id", "currency", "timezone", "data_mode"}, "calendar identity"
    )
    for name in value:
        replay._text(value[name], name)
    subjects.require_mode(value["instrument_id"], value["data_mode"])
    ZoneInfo(value["timezone"])
    return value


def _receipt(value):
    value = replay._object(
        value,
        {field.name for field in fields(valuation_sources.CalendarReceipt)},
        "calendar receipt",
    )
    raw_calendar = replay._object(
        value["calendar"], {field.name for field in fields(kernel.Calendar)}, "calendar"
    )
    sessions = raw_calendar["sessions"]
    if type(sessions) is not list:
        raise ValueError("sessions must be an array")
    if len(sessions) > MAX_SESSIONS:
        raise SourceRejected("COMPARISON_CALENDAR_TOO_LARGE")
    calendar = replay.decode_calendar(raw_calendar)
    timezone = replay._text(value["timezone"], "timezone")
    zone = ZoneInfo(timezone)
    # Daily comparisons require one unambiguous session per local trading date.
    # Approval, not a weekday heuristic, attests that no session was omitted.
    dates = [item.closes_at.astimezone(zone).date() for item in calendar.sessions]
    if len(set(dates)) != len(dates):
        raise ValueError("duplicate trading date")
    receipt = valuation_sources.CalendarReceipt(
        replay._text(value["source_id"], "source_id"),
        _hash(value["input_hash"]),
        calendar,
        replay._timestamp(value["recorded_at"]),
        timezone,
    )
    if calendar.available_at > receipt.recorded_at:
        raise ValueError("receipt predates availability")
    return receipt


def _approval(value):
    value = replay._object(
        value, {field.name for field in fields(valuation_sources.Approval)}, "calendar approval"
    )
    duration = replay._object(value["max_age"], {"microseconds"}, "approval freshness")
    if type(duration["microseconds"]) is not int or duration["microseconds"] <= 0:
        raise ValueError("positive integer freshness required")
    text_fields = {"category", "source_id", "instrument_id", "currency", "timezone", "data_mode"}
    values = {name: replay._text(value[name], name) for name in text_fields}
    values.update(
        normalized_hash=_hash(value["normalized_hash"]),
        max_age=timedelta(microseconds=duration["microseconds"]),
        **{
            name: replay._timestamp(value[name])
            for name in ("approved_at", "valid_from", "valid_through")
        },
    )
    return valuation_sources.Approval(**values)


def validate(
    proof: dict,
    *,
    instrument_id: str,
    currency: str,
    created_at: datetime,
    known_at: datetime,
    expected_mode="fixture",
) -> kernel.Calendar:
    """Check a captured proof at its enclosing immutable report's knowledge time."""
    try:
        created_at, known_at = replay._aware(created_at), replay._aware(known_at)
        proof = replay._object(proof, _PROOF_FIELDS, "comparison calendar proof")
        identity = _identity(proof["identity"])
        subjects.require_mode(instrument_id, expected_mode)
        if (
            proof["contract"] != "comparison-calendar/v1"
            or identity["instrument_id"] != instrument_id
            or identity["currency"] != currency
            or identity["data_mode"] != expected_mode
            or replay._timestamp(proof["created_at"]) != created_at
            or created_at >= known_at
        ):
            raise ValueError("proof identity or time mismatch")
        receipt, approval = _receipt(proof["receipt"]), _approval(proof["approval"])
        receipt_hash = valuation_sources.input_digest(receipt)
        if (
            _hash(proof["receipt_hash"]) != receipt_hash
            or receipt.timezone != identity["timezone"]
            or (
                approval.category,
                approval.source_id,
                approval.normalized_hash,
                approval.instrument_id,
                approval.currency,
                approval.timezone,
                approval.data_mode,
            )
            != (
                "calendar",
                receipt.source_id,
                receipt_hash,
                instrument_id,
                currency,
                identity["timezone"],
                identity["data_mode"],
            )
        ):
            raise ValueError("approval does not bind the full receipt")
        calendar = receipt.calendar
        if not calendar.covers_from <= created_at < known_at <= calendar.covers_through:
            raise SourceRejected("COMPARISON_CALENDAR_COVERAGE")
        # Existing approval semantics allow an independent review after receipt
        # recording. They do not allow approval or receipt from the future.
        if not (
            approval.approved_at <= known_at
            and approval.valid_from <= created_at < known_at < approval.valid_through
            and receipt.recorded_at <= known_at < receipt.recorded_at + approval.max_age
        ):
            raise SourceRejected("COMPARISON_CALENDAR_UNAPPROVED")
        completed = [item.closes_at for item in calendar.sessions if item.closes_at <= known_at]
        as_of = replay._timestamp(proof["as_of"])
        if not completed or not created_at < as_of == max(completed):
            raise SourceRejected("COMPARISON_CLOSE_MISMATCH")
        return calendar
    except SourceRejected:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise SourceRejected("COMPARISON_CALENDAR_PROOF_INVALID") from None


def load(session, row, now: datetime) -> dict:
    """Capture a calendar only; price/action inputs grant no comparison authority."""
    try:
        now, created_at = replay._aware(now), replay._aware(row.created_at)
        try:
            instrument = subjects.source_subject(session, row)
        except subjects.SubjectRejected as error:
            raise SourceRejected(error.code) from None
        identity = _identity(
            {
                "instrument_id": instrument.id,
                "currency": instrument.currency,
                "timezone": instrument.timezone,
                "data_mode": row.data_mode,
            }
        )
        if identity["instrument_id"] != row.instrument_id:
            raise SourceRejected("FIXTURE_IDENTITY_REQUIRED")
        # Capture before executing adapter code; its returned payload or edits
        # to the global registry cannot authorize its own evidence.
        registry = deepcopy(valuation_sources.TRUSTED_REGISTRY)
        provider = valuation_sources.PROVIDERS.get(row.instrument_id)
        if provider is None:
            raise SourceRejected("COMPARISON_EVIDENCE_MISSING")
        try:
            supplied = valuation_sources._load(session, row, now, provider)
        except valuation_sources.SourceRejected as error:
            raise SourceRejected(error.code.replace("VALUATION_", "COMPARISON_", 1)) from None
        if not isinstance(supplied, valuation_sources.ValuationInput) or not isinstance(
            supplied.calendar, valuation_sources.CalendarReceipt
        ):
            raise SourceRejected("COMPARISON_INPUT_INVALID")
        receipt = _receipt(replay.encode(supplied.calendar))
        receipt_hash = valuation_sources.input_digest(receipt)
        matching = [
            approval
            for approval in registry
            if isinstance(approval, valuation_sources.Approval)
            and (
                approval.category,
                approval.source_id,
                approval.normalized_hash,
                approval.instrument_id,
                approval.currency,
                approval.timezone,
                approval.data_mode,
            )
            == (
                "calendar",
                receipt.source_id,
                receipt_hash,
                row.instrument_id,
                row.currency,
                identity["timezone"],
                row.data_mode,
            )
        ]
        if len(matching) != 1:
            raise SourceRejected("COMPARISON_CALENDAR_UNAPPROVED")
        proof = {
            "contract": "comparison-calendar/v1",
            "identity": identity,
            "receipt": replay.encode(receipt),
            "receipt_hash": receipt_hash,
            "approval": registry_payload(matching[0]),
            "created_at": replay.encode(created_at),
            "as_of": replay.encode(replay._aware(supplied.as_of)),
        }
        validate(
            proof,
            instrument_id=row.instrument_id,
            currency=row.currency,
            created_at=created_at,
            known_at=now,
            expected_mode=row.data_mode,
        )
        return proof
    except SourceRejected:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise SourceRejected("COMPARISON_INPUT_INVALID") from None


def point_session(inputs: dict, as_of: datetime) -> tuple[kernel.Session, str]:
    """Read the exact session/timezone from an already verified valuation report.

    The report verifier, not this parser, establishes its immutable input hash
    and original source authorization. No current provider/registry is queried.
    """
    try:
        as_of = replay._aware(as_of)
        inputs = replay._object(
            inputs,
            {"contract", "supplied", "registry", "accepted_prices", "accepted_actions", "reasons"},
            "valuation inputs",
        )
        supplied = replay._object(
            inputs["supplied"], {"as_of", "calendar", "prices", "actions"}, "valuation input"
        )
        receipt = _receipt(supplied["calendar"])
        if (
            inputs["contract"] != "valuation-input/v1"
            or replay._timestamp(supplied["as_of"]) != as_of
            or not receipt.calendar.covers_from <= as_of <= receipt.calendar.covers_through
        ):
            raise ValueError("valuation close mismatch")
        matching = [item for item in receipt.calendar.sessions if item.closes_at == as_of]
        if len(matching) != 1:
            raise ValueError("missing or ambiguous session")
        return matching[0], receipt.timezone
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError):
        raise SourceRejected("COMPARISON_POINT_CALENDAR_INVALID") from None
