"""Synthetic SQLAlchemy-shaped sessions; no database, processes or resources."""

from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from laicai.platform import security_audit_contract as contract
from laicai.platform import security_audit_store as store
from laicai.platform.security_audit_models import SecurityAuditEvent

NOW = datetime(2026, 10, 24, 4, tzinfo=UTC)
PRIVATE = "postgresql://private:secret@hidden/unsafe"
FIELDS = ("id", "ordinal", "previous_id", "occurrence_id", "occurred_at", "recorded_at", "payload")


def event(number=1, **changes):
    return contract.Event.model_validate(
        {
            "contract": contract.EVENT_CONTRACT,
            "occurrence_id": f"{number:032x}",
            "actor": "unidentified_request",
            "action": "write_rejected",
            "object_kind": "local_write_boundary",
            "object_id": None,
            "before_version": None,
            "after_version": None,
            "reason": "WRITE_HOST_REJECTED",
            "occurred_at": NOW,
        }
        | changes
    )


def record(number=1, *, ordinal=1, previous_id=None, occurred_at=NOW, recorded_at=NOW):
    value = event(number, occurred_at=occurred_at)
    return contract.Record(
        contract=contract.RECORD_CONTRACT,
        id=contract.record_id(ordinal, previous_id, value, recorded_at),
        ordinal=ordinal,
        previous_id=previous_id,
        event=value,
        recorded_at=recorded_at,
    )


def row(value):
    return SecurityAuditEvent(
        id=value.id,
        ordinal=value.ordinal,
        previous_id=value.previous_id,
        occurrence_id=value.event.occurrence_id,
        occurred_at=value.event.occurred_at,
        recorded_at=value.recorded_at,
        payload=value.event.model_dump(mode="json"),
    )


def chain(count):
    values, previous = [], None
    for number in range(1, count + 1):
        value = record(
            number,
            ordinal=number,
            previous_id=previous,
            occurred_at=NOW - timedelta(minutes=2) + timedelta(seconds=number),
            recorded_at=NOW - timedelta(minutes=1) + timedelta(seconds=number),
        )
        values.append(row(value))
        previous = value.id
    return values


def raw_rows(rows):
    return [deepcopy({key: getattr(value, key) for key in FIELDS}) for value in rows]


class FakeSession:
    def __init__(self, rows=()):
        self.rows = list(rows)
        self.no_autoflush = nullcontext()
        self.database = "laicai_test_security"
        self.identity = [
            self.database,
            "test_role",
            12345,
            "127.0.0.1",
            15432,
            store.SCHEMA_REVISION,
        ]
        self.calls = []
        self.selects = []
        self.locked = False
        self.pending = []
        self.fail_flush = False

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def execute(self, statement, parameters=None):
        sql = str(statement)
        self.calls.append(sql)
        if "current_database()" in sql:
            return SimpleNamespace(one=lambda: tuple(self.identity))
        if "pg_advisory_xact_lock" in sql:
            assert parameters == {"class_id": 91817, "object_id": 20261024}
            self.locked = True
        else:
            assert sql.startswith("SET LOCAL ")

    def scalar(self, statement):
        self.calls.append(str(statement))
        parameters = statement.compile().params
        self.selects.append((statement, parameters))
        if "occurrence_id_1" in parameters:
            return next(
                (r for r in self.rows if r.occurrence_id == parameters["occurrence_id_1"]), None
            )
        if "ordinal_1" in parameters:
            return next((r for r in self.rows if r.ordinal == parameters["ordinal_1"]), None)
        assert parameters == {"param_1": 1}
        # The fake preserves the selected physical head even when a test corrupts
        # its detached column value; do not let the fake itself fall back.
        return self.rows[-1] if self.rows else None

    def scalars(self, statement):
        self.calls.append(str(statement))
        parameters = statement.compile().params
        self.selects.append((statement, parameters))
        assert set(parameters) == {"ordinal_1", "param_1"}
        return sorted(
            (r for r in self.rows if r.ordinal <= parameters["ordinal_1"]),
            key=lambda r: r.ordinal,
            reverse=True,
        )[: parameters["param_1"]]

    def add(self, value):
        assert self.locked and isinstance(value, SecurityAuditEvent)
        self.calls.append("ADD security")
        self.pending.append(value)

    def flush(self, values):
        assert self.locked and values == self.pending
        self.calls.append("FLUSH security")
        if self.fail_flush:
            raise OSError(PRIVATE)
        self.rows.extend(values)
        self.pending.clear()


def test_first_append_gates_then_locks_writes_flushes_and_returns_verified_record():
    session = FakeSession()
    result = store.append_event(session, event(), recorded_at=NOW)
    assert result == record()
    assert "current_database()" in session.calls[0]
    assert "pg_advisory_xact_lock" in session.calls[1]
    assert session.calls[-2:] == ["ADD security", "FLUSH security"]
    assert store.record_from_row(session.rows[0]) == result
    assert all("platform_security_audit_events" in str(q) for q, _ in session.selects)


def test_same_occurrence_returns_original_without_reclocking_or_writing_after_later_append():
    rows = chain(2)
    session = FakeSession(rows)
    original = store.record_from_row(rows[0])
    before = raw_rows(rows)
    assert store.append_event(session, original.event, recorded_at=NOW) == original
    assert raw_rows(rows) == before
    assert not any(call.startswith(("ADD", "FLUSH")) for call in session.calls)


def test_same_occurrence_different_content_is_conflict_without_new_version():
    session = FakeSession([row(record())])
    with pytest.raises(store.AuditError) as error:
        store.append_event(session, event(reason="WRITE_ORIGIN_REJECTED"), recorded_at=NOW)
    assert (error.value.code, error.value.status) == ("SECURITY_AUDIT_IDEMPOTENCY_CONFLICT", 409)
    assert not session.pending and len(session.rows) == 1


