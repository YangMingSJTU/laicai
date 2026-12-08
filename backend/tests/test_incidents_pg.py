"""Opt-in append-only foundation in a new owned, normally migrated TEST DB.

Controlled Findings exercise the platform store, not real source collection,
financial dispatch or a complete source-history resolver. No API/Worker process.
Only the reviewed process helper creates/migrates/ownership-checks its own DB.
"""

import os
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from importlib import import_module
from threading import Event, Thread
from time import monotonic
from uuid import uuid4

import pytest
from accept_account_matrix import fingerprint
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy import delete, event, func, insert, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_alert_routes import alert
from test_decision_window_alert_routes import decision
from test_extended_alerts_nonempty_pg import _actual_identity

from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.incident_contract import LOCK_KEY, IncidentError, binding_id, source_id
from laicai.platform.incident_models import PlatformIncident, PlatformIncidentEvent
from laicai.platform.incident_schemas import AcknowledgeCommand, Finding

FLAGS = ("LAICAI_INCIDENTS_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
PRIVATE = "PRIVATE_INCIDENT_ERROR_PASSWORD_NEVER_PUBLIC"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit incident foundation acceptance and isolation flags required",
    ),
]


def _source_settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("INCIDENTS_EXPLICIT_ISOLATION_REQUIRED")
    configured = make_url(os.environ.get("LAICAI_TEST_DATABASE_URL", ""))
    if (
        configured.drivername != "postgresql+psycopg"
        or (configured.host, configured.port, configured.username) != ("127.0.0.1", 15432, "laicai")
        or not configured.database
        or "test" not in configured.database.lower().split("_")
        or configured.query
    ):
        raise RuntimeError("INCIDENTS_SOURCE_TARGET_INVALID")
    return Settings(
        database_url=SecretStr(os.environ["LAICAI_TEST_DATABASE_URL"]),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
    )


def _task_finding(number, now, *, scope="fixture", attempt=1, recovered=False):
    item = alert(number, scope=scope, state="recovered" if recovered else "active")
    item.update(
        occurred_at=now - timedelta(seconds=10),
        source_status="succeeded" if recovered else "retry_wait",
        reason_code="SOURCE_TEMPORARILY_UNAVAILABLE",
        severity="warning",
        attempt=attempt,
        message="任务当前记录存在受控失败依据。",
    )
    if recovered:
        item["recovery"].update(occurred_at=now - timedelta(seconds=1), attempt=attempt + 1)
    return Finding.model_validate(
        {
            "binding": {
                "source_scope": scope,
                "source_type": "task",
                "source_key": item["kind"],
                "source_id": item["id"],
                "instrument_id": item["instrument_id"],
            },
            "state": "recovered" if recovered else "open",
            "source_occurred_at": item["occurred_at"],
            "snapshot": {"task": item, "scan": None, "monitor": None},
        }
    )


def _shared_scan(now):
    return Finding.model_validate(
        {
            "binding": {
                "source_scope": "shared",
                "source_type": "scan",
                "source_key": "market_research",
                "source_id": source_id("scan", "market_research"),
                "instrument_id": None,
            },
            "state": "open",
            "source_occurred_at": now - timedelta(seconds=2),
            "snapshot": {
                "task": None,
                "monitor": None,
                "scan": {
                    "worker_mode": "research_only",
                    "configuration_match": "matched",
                    "cycle_started_at": now - timedelta(seconds=4),
                    "item": {
                        "key": "market_research",
                        "execution_scope": "shared",
                        "state": "failed",
                        "reason_code": "SCAN_RAISED",
                        "started_at": now - timedelta(seconds=3),
                        "last_scan": now - timedelta(seconds=2),
                        "outcome": "raised",
                    },
                },
            },
        }
    )


def _missed():
    item = decision(99, scope="fixture", outcome="missed")
    return Finding.model_validate(
        {
            "binding": {
                "source_scope": "fixture",
                "source_type": "task",
                "source_key": item["kind"],
                "source_id": item["id"],
                "instrument_id": item["instrument_id"],
            },
            "state": "open",
            "source_occurred_at": item["occurred_at"],
            "snapshot": {"task": item, "scan": None, "monitor": None},
        }
    )


