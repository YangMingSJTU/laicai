"""Detached normal replay, delivery and store fixtures; no live Session or source."""

import hashlib
import json
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import current_worker_alert_control as control
import current_worker_alert_evidence as oracle
import pytest
from test_confirmation_source_results import Session as FinancialSession
from test_confirmation_source_results_fixtures import (
    CLOSE,
    START,
    _command,
    _fact,
    _response,
    fixture_case,
)
from test_incident_store import Session as IncidentSession

from laicai.execution import accounts, replay
from laicai.platform import confirmation_source_delivery as delivery
from laicai.platform import incident_store
from laicai.platform.confirmation_source_contract import (
    source_fingerprint,
    validate_confirmation_source_event,
)
from laicai.platform.confirmation_source_results import prove_confirmation_result
from laicai.platform.incident_models import PlatformIncident
from laicai.platform.incident_schemas import parse_snapshot
from laicai.platform.incident_timeline_schemas import TimelineEntry, TimelinePage


def at(seconds):
    return CLOSE + timedelta(seconds=seconds)


def raw(value):
    return replay.encode(vars(value))


@pytest.fixture
def case():
    fixture = fixture_case()
    run_id, account_id = fixture.run_id, fixture.row.id
    first = fixture.facts[0]
    before = replay.replay(fixture.initial, [accounts.fact_dict(first)])
    rebuilt, confirmation = _fact(
        before,
        "confirm",
        fixture.facts[1].payload,
        key=f"confirm:{run_id}:2",
        at=at(65),
        sequence=2,
    )
    fixture.facts = [first, confirmation]
    request = {
        "account_id": account_id,
        "expected_revision": None,
        "test_scope": True,
        "order_id": fixture.order_id,
        "evidence_id": fixture.evidence.id,
    }
    command = _command(
        f"confirm:{run_id}:2", "confirm", request, _response(fixture.row, rebuilt, 2, at(65))
    )
    fixture.commands = [*fixture.commands[:2], command]
    fixture.row.state_hash = replay.account_hash(rebuilt)
    fixture.row.projection = accounts._cache(rebuilt, False)
    context = fixture.context
    run = {
        "id": run_id,
        "status": "waiting",
        "reason_code": None,
        "attempt": 0,
        "created_at": fixture.source_times.submitted_at,
        "updated_at": fixture.source_times.submitted_at,
        "next_attempt_at": CLOSE,
        "lease_until": None,
        "last_evidence_id": None,
    }
    attempts = {}
    sources, latest = [], {}

    def capture(relation, row, occurred):
        key = relation, row.get("number")
        old = latest.get(key)
        number = len(sources) + 1
        source = validate_confirmation_source_event(
            {
                "id": number,
                "contract": "platform-confirmation-source/v1",
                "source_relation": relation,
                "run_id": run_id,
                "captured_at": occurred + timedelta(microseconds=number),
                "operation": "insert" if old is None else "update",
                "before": old,
                "after": deepcopy(row),
                "context": context,
            }
        )
        latest[key] = deepcopy(row)
        sources.append(source)

    capture("confirmation_runs", run, at(-0.5))
    run.update(
        status="queued", attempt=1, updated_at=at(1), next_attempt_at=None, lease_until=at(901)
    )
    capture("confirmation_runs", run, at(1))
    attempts[1] = {
        "run_id": run_id,
        "number": 1,
        "status": "queued",
        "reason_code": None,
        "queued_at": at(1),
        "started_at": None,
        "finished_at": None,
        "evidence_id": None,
    }
    capture("confirmation_attempts", attempts[1], at(1))
    run.update(status="running", updated_at=at(2))
    capture("confirmation_runs", run, at(2))
    attempts[1].update(status="running", started_at=at(2))
    capture("confirmation_attempts", attempts[1], at(2))
    attempts[1].update(
        status="failed", reason_code="SOURCE_TEMPORARILY_UNAVAILABLE", finished_at=at(4)
    )
    capture("confirmation_attempts", attempts[1], at(4))
    run.update(
        status="retry_wait",
        reason_code="SOURCE_TEMPORARILY_UNAVAILABLE",
        updated_at=at(4),
        next_attempt_at=at(64),
        lease_until=None,
    )
    capture("confirmation_runs", run, at(4))
    run.update(
        status="queued",
        attempt=2,
        reason_code=None,
        updated_at=at(64),
        next_attempt_at=None,
        lease_until=at(964),
    )
    capture("confirmation_runs", run, at(64))
    attempts[2] = {
        "run_id": run_id,
        "number": 2,
        "status": "queued",
        "reason_code": None,
        "queued_at": at(64),
        "started_at": None,
        "finished_at": None,
        "evidence_id": None,
    }
    capture("confirmation_attempts", attempts[2], at(64))
    run.update(status="running", updated_at=at(64.2))
    capture("confirmation_runs", run, at(64.2))
    attempts[2].update(status="running", started_at=at(64.2))
    capture("confirmation_attempts", attempts[2], at(64.2))
    attempts[2].update(status="succeeded", finished_at=at(66), evidence_id=fixture.evidence.id)
    capture("confirmation_attempts", attempts[2], at(66))
    run.update(
        status="succeeded",
        reason_code=None,
        updated_at=at(66),
        lease_until=None,
        last_evidence_id=fixture.evidence.id,
    )
    capture("confirmation_runs", run, at(66))

    financial_session, incident_session = FinancialSession(fixture), IncidentSession()
    prefix, deliveries, observed = [], [], []
    previous = None
    for source in sources:
        when = source.captured_at + timedelta(seconds=0.1)
        value = delivery.finding(
            financial_session,
            source,
            prefix,
            previous,
            started=START - timedelta(days=1),
            checked=when,
        )
        event = None
        if value is not None:
            event = incident_store.append_finding(
                incident_session, value, detected_at=when, recorded_at=when
            )
            assert event is not None
            observed.append(event)
            previous = SimpleNamespace(
                snapshot=parse_snapshot(event.snapshot), event_id=event.id, history_terminal=False
            )
        deliveries.append(
            {
                "source_event_id": source.id,
                "contract": "platform-task-delivery/v2",
                "source_fingerprint": source_fingerprint(source),
                "outcome": "ignored" if event is None else "observed",
                "incident_id": event.incident_id if event else None,
                "event_id": event.id if event else None,
                "recorded_at": when,
            }
        )
        prefix.append(source)
    binding = incident_session.get(PlatformIncident, observed[-1].incident_id)
    records = []
    head = incident_store._validate_stream(binding, observed, checked_at=at(80), records=records)
    proof = prove_confirmation_result(
        financial_session,
        sources,
        fault=head.snapshot.confirmation_transition.fault,
        checked_at=at(80),
    )
    assert proof.status == "verified"
    token1, token2 = "00000000-0000-4000-8000-000000000001", "00000000-0000-4000-8000-000000000002"
    real_run = {
        **run,
        "account_id": account_id,
        "order_id": fixture.order_id,
        "submit_fact_id": fixture.submit_fact.id,
        "due_at": CLOSE,
        "token": token2,
    }
    real_attempts = [
        {**attempts[1], "reason_code": "CONFIRMATION_TRANSIENT_FAILURE", "token": token1},
        {**attempts[2], "token": token2},
    ]
    state = {
        "contract": "worker-alert-recovery-checks/v1",
        "financial": {
            "strategy": {
                "account": {"id": account_id, "binding_hash": fixture.row.binding_hash},
                "facts": [raw(f) for f in fixture.facts],
                "commands": [raw(c) for c in fixture.commands],
                "run": replay.encode(real_run),
                "attempts": replay.encode(real_attempts),
            }
        },
    }
    spec = {
        "run_id": run_id,
        "account_id": account_id,
        "order_id": fixture.order_id,
        "submit_fact_id": fixture.submit_fact.id,
        "evidence_id": fixture.evidence.id,
        "input_hash": fixture.evidence.input_hash,
        "instrument_id": fixture.row.instrument_id,
        "opens_at": replay.encode(fixture.evidence.opens_at),
        "due_at": replay.encode(CLOSE),
    }
    actor = control.actor_for(
        {"worker_id": "c" * 32},
        "a" * 64,
        {
            "pid": 1234,
            "created_at_ticks": "123456789",
            "witness": "original_windows_process_handle",
        },
    )
    witness = {
        "contract": "current-worker-alert-reader-fault/v1",
        "actor": actor,
        "target": spec,
        "attempt": 1,
        "token_sha256": hashlib.sha256(token1.encode()).hexdigest(),
        "reader_now": replay.encode(at(3)),
        "read_returned_at": replay.encode(at(3.25)),
        "fault": "TEST_POST_READ_DELIVERY_TIMEOUT",
        "original_receipt_validated": True,
    }
    timeline = TimelinePage(
        scope="fixture",
        incident_id=head.incident_id,
        head_event_id=head.event_id,
        checked_at=at(80),
        watermark=max(e.sequence for e in observed),
        total_events=len(observed),
        items=[
            TimelineEntry(
                sequence=e.sequence,
                event_type=e.event_type,
                previous_event_id=e.previous_event_id,
                record=r,
            )
            for e, r in zip(reversed(observed), reversed(records), strict=True)
        ],
        next_cursor=None,
    )
    rows = {
        "sources": [s.model_dump(mode="json") for s in sources],
        "deliveries": replay.encode(deliveries),
        "events": [
            replay.encode({c.name: getattr(e, c.name) for c in e.__table__.columns})
            for e in observed
        ],
        "run": replay.encode(real_run),
        "attempts": replay.encode(real_attempts),
        "verified_result": proof.model_dump(mode="json"),
        "incident": replay.encode(
            {c.name: getattr(binding, c.name) for c in binding.__table__.columns}
        ),
    }
    return SimpleNamespace(
        rows=rows,
        state=state,
        spec=spec,
        witness=witness,
        public=head.model_dump(mode="json"),
        timeline=timeline.model_dump(mode="json"),
    )