@pytest.mark.parametrize("field,value", [(0, "wrong_test"), (-1, "0042_unknown"), (-1, None)])
def test_target_and_current_schema_gate_precedes_every_lock_read_and_write(field, value):
    session = FakeSession()
    session.identity[field] = value
    with pytest.raises(store.AuditError):
        store.append_event(session, event(), recorded_at=NOW)
    assert len(session.calls) == 1 and not session.locked and not session.pending


@pytest.mark.parametrize(
    "field", ["id", "ordinal", "previous_id", "occurrence_id", "occurred_at", "payload"]
)
def test_bad_latest_is_rejected_without_falling_back_or_appending(field):
    rows = chain(2)
    bad = rows[-1]
    changes = {
        "id": "f" * 64,
        "ordinal": True,
        "previous_id": None,
        "occurrence_id": "f" * 32,
        "occurred_at": NOW,
        "payload": {**bad.payload, "extra": PRIVATE},
    }
    setattr(bad, field, changes[field])
    session = FakeSession(rows)
    with pytest.raises(store.AuditError):
        store.append_event(session, event(50), recorded_at=NOW)
    assert not session.pending and not any(c.startswith("ADD") for c in session.calls)


def test_database_offset_display_is_utc_normalized_without_mutating_rows_or_payload():
    value = record()
    raw = row(value)
    zone = timezone(timedelta(hours=8))
    raw.occurred_at = raw.occurred_at.astimezone(zone)
    raw.recorded_at = raw.recorded_at.astimezone(zone)
    before = raw_rows([raw])
    assert store.record_from_row(raw) == value
    assert raw_rows([raw]) == before


@pytest.mark.parametrize("field", ["occurred_at", "recorded_at"])
def test_naive_database_clock_is_never_assumed_utc(field):
    value = row(record())
    setattr(value, field, getattr(value, field).replace(tzinfo=None))
    with pytest.raises(store.AuditError):
        store.record_from_row(value)


def test_database_timezone_normalization_does_not_relax_payload_utc():
    value = row(record())
    value.payload["occurred_at"] = "2026-10-24T12:00:00+08:00"
    with pytest.raises(store.AuditError):
        store.record_from_row(value)


@pytest.mark.parametrize("recorded_at", [NOW - timedelta(microseconds=1), NOW.replace(tzinfo=None)])
def test_append_clock_before_occurrence_or_naive_is_rejected_without_writing(recorded_at):
    session = FakeSession()
    with pytest.raises(store.AuditError):
        store.append_event(session, event(), recorded_at=recorded_at)
    assert not session.pending and not session.rows


def test_append_cannot_regress_registration_clock_of_valid_latest_head():
    session = FakeSession([row(record())])
    with pytest.raises(store.AuditError):
        store.append_event(
            session,
            event(2, occurred_at=NOW - timedelta(seconds=1)),
            recorded_at=NOW - timedelta(microseconds=1),
        )
    assert not session.pending and len(session.rows) == 1


@pytest.mark.parametrize(
    "changes", [{"unknown": True}, {"before_version": False}, {"reason": PRIVATE}]
)
def test_forged_event_instances_reject_before_database_gate(changes):
    session = FakeSession()
    with pytest.raises(store.AuditError):
        store.append_event(session, event().model_copy(update=changes), recorded_at=NOW)
    assert session.calls == [] and not session.pending


@pytest.mark.parametrize("stage", ["commit", "close", "flush"])
def test_persist_never_returns_success_before_transaction_and_session_exit(monkeypatch, stage):
    session = FakeSession()
    events = []

    class OwnedSession:
        def __init__(self, engine, *, autoflush):
            assert engine is sentinel and autoflush is False

        def __enter__(self):
            events.append("enter")
            return session

        def __exit__(self, *error):
            events.append("close")
            if stage == "close":
                raise OSError(PRIVATE)

    class Transaction:
        def __enter__(self):
            events.append("begin")

        def __exit__(self, *error):
            events.append("transaction_exit")
            if stage == "commit":
                raise OSError(PRIVATE)

    sentinel = object()
    original_guard = store.pool_read_guard
    monkeypatch.setattr(
        store,
        "pool_read_guard",
        lambda engine: nullcontext() if engine is sentinel else original_guard(engine),
    )
    session.begin = Transaction
    session.fail_flush = stage == "flush"
    monkeypatch.setattr(store, "Session", OwnedSession)
    with pytest.raises(store.AuditError) as error:
        store.persist_event(sentinel, event(), recorded_at=NOW)
    assert str(error.value) == "SECURITY_AUDIT_STORAGE_UNAVAILABLE"
    assert events == ["enter", "begin", "transaction_exit", "close"]


def test_persist_success_follows_both_exits_and_keeps_finite_sql_budgets(monkeypatch):
    session, lifecycle = FakeSession(), []
    sentinel = object()
    original_guard = store.pool_read_guard
    monkeypatch.setattr(
        store,
        "pool_read_guard",
        lambda engine: nullcontext() if engine is sentinel else original_guard(engine),
    )

    class Scope:
        def __init__(self, name):
            self.name = name

        def __enter__(self):
            return session

        def __exit__(self, *error):
            lifecycle.append(self.name)

    session.begin = lambda: Scope("transaction")
    monkeypatch.setattr(store, "Session", lambda *args, **kwargs: Scope("session"))
    assert store.persist_event(sentinel, event(), recorded_at=NOW) == record()
    assert lifecycle == ["transaction", "session"]
    assert session.calls[:2] == [
        "SET LOCAL statement_timeout = '1500ms'",
        "SET LOCAL lock_timeout = '250ms'",
    ]
