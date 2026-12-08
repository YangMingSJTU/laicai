"""Reviewed regular-session references, never actual opening or execution evidence.

Only these exact four official originals were reviewed. A source change requires
a new review, not a permissive parser or a fallback to an older successful read.
The annual schedule does not establish absence of exceptional market closures.
"""

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta


@dataclass(frozen=True)
class SourceSpec:
    kind: str
    url: str
    sha256: str
    byte_length: int
    published_on: str


_ROOT = "https://www.sse.com.cn/"
_RULE_ROOT = _ROOT + "lawandrules/sselawsrules2025/stocks/exchange/c/"
SOURCES = (
    SourceSpec(
        "rule_notice",
        _RULE_ROOT + "c_20260424_10816482.shtml",
        "758840542d49dd5d448a4ff8f42e9210085afef7b5e5c01d2f56adfc4c8151c4",
        33615,
        "2026-04-24",
    ),
    SourceSpec(
        "rules",
        _RULE_ROOT + "10816482/files/e3a3b98e36894edca77841837936e006.docx",
        "fc922c433438b2636cb631eab25cca405209712acbb6aaded768c45456ff8888",
        65302,
        "2026-04-24",
    ),
    SourceSpec(
        "deferred",
        _RULE_ROOT + "10816482/files/c4510656662e48dc9d8d0deb8cc864b3.docx",
        "f4a0d0976a01e3e95f82460170900993824b70d91183e42d09e13ba10a9958c5",
        16476,
        "2026-04-24",
    ),
    SourceSpec(
        "holidays",
        _ROOT + "disclosure/announcement/general/c/c_20251222_10802507.shtml",
        "090c75b3fb9bbcbd447fd93607e28cca821603b897a58ef7df84eb05ea4be841",
        28062,
        "2025-12-22",
    ),
)
CONTRACT = "sse-regular-session-source/v1"
MAX_PAYLOAD_BYTES = 1_048_576
_INSTANT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
    r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)\Z",
    re.ASCII,
)
SEGMENTS = (
    ("opening_auction", "09:15", "09:25"),
    ("continuous_am", "09:30", "11:30"),
    ("continuous_pm", "13:00", "14:57"),
    ("closing_auction", "14:57", "15:00"),
)
_CLOSURES = (
    (date(2026, 1, 1), date(2026, 1, 4)),
    (date(2026, 2, 15), date(2026, 2, 23)),
    (date(2026, 4, 4), date(2026, 4, 6)),
    (date(2026, 5, 1), date(2026, 5, 5)),
    (date(2026, 6, 19), date(2026, 6, 21)),
    (date(2026, 9, 25), date(2026, 9, 27)),
    (date(2026, 10, 1), date(2026, 10, 7)),
)


class ScheduleRejected(ValueError):
    """A fixed safe failure, without raw source or driver diagnostics."""

    def __init__(self):
        super().__init__("EXCHANGE_SESSION_REFERENCE_INVALID")


def instant(value: object) -> datetime:
    if type(value) is not str or not _INSTANT.fullmatch(value):
        raise ScheduleRejected()
    try:
        parsed = datetime.fromisoformat(value)
        if parsed.isoformat()[:19] != value[:19]:
            raise ScheduleRejected()
        return parsed
    except (ValueError, OverflowError):
        raise ScheduleRejected() from None


def _clock(value: object) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise ScheduleRejected()
    return value.astimezone(UTC)


def canonical_bytes(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def validate_payload(payload: object) -> dict:
    if (
        type(payload) is not dict
        or payload.keys() != {"contract", "documents"}
        or payload["contract"] != CONTRACT
        or type(payload["documents"]) is not list
        or len(payload["documents"]) != len(SOURCES)
    ):
        raise ScheduleRejected()
    previous = None
    documents = []
    for source, document in zip(SOURCES, payload["documents"], strict=True):
        if (
            type(document) is not dict
            or document.keys()
            != {"kind", "url", "sha256", "byte_length", "received_at", "body_base64"}
            or document["kind"] != source.kind
            or document["url"] != source.url
            or document["sha256"] != source.sha256
            or type(document["byte_length"]) is not int
            or document["byte_length"] != source.byte_length
            or type(document["body_base64"]) is not str
            or len(document["body_base64"]) != 4 * ((source.byte_length + 2) // 3)
        ):
            raise ScheduleRejected()
        received = instant(document["received_at"])
        if received.date() < date.fromisoformat(source.published_on) or (
            previous is not None and received < previous
        ):
            raise ScheduleRejected()
        previous = received
        try:
            body = base64.b64decode(document["body_base64"], validate=True)
        except (ValueError, binascii.Error):
            raise ScheduleRejected() from None
        if (
            len(body) != source.byte_length
            or base64.b64encode(body).decode("ascii") != document["body_base64"]
            or hashlib.sha256(body).hexdigest() != source.sha256
        ):
            raise ScheduleRejected()
        documents.append(dict(document))
    result = {"contract": CONTRACT, "documents": documents}
    if len(canonical_bytes(result)) > MAX_PAYLOAD_BYTES:
        raise ScheduleRejected()
    return result


def payload_id(payload: object) -> str:
    return hashlib.sha256(canonical_bytes(validate_payload(payload))).hexdigest()


def scheduled_dates() -> tuple[date, ...]:
    """Annual-notice plan only; no exceptional closure or actual-session claim."""
    first = date(2026, 1, 1)
    return tuple(
        day
        for offset in range(365)
        for day in (first + timedelta(days=offset),)
        if day.weekday() < 5 and not any(start <= day <= end for start, end in _CLOSURES)
    )


def public_reference(payload: object, recorded_at: datetime, checked_at: datetime) -> dict:
    checked = validate_payload(payload)
    received = instant(checked["documents"][-1]["received_at"])
    recorded, now = _clock(recorded_at), _clock(checked_at)
    if not received <= recorded <= now:
        raise ScheduleRejected()
    days = scheduled_dates()
    return {
        "evidence_id": payload_id(checked),
        "recorded_at": recorded.isoformat(),
        "received_at": received.isoformat(),
        "effective_from": "2026-07-06",
        "calendar_year": 2026,
        "scheduled_days": len(days),
        "first_scheduled_day": days[0].isoformat(),
        "last_scheduled_day": days[-1].isoformat(),
        "exception_coverage": "unverified",
        "simulation_enabled": False,
        "segments": [{"kind": kind, "start": start, "end": end} for kind, start, end in SEGMENTS],
        "sources": [
            {
                "kind": source.kind,
                "url": source.url,
                "sha256": source.sha256,
                "byte_length": source.byte_length,
                "received_at": document["received_at"],
                "published_on": source.published_on,
            }
            for source, document in zip(SOURCES, checked["documents"], strict=True)
        ],
    }