def verify(case, checked=80):
    return oracle.verify(
        case.rows,
        case.state,
        case.spec,
        case.witness,
        case.public,
        case.timeline,
        at(0),
        at(checked),
    )


def test_original_control_actor_uses_manifest_hex32_worker_identity(case):
    manifest = {"worker_id": "c" * 32}
    case.witness["actor"] = control.actor_for(
        manifest, "a" * 64, case.witness["actor"]["process_identity"]
    )
    assert case.witness["actor"]["worker_id"] == manifest["worker_id"]
    assert verify(case)["contract"] == oracle.CONTRACT


def test_real_detached_replay_delivery_stream_and_http_rows_close_one_causal_chain(case):
    before = deepcopy(vars(case))
    result = verify(case)
    assert result["contract"] == oracle.CONTRACT
    assert result["source_count"] == 13 and result["ignored_deliveries"] == 5
    assert result["observed_deliveries"] == 8
    assert result["confirmation_command_key"] == f"confirm:{case.spec['run_id']}:2"
    assert result["recovery_event_id"] == case.public["event_id"]
    assert result["original_failure_finished_at"] == at(4).isoformat()
    assert result == verify(case, checked=180)
    assert vars(case) == before


@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "reversed",
        "duplicate",
        "cross-run",
        "context",
        "before",
        "future",
        "fingerprint",
        "undelivered",
        "ignored-fault",
        "delivery-contract",
        "event-hash",
        "event-link",
        "incident",
        "public-head",
        "public-snapshot",
        "timeline-head",
        "timeline-truncated",
        "timeline-record",
    ],
)
def test_source_delivery_and_public_causality_cannot_be_self_reported(case, kind):
    if kind == "missing":
        case.rows["sources"].pop(3)
    elif kind == "reversed":
        case.rows["sources"].reverse()
    elif kind == "duplicate":
        case.rows["sources"][2] = deepcopy(case.rows["sources"][1])
    elif kind == "cross-run":
        case.rows["sources"][2]["run_id"] = "00000000-0000-4000-8000-000000000099"
    elif kind == "context":
        case.rows["sources"][2]["context"]["binding_hash"] = "f" * 64
    elif kind == "before":
        case.rows["sources"][6]["before"]["attempt"] = 2
    elif kind == "future":
        case.rows["sources"][-1]["captured_at"] = at(81).isoformat()
    elif kind == "fingerprint":
        case.rows["deliveries"][3]["source_fingerprint"] = "f" * 64
    elif kind == "undelivered":
        case.rows["deliveries"].pop()
    elif kind == "ignored-fault":
        case.rows["deliveries"][5].update(outcome="ignored", incident_id=None, event_id=None)
    elif kind == "delivery-contract":
        case.rows["deliveries"][0]["contract"] = "platform-task-delivery/v1"
    elif kind == "event-hash":
        case.rows["events"][0]["id"] = "f" * 64
    elif kind == "event-link":
        case.rows["events"][1]["previous_event_id"] = "f" * 64
    elif kind == "incident":
        case.rows["incident"]["source_id"] = "f" * 64
    elif kind == "public-head":
        case.public["event_id"] = "f" * 64
    elif kind == "public-snapshot":
        case.public["snapshot"]["confirmation_transition"]["source_fingerprint"] = "f" * 64
    elif kind == "timeline-head":
        case.timeline["head_event_id"] = "f" * 64
    elif kind == "timeline-truncated":
        case.timeline["items"].pop()
    elif kind == "timeline-record":
        case.timeline["items"][2]["record"]["recorded_at"] = at(79).isoformat()
    with pytest.raises(oracle.EvidenceRejected, match="^" + oracle.ERROR + "$"):
        verify(case)


