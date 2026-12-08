"""Mixed legacy/versioned valuation chains using fake sessions only."""

from copy import deepcopy
from datetime import timedelta

import pytest
from incident_history_fixtures import legacy_not_reported
from test_incident_store import NOW, append, command, db_clocks, db_timezone, rows
from test_incident_timeline_store import TimelineSession, timeline
from test_incident_valuation_contract import legacy, valuation_finding

from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store
from laicai.platform.incident_schemas import Finding, ValuationSnapshot


def positive(previous, **kwargs):
    return valuation_finding(basis=previous.id, **kwargs)


def rejected(previous, *, at=NOW, **kwargs):
    return positive(previous, verified=False, detected=at, **kwargs)


def read(session, *, watermark=None, at=NOW + timedelta(hours=1)):
    return rows(session, scope="fixture", watermark=watermark, at=at)


def test_literal_legacy_v1_hash_vectors_and_three_key_snapshot_do_not_change():
    session = TimelineSession()
    first = append(session, legacy())
    store.acknowledge(
        session, incident_id=first.incident_id, command=command(first, scope="fixture"), now=NOW
    )
    legacy_not_reported(session, first.incident_id, detected_at=NOW, recorded_at=NOW)
    assert [(event.event_type, event.id, event.signature) for event in session.events] == [
        (
            "observed",
            "947eaef73680df4aa153c7d49a5fbbbb24e6a9e01ff1cecf23472dff10d9e29b",
            "f5e7c651551a3fbb0ba025abcea8f46762f7a8524fc549054b3b7c06e229220d",
        ),
        (
            "acknowledged",
            "3c7e52e326158aeff2f422870d31ecd3a69aa11f64e314fa58b2320a1255a588",
            "f5e7c651551a3fbb0ba025abcea8f46762f7a8524fc549054b3b7c06e229220d",
        ),
        (
            "not_reported",
            "94e689c7703598d66506320296a94c610bcbb553c6582cd667233b584233c013",
            "9923e0f55b4f9f31f6f317aab1e7ba5abfd82203ee25821d006e0ce8490ecdbc",
        ),
    ]
    assert all(set(event.snapshot) == {"task", "scan", "monitor"} for event in session.events)
    assert read(session)[1][0].state == "unverified"


@pytest.mark.parametrize("role", ["strategy", "benchmark"])
def test_verified_report_can_reference_older_prefix_and_reused_original_report(role):
    session = TimelineSession()
    first = append(session, legacy(role=role))
    old = read(session, watermark=1, at=NOW)
    original = deepcopy(first.snapshot)
    event = append(session, positive(first, role=role), at=NOW + timedelta(seconds=1))
    row = read(session)[1][0]
    assert row.state == "recovered" and row.acknowledgement is None
    assert row.snapshot.valuation.checked_revision == 12
    assert row.snapshot.valuation.report.account_revision == 10
    assert row.snapshot.valuation.report.recorded_at < first.detected_at
    assert row.history_terminal is False and event.ordinal == 2
    assert first.snapshot == original and read(session, watermark=1, at=NOW) == old
    assert not any("simulation_" in call or "account_valuations" in call for call in session.calls)


@pytest.mark.parametrize("verified", [False, True])
def test_no_healthy_or_rejected_baseline_is_created_without_existing_stream(verified):
    session = TimelineSession()
    with pytest.raises(store.IncidentError):
        append(session, valuation_finding(verified=verified))
    assert not session.events and not session.bindings
    assert not any(call.startswith(("ADD", "FLUSH")) for call in session.calls)


@pytest.mark.parametrize("verified", [False, True])
def test_basis_must_be_exact_head_even_when_only_acknowledgement_changed(verified):
    session = TimelineSession()
    first = append(session, legacy())
    ack = store.acknowledge(
        session, incident_id=first.incident_id, command=command(first, scope="fixture"), now=NOW
    )
    with pytest.raises(store.IncidentError, match="^INCIDENT_HEAD_CHANGED$") as caught:
        append(session, positive(first, verified=verified))
    assert caught.value.status == 409 and len(session.events) == 2
    event = append(session, positive(session.events[-1], verified=verified))
    assert event.previous_event_id == ack.event_id
    assert read(session)[1][0].acknowledgement is None


