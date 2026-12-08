"""Window projection preserves durable full-stream history; fake sessions only."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
import test_comparison_transition_history as comparison
import test_confirmation_transition_delivery as confirmation
import test_corporate_transition_history as corporate
import test_decision_transition_history as decision
import test_task_transition_contract as task
import test_valuation_transition_delivery as valuation
from test_incident_store import append, command
from test_incident_timeline_pages import DATABASE
from test_incident_timeline_store import TimelineSession

from laicai.platform import incident_contract as contract
from laicai.platform import incident_store as store
from laicai.platform import incident_timeline_pages as pages
from laicai.platform.incident_models import PlatformIncidentEvent

FAMILIES = ("corporate", "comparison", "decision", "confirmation", "valuation", "task")


def previous(session):
    head = session.events[-1]
    snapshot = contract.parse_snapshot(head.snapshot)
    return SimpleNamespace(
        snapshot=snapshot, event_id=head.id, history_terminal=store._historical(snapshot)
    )


def acknowledge(session, at, *, number=1):
    head = session.events[-1]
    return store.acknowledge(
        session,
        incident_id=head.incident_id,
        command=command(head, scope="fixture", number=number),
        now=at,
    )


def history(family, monkeypatch, *, bridge="fault_ack", outcome="submitted"):
    metadata = {}
    if family == "corporate":
        session, _, source, initial = corporate.bridge_history(bridge)
        prefix = deepcopy(session)
        target, value = corporate.next_value(session, source)
        corporate.observe(session, target, value)
        checked = corporate.CHECKED
        metadata.update(prefix=prefix, source=source, initial=initial, target=target, value=value)
    elif family == "comparison":
        session, source, original_a, _ = comparison.history(bridge)
        target, value = comparison.return_to_a(session, source, original_a)
        comparison.observe(session, target, value)
        checked = comparison.CHECKED
        metadata.update(target=target, value=value)
    elif family == "decision":
        reason = "TARGET_ALREADY_MET" if outcome == "no_trade" else None
        session = decision.Session()
        failed = decision.private()
        decision.write(session, failed, monkeypatch)
        unknown = decision.private(2, prior=failed, reason="DECISION_REASON_UNRECOGNIZED")
        decision.write(session, unknown, monkeypatch, prefix=[failed])
        decision.acknowledge(session)
        item = decision.private(3, prior=unknown, status=outcome, reason=reason)
        terminal = decision.write(
            session, item, monkeypatch, prefix=[failed, unknown], result=decision.proof(item)
        )
        acknowledge(session, terminal.recorded_at + timedelta(seconds=1), number=2)
        target = decision.successor(item)
        value = decision.next_result(target, terminal)
        decision.write(session, target, monkeypatch, prefix=[failed, unknown, item], result=value)
        checked = decision.CHECKED
        metadata.update(target=target)
    elif family == "confirmation":
        session = TimelineSession()
        source = confirmation.event(status="failed", reason_code="PROCESSING_FAILED", attempt=1)
        append(session, confirmation.observe(source), at=confirmation.CHECKED)
        acknowledge(session, confirmation.CHECKED)
        target = confirmation.event(2, prior=source, status="queued", reason_code=None, attempt=2)
        value = confirmation.observe(target, prefix=[source], previous=previous(session))
        append(session, value, at=confirmation.CHECKED)
        checked = confirmation.CHECKED
    elif family == "valuation":
        session = TimelineSession()
        source = valuation.event(status="blocked", reason_code="VALUATION_PROVIDER_UNAVAILABLE")
        append(session, valuation.observe(source), at=valuation.CHECKED)
        acknowledge(session, valuation.CHECKED)
        target = valuation.event(
            2,
            prior=source,
            status="blocked",
            reason_code="PRICE_MISSING",
            last_checked_at=valuation.AT + timedelta(seconds=1),
        )
        value = valuation.observe(target, prefix=[source], previous=previous(session))
        append(session, value, at=valuation.CHECKED)
        checked = valuation.CHECKED
    elif family == "task":
        session = TimelineSession()
        task.append(session, task.transition())
        acknowledge(session, task.NOW)
        task.append(
            session,
            task.transition(
                number=2,
                basis=session.events[-1].id,
                status="running",
                assessment="continuing",
            ),
        )
        checked = task.NOW + timedelta(minutes=5)
    else:
        raise AssertionError(family)
    detached = TimelineSession(database=session.database)
    detached.__dict__.update(deepcopy(session.__dict__))
    return SimpleNamespace(family=family, session=detached, checked=checked, **metadata)


def options(case, *, limit=1, tail=False):
    session = case.session
    head = session.events[-1]
    arguments = dict(
        scope="fixture",
        incident_id=head.incident_id,
        expected_event_id=head.id,
        watermark=session.counter,
        limit=limit,
        now=case.checked,
        database=DATABASE,
        cursor=None,
    )
    if tail:
        assert limit == 1 and len(session.events) > 1
        arguments["cursor"] = pages.TimelineCursor(
            version=1,
            database=DATABASE,
            scope="fixture",
            incident_id=head.incident_id,
            head_event_id=head.id,
            watermark=session.counter,
            total_events=len(session.events),
            checked_at=case.checked,
            limit=1,
            offset=len(session.events) - 1,
        )
    return arguments


def original_page(session, arguments):
    cursor = arguments["cursor"]
    entries = store.read_timeline(
        session,
        scope=arguments["scope"],
        incident_id=arguments["incident_id"],
        expected_event_id=arguments["expected_event_id"],
        watermark=arguments["watermark"],
        checked_at=cursor.checked_at if cursor else arguments["now"],
    )
    return pages.build_page(
        entries,
        head_event_id=arguments["expected_event_id"],
        **{key: value for key, value in arguments.items() if key != "expected_event_id"},
    )


def next_cursor(page, arguments):
    return pages.decode_cursor(
        page.next_cursor,
        head_event_id=arguments["expected_event_id"],
        **{
            key: arguments[key]
            for key in ("scope", "incident_id", "watermark", "limit", "now", "database")
        },
    )


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("limit", [1, 2, 20])
def test_all_durable_history_pages_equal_original_full_prefix(monkeypatch, family, limit):
    case = history(family, monkeypatch)
    arguments = options(case, limit=limit)
    seen = []
    while True:
        expected = original_page(case.session, arguments)
        actual = store.read_timeline_page(case.session, **arguments)
        assert actual.model_dump(mode="json") == expected.model_dump(mode="json")
        seen.extend(entry.record.event_id for entry in actual.items)
        if actual.next_cursor is None:
            break
        arguments["cursor"] = next_cursor(actual, arguments)
    assert seen == [event.id for event in reversed(case.session.events)]


@pytest.mark.parametrize(
    "family,name",
    [(family, f"_{family}_transition") for family in FAMILIES]
    + [
        ("corporate", "_corporate_phase_progress"),
        ("comparison", "_comparison_progress"),
        ("decision", "_decision_progress"),
    ],
)
def test_hidden_durable_events_still_run_original_transition_validator(monkeypatch, family, name):
    case = history(family, monkeypatch)
    expected = original_page(case.session, options(case, tail=True))
    seen = []
    original = getattr(store, name)

    def validated(*args, **kwargs):
        snapshot = args[1]
        seen.append(snapshot.model_dump(mode="json"))
        return original(*args, **kwargs)

    monkeypatch.setattr(store, name, validated)
    actual = store.read_timeline_page(case.session, **options(case, tail=True))
    assert actual == expected and len(actual.items) == 1
    assert actual.items[0].record.event_id == case.session.events[0].id
    assert seen == [
        event.snapshot for event in case.session.events if event.event_type == "observed"
    ]
    assert len(seen) > len(actual.items)


def replace_head(case, snapshot, finding):
    head = case.session.events[-1]
    head.snapshot = snapshot.model_dump(mode="json")
    head.state = finding.state
    head.source_occurred_at = finding.source_occurred_at
    head.signature = contract.semantic_signature(finding)
    head.id = contract.event_id(head)
    assert contract.event_id(head) == head.id


def rejects_hidden_head(case):
    arguments = options(case, tail=True)
    assert arguments["cursor"].offset == len(case.session.events) - 1
    for reader in (original_page, lambda session, args: store.read_timeline_page(session, **args)):
        before = len(case.session.calls)
        with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
            reader(case.session, arguments)
        assert all(sql.startswith("SELECT") for sql in case.session.calls[before:])


@pytest.mark.parametrize("bridge", ["fault_ack", "source_unverified_ack"])
@pytest.mark.parametrize(
    "change", ["phase_regression", "same_head_latest", "same_head_prefix_fingerprint"]
)
def test_hidden_corporate_rehashed_phase_fork_preserves_long_verified_anchor(
    monkeypatch, bridge, change
):
    case = history("corporate", monkeypatch, bridge=bridge)
    source, forged = corporate.forged_value(case.prefix, case.source, case.initial, change)
    prior = case.session.events[-2]
    corporate.validate_transition(contract.parse_snapshot(prior.snapshot), prior.id, forged)
    replace_head(case, forged, corporate.finding(source, forged))
    rejects_hidden_head(case)


@pytest.mark.parametrize("bridge", ["fault_ack", "source_unverified_ack"])
@pytest.mark.parametrize("change", ["report_manifest", "report_quality", "strategy_prefix"])
def test_hidden_comparison_a_b_a_rehash_cannot_rewrite_original_a(monkeypatch, bridge, change):
    case = history("comparison", monkeypatch, bridge=bridge)
    forged = comparison.mutate(case.value, change)
    prior = case.session.events[-2]
    comparison.validate_transition(contract.parse_snapshot(prior.snapshot), prior.id, forged)
    replace_head(case, forged, comparison.finding(case.target, forged))
    rejects_hidden_head(case)


@pytest.mark.parametrize("outcome", ["submitted", "no_trade"])
@pytest.mark.parametrize("change", ["verified_prefix", "original_reference", "original_time"])
def test_hidden_decision_rehash_keeps_verified_consumption_across_unknown_and_ack(
    monkeypatch, outcome, change
):
    case = history("decision", monkeypatch, outcome=outcome)
    valid = contract.parse_snapshot(case.session.events[-1].snapshot)
    forged = decision.mutate_valid(valid, change)
    replace_head(case, forged, decision.finding(case.target, forged))
    rejects_hidden_head(case)


@pytest.mark.parametrize("family", FAMILIES)
@pytest.mark.parametrize("change", ["state_copy", "target", "request_reuse"])
def test_hidden_ack_still_binds_original_target_copy_and_unique_request(
    monkeypatch, family, change
):
    case = history(family, monkeypatch)
    acknowledge(case.session, case.checked, number=1000)
    head = case.session.events[-1]
    original_page(case.session, options(case, tail=True))
    if change == "state_copy":
        head.state = "unverified" if head.state != "unverified" else "waiting"
    elif change == "target":
        head.acknowledged_event_id = case.session.events[0].id
    else:
        head.request_id = next(
            event.request_id
            for event in case.session.events[:-1]
            if event.event_type == "acknowledged"
        )
    head.id = contract.event_id(head)
    assert contract.event_id(head) == head.id
    rejects_hidden_head(case)


@pytest.mark.parametrize("offset", [1, 2])
def test_hidden_identity_map_sequence_cannot_escape_the_fixed_watermark(monkeypatch, offset):
    case = history("task", monkeypatch)
    persisted_sequences = {event.id: event.sequence for event in case.session.events}

    class IdentityMapSession(TimelineSession):
        def scalar(self, statement):
            if "max(" in str(statement):
                # An unrelated incident has the committed global sequence100.
                self.calls.append(str(statement))
                return 100
            return super().scalar(statement)

        def scalars(self, statement):
            params = statement.compile().params
            if (
                statement.column_descriptions[0]["entity"] is PlatformIncidentEvent
                and "incident_id_1" in params
            ):
                self.calls.append(str(statement))
                assert params["sequence_1"] == 100
                # SQL filters/orders committed values, while an existing ORM
                # identity can retain its current local attribute unchanged.
                return sorted(
                    (
                        event
                        for event in self.events
                        if event.incident_id == params["incident_id_1"]
                        and persisted_sequences[event.id] <= params["sequence_1"]
                    ),
                    key=lambda event: persisted_sequences[event.id],
                )
            return super().scalars(statement)

    session = IdentityMapSession(database=case.session.database)
    session.__dict__.update(case.session.__dict__)
    case.session = session
    session.counter = 100
    session.events[-1].sequence = 101
    assert persisted_sequences[session.events[-1].id] == 3
    assert contract.event_id(session.events[-1]) == session.events[-1].id
    arguments = options(case, tail=True)
    body = arguments["cursor"].model_dump(mode="python")
    arguments["cursor"] = pages.TimelineCursor.model_validate({**body, "offset": offset})
    # The generic full-prefix oracle checks the hidden head, not just the
    # selected old row (whose sequence is still inside the fixed watermark).
    with pytest.raises(
        (store.IncidentError, pages.IncidentPageError),
        match="^INCIDENTS_STORAGE_UNAVAILABLE$",
    ) as oracle_error:
        original_page(session, arguments)
    assert oracle_error.value.status == 503
    with pytest.raises(store.IncidentError, match="^INCIDENTS_STORAGE_UNAVAILABLE$"):
        store.read_timeline_page(session, **arguments)