def _read(store, engine, *, scope, now, watermark=None, shanghai=False):
    queries = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert (
            normalized.startswith(("SELECT ", "SHOW ")) or normalized == "SET TRANSACTION READ ONLY"
        )
        assert not any(
            marker in normalized
            for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
        )
        if "PLATFORM_INCIDENT" in normalized:
            assert connection.get_isolation_level() == "REPEATABLE READ"
            assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
            queries.append(normalized)

    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SELECT 1"))
            if shanghai:
                # Test-owned session setup is outside the reader SQL guard.
                connection.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
            event.listen(engine, "before_cursor_execute", guard)
            try:
                with Session(connection, autoflush=False) as session:
                    found, rows = store.read_rows(
                        session, scope=scope, watermark=watermark, checked_at=now
                    )
            finally:
                event.remove(engine, "before_cursor_execute", guard)
    assert queries
    assert type(found) is int and found >= 0
    result = {row.incident_id: row for row in rows}
    assert len(result) == len(rows)
    for row in rows:
        assert row.binding.source_scope in {scope, "shared"}
        public = row.model_dump_json()
        assert PRIVATE not in public
        assert not any(
            key in public
            for key in (
                "request_payload",
                "attempt_token",
                "lease_until",
                "postgresql://",
                "raw_result",
            )
        )
    return found, result


def _append(store, engine, finding, now):
    with Session(engine, expire_on_commit=False) as session, session.begin():
        return store.append_finding(
            session, finding, detected_at=now, recorded_at=now + timedelta(microseconds=1)
        )


def _ack(store, engine, incident_id, command, now, *, shanghai=False):
    with Session(engine, expire_on_commit=False) as session, session.begin():
        if shanghai:
            session.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
        return store.acknowledge(session, incident_id=incident_id, command=command, now=now)


def _assert_store_rejected_without_writes(engine, action, code):
    before = fingerprint(engine)
    with pytest.raises(IncidentError) as caught:
        action()
    assert caught.value.code == code
    assert PRIVATE not in str(caught.value)
    assert fingerprint(engine) == before


def _rows_unchanged_by_rejected_sql(engine, statement, *, lock=False):
    with engine.connect() as connection:
        previous = tuple(
            connection.execute(select(func.count(), func.max(PlatformIncidentEvent.sequence))).one()
        )
    with pytest.raises(DBAPIError):
        with engine.begin() as connection:
            if lock:
                connection.execute(
                    text("SELECT pg_advisory_xact_lock(:left, :right)"),
                    {"left": LOCK_KEY[0], "right": LOCK_KEY[1]},
                )
            connection.execute(statement)
    with engine.connect() as connection:
        current = tuple(
            connection.execute(select(func.count(), func.max(PlatformIncidentEvent.sequence))).one()
        )
    # Rejected INSERT can consume an identity number; gaps are not lost events.
    assert current == previous