@pytest.mark.parametrize(
    "kind",
    [
        "reason",
        "early-retry",
        "same-token",
        "token-hash",
        "target",
        "receipt-false",
        "reader-before-start",
        "reader-after-fail",
        "wrong-fault",
        "actor-birth",
        "raw-run",
        "retry-schedule",
    ],
)
def test_one_original_post_read_fault_and_unchanged_retry_are_required(case, kind):
    if kind == "reason":
        case.rows["attempts"][0]["reason_code"] = "PRIVATE provider URL"
    elif kind == "early-retry":
        case.rows["attempts"][1]["queued_at"] = at(63.9).isoformat()
    elif kind == "same-token":
        case.rows["attempts"][1]["token"] = case.rows["attempts"][0]["token"]
    elif kind == "token-hash":
        case.witness["token_sha256"] = "f" * 64
    elif kind == "target":
        case.witness["target"] = {**case.spec, "account_id": "00000000-0000-4000-8000-000000000099"}
    elif kind == "receipt-false":
        case.witness["original_receipt_validated"] = 1
    elif kind == "reader-before-start":
        case.witness["reader_now"] = at(1.9).isoformat()
    elif kind == "reader-after-fail":
        case.witness["read_returned_at"] = at(4.1).isoformat()
    elif kind == "wrong-fault":
        case.witness["fault"] = "PRIVATE"
    elif kind == "actor-birth":
        case.witness["actor"]["process_identity"]["witness"] = "numeric_pid"
    elif kind == "raw-run":
        case.rows["run"]["last_evidence_id"] = "f" * 64
    elif kind == "retry-schedule":
        case.rows["sources"][6]["after"]["next_attempt_at"] = at(4.1).isoformat()
    with pytest.raises(oracle.EvidenceRejected, match="^" + oracle.ERROR + "$"):
        verify(case)