@pytest.mark.parametrize(
    "field,value",
    [
        ("object_id", "20000000-0000-4000-8000-000000000001"),
        ("account_role", "benchmark"),
        ("currency", "USD"),
        ("reference_kind", "platform_observation"),
        ("reference_at", NOW - timedelta(hours=1)),
        ("checked_revision", 11),
    ],
)
def test_positive_subject_original_reference_and_checked_head_cannot_drift(field, value):
    session = TimelineSession()
    first = append(session, legacy())
    data = positive(first).model_dump()
    data["snapshot"]["valuation"][field] = value
    with pytest.raises(store.IncidentError):
        append(session, data)
    assert len(session.events) == 1


def test_first_rejection_reference_is_frozen_and_same_fingerprint_dedupes_after_ack():
    session = TimelineSession()
    first = append(session, legacy())
    rejected_at = NOW + timedelta(seconds=1)
    second = append(session, rejected(first, at=rejected_at), at=rejected_at)
    ack = store.acknowledge(
        session,
        incident_id=first.incident_id,
        command=command(second, scope="fixture"),
        now=rejected_at,
    )
    later = rejected_at + timedelta(minutes=1)
    assert append(session, rejected(session.events[-1], at=later), at=later) is None
    row = read(session)[1][0]
    assert len(session.events) == 3 and row.event_id == ack.event_id
    assert row.snapshot.valuation.reference_at == rejected_at
    changed = append(
        session, rejected(session.events[-1], at=later, fingerprint="4" * 64), at=later
    )
    assert changed.ordinal == 4 and read(session)[1][0].acknowledgement is None


def test_not_reported_and_ack_do_not_slide_same_rejected_record_first_reference():
    session = TimelineSession()
    first = append(session, legacy())
    second = append(session, rejected(first))
    missing = legacy_not_reported(
        session,
        first.incident_id,
        detected_at=NOW + timedelta(seconds=1),
        recorded_at=NOW + timedelta(seconds=1),
    )
    store.acknowledge(
        session,
        incident_id=first.incident_id,
        command=command(missing, scope="fixture"),
        now=NOW + timedelta(seconds=2),
    )
    later = NOW + timedelta(minutes=1)
    assert append(session, rejected(session.events[-1], at=later), at=later) is None
    row = read(session)[1][0]
    assert row.snapshot == read(session, watermark=2)[1][0].snapshot
    assert row.snapshot.valuation.reference_at == second.detected_at

    forged = deepcopy(session.events[-1])
    forged.event_type = "observed"
    forged.ordinal = forged.sequence = 5
    forged.previous_event_id = session.events[-1].id
    forged.request_id = forged.request_scope = forged.acknowledged_event_id = None
    candidate = rejected(session.events[-1], at=later)
    forged.snapshot = candidate.snapshot.model_dump(mode="json")
    forged.detected_at = forged.recorded_at = later
    forged.signature = contract.semantic_signature(candidate)
    forged.id = contract.event_id(forged)
    session.events.append(forged)
    with pytest.raises(store.IncidentError):
        read(session)


def test_bad_future_record_naturally_becoming_past_is_not_a_recovery():
    session = TimelineSession()
    first = append(session, legacy())
    second = append(session, rejected(first), at=NOW)
    later = NOW + timedelta(minutes=2)
    candidate = positive(
        second,
        reference=NOW,
        reference_kind="platform_observation",
        checked=NOW + timedelta(minutes=1),
    )
    with pytest.raises(store.IncidentError):
        append(session, candidate, at=later)
    assert len(session.events) == 2
    new = positive(
        second,
        reference=NOW,
        reference_kind="platform_observation",
        checked=NOW + timedelta(minutes=1),
        fingerprint="4" * 64,
    )
    assert append(session, new, at=later).state == "recovered"


def test_verified_routine_checks_do_not_append_after_recovery_but_bad_read_chain_is_rejected():
    session = TimelineSession()
    first = append(session, legacy())
    second = append(session, positive(first))
    assert append(session, positive(second)) is None
    assert len(session.events) == 2
    forged = deepcopy(second)
    forged.id = "f" * 64
    forged.ordinal, forged.sequence = 3, 3
    forged.previous_event_id = second.id
    forged.snapshot["valuation"]["basis_event_id"] = second.id
    forged.id = contract.event_id(forged)
    session.events.append(forged)
    with pytest.raises(store.IncidentError):
        read(session)


