"""Fixed-watermark incident timelines use fake sessions, never PostgreSQL."""

from copy import deepcopy
from datetime import timedelta, timezone

import pytest
from test_alert_routes import alert
from test_incident_store import (
    NOW,
    Session,
    append,
    command,
    db_clocks,
    db_timezone,
    finding,
    scan_finding,
)

from laicai.platform import incident_store as store
from laicai.platform.incident_models import PlatformIncident


class TimelineSession(Session):
    def scalars(self, statement):
        parameters = statement.compile().params
        binding_query = statement.column_descriptions[0]["entity"] is PlatformIncident
        if (binding_query and "id_1" not in parameters) or (
            not binding_query and "incident_id_1" not in parameters
        ):
            return super().scalars(statement)
        self.calls.append(str(statement))
        if binding_query:
            return [
                row
                for row in self.bindings.values()
                if row.id == parameters["id_1"] and row.source_scope in parameters["source_scope_1"]
            ]
        return sorted(
            (
                row
                for row in self.events
                if row.incident_id == parameters["incident_id_1"]
                and row.sequence <= parameters.get("sequence_1", self.counter)
            ),
            key=lambda row: row.sequence,
        )


def timeline(session, event, *, scope="real", watermark=None, expected=None, at=NOW):
    return store.read_timeline(
        session,
        scope=scope,
        incident_id=event.incident_id,
        watermark=session.counter if watermark is None else watermark,
        expected_event_id=event.id if expected is None else expected,
        checked_at=at,
    )


def chain(session):
    # Scan coverage remains sampled; all four task kinds now use durable sources.
    first = append(session, scan_finding())
    store.acknowledge(session, incident_id=first.incident_id, command=command(first), now=NOW)
    second = append(session, scan_finding(mode="research_only"))
    missing = store.append_not_reported(
        session, first.incident_id, detected_at=NOW, recorded_at=NOW
    )
    store.acknowledge(
        session, incident_id=first.incident_id, command=command(missing, number=2), now=NOW
    )
    return first, second, session.events[-1]


def test_each_event_has_its_then_current_record_and_only_its_own_acknowledgement():
    session = TimelineSession()
    first, second, head = chain(session)
    entries = timeline(session, head)
    assert [entry.sequence for entry in entries] == [5, 4, 3, 2, 1]
    assert [entry.record.version for entry in entries] == [5, 4, 3, 2, 1]
    assert [entry.event_type for entry in entries] == [
        "acknowledged",
        "not_reported",
        "observed",
        "acknowledged",
        "observed",
    ]
    assert [entry.record.state for entry in entries] == [
        "unverified",
        "unverified",
        "open",
        "open",
        "open",
    ]
    for index, entry in enumerate(entries):
        record = entry.record
        assert record.incident_id == first.incident_id
        assert record.first_detected_at == NOW
        assert record.binding == entries[-1].record.binding
        assert record.history_terminal is False
        assert entry.previous_event_id == (
            entries[index + 1].record.event_id if index + 1 < len(entries) else None
        )
        if entry.event_type == "acknowledged":
            assert record.acknowledgement.event_id == record.event_id
            assert record.acknowledgement.acknowledged_event_id == entry.previous_event_id
        else:
            assert record.acknowledgement is None
    assert entries[2].record.event_id == second.id
    assert entries[-1].record.event_id == first.id
    assert entries[0].record.snapshot.scan.worker_mode == "research_only"
    assert entries[-1].record.snapshot.scan.worker_mode == "full"


def test_global_sequence_gaps_do_not_become_stream_ordinal_gaps():
    session = TimelineSession()
    first = append(session)
    append(session, finding(task=alert(2)))
    head = append(session, finding(task={**alert(), "attempt": 2}))
    entries = timeline(session, head)
    assert [entry.sequence for entry in entries] == [3, 1]
    assert [entry.record.version for entry in entries] == [2, 1]
    assert entries[0].previous_event_id == first.id


def test_fixed_prefix_ignores_new_head_and_even_bad_later_data():
    session = TimelineSession()
    first = append(session)
    expected = timeline(session, first, watermark=1)
    later = append(session, finding(task={**alert(), "attempt": 2}), at=NOW + timedelta(seconds=1))
    later.snapshot["task"]["message"] = "SECRET later corrupted record"
    later.recorded_at = NOW.replace(tzinfo=None)
    assert timeline(session, first, watermark=1) == expected


def test_frozen_head_mismatch_is_conflict_even_if_expected_exists_in_prefix():
    session = TimelineSession()
    first, second, head = chain(session)
    with pytest.raises(store.IncidentError, match="^INCIDENT_HEAD_CHANGED$") as error:
        timeline(session, head, expected=first.id)
    assert error.value.status == 409
    assert timeline(session, second, watermark=3)[0].record.event_id == second.id


@pytest.mark.parametrize("scope", ["real", "fixture"])
def test_shared_binding_is_visible_from_both_views_without_duplicate_events(scope):
    session = TimelineSession()
    event = append(session, scan_finding())
    entries = timeline(session, event, scope=scope)
    assert len(entries) == 1 and entries[0].record.binding.source_scope == "shared"


@pytest.mark.parametrize("source_scope,view", [("fixture", "real"), ("real", "fixture")])
def test_other_scope_is_404_and_never_selects_hidden_event_prefix(source_scope, view):
    session = TimelineSession()
    event = append(session, finding(scope=source_scope))
    session.calls.clear()
    with pytest.raises(store.IncidentError, match="^INCIDENT_NOT_FOUND$") as error:
        timeline(session, event, scope=view)
    assert error.value.status == 404
    assert not any("ORDER BY platform_incident_events.sequence" in sql for sql in session.calls)