@pytest.mark.parametrize(
    "kind",
    [
        "command-key",
        "second-command",
        "request",
        "response-revision",
        "response-state",
        "reference",
        "prefix",
        "fact-id",
        "fact-payload",
        "fact-command",
        "fact-clock",
        "fact-registration",
        "source-pair",
        "unverified",
        "old-contract",
    ],
)
def test_published_recovery_must_bind_saved_sole_original_financial_command(case, kind):
    financial = case.state["financial"]["strategy"]
    command, fact = financial["commands"][-1], financial["facts"][-1]
    if kind == "command-key":
        command["key"] = f"confirm:{case.spec['run_id']}:1"
    elif kind == "second-command":
        financial["commands"].append(deepcopy(command))
    elif kind == "request":
        command["request_hash"] = "f" * 64
    elif kind == "response-revision":
        command["response"]["revision"] = 1
    elif kind == "response-state":
        command["response"]["state_hash"] = "f" * 64
    elif kind == "reference":
        case.rows["verified_result"]["confirmation_reference"] = "f" * 64
    elif kind == "prefix":
        case.rows["verified_result"]["prefix_fingerprint"] = "f" * 64
    elif kind == "fact-id":
        fact["id"] = "f" * 64
    elif kind == "fact-payload":
        fact["payload"]["order_id"] = "f" * 64
    elif kind == "fact-command":
        fact["command_key"] = "different"
    elif kind == "fact-clock":
        fact["processed_at"] = at(66.5).isoformat()
    elif kind == "fact-registration":
        fact["recorded_at"] = at(80).isoformat()
    elif kind == "source-pair":
        case.rows["verified_result"]["run_source_event_id"] = 10
    elif kind == "unverified":
        case.rows["verified_result"]["status"] = "unverified"
    elif kind == "old-contract":
        case.state["contract"] = "current-worker-partial-checks/v1"
    with pytest.raises(oracle.EvidenceRejected, match="^" + oracle.ERROR + "$"):
        verify(case)


def test_closed_receipt_has_no_tokens_private_accounts_or_volatile_checked_clock(case):
    result = verify(case)
    encoded = json.dumps(result)
    assert "checked_at" not in result and "token" not in encoded
    assert case.rows["attempts"][0]["token"] not in encoded
    assert case.rows["attempts"][1]["token"] not in encoded
    assert case.spec["account_id"] not in encoded


@pytest.mark.parametrize(
    "worker_id",
    [
        "00000000-0000-4000-8000-000000000003",
        "C" * 32,
        "c" * 31,
        123,
    ],
)
def test_actor_hex_worker_id_does_not_relax_canonical_run_or_account_identity(case, worker_id):
    case.witness["actor"]["worker_id"] = worker_id
    with pytest.raises(oracle.EvidenceRejected):
        verify(case)
