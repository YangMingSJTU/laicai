"""Detached source-capture storage boundaries; no source, database or processes."""

import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from laicai.market import calendar_receipt_contract as contract
from laicai.market import calendar_receipt_store as store
from laicai.market.collection import calendar_for_capture
from laicai.market.exchange_schedule_contract import scheduled_dates
from laicai.research.pipeline import digest

NOW = datetime(2026, 10, 26, 1, 0, tzinfo=UTC)
PRIVATE = "PRIVATE_CAPTURE_OR_DRIVER_DIAGNOSTIC"


def metadata():
    first = date(2026, 1, 1)
    opens = set(scheduled_dates())
    return {
        "basic": [
            {
                "code": "sh.510300",
                "code_name": "TEST: calendar capture",
                "ipoDate": "2012-05-28",
                "outDate": "",
                "type": "5",
                "status": "1",
            }
        ],
        "calendar": [
            {
                "calendar_date": (first + timedelta(days=n)).isoformat(),
                "is_trading_day": "1" if first + timedelta(days=n) in opens else "0",
            }
            for n in range(365)
        ],
    }


def capture(*, received_at=NOW):
    raw = json.dumps(metadata(), ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return contract.MetadataCapture(
        request_start=date(2026, 1, 1),
        request_end=date(2026, 12, 31),
        request_started_at=received_at - timedelta(seconds=1),
        received_at=received_at,
        stdout=raw,
    )


def calendar_row(calendar):
    return {
        "id": digest({"mode": "real", **calendar.model_dump(mode="json")}),
        "venue": calendar.venue,
        "timezone": calendar.timezone,
        "data_mode": "real",
        "covered_start": calendar.covered_start,
        "covered_end": calendar.covered_end,
        "as_of": calendar.as_of,
        "verified": calendar.verified,
        "sessions": [item.model_dump(mode="json") for item in calendar.sessions],
        "evidence": calendar.model_dump(mode="json", exclude={"sessions"}),
    }


def receipt_row(value, *, registered_at=NOW + timedelta(seconds=1)):
    return {
        "id": contract.capture_id(value),
        "calendar_snapshot_id": calendar_row(calendar_for_capture(value))["id"],
        "registered_at": registered_at,
        "payload": contract.capture_payload(value),
    }


class Result:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def one_or_none(self):
        return self.row


class FakeSession:
    def __init__(self, value=None):
        self.value = value or capture()
        self.calendar = calendar_row(calendar_for_capture(self.value))
        self.receipts = {}
        self.database_clock = NOW + timedelta(seconds=2)
        self.calls = []
        self.protected = 0
        self.fail_insert = None
        self.lose_insert = False
        self.dirty = {SimpleNamespace.__name__: {"unrelated": PRIVATE}}

    @property
    @contextmanager
    def no_autoflush(self):
        self.protected += 1
        try:
            yield
        finally:
            self.protected -= 1

    def execute(self, statement):
        assert self.protected == 1
        sql = str(statement)
        parameters = statement.compile().params
        self.calls.append((sql, deepcopy(parameters)))
        assert "FOR UPDATE" not in sql and not statement.get_execution_options()
        if sql.startswith("SELECT calendar_snapshots."):
            return Result(self.calendar)
        if sql.startswith("SELECT market_calendar_collection_receipts."):
            return Result(self.receipts.get(parameters["id_1"]))
        assert sql.startswith("INSERT INTO market_calendar_collection_receipts ")
        assert "ON CONFLICT (id) DO NOTHING" in sql
        assert set(parameters) == {"id", "calendar_snapshot_id", "payload"}
        if self.fail_insert is not None:
            raise self.fail_insert
        if not self.lose_insert:
            self.receipts.setdefault(
                parameters["id"], dict(parameters, registered_at=self.database_clock)
            )
        return Result(None)

    def get(self, *_):
        pytest.fail("A cached ORM object cannot establish actual stored columns")

    def flush(self):
        pytest.fail("The caller owns flushing unrelated dirty state")

    def commit(self):
        pytest.fail("The caller owns the transaction")

    rollback = commit


@pytest.fixture(autouse=True)
def current_clock(monkeypatch):
    monkeypatch.setattr(store, "utc_now", lambda: NOW + timedelta(seconds=5))


def test_append_binds_complete_calendar_and_actual_frame_without_mutating_callers():
    value = capture()
    calendar = calendar_for_capture(value)
    session = FakeSession(value)
    original = (deepcopy(session.calendar), deepcopy(session.dirty), value.stdout)
    identity = store.store_calendar_receipt(session, value, calendar)
    assert identity == contract.capture_id(value)
    assert len(session.calls) == 3 and session.protected == 0
    assert session.receipts[identity]["registered_at"] == session.database_clock
    assert "registered_at" not in session.calls[1][1]
    assert session.receipts[identity]["payload"] == contract.capture_payload(value)
    assert (session.calendar, session.dirty, value.stdout) == original


def test_duplicate_keeps_original_payload_calendar_and_database_registration():
    value = capture()
    session = FakeSession(value)
    row = receipt_row(value)
    session.receipts[row["id"]] = row
    original = deepcopy(row)
    assert store.store_calendar_receipt(session, value, calendar_for_capture(value)) == row["id"]
    assert session.receipts == {row["id"]: original}
    assert not any("UPDATE" in sql for sql, _ in session.calls)


def test_same_rows_with_new_real_receipt_clock_get_new_calendar_and_capture_ids():
    one = capture()
    two = capture(received_at=NOW + timedelta(seconds=1))
    assert contract.capture_metadata(one) == contract.capture_metadata(two)
    assert contract.capture_id(one) != contract.capture_id(two)
    assert (
        calendar_row(calendar_for_capture(one))["id"]
        != calendar_row(calendar_for_capture(two))["id"]
    )


@pytest.mark.parametrize(
    "changed",
    [
        {"as_of": NOW - timedelta(seconds=1)},
        {"verified": False},
        {"venue": "XSHE"},
        {"timezone": "UTC"},
        {"evidence_refs": ("TEST: fabricated reference",)},
        {"covered_start": date(2026, 1, 2)},
        {"sessions": ()},
    ],
)
def test_mismatched_or_shallow_copied_calendar_rejects_before_database(changed):
    value = capture()
    calendar = calendar_for_capture(value).model_copy(update=changed)
    session = FakeSession(value)
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, value, calendar)
    assert session.calls == []