def _foundation(store, engine, progress):
    now = datetime.now(UTC)
    findings = {
        "real": _task_finding(1, now, scope="real"),
        "fixture": _task_finding(2, now),
        "shared": _shared_scan(now),
        "missed": _missed(),
    }
    first = {name: _append(store, engine, item, now) for name, item in findings.items()}
    assert all(item is not None and item.ordinal == 1 for item in first.values())
    ids = {name: binding_id(item.binding) for name, item in findings.items()}
    baseline = fingerprint(engine)
    assert _append(store, engine, findings["fixture"], now + timedelta(seconds=1)) is None
    assert fingerprint(engine) == baseline

    progress["stage"] = "fixed-watermark-scoped-read"
    watermark, real_rows = _read(store, engine, scope="real", now=now + timedelta(seconds=1))
    second_watermark, fixture_rows = _read(
        store, engine, scope="fixture", now=now + timedelta(seconds=1)
    )
    assert watermark == second_watermark
    assert set(real_rows) == {ids["real"], ids["shared"]}
    assert set(fixture_rows) == {ids["fixture"], ids["shared"], ids["missed"]}
    assert real_rows[ids["shared"]] == fixture_rows[ids["shared"]]
    assert fixture_rows[ids["missed"]].history_terminal is True
    assert all(item.acknowledgement is None for item in fixture_rows.values())
    assert fingerprint(engine) == baseline
    progress["stage"] = "readonly-database-timezone-normalization"
    offset_watermark, offset_rows = _read(
        store, engine, scope="fixture", now=now + timedelta(seconds=1), shanghai=True
    )
    assert offset_watermark == watermark and offset_rows == fixture_rows
    assert all(
        row.first_detected_at.utcoffset()
        == row.detected_at.utcoffset()
        == row.recorded_at.utcoffset()
        == timedelta(0)
        for row in offset_rows.values()
    )
    assert fingerprint(engine) == baseline

    progress["stage"] = "ack-head-and-scope-refusals"
    bad_head = AcknowledgeCommand(
        scope="fixture", expected_event_id="f" * 64, request_id=str(uuid4())
    )
    _assert_store_rejected_without_writes(
        engine,
        lambda: _ack(store, engine, ids["fixture"], bad_head, now + timedelta(seconds=2)),
        "INCIDENT_HEAD_CHANGED",
    )
    other_scope = AcknowledgeCommand(
        scope="real", expected_event_id=first["fixture"].id, request_id=str(uuid4())
    )
    _assert_store_rejected_without_writes(
        engine,
        lambda: _ack(store, engine, ids["fixture"], other_scope, now + timedelta(seconds=2)),
        "INCIDENT_NOT_FOUND",
    )

    progress["stage"] = "ack-idempotency-not-recovery"
    command = AcknowledgeCommand(
        scope="fixture", expected_event_id=first["fixture"].id, request_id=str(uuid4())
    )
    receipt = _ack(store, engine, ids["fixture"], command, now + timedelta(seconds=2))
    assert receipt.version == 2 and receipt.acknowledged_event_id == first["fixture"].id
    assert receipt.event_id != receipt.acknowledged_event_id
    baseline = fingerprint(engine)
    assert _ack(store, engine, ids["fixture"], command, now + timedelta(seconds=3)) == receipt
    assert (
        _ack(
            store,
            engine,
            ids["fixture"],
            command,
            now + timedelta(seconds=3),
            shanghai=True,
        )
        == receipt
    )
    assert fingerprint(engine) == baseline
    changed_request = command.model_copy(update={"expected_event_id": receipt.event_id})
    _assert_store_rejected_without_writes(
        engine,
        lambda: _ack(store, engine, ids["fixture"], changed_request, now + timedelta(seconds=3)),
        "INCIDENT_REQUEST_CONFLICT",
    )
    other_request = command.model_copy(
        update={"request_id": str(uuid4()), "expected_event_id": receipt.event_id}
    )
    _assert_store_rejected_without_writes(
        engine,
        lambda: _ack(store, engine, ids["fixture"], other_request, now + timedelta(seconds=3)),
        "INCIDENT_ALREADY_ACKNOWLEDGED",
    )

    progress["stage"] = "new-event-and-immutable-old-watermark"
    changed = _task_finding(2, now + timedelta(seconds=4), attempt=2)
    second = _append(store, engine, changed, now + timedelta(seconds=4))
    assert second.ordinal == 3 and second.previous_event_id == receipt.event_id
    fresh_watermark, current = _read(store, engine, scope="fixture", now=now + timedelta(seconds=5))
    assert fresh_watermark > watermark
    assert current[ids["fixture"]].state == "open"
    assert current[ids["fixture"]].acknowledgement is None
    old_watermark, old = _read(
        store, engine, scope="fixture", now=now + timedelta(seconds=5), watermark=watermark
    )
    assert old_watermark == watermark and old == fixture_rows

    progress["stage"] = "missed-review-never-recovered"
    missed_command = AcknowledgeCommand(
        scope="fixture", expected_event_id=first["missed"].id, request_id=str(uuid4())
    )
    _ack(store, engine, ids["missed"], missed_command, now + timedelta(seconds=6))
    _, current = _read(store, engine, scope="fixture", now=now + timedelta(seconds=7))
    missed = current[ids["missed"]]
    assert missed.acknowledgement is not None and missed.history_terminal is True
    assert missed.state == "open" and missed.snapshot.task.source_status == "missed"
    assert (
        missed.snapshot.task.decision_window.resume_fact_id
        == findings["missed"].snapshot.task.decision_window.resume_fact_id
    )

    progress["stage"] = "not-reported-is-unverified"
    with Session(engine, expire_on_commit=False) as session, session.begin():
        missing = store.append_not_reported(
            session,
            ids["fixture"],
            detected_at=now + timedelta(seconds=8),
            recorded_at=now + timedelta(seconds=8, microseconds=1),
        )
    assert missing is not None
    _, current = _read(store, engine, scope="fixture", now=now + timedelta(seconds=9))
    assert current[ids["fixture"]].state == "unverified"
    assert current[ids["fixture"]].snapshot.task.recovery is None

    progress["stage"] = "equal-clock-ordinal-recovery"
    resolved = changed.model_dump(mode="python")
    resolved["state"] = "recovered"
    resolved["snapshot"]["task"].update(
        state="recovered",
        source_status="succeeded",
        recovery={
            "occurred_at": now + timedelta(seconds=7),
            "attempt": 3,
            "message": "原任务后续成功依据，未改写原失败。",
        },
    )
    resolved = Finding.model_validate(resolved)
    with Session(engine, expire_on_commit=False) as session, session.begin():
        recovered = store.append_finding(
            session,
            resolved,
            detected_at=missing.detected_at,
            recorded_at=missing.recorded_at,
        )
    assert recovered.ordinal == missing.ordinal + 1
    assert recovered.previous_event_id == missing.id
    assert recovered.detected_at == missing.detected_at
    assert recovered.recorded_at == missing.recorded_at
    _, current = _read(store, engine, scope="fixture", now=now + timedelta(seconds=9))
    assert current[ids["fixture"]].state == "recovered"
    assert current[ids["fixture"]].acknowledgement is None
    assert current[ids["fixture"]].snapshot.task.recovery.attempt == 3

    progress["stage"] = "shared-one-stream-review"
    shared_command = AcknowledgeCommand(
        scope="real", expected_event_id=first["shared"].id, request_id=str(uuid4())
    )
    shared_ack = _ack(store, engine, ids["shared"], shared_command, now + timedelta(seconds=10))
    _, real_rows = _read(store, engine, scope="real", now=now + timedelta(seconds=11))
    _, fixture_rows = _read(store, engine, scope="fixture", now=now + timedelta(seconds=11))
    assert real_rows[ids["shared"]] == fixture_rows[ids["shared"]]
    assert real_rows[ids["shared"]].acknowledgement.event_id == shared_ack.event_id
    assert real_rows[ids["shared"]].state == "open"
    _assert_store_rejected_without_writes(
        engine,
        lambda: _ack(
            store,
            engine,
            ids["shared"],
            shared_command.model_copy(update={"scope": "fixture"}),
            now + timedelta(seconds=11),
        ),
        "INCIDENT_REQUEST_CONFLICT",
    )

    progress["stage"] = "immutable-update-delete"
    for model, identity, column in (
        (PlatformIncident, ids["real"], "first_detected_at"),
        (PlatformIncidentEvent, first["real"].id, "detected_at"),
    ):
        _rows_unchanged_by_rejected_sql(
            engine, update(model).where(model.id == identity).values(**{column: now})
        )
        _rows_unchanged_by_rejected_sql(engine, delete(model).where(model.id == identity))

    progress["stage"] = "db-insert-lock-and-chain-fences"
    isolated = _task_finding(7, now)
    binding_values = {
        "id": binding_id(isolated.binding),
        **isolated.binding.model_dump(),
        "first_detected_at": now,
    }
    _rows_unchanged_by_rejected_sql(engine, insert(PlatformIncident).values(**binding_values))
    # Even a held lock cannot commit an orphan: the deferred binding constraint
    # requires ordinal-1 event in the same transaction, as the valid store does.
    _rows_unchanged_by_rejected_sql(
        engine, insert(PlatformIncident).values(**binding_values), lock=True
    )
    with Session(engine) as session:
        head = session.scalar(
            select(PlatformIncidentEvent)
            .where(PlatformIncidentEvent.incident_id == ids["fixture"])
            .order_by(PlatformIncidentEvent.sequence.desc())
        )
        template = {
            column.name: deepcopy(getattr(head, column.name))
            for column in PlatformIncidentEvent.__table__.columns
            if column.name != "sequence"
        }
    template.update(
        id="e" * 64,
        signature="d" * 64,
        previous_event_id=head.id,
        ordinal=head.ordinal + 1,
    )
    _rows_unchanged_by_rejected_sql(engine, insert(PlatformIncidentEvent).values(**template))
    for change in (
        {"ordinal": head.ordinal + 2},
        {"previous_event_id": None},
        {"previous_event_id": first["fixture"].id},
        {
            "detected_at": head.detected_at - timedelta(microseconds=1),
            "recorded_at": head.recorded_at - timedelta(microseconds=1),
        },
    ):
        _rows_unchanged_by_rejected_sql(
            engine, insert(PlatformIncidentEvent).values(**(template | change)), lock=True
        )

    progress["stage"] = "fixture-actual-identity-gate"
    original_url = engine.url
    baseline = fingerprint(engine)
    try:
        engine.url = engine.url.set(database="laicai_preview")
        with Session(engine) as session, session.begin():
            with pytest.raises(IncidentError) as caught:
                store.read_rows(session, scope="fixture", checked_at=now + timedelta(seconds=12))
            assert caught.value.code == "INCIDENTS_FIXTURE_ISOLATION_REQUIRED"
    finally:
        engine.url = original_url
    assert fingerprint(engine) == baseline
    with Session(engine) as session:
        assert session.scalar(select(func.count()).select_from(PlatformIncident)) == 4
        assert session.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
        assert session.scalar(text("SELECT count(*) FROM simulation_facts")) == 0
    return now


