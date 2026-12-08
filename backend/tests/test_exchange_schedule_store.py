"""Source storage mechanics with an independent synthetic contract and no I/O."""

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from laicai.market import exchange_schedule_store as store

NOW = datetime(2026, 10, 24, 3, 0, tzinfo=UTC)
PRIVATE = "PRIVATE_SOURCE_BODY_OR_DRIVER_ERROR"


def payload(number=1):
    return {"contract": "synthetic-storage/v1", "number": number}


def identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()


def row(number=1, *, recorded_at=NOW):
    value = payload(number)
    return SimpleNamespace(id=identity(value), recorded_at=recorded_at, payload=value)


@pytest.fixture(autouse=True)
def independent_contract(monkeypatch):
    def validate(value):
        if (
            type(value) is not dict
            or set(value) != {"contract", "number"}
            or value["contract"] != "synthetic-storage/v1"
            or type(value["number"]) is not int
        ):
            raise ValueError(PRIVATE)
        return deepcopy(value)

    def public(value, recorded_at, checked_at):
        validate(value)
        if recorded_at > checked_at:
            raise ValueError(PRIVATE)
        return {
            "id": identity(value),
            "recorded_at": recorded_at.isoformat(),
            "checked_at": checked_at.isoformat(),
            "number": value["number"],
        }

    monkeypatch.setattr(store.contract, "validate_payload", validate)
    monkeypatch.setattr(store.contract, "payload_id", identity)
    monkeypatch.setattr(store.contract, "public_reference", public)
    monkeypatch.setattr(store, "utc_now", lambda: NOW)


class FakeSession:
    def __init__(self, rows=(), *, database_clock=NOW):
        self.rows = list(rows)
        self.database_clock = database_clock
        self.calls = []
        self.protected = 0
        self.fail_insert = False
        self.lose_insert = False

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
        self.calls.append((sql, parameters))
        assert sql.startswith("INSERT INTO market_exchange_schedule_receipts ")
        assert "ON CONFLICT (id) DO NOTHING" in sql
        assert set(parameters) == {"id", "payload"}
        if self.fail_insert:
            raise RuntimeError(PRIVATE)
        if not self.lose_insert and not any(r.id == parameters["id"] for r in self.rows):
            self.rows.append(
                SimpleNamespace(
                    id=parameters["id"],
                    payload=deepcopy(parameters["payload"]),
                    recorded_at=self.database_clock,
                )
            )

    def scalar(self, statement):
        assert self.protected == 1
        sql = str(statement)
        parameters = statement.compile().params
        self.calls.append((sql, parameters))
        assert sql.startswith("SELECT ") and "FOR UPDATE" not in sql
        assert statement.get_execution_options()["populate_existing"] is True
        if "id_1" in parameters:
            return next((r for r in self.rows if r.id == parameters["id_1"]), None)
        assert parameters == {"param_1": 1}
        assert "ORDER BY market_exchange_schedule_receipts.recorded_at DESC" in sql
        assert "market_exchange_schedule_receipts.id DESC" in sql
        # Preserve the selected physical head even when tests corrupt its columns.
        return self.rows[-1] if self.rows else None


def test_new_append_uses_database_default_clock_and_no_commit_or_flush():
    database_clock = NOW + timedelta(seconds=2)
    session = FakeSession(database_clock=database_clock)
    original = payload()
    assert store.store_schedule_reference(session, original) == identity(original)
    assert original == payload()
    assert len(session.calls) == 2 and session.protected == 0
    assert session.rows[0].recorded_at == database_clock
    assert "recorded_at" not in session.calls[0][1]


def test_repeated_id_retains_original_timestamp_and_payload():
    original = row(recorded_at=NOW - timedelta(days=4))
    session = FakeSession([original])
    before = deepcopy(vars(original))
    assert store.store_schedule_reference(session, payload()) == original.id
    assert len(session.rows) == 1 and vars(original) == before
    assert "DO NOTHING" in session.calls[0][0]
    assert "UPDATE" not in session.calls[0][0]


def test_new_body_appends_without_overwriting_prior_receipt():
    original = row(recorded_at=NOW - timedelta(days=1))
    session = FakeSession([original])
    assert store.store_schedule_reference(session, payload(2)) == identity(payload(2))
    assert len(session.rows) == 2 and vars(session.rows[0]) == vars(original)


