"""Opt-in normal confirmation writers and delivery in a new owned TEST database.

No retained database, source provider, Worker, API listener or invented delivery
is used. Business clocks are explicitly historical TEST anchors; SQL capture
and consumer receipt clocks remain actual UTC.
"""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, current_thread
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from accept_account_matrix import fingerprint
from benchmark_fixtures import seed
from corporate_fixtures import install
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_incidents_http_pg import _get, _post, _sql_phase
from test_task_source_capture_pg import FLAGS, _events, _safe_pg
from test_task_source_capture_pg import captured as captured  # noqa: F401
from test_task_source_delivery_pg import (
    _business_preserved,
    _business_sequences,
    _head,
    _raw_platform_events,
    _receipts,
)

from laicai import main
from laicai.execution import accounts, corporate_service, evidence, kernel
from laicai.execution import confirmation_jobs as jobs
from laicai.execution.models import SimulationCommand, SimulationConfirmationRun, SimulationFact
from laicai.platform import confirmation_source_results as results
from laicai.platform import task_source_delivery as delivery
from laicai.platform.confirmation_source_contract import validate_confirmation_source_event
from laicai.platform.confirmation_transition_contract import ConfirmationTransitionSnapshot
from laicai.platform.incident_contract import IncidentError
from laicai.platform.incident_timeline_schemas import TimelinePage
from laicai.platform.tasks import create_task_app

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]
MUTABLE = re.compile(
    r"\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?"
    r"(?:RESEARCH_RUNS|RESEARCH_ATTEMPTS|BACKTEST_RUNS|BACKTEST_ATTEMPTS|"
    r"CONFIRMATION_RUNS|CONFIRMATION_ATTEMPTS)\b"
)


@pytest.fixture
def env(captured, record_property):
    with Session(captured.engine) as session:
        identity = session.execute(
            text("SELECT current_database(), oid FROM pg_database WHERE datname=current_database()")
        ).one()
        record_property("owned_database_name", identity[0])
        record_property("owned_database_oid", identity[1])
        assert session.scalar(text("SELECT version_num FROM alembic_version")) == (
            "0046_forward_simulation"
        )
        assert (
            session.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")) == 69
        )
        assert (
            session.scalar(
                text(
                    "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                    "JOIN pg_namespace n ON n.oid=c.relnamespace "
                    "WHERE n.nspname='public' AND NOT t.tgisinternal AND t.tgenabled='O'"
                )
            )
            == 106
        )
        assert (
            session.scalar(text("SELECT count(*) FROM pg_sequences WHERE schemaname='public'"))
            == 13
        )
    return SimpleNamespace(
        engine=captured.engine,
        settings=captured.market[5].model_copy(update={"incident_monitor_enabled": False}),
    )