def _collect_empty_business_sources(store, engine, settings, now, progress):
    from laicai.platform.incident_collection import publish_once
    from laicai.platform.scan_records import COVERAGE

    progress["stage"] = "actual-nine-source-thirteen-scan-collector"
    before = fingerprint(engine)
    sql = []

    def guard(_connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        assert normalized.startswith(
            (
                "SELECT ",
                "SHOW ",
                "SET LOCAL ",
                "SAVEPOINT ",
                "RELEASE SAVEPOINT ",
                "INSERT INTO PLATFORM_INCIDENTS ",
                "INSERT INTO PLATFORM_INCIDENT_EVENTS ",
            )
        )
        sql.append(normalized)

    event.listen(engine, "before_cursor_execute", guard)
    try:
        result = publish_once(engine, settings, clock=lambda: now)
    finally:
        event.remove(engine, "before_cursor_execute", guard)
    assert result["status"] == "recorded" and result["observations"] > 0
    after = fingerprint(engine)
    assert set(after) == set(before)
    assert all(
        after[key] == value
        for key, value in before.items()
        if key not in {"schema", "platform_incidents", "platform_incident_events"}
    )
    _, real = _read(store, engine, scope="real", now=now + timedelta(seconds=1))
    _, fixture = _read(store, engine, scope="fixture", now=now + timedelta(seconds=1))
    combined = real | fixture
    scans = {
        row.binding.source_key: row
        for row in combined.values()
        if row.binding.source_type == "scan"
    }
    assert set(scans) == set(COVERAGE) and len(scans) == 14
    assert all(
        row.state == "open" and row.snapshot.scan.item.state == "missing" for row in scans.values()
    )
    assert not any(row.binding.source_type == "monitor" for row in combined.values())
    assert all(
        row.state in {"unverified", "recovered"}
        for row in combined.values()
        if row.binding.source_type == "task"
    )
    for table in (
        "RESEARCH_RUNS",
        "BACKTEST_RUNS",
        "CONFIRMATION_RUNS",
        "ACTION_JOBS",
        "VALUATION_JOBS",
        "COMPARISON_JOBS",
        "PREDICTIONS",
        "DECISION_WINDOWS",
    ):
        assert any(table in query for query in sql)
    assert any(
        query.startswith("SELECT PLATFORM_METADATA.KEY, PLATFORM_METADATA.VALUE") for query in sql
    )


def _concurrent_commit_watermark(store, engine, now, progress):
    progress["stage"] = "real-concurrent-commit-watermark"
    entered, appended, release = Event(), Event(), Event()
    state = {"pid": None, "event": None, "failed": False}
    first_finding = _task_finding(20, now)
    second_finding = _task_finding(21, now)
    first_id, second_id = binding_id(first_finding.binding), binding_id(second_finding.binding)
    session = Session(engine, expire_on_commit=False)
    transaction = session.begin()
    thread = None

    def second_writer():
        try:
            with Session(engine, expire_on_commit=False) as other, other.begin():
                state["pid"] = other.scalar(text("SELECT pg_backend_pid()"))
                entered.set()
                state["event"] = store.append_finding(
                    other,
                    second_finding,
                    detected_at=now,
                    recorded_at=now + timedelta(microseconds=1),
                )
                appended.set()
                if not release.wait(4):
                    raise RuntimeError("INCIDENT_TEST_COMMIT_RELEASE_TIMEOUT")
        except Exception:
            # Never retain raw driver errors in thread state or diagnostics.
            state["failed"] = True
            entered.set()
            appended.set()

    try:
        first = store.append_finding(
            session, first_finding, detected_at=now, recorded_at=now + timedelta(microseconds=1)
        )
        assert first is not None
        thread = Thread(target=second_writer, name="incident-test-writer")
        thread.start()
        assert entered.wait(1)
        deadline = monotonic() + 1.5
        blocked = False
        while monotonic() < deadline:
            with engine.connect() as connection:
                blocked = connection.scalar(
                    text(
                        "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype='advisory' "
                        "AND pid=:pid AND classid=:left AND objid=:right AND objsubid=2 "
                        "AND mode='ExclusiveLock' AND NOT granted)"
                    ),
                    {"pid": state["pid"], "left": LOCK_KEY[0], "right": LOCK_KEY[1]},
                )
                if blocked:
                    assert (
                        connection.scalar(
                            text("SELECT last_value FROM platform_incident_events_sequence_seq")
                        )
                        == first.sequence
                    )
                    break
            if state["failed"]:
                raise AssertionError("SECOND_WRITER_FAILED_BEFORE_LOCK")
            appended.wait(0.01)
        assert blocked is True and not appended.is_set()
        transaction.commit()
        assert appended.wait(2) and not state["failed"]
        second = state["event"]
        assert second is not None and second.sequence > first.sequence
        watermark, current = _read(store, engine, scope="fixture", now=now + timedelta(seconds=1))
        assert watermark == first.sequence
        assert first_id in current and second_id not in current
        release.set()
        thread.join(3)
        assert not thread.is_alive() and not state["failed"]
        fixed, history = _read(
            store, engine, scope="fixture", now=now + timedelta(seconds=1), watermark=watermark
        )
        assert fixed == watermark and history == current and second_id not in history
        latest, rows = _read(store, engine, scope="fixture", now=now + timedelta(seconds=1))
        assert latest == second.sequence and first_id in rows and second_id in rows
    finally:
        release.set()
        if transaction.is_active:
            transaction.rollback()
        session.close()
        if thread is not None:
            thread.join(5)
            assert not thread.is_alive(), "INCIDENT_TEST_THREAD_DID_NOT_FINISH"


def _acceptance(progress):
    settings = _source_settings()
    source = create_database_engine(settings)
    try:
        _actual_identity(source)
        original = fingerprint(source)
        try:
            with isolated_process_database(settings) as lease:
                engine = create_database_engine(lease.settings)
                try:
                    progress["stage"] = "owned-migrated-identity"
                    _actual_identity(engine)
                    assert lease.name != source.url.database
                    assert database_health(engine).status == "ready"
                    store = import_module("laicai.platform.incident_store")
                    started = _foundation(store, engine, progress)
                    _collect_empty_business_sources(
                        store, engine, lease.settings, started + timedelta(seconds=20), progress
                    )
                    _concurrent_commit_watermark(
                        store, engine, started + timedelta(seconds=30), progress
                    )
                finally:
                    engine.dispose()
        finally:
            previous = progress["stage"]
            progress["stage"] = "source-history-preservation"
            assert fingerprint(source) == original
            progress["stage"] = previous
    finally:
        source.dispose()


def test_append_only_platform_incident_foundation_with_review_and_fixed_watermark():
    # Never retain raw driver errors, connection URLs or inherited environment.
    progress = {"stage": "source-isolation-guard"}
    failed_stage = None
    try:
        _acceptance(progress)
    except Exception:
        failed_stage = progress["stage"]
    if failed_stage is not None:
        pytest.fail("INCIDENTS_ACCEPTANCE_FAILED: " + failed_stage, pytrace=False)