@pytest.mark.parametrize("invalid", [None, [], {}, {"extra": PRIVATE}, payload(True)])
def test_invalid_payload_rejected_before_any_database_operation(invalid):
    session = FakeSession()
    with pytest.raises(
        store.ExchangeScheduleStorageRejected, match="^EXCHANGE_SCHEDULE_STORAGE_INVALID$"
    ):
        store.store_schedule_reference(session, invalid)
    assert session.calls == [] and not session.rows


@pytest.mark.parametrize("invalid", [None, NOW.replace(tzinfo=None), NOW.isoformat(), 0, True])
def test_invalid_check_clock_does_not_query(invalid):
    session = FakeSession()
    with pytest.raises(store.ExchangeScheduleStorageRejected):
        store.get_schedule_reference(session, invalid)
    assert session.calls == []


def test_empty_reference_is_none_after_only_one_nonlocking_read():
    session = FakeSession()
    assert store.get_schedule_reference(session, NOW) is None
    assert len(session.calls) == 1 and session.protected == 0


def test_latest_read_uses_single_bounded_descending_selection():
    session = FakeSession([row(1, recorded_at=NOW - timedelta(days=1)), row(2)])
    before = deepcopy([vars(item) for item in session.rows])
    result = store.get_schedule_reference(session, NOW)
    assert result["number"] == 2 and result["recorded_at"] == NOW.isoformat()
    assert len(session.calls) == 1
    assert [vars(item) for item in session.rows] == before


@pytest.mark.parametrize(
    "field,changed",
    [
        ("id", "f" * 64),
        ("id", None),
        ("payload", {"secret": PRIVATE}),
        ("recorded_at", NOW.replace(tzinfo=None)),
        ("recorded_at", NOW + timedelta(microseconds=1)),
        ("recorded_at", NOW.isoformat()),
    ],
)
def test_corrupt_newest_rejects_without_older_fallback(field, changed):
    latest = row(2)
    setattr(latest, field, changed)
    session = FakeSession([row(1, recorded_at=NOW - timedelta(days=1)), latest])
    with pytest.raises(store.ExchangeScheduleStorageRejected) as error:
        store.get_schedule_reference(session, NOW)
    assert str(error.value) == error.value.code == "EXCHANGE_SCHEDULE_STORAGE_INVALID"
    assert PRIVATE not in str(error.value)
    assert len(session.calls) == 1 and len(session.rows) == 2


def test_database_offsets_normalize_but_do_not_mutate_original_row():
    zone = timezone(timedelta(hours=8))
    value = row(recorded_at=NOW.astimezone(zone))
    session = FakeSession([value])
    before = deepcopy(vars(value))
    assert store.get_schedule_reference(session, NOW)["recorded_at"] == NOW.isoformat()
    assert vars(value) == before


def test_hash_mismatch_existing_id_is_not_replaced():
    value = row()
    value.payload = payload(2)
    session = FakeSession([value])
    before = deepcopy(vars(value))
    with pytest.raises(store.ExchangeScheduleStorageRejected):
        store.store_schedule_reference(session, payload())
    assert len(session.rows) == 1 and vars(value) == before


def test_missing_insert_readback_is_not_success():
    session = FakeSession()
    session.lose_insert = True
    with pytest.raises(store.ExchangeScheduleStorageRejected):
        store.store_schedule_reference(session, payload())
    assert len(session.calls) == 2 and session.rows == []


def test_source_future_rejection_precedes_insert(monkeypatch):
    def reject(*_):
        raise ValueError(PRIVATE)

    monkeypatch.setattr(store.contract, "public_reference", reject)
    session = FakeSession()
    with pytest.raises(store.ExchangeScheduleStorageRejected):
        store.store_schedule_reference(session, payload())
    assert session.calls == [] and session.rows == []


def test_write_failure_is_not_relabelled_as_success_or_rollback():
    session = FakeSession()
    session.fail_insert = True
    with pytest.raises(RuntimeError, match=PRIVATE):
        store.store_schedule_reference(session, payload())
    assert len(session.calls) == 1 and not session.rows and session.protected == 0


@pytest.mark.parametrize("interruption", [KeyboardInterrupt, SystemExit])
def test_original_interruption_from_contract_is_preserved(monkeypatch, interruption):
    error = interruption()

    def interrupt(_):
        raise error

    monkeypatch.setattr(store.contract, "validate_payload", interrupt)
    session = FakeSession()
    with pytest.raises(interruption) as captured:
        store.store_schedule_reference(session, payload())
    assert captured.value is error and session.calls == []