def test_recovery_snapshot_survives_ack_not_reported_recurrence_and_new_recovery():
    session = TimelineSession()
    first = append(session, legacy())
    second = append(session, positive(first))
    frozen = read(session, watermark=2, at=NOW)
    ack = store.acknowledge(
        session, incident_id=first.incident_id, command=command(second, scope="fixture"), now=NOW
    )
    third = session.events[-1]
    assert ack.event_id == third.id and third.snapshot == second.snapshot
    missing = legacy_not_reported(session, first.incident_id, detected_at=NOW, recorded_at=NOW)
    assert missing.snapshot == second.snapshot and missing.state == "unverified"
    context = contract.valuation_context(read(session)[1][0])
    assert context["reference_kind"] == "source_check"
    assert context["reference_at"] == second.source_occurred_at
    recurrence = legacy()
    data = recurrence.model_dump()
    data["snapshot"]["task"]["occurred_at"] = NOW
    data["snapshot"]["task"]["account_job"]["next_check_at"] = NOW + timedelta(minutes=15)
    data["snapshot"]["task"]["account_job"]["current_revision"] = 13
    data["source_occurred_at"] = NOW
    repeated = append(session, Finding.model_validate(data), at=NOW)
    last = append(
        session,
        positive(repeated, reference=NOW, checked=NOW + timedelta(seconds=1), revision=13),
        at=NOW + timedelta(seconds=1),
    )
    assert read(session, watermark=2, at=NOW) == frozen
    entries = timeline(session, last, scope="fixture", at=NOW + timedelta(seconds=1))
    assert [entry.event_type for entry in entries] == [
        "observed",
        "observed",
        "not_reported",
        "acknowledged",
        "observed",
        "observed",
    ]
    assert entries[2].record.snapshot == entries[3].record.snapshot == entries[4].record.snapshot
    assert read(session)[1][0].state == "recovered"


def test_after_not_reported_verified_snapshot_requires_new_record_and_its_last_source_check():
    session = TimelineSession()
    first = append(session, legacy())
    second = append(session, positive(first))
    missing = legacy_not_reported(session, first.incident_id, detected_at=NOW, recorded_at=NOW)
    with pytest.raises(store.IncidentError):
        append(session, positive(missing, reference=second.source_occurred_at, checked=NOW))
    value = positive(
        missing, reference=second.source_occurred_at, checked=NOW, fingerprint="4" * 64
    )
    assert append(session, value).state == "recovered"


def test_not_reported_ack_keeps_old_verified_source_as_strict_future_recovery_baseline():
    session = TimelineSession()
    first = append(session, legacy())
    second = append(session, positive(first))
    missing = legacy_not_reported(session, first.incident_id, detected_at=NOW, recorded_at=NOW)
    store.acknowledge(
        session, incident_id=first.incident_id, command=command(missing, scope="fixture"), now=NOW
    )
    previous = session.events[-1]
    old_source = second.source_occurred_at
    data = positive(previous, reference=old_source, checked=NOW, fingerprint="4" * 64).model_dump()
    data["snapshot"]["valuation"]["source_checked_at"] = old_source
    data["source_occurred_at"] = old_source
    with pytest.raises(store.IncidentError):
        append(session, data)
    assert len(session.events) == 4
    assert (
        append(
            session, positive(previous, reference=old_source, checked=NOW, fingerprint="4" * 64)
        ).state
        == "recovered"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("basis_event_id", "4" * 64),
        ("object_id", "20000000-0000-4000-8000-000000000001"),
        ("currency", "USD"),
        ("account_role", "benchmark"),
        ("reference_kind", "platform_observation"),
        ("reference_at", NOW - timedelta(hours=1)),
        ("checked_revision", 11),
    ],
)
def test_readers_revalidate_new_transition_even_after_attacker_rehashes_event(field, value):
    session = TimelineSession()
    first = append(session, legacy())
    second = append(session, positive(first))
    second.snapshot["valuation"][field] = value
    candidate = Finding(
        binding=legacy().binding,
        state=second.state,
        snapshot=second.snapshot,
        source_occurred_at=second.source_occurred_at,
    )
    second.signature = contract.semantic_signature(candidate)
    second.id = contract.event_id(second)
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        read(session)
    with pytest.raises(store.IncidentError):
        timeline(session, second, scope="fixture")


def test_non_utc_db_presentation_new_snapshots_read_utc_without_dirtying_or_writes():
    session = TimelineSession()
    first = append(session, legacy())
    second = append(session, positive(first))
    expected = read(session)
    db_timezone(session, timedelta(hours=8))
    original = db_clocks(session)
    count = len(session.calls)
    assert read(session) == expected and db_clocks(session) == original
    assert all(call.startswith("SELECT") for call in session.calls[count:])
    assert isinstance(expected[1][0].snapshot, ValuationSnapshot)
    assert timeline(session, second, scope="fixture")[0].record.state == "recovered"
