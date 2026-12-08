"""No PostgreSQL: delivered-prefix state machine and atomic orchestration contracts."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy.dialects import postgresql
from test_task_source_contract import NOW, source_event

from laicai.platform import task_source_delivery as delivery
from laicai.platform.incident_contract import IncidentError, event_id, semantic_signature
from laicai.platform.task_source_contract import validate_source_event
from laicai.platform.task_source_delivery_models import PlatformTaskSourceDelivery
from laicai.platform.task_source_models import PlatformTaskSourceCapture
from laicai.platform.task_transition_contract import source_fingerprint

STARTED = NOW - timedelta(days=1)


def event(index=1, *, prior=None, relation="research_runs", **changes):
    value = source_event(relation)
    value["id"] = index
    if prior is not None:
        value.update(operation="update", before=prior.after.model_dump(mode="json"))
        value["after"] = deepcopy(value["before"])
    value["after"].update(changes)
    return validate_source_event(value)


def test_healthy_baseline_is_ignored_but_fault_and_waiting_are_preserved():
    healthy = event()
    assert delivery._finding(None, healthy, [], None, started=STARTED) is None
    failed = event(2, prior=healthy, status="blocked", reason_code="SOURCE_NOT_VERIFIED")
    finding = delivery._finding(None, failed, [healthy], None, started=STARTED)
    assert finding.state == "open"
    fault = finding.snapshot.task_transition.fault
    assert fault.source_event_id == 2 and fault.attempt == 0
    previous = SimpleNamespace(snapshot=finding.snapshot, event_id="b" * 64, history_terminal=False)
    queued = event(3, prior=failed, status="queued", reason_code=None, attempt=1)
    waiting = delivery._finding(None, queued, [healthy, failed], previous, started=STARTED)
    assert waiting.state == "waiting" and waiting.snapshot.task_transition.fault == fault
    cancelled = event(4, prior=queued, status="cancelled", reason_code="USER_CANCELLED")
    closed = delivery._finding(
        None, cancelled, [healthy, failed, queued], previous, started=STARTED
    )
    assert closed.state == "closed" and closed.snapshot.task_transition.fault == fault


@pytest.mark.parametrize("status", ["failed", "missed", "blocked", "expired", "retry_wait"])
def test_each_actual_fault_has_exact_source_reference(status):
    source = event(status=status, reason_code="PROCESSING_FAILED")
    finding = delivery._finding(None, source, [], None, started=STARTED)
    evidence = finding.snapshot.task_transition
    assert evidence.fault.status == status
    assert evidence.fault.occurred_at == source.after.updated_at
    assert evidence.source_fingerprint == source_fingerprint(source)
    assert evidence.historical == (status == "missed")


def test_unknown_reason_is_unverified_not_a_fake_recovery_or_disclosed_text():
    source = event(status="failed", reason_code="TASK_REASON_UNRECOGNIZED")
    finding = delivery._finding(None, source, [], None, started=STARTED)
    assert finding.state == "unverified"
    assert finding.snapshot.task_transition.assessment == "source_unverified"


@pytest.mark.parametrize(
    "changes",
    [{"status": "unknown"}, {"status": "succeeded", "reason_code": "TASK_REASON_UNRECOGNIZED"}],
)
def test_unrecognized_baseline_cannot_be_ignored_as_healthy(changes):
    with pytest.raises(IncidentError, match=delivery.ERROR):
        delivery._finding(None, event(**changes), [], None, started=STARTED)


def test_full_captured_identity_is_fixed_even_for_ignored_rows():
    first = event()
    changed = event(2, prior=first, kind="backfill")
    with pytest.raises(IncidentError, match=delivery.ORDER_ERROR):
        delivery._source(SimpleNamespace(**changed.model_dump()), STARTED)
    with pytest.raises(IncidentError, match=delivery.ORDER_ERROR):
        delivery._check_edge([first], changed)


@pytest.mark.parametrize("change", ["contract", "fingerprint", "outcome", "fault", "unknown"])
def test_existing_ignored_receipts_are_not_trusted_without_validation(change):
    source = (
        event(status="failed", reason_code="PROCESSING_FAILED")
        if change == "fault"
        else (event(status="unknown") if change == "unknown" else event())
    )
    receipt = SimpleNamespace(
        contract=delivery.DELIVERY_CONTRACT,
        source_event_id=source.id,
        source_fingerprint=source_fingerprint(source),
        recorded_at=NOW,
        outcome="ignored",
        incident_id=None,
        event_id=None,
    )
    if change == "contract":
        receipt.contract = "platform-task-delivery/v2"
    elif change == "fingerprint":
        receipt.source_fingerprint = "f" * 64
    elif change == "outcome":
        receipt.outcome = "observed"
    with pytest.raises(IncidentError, match=delivery.ERROR):
        delivery._validate_receipt(
            SimpleNamespace(get=lambda *_: None), receipt, source, checked=NOW
        )


def test_rows_are_chained_by_own_key_and_no_missing_before_is_invented():
    initial = event()
    updated = event(2, prior=initial, status="queued", attempt=1)
    attempt = event(3, relation="research_attempts")
    delivery._check_edge([initial], updated)
    delivery._check_edge([initial, updated], attempt)
    # Installation can begin at an UPDATE: its actual OLD is not a fabricated INSERT.
    delivery._check_edge([], updated)
    broken = event(4, prior=initial, status="running")
    with pytest.raises(IncidentError, match=delivery.ORDER_ERROR):
        delivery._check_edge([initial, updated], broken)


@pytest.mark.parametrize("kind", ["duplicate", "late", "instrument", "run"])
def test_same_run_reverse_or_changed_binding_is_rejected(kind):
    prior = event(5)
    raw = source_event()
    raw["id"] = 5 if kind == "duplicate" else 4 if kind == "late" else 6
    if kind == "instrument":
        raw["after"]["instrument_id"] = "TEST:OTHER"
    if kind == "run":
        raw["run_id"] = raw["after"]["id"] = "22222222-2222-4222-8222-222222222222"
    with pytest.raises(IncidentError, match=delivery.ORDER_ERROR):
        delivery._check_edge([prior], validate_source_event(raw))


def test_selection_is_anti_join_not_max_watermark_or_business_row_query():
    sql = str(delivery._undelivered().compile(dialect=postgresql.dialect()))
    assert "NOT (EXISTS" in sql and "platform_task_source_deliveries" in sql
    assert "max(" not in sql.lower() and "FOR UPDATE" not in sql
    assert "research_runs" not in sql and "backtest_runs" not in sql


@pytest.fixture
def harness(monkeypatch):
    state = SimpleNamespace(sources=[], receipts={}, findings=[], events={}, calls=[], busy=False)

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def execution_options(self, **options):
            state.calls.append(options)
            return self

        @contextmanager
        def begin(self):
            saved = (dict(state.receipts), list(state.findings), dict(state.events))
            try:
                yield
            except Exception:
                state.receipts, state.findings, state.events = saved
                raise

        def execute(self, statement):
            state.calls.append(str(statement))

        def scalar(self, statement):
            state.calls.append(str(statement))
            return not state.busy

    connection = Connection()
    engine = SimpleNamespace(
        connect=lambda: connection, url=SimpleNamespace(database="test_delivery")
    )

    class Session:
        def __init__(self, bind, **options):
            assert bind is connection and options == {"autoflush": False}

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def get(self, model, identity):
            if model is PlatformTaskSourceCapture:
                return SimpleNamespace(contract="platform-task-source/v1", started_at=STARTED)
            return state.events.get(identity)

        def scalar(self, statement):
            sql = str(statement)
            state.calls.append(sql)
            if sql == "SELECT current_database()":
                return engine.url.database
            return any(item.id not in state.receipts for item in state.sources)

        def scalars(self, statement):
            state.calls.append(str(statement))
            if str(statement) == "SELECT version_num FROM alembic_version":
                return [delivery.SCHEMA_REVISION]
            limit = statement._limit_clause.value
            return [row for row in state.sources if row.id not in state.receipts][:limit]

        def execute(self, statement):
            state.calls.append(str(statement))
            return [
                (state.receipts[row.id], row) for row in state.sources if row.id in state.receipts
            ]

        def add(self, receipt):
            assert isinstance(receipt, PlatformTaskSourceDelivery)
            state.receipts[receipt.source_event_id] = receipt

        def flush(self, rows):
            pass

    def append(session, finding, *, detected_at, recorded_at):
        state.findings.append(finding)
        identifier = f"{len(state.findings):064x}"
        record = SimpleNamespace(
            id=identifier,
            sequence=len(state.findings),
            incident_id=delivery.binding_id(finding.binding),
            ordinal=len(state.findings),
            previous_event_id=list(state.events)[-1] if state.events else None,
            event_type="observed",
            state=finding.state,
            snapshot=finding.snapshot.model_dump(mode="json"),
            source_occurred_at=finding.source_occurred_at,
            detected_at=detected_at,
            recorded_at=recorded_at,
            signature=semantic_signature(finding),
            request_id=None,
            request_scope=None,
            acknowledged_event_id=None,
        )
        record.id = event_id(record)
        state.events[record.id] = record
        return record

    monkeypatch.setattr(delivery, "Session", Session)
    monkeypatch.setattr(delivery.store, "read_rows", lambda *_, **__: (0, []))
    monkeypatch.setattr(delivery, "_append_finding", append)
    state.engine = engine
    state.add = lambda source: state.sources.append(
        SimpleNamespace(**source.model_dump(mode="python"))
    )
    return state


def test_empty_busy_and_bounded_batches_have_controlled_receipts(harness):
    def consume(limit=100):
        return delivery.consume_once(harness.engine, None, clock=lambda: NOW, limit=limit)

    assert consume() == dict(
        status="recorded", consumed=0, observations=0, ignored=0, has_more=False
    )
    harness.busy = True
    assert consume()["status"] == "busy"
    harness.busy = False
    baseline = event()
    harness.add(baseline)
    harness.add(event(2, prior=baseline, status="failed", reason_code="PROCESSING_FAILED"))
    assert consume(1) == dict(
        status="recorded", consumed=1, observations=0, ignored=1, has_more=True
    )
    assert consume(1) == dict(
        status="recorded", consumed=1, observations=1, ignored=0, has_more=False
    )
    assert len(harness.receipts) == 2 and len(harness.findings) == 1
    assert harness.calls[0] == {"isolation_level": "READ COMMITTED"}


def test_empty_batch_still_rejects_a_bad_existing_receipt(harness):
    harness.add(event())
    assert delivery.consume_once(harness.engine, None, clock=lambda: NOW)["ignored"] == 1
    harness.receipts[1].source_fingerprint = "f" * 64
    with pytest.raises(IncidentError, match=delivery.ERROR):
        delivery.consume_once(harness.engine, None, clock=lambda: NOW)


@pytest.mark.parametrize("status", ["queued", "running", "retry_wait", "cancelled"])
@pytest.mark.parametrize("offset", [-1, 0, 1])
def test_legacy_pre_fault_edges_are_not_presented_as_subsequent_wait_or_cancel(status, offset):
    occurred = NOW - timedelta(minutes=5)
    previous = SimpleNamespace(
        snapshot=SimpleNamespace(
            task=SimpleNamespace(
                source_status="failed",
                reason_code="PROCESSING_FAILED",
                attempt=1,
                occurred_at=occurred,
            )
        ),
        event_id="b" * 64,
        history_terminal=False,
    )
    source = event(status=status, updated_at=occurred + timedelta(seconds=offset))
    finding = delivery._finding(None, source, [], previous, started=STARTED)
    expected = (
        "source_unverified"
        if offset < 0
        else ("cancelled" if status == "cancelled" else "continuing")
    )
    assert finding.snapshot.task_transition.assessment == expected
    assert finding.snapshot.task_transition.fault.occurred_at == occurred


@pytest.mark.parametrize("boundary", ["append", "receipt"])
def test_mid_transaction_failure_rolls_back_both_incident_and_receipt(
    harness, monkeypatch, boundary
):
    harness.add(event(status="failed", reason_code="PROCESSING_FAILED"))
    name = "_append_finding" if boundary == "append" else "_record_delivery"
    original = getattr(delivery, name)

    def crash(*args, **kwargs):
        original(*args, **kwargs)
        raise RuntimeError("private://must-not-escape")

    monkeypatch.setattr(delivery, name, crash)
    with pytest.raises(IncidentError, match=delivery.ERROR) as error:
        delivery.consume_once(harness.engine, None, clock=lambda: NOW)
    assert "private" not in str(error.value)
    assert harness.receipts == {} and harness.findings == []


@pytest.mark.parametrize("limit", [0, 101, True, 1.0, None])
def test_limit_is_strict_and_rejected_before_connecting(limit):
    with pytest.raises(IncidentError):
        delivery.consume_once(None, None, limit=limit)