@pytest.mark.parametrize("invalid", [None, {}, "TEST: capture", object()])
def test_invalid_capture_rejects_before_database(invalid):
    session = FakeSession()
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, invalid, calendar_for_capture(capture()))
    assert session.calls == []


def test_future_parent_receipt_clock_rejects_before_database():
    value = capture(received_at=NOW + timedelta(days=1))
    session = FakeSession(value)
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, value, calendar_for_capture(value))
    assert session.calls == []


@pytest.mark.parametrize(
    "field,changed",
    [
        ("id", "0" * 64),
        ("venue", "XSHE"),
        ("timezone", "UTC"),
        ("data_mode", "fixture"),
        ("covered_end", date(2026, 12, 30)),
        ("as_of", NOW + timedelta(microseconds=1)),
        ("verified", 1),
        ("verified", False),
        ("sessions", []),
        ("evidence", {}),
    ],
)
def test_actual_calendar_mismatch_prevents_receipt_append(field, changed):
    value = capture()
    session = FakeSession(value)
    session.calendar[field] = changed
    original = deepcopy(session.calendar)
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, value, calendar_for_capture(value))
    assert len(session.calls) == 1 and session.receipts == {}
    assert session.calendar == original


def test_bad_existing_calendar_json_boolean_cannot_pass_python_true_equals_one():
    value = capture()
    session = FakeSession(value)
    session.calendar["evidence"]["verified"] = 1
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, value, calendar_for_capture(value))
    assert len(session.calls) == 1 and not session.receipts


def test_missing_calendar_never_receives_a_receipt():
    session = FakeSession()
    session.calendar = None
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, session.value, calendar_for_capture(session.value))
    assert len(session.calls) == 1


@pytest.mark.parametrize(
    "field,changed",
    [
        ("id", "f" * 64),
        ("calendar_snapshot_id", "f" * 64),
        ("payload", {}),
        ("registered_at", NOW - timedelta(microseconds=1)),
        ("registered_at", NOW + timedelta(seconds=6)),
        ("registered_at", NOW.replace(tzinfo=None)),
        ("registered_at", NOW.isoformat()),
    ],
)
def test_duplicate_bad_actual_row_rejects_without_rewriting_it(field, changed):
    value = capture()
    session = FakeSession(value)
    row = receipt_row(value)
    row[field] = changed
    session.receipts[contract.capture_id(value)] = row
    original = deepcopy(session.receipts)
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, value, calendar_for_capture(value))
    assert session.receipts == original and len(session.calls) == 3


