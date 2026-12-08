"""Request-local page projection still admits every original incident event."""

from copy import deepcopy
from datetime import timedelta

import pytest
from test_incident_store import NOW, append, command, scan_finding
from test_incident_timeline_pages import DATABASE
from test_incident_timeline_store import TimelineSession

from laicai.platform import incident_store as store
from laicai.platform import incident_timeline_pages as pages


@pytest.fixture(scope="module")
def original_chain():
    session = TimelineSession()
    for index in range(33):
        event = append(
            session,
            scan_finding(mode="full" if index % 2 == 0 else "research_only"),
        )
        if index in {0, 12, 24}:
            store.acknowledge(
                session,
                incident_id=event.incident_id,
                command=command(event, number=index + 1),
                now=NOW,
            )
    return session


@pytest.fixture
def chain(original_chain):
    return deepcopy(original_chain)


def options(session, *, head=None, watermark=None, **changes):
    head = head or session.events[-1]
    return dict(
        scope="real",
        incident_id=head.incident_id,
        expected_event_id=head.id,
        watermark=session.counter if watermark is None else watermark,
        limit=20,
        now=NOW,
        database=DATABASE,
        cursor=None,
        **changes,
    )


def complete_page(session, arguments):
    context = arguments["cursor"]
    entries = store.read_timeline(
        session,
        scope=arguments["scope"],
        incident_id=arguments["incident_id"],
        expected_event_id=arguments["expected_event_id"],
        watermark=arguments["watermark"],
        checked_at=context.checked_at if context else arguments["now"],
    )
    return pages.build_page(
        entries,
        **{key: value for key, value in arguments.items() if key != "expected_event_id"},
        head_event_id=arguments["expected_event_id"],
    )


def next_context(page, arguments):
    return pages.decode_cursor(
        page.next_cursor,
        **{
            key: arguments[key]
            for key in ("scope", "incident_id", "watermark", "limit", "now", "database")
        },
        head_event_id=arguments["expected_event_id"],
    )


@pytest.mark.parametrize("limit", [1, 7, 20])
def test_every_page_is_exactly_the_original_full_prefix_projection(chain, limit):
    arguments = {**options(chain), "limit": limit}
    seen = []
    while True:
        expected = complete_page(chain, arguments)
        actual = store.read_timeline_page(chain, **arguments)
        assert actual.model_dump(mode="json") == expected.model_dump(mode="json")
        seen.extend(entry.record.event_id for entry in actual.items)
        if actual.next_cursor is None:
            break
        arguments["cursor"] = next_context(actual, arguments)
    assert seen == [event.id for event in reversed(chain.events)]


@pytest.mark.parametrize("offset_page", [0, 1])
def test_only_selected_records_are_constructed_but_all_original_hashes_recomputed(
    chain, monkeypatch, offset_page
):
    arguments = options(chain)
    if offset_page:
        first = complete_page(chain, arguments)
        arguments["cursor"] = next_context(first, arguments)
    expected = complete_page(chain, arguments)
    hashes, records = [], []
    original_hash = store.event_id
    original_record = store._record_at

    def hashed(event):
        hashes.append(event.id)
        return original_hash(event)

    def materialized(binding_row, binding, event, snapshot, acknowledgement):
        records.append(event.id)
        return original_record(binding_row, binding, event, snapshot, acknowledgement)

    monkeypatch.setattr(store, "event_id", hashed)
    monkeypatch.setattr(store, "_record_at", materialized)
    chain.calls.clear()
    actual = store.read_timeline_page(chain, **arguments)
    assert actual == expected
    assert hashes == [event.id for event in chain.events]
    assert records == [entry.record.event_id for entry in expected.items]
    assert len(records) <= 20
    assert len(chain.calls) == 4
    assert all(sql.startswith("SELECT") for sql in chain.calls)
    assert all("FOR UPDATE" not in sql and "pg_advisory" not in sql for sql in chain.calls)
    assert "platform_incident_events.sequence <=" in chain.calls[-1]


@pytest.mark.parametrize("position", [0, 1, 14])
@pytest.mark.parametrize(
    "field", ["id", "signature", "ordinal", "sequence", "previous", "clock", "snapshot", "remove"]
)
def test_unselected_prefix_corruption_never_hides_behind_a_valid_page(chain, position, field):
    arguments = options(chain)
    damaged = chain.events[position]
    if field == "id":
        damaged.id = "f" * 64
    elif field == "signature":
        damaged.signature = "f" * 64
    elif field == "ordinal":
        damaged.ordinal += 1
    elif field == "sequence":
        damaged.sequence = True
    elif field == "previous":
        damaged.previous_event_id = damaged.id
    elif field == "clock":
        damaged.recorded_at = NOW + timedelta(seconds=1)
    elif field == "snapshot":
        damaged.snapshot["scan"]["item"]["reason_code"] = "PRIVATE invalid history"
    else:
        chain.events.remove(damaged)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        store.read_timeline_page(chain, **arguments)


def test_same_head_and_watermark_never_cache_trust_across_requests(chain):
    arguments = options(chain)
    store.read_timeline_page(chain, **arguments)
    chain.events[0].signature = "f" * 64
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        store.read_timeline_page(chain, **arguments)


def test_new_bad_events_outside_original_watermark_do_not_poison_original_page(chain):
    arguments = options(chain)
    expected = complete_page(chain, arguments)
    later = append(chain, scan_finding(mode="research_only"), at=NOW + timedelta(seconds=1))
    later.snapshot["scan"]["item"]["reason_code"] = "PRIVATE later invalid history"
    later.recorded_at = NOW.replace(tzinfo=None)
    assert store.read_timeline_page(chain, **arguments) == expected


@pytest.mark.parametrize("bad_limit", [True, 0, 21])
def test_bad_page_limit_rejected_before_storage(chain, bad_limit):
    chain.calls.clear()
    with pytest.raises((store.IncidentError, pages.IncidentPageError)):
        store.read_timeline_page(chain, **{**options(chain), "limit": bad_limit})
    assert chain.calls == []
