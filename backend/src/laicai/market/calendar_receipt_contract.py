"""Pure evidence for an actual SDK-decoded metadata stdout capture.

These are parent process clocks and original child stdout bytes, not upstream
wire bytes, a published-at timestamp, database commit proof or source approval.
Only the normal transport establishes that a capture actually took place.
"""

import base64
import binascii
import hashlib
import json
from dataclasses import dataclass
from datetime import date, datetime, timedelta

CONTRACT = "baostock-metadata-capture/v1"
EVIDENCE_LEVEL = "sdk_decoded_stdout_json"
MAX_STDOUT_BYTES = 2 * 1024 * 1024
MAX_PAYLOAD_BYTES = 4 * 1024 * 1024
BASIC_FIELDS = ("code", "code_name", "ipoDate", "outDate", "type", "status")
CALENDAR_FIELDS = ("calendar_date", "is_trading_day")
_PAYLOAD_FIELDS = frozenset(
    {
        "contract",
        "evidence_level",
        "operation",
        "request_start",
        "request_end",
        "request_started_at",
        "received_at",
        "stdout_bytes",
        "stdout_sha256",
        "stdout_base64",
        "metadata_sha256",
    }
)


class CaptureRejected(ValueError):
    def __init__(self):
        self.code = "CALENDAR_METADATA_CAPTURE_INVALID"
        super().__init__(self.code)


@dataclass(frozen=True, slots=True)
class MetadataCapture:
    request_start: date
    request_end: date
    request_started_at: datetime
    received_at: datetime
    stdout: bytes


def _require(value):
    if not value:
        raise CaptureRejected()


def _json_value(value):
    if value is None or type(value) in (str, bool, int):
        return
    if type(value) is list:
        for item in value:
            _json_value(item)
        return
    if type(value) is dict and all(type(key) is str for key in value):
        for item in value.values():
            _json_value(item)
        return
    raise CaptureRejected()


def canonical_bytes(value) -> bytes:
    """Canonical ordinary JSON objects/arrays, without float or implicit coercion."""
    try:
        _json_value(value)
        return json.dumps(
            value, sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
        ).encode("ascii")
    except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError):
        raise CaptureRejected() from None


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _clock(value):
    _require(type(value) is datetime and value.utcoffset() == timedelta(0))
    return value


def _stamp(value):
    return _clock(value).isoformat(timespec="microseconds")


def _parse_clock(value):
    _require(type(value) is str)
    result = _clock(datetime.fromisoformat(value))
    _require(_stamp(result) == value)
    return result


def _parse_date(value):
    _require(type(value) is str)
    result = date.fromisoformat(value)
    _require(result.isoformat() == value)
    return result


def _request(start, end):
    _require(type(start) is type(end) is date)
    _require(1990 <= start.year <= 2100)
    _require(start == date(start.year, 1, 1) and end == date(start.year, 12, 31))


def _metadata(raw, start, end):
    def pairs(items):
        value = {}
        for name, item in items:
            _require(name not in value)
            value[name] = item
        return value

    def invalid(_value):
        raise CaptureRejected()

    result = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=pairs,
        parse_float=invalid,
        parse_constant=invalid,
    )
    _require(type(result) is dict and set(result) == {"basic", "calendar"})
    for key, fields, count in (
        ("basic", BASIC_FIELDS, 1),
        ("calendar", CALENDAR_FIELDS, (end - start).days + 1),
    ):
        rows = result[key]
        _require(type(rows) is list and len(rows) == count)
        for row in rows:
            _require(type(row) is dict and set(row) == set(fields))
            for value in row.values():
                _require(type(value) is str and len(value) <= 128)
                value.encode("utf-8")  # Reject isolated Unicode surrogates.
    for offset, row in enumerate(result["calendar"]):
        _require(row["calendar_date"] == (start + timedelta(days=offset)).isoformat())
        _require(row["is_trading_day"] in ("0", "1"))
    return result


def admit_capture(value) -> MetadataCapture:
    """Revalidate every original; frozen dataclass construction alone is no admission."""
    try:
        _require(type(value) is MetadataCapture)
        _request(value.request_start, value.request_end)
        _require(_clock(value.request_started_at) <= _clock(value.received_at))
        _require(type(value.stdout) is bytes and 0 < len(value.stdout) <= MAX_STDOUT_BYTES)
        _metadata(value.stdout, value.request_start, value.request_end)
        return value
    except CaptureRejected:
        raise
    except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError, AttributeError):
        raise CaptureRejected() from None


def capture_metadata(value) -> dict:
    """Return a fresh strict decode; never retain a mutable trusted row cache."""
    checked = admit_capture(value)
    return _metadata(checked.stdout, checked.request_start, checked.request_end)


def capture_payload(value) -> dict:
    checked = admit_capture(value)
    metadata = capture_metadata(checked)
    payload = {
        "contract": CONTRACT,
        "evidence_level": EVIDENCE_LEVEL,
        "operation": "metadata",
        "request_start": checked.request_start.isoformat(),
        "request_end": checked.request_end.isoformat(),
        "request_started_at": _stamp(checked.request_started_at),
        "received_at": _stamp(checked.received_at),
        "stdout_bytes": len(checked.stdout),
        "stdout_sha256": _sha(checked.stdout),
        "stdout_base64": base64.b64encode(checked.stdout).decode("ascii"),
        "metadata_sha256": _sha(canonical_bytes(metadata)),
    }
    _require(len(canonical_bytes(payload)) <= MAX_PAYLOAD_BYTES)
    return payload


def capture_id(value) -> str:
    return _sha(canonical_bytes(capture_payload(value)))


def capture_from_payload(payload) -> MetadataCapture:
    try:
        _require(type(payload) is dict and set(payload) == _PAYLOAD_FIELDS)
        _require(len(canonical_bytes(payload)) <= MAX_PAYLOAD_BYTES)
        _require(type(payload["stdout_bytes"]) is int)
        _require(0 < payload["stdout_bytes"] <= MAX_STDOUT_BYTES)
        _require(type(payload["stdout_base64"]) is str)
        _require(len(payload["stdout_base64"]) == 4 * ((payload["stdout_bytes"] + 2) // 3))
        raw = base64.b64decode(payload["stdout_base64"], validate=True)
        _require(base64.b64encode(raw).decode("ascii") == payload["stdout_base64"])
        value = MetadataCapture(
            request_start=_parse_date(payload["request_start"]),
            request_end=_parse_date(payload["request_end"]),
            request_started_at=_parse_clock(payload["request_started_at"]),
            received_at=_parse_clock(payload["received_at"]),
            stdout=raw,
        )
        _require(capture_payload(value) == payload)
        return value
    except CaptureRejected:
        raise
    except (ValueError, TypeError, OverflowError, RecursionError, UnicodeError, binascii.Error):
        raise CaptureRejected() from None