@pytest.mark.parametrize("missing", ["binding", "watermark_prefix"])
def test_not_present_in_snapshot_is_404(missing):
    session = TimelineSession()
    if missing == "watermark_prefix":
        append(session, finding(task=alert(2)))
    event = append(session)
    if missing == "binding":
        del session.bindings[event.incident_id]
    with pytest.raises(store.IncidentError, match="^INCIDENT_NOT_FOUND$"):
        timeline(session, event, watermark=1)


def test_watermark_above_global_committed_max_is_conflict():
    session = TimelineSession()
    event = append(session)
    with pytest.raises(store.IncidentError, match="^INCIDENT_WATERMARK_INVALID$") as error:
        timeline(session, event, watermark=2)
    assert error.value.status == 409


@pytest.mark.parametrize(
    "field,value",
    [
        ("scope", "shared"),
        ("incident_id", "A" * 64),
        ("expected_event_id", "private SECRET"),
        ("watermark", True),
        ("watermark", 0),
        ("watermark", -1),
        ("watermark", 9007199254740992),
        ("checked_at", NOW.replace(tzinfo=None)),
        ("checked_at", NOW.astimezone(timezone(timedelta(hours=8)))),
    ],
)
def test_invalid_inputs_are_static_and_do_not_read_storage(field, value):
    session = TimelineSession()
    event = append(session)
    session.calls.clear()
    arguments = dict(
        scope="real",
        incident_id=event.incident_id,
        watermark=1,
        expected_event_id=event.id,
        checked_at=NOW,
    )
    arguments[field] = value
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$") as error:
        store.read_timeline(session, **arguments)
    assert "SECRET" not in str(error.value)
    assert session.calls == []


@pytest.mark.parametrize("database", ["laicai_preview", "laicai_contest"])
def test_fixture_gate_uses_actual_test_database_before_ledger_reads(database):
    session = TimelineSession()
    event = append(session, finding(scope="fixture"))
    session.database = session.connected = database
    session.calls.clear()
    with pytest.raises(store.IncidentError, match="^INCIDENTS_FIXTURE_ISOLATION_REQUIRED$"):
        timeline(session, event, scope="fixture")
    assert session.calls == ["SELECT current_database()"]


def test_real_scope_also_checks_actual_database_and_driver_errors_are_safe():
    session = TimelineSession()
    event = append(session)
    session.connected = "other"
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        timeline(session, event)
    session.fail = True
    with pytest.raises(store.IncidentError) as error:
        timeline(session, event)
    assert str(error.value) == "INCIDENTS_STORAGE_UNAVAILABLE"
    assert error.value.__suppress_context__


@pytest.mark.parametrize(
    "change",
    ["id", "signature", "ordinal", "previous", "recorded", "source", "snapshot", "missing"],
)
def test_old_corrupted_event_cannot_hide_behind_a_valid_latest_head(change):
    session = TimelineSession()
    first, _, head = chain(session)
    if change == "id":
        first.id = "f" * 64
    elif change == "signature":
        first.signature = "f" * 64
    elif change == "ordinal":
        first.ordinal = 2
    elif change == "previous":
        first.previous_event_id = "f" * 64
    elif change == "recorded":
        first.recorded_at = NOW + timedelta(seconds=1)
    elif change == "source":
        first.source_occurred_at = NOW + timedelta(seconds=1)
    elif change == "snapshot":
        first.snapshot["scan"]["item"]["reason_code"] = "SECRET corrupted history"
    else:
        session.events.remove(first)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$") as error:
        timeline(session, head)
    assert "SECRET" not in str(error.value)


def test_full_stream_is_validated_once_with_one_hash_recompute_per_event(monkeypatch):
    session = TimelineSession()
    _, _, head = chain(session)
    count = 0
    original = store.event_id

    def counted(event):
        nonlocal count
        count += 1
        return original(event)

    monkeypatch.setattr(store, "event_id", counted)
    session.calls.clear()
    assert len(timeline(session, head)) == 5
    assert count == 5
    assert len(session.calls) == 4
    assert all(sql.startswith("SELECT") for sql in session.calls)
    assert all("FOR UPDATE" not in sql and "pg_advisory" not in sql for sql in session.calls)
    assert "platform_incident_events.sequence <=" in session.calls[-1]


def test_detached_timezone_copies_preserve_db_values_and_return_utc():
    session = TimelineSession()
    _, _, head = chain(session)
    expected = timeline(session, head)
    db_timezone(session, timedelta(hours=8))
    before = db_clocks(session)
    assert timeline(session, head) == expected
    assert db_clocks(session) == before
    for entry in timeline(session, head):
        assert entry.record.recorded_at.utcoffset() == timedelta(0)
        if entry.record.acknowledgement is not None:
            assert entry.record.acknowledgement.acknowledged_at.utcoffset() == timedelta(0)


def test_historical_classification_is_each_events_snapshot_not_latest_projection():
    session = TimelineSession()
    first = append(session)
    task = deepcopy(alert())
    task["source_status"] = "missed"
    head = append(session, finding(task=task))
    entries = timeline(session, head)
    assert entries[0].record.history_terminal is True
    assert entries[1].record.history_terminal is False
    assert entries[1].record.event_id == first.id


def test_existing_read_rows_remains_same_latest_record():
    session = TimelineSession()
    _, _, head = chain(session)
    entries = timeline(session, head)
    assert store.read_rows(session, scope="real", checked_at=NOW) == (5, [entries[0].record])