def _seed(env, monkeypatch):
    at = (datetime.now(UTC) - timedelta(days=3)).replace(hour=16, minute=0, second=0, microsecond=0)
    with Session(env.engine) as session, session.begin():
        item = seed(session, monkeypatch, now=at, bearish=False)
        run = session.scalar(
            select(SimulationConfirmationRun).where(
                SimulationConfirmationRun.account_id == item.benchmark_account_id
            )
        )
        item.run_id, item.submit_fact_id = run.id, run.submit_fact_id
        item.order = item.result["benchmark_account"]["orders"][0]
    item.account_id, item.actions = item.benchmark_account_id, ()
    item.clock.now = item.closes_at
    monkeypatch.setattr(jobs, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(evidence, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(corporate_service, "utc_now", lambda: item.clock.now)
    install(item, monkeypatch)
    item.task = create_task_app(env.settings, synchronous=True).tasks["simulation.confirm"]
    return item


@contextmanager
def _sql(engine):
    from test_task_source_delivery_pg import _delivery_sql

    def guard(_connection, _cursor, statement, *_args):
        assert not MUTABLE.search(" ".join(statement.upper().replace('"', "").split()))

    event.listen(engine, "before_cursor_execute", guard)
    try:
        with _delivery_sql(engine):
            yield
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _consume(env, *, limit=100):
    with _safe_pg(), _business_preserved(env.engine), _sql(env.engine):
        result = delivery.consume_once(env.engine, env.settings, limit=limit)
    assert result["status"] == "recorded"
    assert result["consumed"] == result["observations"] + result["ignored"]
    return result


def _drain(env, *, limit=100, after_each=None):
    for _ in range(100):
        result = _consume(env, limit=limit)
        if after_each is not None:
            after_each()
        if not result["has_more"]:
            return
    pytest.fail("CONFIRMATION_DELIVERY_DRAIN_BOUND_EXCEEDED")


def _transition(env, item):
    head = _head(env, "order_confirmation", item.run_id)
    return ConfirmationTransitionSnapshot.model_validate(head.snapshot).confirmation_transition


def _waiting(env, item):
    item.clock.now += timedelta(seconds=1)
    jobs.execute(env.engine, *_enqueue(env, item))
    _drain(env)
    assert _transition(env, item).assessment == "waiting"
    assert _transition(env, item).fault is None


def _fault(env, item):
    item.clock.now += jobs.EVIDENCE_RETRY
    arguments = _enqueue(env, item)
    assert jobs.claim(env.engine, *arguments) is not None
    item.clock.now += timedelta(seconds=1)
    jobs.fail_attempt(env.engine, *arguments, "CONFIRMATION_TRANSIENT_FAILURE", retryable=True)
    _drain(env)
    transition = _transition(env, item)
    assert transition.assessment == "fault"
    assert transition.fault.reason_code == "SOURCE_TEMPORARILY_UNAVAILABLE"
    assert transition.fault.attempt == 2


def _opening(env, item, *, suspended=False):
    from decimal import Decimal

    with Session(env.engine) as session, session.begin():
        return evidence.register_evidence(
            session,
            kernel.OpenEvidence(
                "confirmation-pg-" + uuid4().hex,
                item.instrument_id,
                item.opens_at,
                item.clock.now,
                "suspended" if suspended else "tradable",
                None if suspended else Decimal("100"),
            ),
            test_scope=True,
        ).id


def _finish(env, item, *, outcome="new"):
    item.clock.now += jobs.TRANSPORT_RETRY
    identifier = _opening(env, item, suspended=outcome == "zero")
    if outcome == "existing":
        with Session(env.engine) as session, session.begin():
            accounts.confirm_order(
                session,
                item.account_id,
                order_id=item.order["id"],
                evidence_id=identifier,
                key="manual-terminal-" + uuid4().hex,
                test_scope=True,
            )
    arguments = _enqueue(env, item)
    assert arguments[1] == 3
    assert jobs.claim(env.engine, *arguments) is not None
    item.clock.now += timedelta(seconds=1)
    assert jobs.publish(env.engine, *arguments, identifier)
    return arguments


@pytest.mark.parametrize("outcome", ["new", "zero", "existing"])
def test_normal_retry_completion_needs_both_source_edges_and_preserves_fixed_prefix(
    env, monkeypatch, outcome
):
    item = _seed(env, monkeypatch)
    _waiting(env, item)
    _fault(env, item)
    fault = _transition(env, item).fault
    _finish(env, item, outcome=outcome)
    source = [validate_confirmation_source_event(row) for row in _events(env.engine, item.run_id)]
    success = [row for row in source if row.after.status == "succeeded"]
    assert len(success) == 2
    with Session(env.engine) as session:
        complete = results.prove_confirmation_result(
            session, source, fault=fault, checked_at=datetime.now(UTC)
        )
        one_edge = results.prove_confirmation_result(
            session, source[:-1], fault=fault, checked_at=datetime.now(UTC)
        )
    assert one_edge.status == "unverified" and one_edge.reason == "ATTEMPT_UNCONFIRMED"
    assert complete.status == "verified", complete
    assert complete.outcome == (
        "existing_terminal" if outcome == "existing" else "new_confirmation"
    )
    assert (complete.confirmation_reference is None) == (outcome == "existing")
    assert complete.command_key == f"confirm:{item.run_id}:3"
    observed = []

    def inspect():
        observed.append(_transition(env, item).model_copy(deep=True))

    _drain(env, limit=1, after_each=inspect)
    candidates = [row for row in observed if row.assessment.startswith("success_")]
    assert [row.assessment for row in candidates] == ["success_unverified", "success_verified"]
    assert candidates[0].result.reason == "ATTEMPT_UNCONFIRMED"
    assert candidates[-1].result == complete
    assert candidates[-1].fault == fault
    with Session(env.engine) as session:
        facts = list(
            session.scalars(
                select(SimulationFact)
                .where(SimulationFact.account_id == item.account_id)
                .order_by(SimulationFact.sequence)
            )
        )
        target = [fact for fact in facts if fact.command_key == complete.command_key]
        assert len(target) == (0 if outcome == "existing" else 1)
        if outcome == "zero":
            assert target[0].events[0]["kind"] == "unfilled"
            assert all(
                target[0].events[0][key] == "0"
                for key in ("quantity", "cash", "cost", "commission", "tax")
            )
            assert target[0].events[-1]["kind"] == "remainder_cancelled"
            response = session.get(SimulationCommand, complete.command_key).response
            assert response["cash"] == response["initial_cash"] == "100000"
            assert response["fees"] == response["frozen_cash"] == "0"
            order = next(value for value in response["orders"] if value["id"] == item.order["id"])
            assert order["status"] == "cancelled" and order["filled_quantity"] == "0"
            assert order["execution_price"] is None
    # A later genuine owner lifecycle fact cannot move the hidden benchmark's
    # fixed response or force verification through the mutable parent cache.
    # Same-account old-R-after-later-facts is separately covered by pure replay.
    item.clock.now += timedelta(seconds=1)
    with Session(env.engine) as session, session.begin():
        accounts.set_state(
            session,
            item.strategy_account_id,
            state="stopped",
            expected_revision=0,
            key="owner-state-after-proof-" + uuid4().hex,
            test_scope=True,
        )
    with Session(env.engine) as session:
        assert (
            results.prove_confirmation_result(
                session, source, fault=fault, checked_at=datetime.now(UTC)
            )
            == complete
        )
    assert _consume(env)["consumed"] == 0


def _enqueue(env, item):
    assert jobs.scan(env.engine, item.task) == 1
    with Session(env.engine) as session:
        run = session.get(SimulationConfirmationRun, item.run_id)
        assert run.status == "queued"
        return run.id, run.attempt, run.token


def test_current_schema_normal_waiting_capture_and_real_consumer_are_closed(env, monkeypatch):
    item = _seed(env, monkeypatch)
    initial = _events(env.engine, item.run_id)
    assert len(initial) == 1
    assert initial[0]["source_relation"] == "confirmation_runs"
    with Session(env.engine) as session:
        started = session.scalar(
            text("SELECT started_at FROM platform_confirmation_source_capture")
        )
    for source in initial:
        parsed = validate_confirmation_source_event(source, capture_started_at=started)
        assert parsed.context.account_id == item.benchmark_account_id
        assert parsed.context.visible_account_id == item.strategy_account_id
    result = _consume(env)
    assert result["consumed"] == result["ignored"] == 1
    assert result["observations"] == 0
    assert _raw_platform_events(env.engine) == []
    item.clock.now += timedelta(seconds=1)
    jobs.execute(env.engine, *_enqueue(env, item))
    assert _consume(env)["observations"] > 0
    head = _head(env, "order_confirmation", item.run_id)
    transition = ConfirmationTransitionSnapshot.model_validate(
        head.snapshot
    ).confirmation_transition
    assert transition.assessment == "waiting" and transition.fault is None
    assert transition.result is None
    assert transition.source_projection.identity.account_id == item.strategy_account_id
    assert transition.source_projection.identity.account_role == "benchmark"
    receipts = _receipts(env.engine)
    assert len(receipts) == len(_events(env.engine))
    assert {row["contract"] for row in receipts} == {"platform-task-delivery/v2"}


def test_confirmation_receipt_and_append_rollback_then_unknown_commit_retries_once(
    env, monkeypatch
):
    item = _seed(env, monkeypatch)
    item.clock.now += timedelta(seconds=1)
    jobs.execute(env.engine, *_enqueue(env, item))
    original_append, original_record = delivery._append_finding, delivery._record_delivery
    private = "PRIVATE_CONFIRMATION_DELIVERY_ERROR_NEVER_PUBLIC"
    for name, original in (
        ("_append_finding", original_append),
        ("_record_delivery", original_record),
    ):

        def fail_after(*args, _original=original, **kwargs):
            _original(*args, **kwargs)
            raise RuntimeError(private)

        with monkeypatch.context() as patch:
            patch.setattr(delivery, name, fail_after)
            with pytest.raises(IncidentError) as caught:
                _consume(env)
        assert str(caught.value) == "TASK_SOURCE_DELIVERY_UNAVAILABLE"
        assert _receipts(env.engine) == [] and _raw_platform_events(env.engine) == []

    armed = {"connection": None, "fired": False}
    original_commit = psycopg.Connection.commit

    def record_and_arm(session, *args, **kwargs):
        value = original_record(session, *args, **kwargs)
        armed["connection"] = session.connection().connection.driver_connection
        return value

    def commit_then_lose_response(connection):
        original_commit(connection)
        if connection is armed["connection"] and not armed["fired"]:
            armed["fired"] = True
            raise psycopg.OperationalError(private)

    with monkeypatch.context() as patch:
        patch.setattr(delivery, "_record_delivery", record_and_arm)
        patch.setattr(psycopg.Connection, "commit", commit_then_lose_response)
        with pytest.raises(IncidentError) as caught:
            _consume(env)
        assert str(caught.value) == "TASK_SOURCE_DELIVERY_UNAVAILABLE"
    assert armed["fired"] is True
    receipts, events = _receipts(env.engine), _raw_platform_events(env.engine)
    assert len(receipts) == len(_events(env.engine)) and events
    before = fingerprint(env.engine)
    assert _consume(env)["consumed"] == 0
    assert _receipts(env.engine) == receipts and _raw_platform_events(env.engine) == events
    assert fingerprint(env.engine) == before


def test_two_consumers_deliver_confirmation_receipts_once_without_live_task_reads(env, monkeypatch):
    item = _seed(env, monkeypatch)
    item.clock.now += timedelta(seconds=1)
    jobs.execute(env.engine, *_enqueue(env, item))
    entered, release = Event(), Event()
    original = delivery._append_finding

    def hold(*args, **kwargs):
        value = original(*args, **kwargs)
        if current_thread().name.endswith("_0") and not entered.is_set():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("CONFIRMATION_DELIVERY_TEST_RELEASE_TIMEOUT")
        return value

    # Listeners span the entire thread group; never remove a hook mid-dispatch.
    with _safe_pg(), _business_preserved(env.engine), _sql(env.engine):
        with monkeypatch.context() as patch:
            patch.setattr(delivery, "_append_finding", hold)
            with ThreadPoolExecutor(
                max_workers=2, thread_name_prefix="confirmation-delivery"
            ) as pool:
                first = pool.submit(delivery.consume_once, env.engine, env.settings)
                try:
                    assert entered.wait(2)
                    second = pool.submit(delivery.consume_once, env.engine, env.settings)
                    other = second.result(timeout=3)
                    assert other["status"] == "busy" and other["consumed"] == 0
                finally:
                    release.set()
                assert first.result(timeout=5)["consumed"] == len(_events(env.engine))
    receipts = _receipts(env.engine)
    assert len(receipts) == len({row["source_event_id"] for row in receipts})
    assert _consume(env)["consumed"] == 0


@pytest.mark.parametrize("commit_during_batch", [False, True])
def test_late_low_confirmation_ids_are_delivered_by_receipt_not_max_watermark(
    env, monkeypatch, commit_during_batch
):
    at = (datetime.now(UTC) - timedelta(days=3)).replace(hour=16, minute=0, second=0, microsecond=0)
    with Session(env.engine) as low:
        transaction = low.begin()
        try:
            # Distinct immutable calendar identity avoids testing unrelated
            # ON-CONFLICT contention against the held uncommitted seed.
            pending = seed(low, monkeypatch, now=at - timedelta(days=2), bearish=False)
            low_id = low.scalar(
                text(
                    "SELECT e.id FROM platform_task_source_events e "
                    "JOIN confirmation_runs r ON r.id=e.run_id WHERE r.account_id=:id"
                ),
                {"id": pending.benchmark_account_id},
            )
            visible = _seed(env, monkeypatch)
            high_id = _events(env.engine, visible.run_id)[0]["id"]
            assert low_id < high_id
            if commit_during_batch:
                original = delivery._record_delivery
                committed = False

                def record_then_commit_low(*args, **kwargs):
                    nonlocal committed
                    value = original(*args, **kwargs)
                    if not committed:
                        transaction.commit()
                        committed = True
                    return value

                # The other transaction intentionally commits business history
                # during this batch. Do not misattribute its changes to delivery.
                with monkeypatch.context() as patch, _sql(env.engine):
                    patch.setattr(delivery, "_record_delivery", record_then_commit_low)
                    first = delivery.consume_once(env.engine, env.settings)
                assert committed and first["has_more"] is True
            else:
                first = _consume(env)
                assert first["has_more"] is False
                transaction.commit()
            assert first["consumed"] == first["ignored"] == 1
            assert [row["source_event_id"] for row in _receipts(env.engine)] == [high_id]
        finally:
            if transaction.is_active:
                transaction.rollback()
    assert _consume(env)["consumed"] == 1
    assert {row["source_event_id"] for row in _receipts(env.engine)} == {low_id, high_id}
    assert _raw_platform_events(env.engine) == []


def test_confirmation_capture_and_delivery_are_immutable_and_direct_source_insert_is_rejected(
    env, monkeypatch
):
    item = _seed(env, monkeypatch)
    _waiting(env, item)
    before = fingerprint(env.engine)
    before_sequences = _business_sequences(env.engine)
    statements = (
        "UPDATE platform_task_source_events SET captured_at=captured_at",
        "DELETE FROM platform_task_source_events",
        "TRUNCATE platform_task_source_events,platform_task_source_deliveries",
        "UPDATE platform_task_source_deliveries SET recorded_at=recorded_at",
        "DELETE FROM platform_task_source_deliveries",
        "TRUNCATE platform_task_source_deliveries",
        "UPDATE platform_confirmation_source_capture SET started_at=started_at",
        "DELETE FROM platform_confirmation_source_capture",
        "TRUNCATE platform_confirmation_source_capture",
        "INSERT INTO platform_task_source_events "
        '(contract,source_relation,run_id,captured_at,operation,"before","after",context) '
        'SELECT contract,source_relation,run_id,captured_at,operation,"before","after",context '
        "FROM platform_task_source_events LIMIT 1",
    )
    with Session(env.engine) as session, session.begin():
        for statement in statements:
            savepoint = session.begin_nested()
            try:
                with pytest.raises(DBAPIError) as caught:
                    session.execute(text(statement))
                assert getattr(caught.value.orig, "sqlstate", None) == "P0001"
            finally:
                savepoint.rollback()
    after = fingerprint(env.engine)
    assert {key: value for key, value in after.items() if key != "schema"} == {
        key: value for key, value in before.items() if key != "schema"
    }
    assert after["schema"]["trigger_count"] == before["schema"]["trigger_count"] == 106
    assert all(
        after["schema"]["components"][name] == value
        for name, value in before["schema"]["components"].items()
        if name != "sequences"
    )
    # The rejected direct INSERT allocates one ID before its guard fires.
    # Sequence allocation is deliberately nontransactional; never rewind it.
    journal_sequence = "platform_task_source_events_id_seq"
    assert _business_sequences(env.engine) == {
        **before_sequences,
        journal_sequence: (before_sequences[journal_sequence][0] + 1, True),
    }
    assert _consume(env)["consumed"] == 0


def _capture_page(client, env, document, *, status="all", limit=1):
    group = {"status": status, "pages": []}
    cursor = None
    for _ in range(20):
        body = _get(client, env.engine, scope="fixture", status=status, limit=limit, cursor=cursor)
        group["pages"].append(body)
        cursor = body["next_cursor"]
        if cursor is None:
            document["incident_pages"].append(group)
            return [row for page in group["pages"] for row in page["items"]]
    pytest.fail("CONFIRMATION_PUBLIC_PAGE_BOUND_EXCEEDED")


def _capture_timeline(client, env, document, row, *, limit=2):
    group, cursor = [], None
    # The anchor must come from an actual prior incident page, never itself.
    page = next(
        page
        for collection in reversed(document["incident_pages"])
        for page in collection["pages"]
        if any(
            item["incident_id"] == row["incident_id"] and item["event_id"] == row["event_id"]
            for item in page["items"]
        )
    )
    for _ in range(50):
        params = dict(
            scope="fixture", head_event_id=row["event_id"], watermark=page["watermark"], limit=limit
        )
        if cursor is not None:
            params["cursor"] = cursor
        before = fingerprint(env.engine)
        with _sql_phase(env.engine, "get"):
            response = client.get(
                f"/api/v1/system/incidents/{row['incident_id']}/events", params=params
            )
        assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
        body = response.json()
        parsed = TimelinePage.model_validate(body)
        assert parsed.head_event_id == row["event_id"]
        assert parsed.watermark == page["watermark"]
        assert parsed.scope == "fixture" and parsed.incident_id == row["incident_id"]
        assert fingerprint(env.engine) == before
        group.append(body)
        cursor = body["next_cursor"]
        if cursor is None:
            document["timeline_pages"].append(group)
            return
    pytest.fail("CONFIRMATION_PUBLIC_TIMELINE_BOUND_EXCEEDED")


def test_actual_asgi_public_wait_fault_both_completion_kinds_ack_and_timeline_are_private(
    env, monkeypatch, record_property
):
    document = {
        "contract": "confirmation-transition-http-capture/v1",
        "scope": "fixture",
        "incident_pages": [],
        "timeline_pages": [],
        "acknowledgements": [],
    }
    # The production browser decoders request fixed 20-row pages. Preserve the
    # smaller real-PG pagination checks separately; never relabel their bodies
    # or mix two request-size contracts in the cross-stack artifact.
    crossstack = {
        "contract": "confirmation-transition-http-capture/v1",
        "scope": "fixture",
        "incident_pages": [],
        "timeline_pages": [],
        "acknowledgements": [],
    }
    secrets, outcomes = [], []
    with monkeypatch.context() as patch:
        patch.setattr(main, "create_database_engine", lambda _settings: env.engine)
        with TestClient(
            main.create_app(env.settings),
            base_url="http://127.0.0.1:8000",
            client=("127.0.0.1", 50000),
        ) as client:
            for outcome in ("new", "existing"):
                item = _seed(env, monkeypatch)
                secrets.extend((item.benchmark_account_id, item.pair_id, item.submit_fact_id))
                _waiting(env, item)
                waiting = _capture_page(client, env, document)
                assert any(row["state"] == "waiting" for row in waiting)
                _capture_page(client, env, crossstack, limit=20)
                _fault(env, item)
                fault = _capture_page(client, env, document)
                assert any(row["state"] == "open" for row in fault)
                _capture_page(client, env, crossstack, limit=20)
                _finish(env, item, outcome=outcome)
                _drain(env)
                rows = _capture_page(client, env, document)
                head = _head(env, "order_confirmation", item.run_id)
                target = next(row for row in rows if row["incident_id"] == head.incident_id)
                assert target["state"] == "recovered"
                actual = ConfirmationTransitionSnapshot.model_validate(
                    target["snapshot"]
                ).confirmation_transition
                outcomes.append(actual.result.outcome)
                _capture_timeline(client, env, document, target)
                production_rows = _capture_page(client, env, crossstack, limit=20)
                production_target = next(
                    row for row in production_rows if row["incident_id"] == target["incident_id"]
                )
                _capture_timeline(client, env, crossstack, production_target, limit=20)
            assert outcomes == ["new_confirmation", "existing_terminal"]
            command = dict(
                scope="fixture", expected_event_id=target["event_id"], request_id=str(uuid4())
            )
            body = _post(client, env.engine, target["incident_id"], command)
            document["acknowledgements"].append({"command": command, "payload": body})
            crossstack["acknowledgements"].append({"command": command, "payload": body})
            acknowledged = next(
                row
                for row in _capture_page(client, env, document)
                if row["incident_id"] == target["incident_id"]
            )
            assert acknowledged["event_id"] == body["event_id"]
            assert acknowledged["version"] == target["version"] + 1
            assert acknowledged["snapshot"] == target["snapshot"]
            assert acknowledged["state"] == target["state"]
            _capture_timeline(client, env, document, acknowledged)
            _capture_page(client, env, document, status="unacknowledged")
            production_acknowledged = next(
                row
                for row in _capture_page(client, env, crossstack, limit=20)
                if row["incident_id"] == acknowledged["incident_id"]
            )
            _capture_timeline(client, env, crossstack, production_acknowledged, limit=20)
            _capture_page(client, env, crossstack, status="unacknowledged", limit=20)
            # Wrong scope cannot discover the fixture stream or hidden account.
            before = fingerprint(env.engine)
            with _sql_phase(env.engine, "get"):
                denied = client.get(
                    f"/api/v1/system/incidents/{target['incident_id']}/events",
                    params=dict(
                        scope="real",
                        head_event_id=target["event_id"],
                        watermark=page_watermark(document),
                    ),
                )
            assert denied.status_code == 404 and fingerprint(env.engine) == before
    assert any(len(group["pages"]) > 1 for group in document["incident_pages"])
    assert any(len(group) > 1 for group in document["timeline_pages"])
    assert all(len(group["pages"]) == 1 for group in crossstack["incident_pages"])
    assert all(len(group) == 1 for group in crossstack["timeline_pages"])
    for capture in (document, crossstack):
        serialized = json.dumps(capture, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        assert not any(value in serialized for value in secrets)
        assert env.engine.url.database not in serialized
        assert not any(key in serialized for key in ('"token"', '"submit_fact_id"', '"pair_id"'))
    artifact = (
        Path(__file__).resolve().parents[2]
        / "artifacts"
        / (
            "confirmation-source-public-api-limit20-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + uuid4().hex
            + ".json"
        )
    )
    with artifact.open("x", encoding="utf-8") as output:
        output.write(serialized + "\n")
    record_property("public_http_capture", artifact.as_posix())
    record_property("public_http_request_page_size", 20)
    record_property("small_page_incident_request_size", 1)
    record_property("small_page_timeline_request_size", 2)


def page_watermark(document):
    return max(page["watermark"] for group in document["incident_pages"] for page in group["pages"])