def test_lost_insert_readback_is_not_a_success():
    session = FakeSession()
    session.lose_insert = True
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, session.value, calendar_for_capture(session.value))
    assert len(session.calls) == 3 and not session.receipts


@pytest.mark.parametrize("error", [RuntimeError(PRIVATE), KeyboardInterrupt(), SystemExit()])
def test_original_insert_failure_preserved_without_commit_or_rollback(error):
    session = FakeSession()
    session.fail_insert = error
    with pytest.raises(type(error)) as caught:
        store.store_calendar_receipt(session, session.value, calendar_for_capture(session.value))
    assert caught.value is error and len(session.calls) == 2 and session.protected == 0


def test_pure_stored_admission_returns_original_capture_without_database_io():
    value = capture()
    row = receipt_row(value)
    calendar = calendar_row(calendar_for_capture(value))
    original = deepcopy((row, calendar))
    assert store.admit_stored_receipt(row, calendar, checked_at=NOW + timedelta(seconds=5)) == value
    assert (row, calendar) == original


def test_database_offset_clock_normalizes_for_comparison_without_rewriting_it():
    value = capture()
    row = receipt_row(
        value, registered_at=(NOW + timedelta(seconds=1)).astimezone(timezone(timedelta(hours=8)))
    )
    before = deepcopy(row)
    store.admit_stored_receipt(
        row, calendar_row(calendar_for_capture(value)), checked_at=NOW + timedelta(seconds=2)
    )
    assert row == before


@pytest.mark.parametrize("bad", [None, {}, {"extra": PRIVATE}])
def test_pure_stored_admission_fails_with_closed_error(bad):
    with pytest.raises(store.CalendarReceiptStorageRejected) as caught:
        store.admit_stored_receipt(bad, {}, checked_at=NOW)
    assert str(caught.value) == caught.value.code == "CALENDAR_RECEIPT_STORAGE_INVALID"
    assert PRIVATE not in str(caught.value)


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, SystemExit])
def test_original_contract_cancellation_is_preserved(monkeypatch, interruption):
    error = interruption()
    session = FakeSession()
    calendar = calendar_for_capture(session.value)

    def stop(_):
        raise error

    monkeypatch.setattr(store.contract, "admit_capture", stop)
    with pytest.raises(interruption) as caught:
        store.store_calendar_receipt(session, session.value, calendar)
    assert caught.value is error and session.calls == []


@pytest.mark.parametrize(
    "kind",
    [
        "extra",
        "pydantic_extra",
        "bool_verified",
        "bool_date",
        "list_refs",
        "nested_extra",
        "nested_bool_date",
        "nested_bad_clock",
    ],
)
def test_hidden_or_shallow_mutated_model_state_is_not_sanitized_by_dump(kind):
    session = FakeSession()
    calendar = calendar_for_capture(session.value)
    if kind == "extra":
        calendar = calendar.model_copy(update={"extra": PRIVATE})
    elif kind == "pydantic_extra":
        object.__setattr__(calendar, "__pydantic_extra__", {"extra": PRIVATE})
    elif kind == "bool_verified":
        calendar = calendar.model_copy(update={"verified": 1})
    elif kind == "bool_date":
        calendar = calendar.model_copy(update={"covered_start": True})
    elif kind == "list_refs":
        calendar = calendar.model_copy(update={"evidence_refs": list(calendar.evidence_refs)})
    else:
        fields = {
            "nested_extra": {"extra": PRIVATE},
            "nested_bool_date": {"trading_date": True},
            "nested_bad_clock": {"close_at": NOW.replace(tzinfo=None)},
        }
        changed = calendar.sessions[0].model_copy(update=fields[kind])
        calendar = calendar.model_copy(update={"sessions": (changed, *calendar.sessions[1:])})
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, session.value, calendar)
    assert session.calls == []


def test_missing_calendar_argument_cannot_create_receipt_from_capture_alone():
    session = FakeSession()
    with pytest.raises(store.CalendarReceiptStorageRejected):
        store.store_calendar_receipt(session, session.value, None)
    assert session.calls == []
