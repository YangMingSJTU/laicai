"""Owned PG decision windows: historical TEST clocks, actual SQL/ASGI evidence.

Normal immutable financial and research writers create all source rows. No daily
database, Worker, listener, external provider, trigger bypass or invented journal.
"""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from threading import Event, current_thread
from uuid import uuid4

import psycopg
import pytest
from accept_account_matrix import fingerprint
from resume_account_fixtures import approve, publish, seed
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_confirmation_source_delivery_pg import _capture_page, _capture_timeline
from test_corporate_source_delivery_pg import _sql as corporate_sql
from test_corporate_source_delivery_pg import env as env  # noqa: F401
from test_incidents_http_pg import _post
from test_resume_accounts_postgres import dispatch, resume, window
from test_task_source_capture_pg import FLAGS, _events, _safe_pg
from test_task_source_capture_pg import captured as captured  # noqa: F401
from test_task_source_delivery_pg import _business_preserved, _head, _raw_platform_events, _receipts

from laicai import main
from laicai.execution import accounts, decision_jobs, decision_receipts, resume_gate, signals
from laicai.execution.models import SimulationAccount, SimulationDecisionWindow
from laicai.platform import decision_source_results as results
from laicai.platform import decision_window_alerts, incident_collection
from laicai.platform import task_source_delivery as delivery
from laicai.platform.decision_source_contract import (
    DecisionSourceEvent,
    validate_decision_source_event,
)
from laicai.platform.decision_transition_contract import DecisionTransitionSnapshot
from laicai.platform.incident_contract import IncidentError
from laicai.research.strategies import service as strategies

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]
MUTABLE = re.compile(r"\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?(?:DECISION_WINDOWS|COMPARISON_JOBS)\b")


def _activate(item, monkeypatch):
    monkeypatch.setattr(accounts, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(decision_jobs, "utc_now", lambda: item.clock.now)
    approve(item, monkeypatch)


def _seed(env, monkeypatch, *, cash=False, offset=0, extra_sessions=0):
    close = (datetime.now(UTC) - timedelta(days=4 + offset)).replace(
        hour=15, minute=0, second=0, microsecond=0
    )

    class HistoricalTestDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return (close - timedelta(days=1)).astimezone(tz)

    monkeypatch.setattr(strategies, "datetime", HistoricalTestDateTime)
    with Session(env.engine) as session, session.begin():
        item = seed(session, monkeypatch, decision_close=close, extra_sessions=extra_sessions)
    item.cash = cash
    _activate(item, monkeypatch)
    assert item.clock.now < datetime.now(UTC)
    return item


def _resume(env, item, monkeypatch):
    _activate(item, monkeypatch)
    observed = []

    def pending_head(connection, _cursor, statement, parameters, *_args):
        if "INSERT INTO DECISION_WINDOWS " not in " ".join(statement.upper().split()):
            return
        observed.append(
            connection.execute(
                text(
                    "SELECT a.revision, max(f.sequence) FROM simulation_accounts a "
                    "JOIN simulation_facts f ON f.account_id=a.id WHERE a.id=:id "
                    "GROUP BY a.revision"
                ),
                {"id": item.account_id},
            ).one()
        )

    event.listen(env.engine, "before_cursor_execute", pending_head)
    try:
        with Session(env.engine) as session, session.begin():
            result = resume(session, item)
            item.window = window(session, item)
            item.window_id = item.window.id
            item.window_start, item.window_end = item.window.window_start, item.window.window_end
    finally:
        event.remove(env.engine, "before_cursor_execute", pending_head)
    assert result["revision"] == 2 and observed == [(1, 2)]
    sources = _sources(env, item)
    assert len(sources) == 1
    assert sources[0].context.resume_revision == sources[0].context.prefix_revision == 2
    assert sources[0].context.resume_fact_id == sources[0].context.prefix_fact_id
    with Session(env.engine) as session:
        assert session.get(SimulationAccount, item.account_id).revision == 2
    return result


def _publish(env, item, monkeypatch):
    _activate(item, monkeypatch)
    if item.cash:
        item.batch = item.batch.model_copy(
            update={
                "bars": tuple(
                    bar.model_copy(
                        update={
                            "open": Decimal(200 - index),
                            "high": Decimal(202 - index),
                            "low": Decimal(199 - index),
                            "close": Decimal(201 - index),
                        }
                    )
                    for index, bar in enumerate(item.batch.bars)
                )
            }
        )
    with Session(env.engine) as session, session.begin():
        publish(session, item)
    item.clock.now = item.batch.cutoff + timedelta(seconds=2)
    _activate(item, monkeypatch)


def _dispatch(env, item):
    with Session(env.engine) as session, session.begin():
        return dispatch(session, item, session.get(type(item.window), item.window_id))


def _next_check(env, item, monkeypatch):
    with Session(env.engine) as session:
        following = session.get(type(item.window), item.window_id).next_check_at
    if following is not None:
        item.clock.now = max(item.clock.now, following)
    _activate(item, monkeypatch)


def _sources(env, item):
    return [
        validate_decision_source_event(row)
        for row in _events(env.engine, item.window_id)
        if row["contract"] == "platform-decision-source/v1"
    ]


@contextmanager
def _sql(engine):
    def guard(_connection, _cursor, statement, *_args):
        normalized = " ".join(statement.upper().replace('"', "").split())
        assert not MUTABLE.search(normalized), "DELIVERY_READ_MUTABLE_DECISION_WINDOW"

    event.listen(engine, "before_cursor_execute", guard)
    try:
        with corporate_sql(engine):
            yield
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _drain(env):
    for _ in range(50):
        with _safe_pg(), _business_preserved(env.engine), _sql(env.engine):
            value = delivery.consume_once(env.engine, env.settings)
        assert value["status"] == "recorded"
        if not value["has_more"]:
            return value
    pytest.fail("DECISION_DELIVERY_DRAIN_BOUND_EXCEEDED")


def _transition(env, item):
    head = _head(env, "decision_window", item.window_id)
    assert head is not None
    return DecisionTransitionSnapshot.model_validate(head.snapshot).decision_transition


def test_actual_pending_resume_wait_fault_submitted_no_trade_api_and_ack(
    env, monkeypatch, record_property
):
    from fastapi.testclient import TestClient

    document = dict(
        contract="decision-transition-http-capture/v1",
        scope="fixture",
        incident_pages=[],
        timeline_pages=[],
        acknowledgements=[],
    )
    item = _seed(env, monkeypatch)
    _resume(env, item, monkeypatch)
    _drain(env)
    assert _head(env, "decision_window", item.window_id) is None
    with monkeypatch.context() as patch:
        patch.setattr(main, "create_database_engine", lambda _settings: env.engine)
        with TestClient(
            main.create_app(env.settings),
            base_url="http://127.0.0.1:8000",
            client=("127.0.0.1", 50000),
        ) as client:
            item.clock.now = item.window_start + timedelta(seconds=1)
            _dispatch(env, item)
            _drain(env)
            assert _transition(env, item).assessment == "waiting"
            _capture_page(client, env, document, limit=20)
            _publish(env, item, monkeypatch)
            _next_check(env, item, monkeypatch)

            def unavailable(*_args):
                raise RuntimeError("PRIVATE_DECISION_PROVIDER_FAILURE_NEVER_PUBLIC")

            monkeypatch.setattr(resume_gate, "PROVIDERS", {item.instrument_id: unavailable})
            _dispatch(env, item)
            _drain(env)
            fault = _transition(env, item)
            assert fault.assessment == "fault" and fault.fault is not None, fault
            _capture_page(client, env, document, limit=20)
            _next_check(env, item, monkeypatch)
            accepted = _dispatch(env, item)
            assert len(accepted["orders"]) == 1 and accepted["revision"] == 3
            _drain(env)
            terminal = _transition(env, item)
            assert terminal.assessment == "terminal_verified", terminal.result
            assert terminal.result.outcome == "submitted" and terminal.fault == fault.fault
            sources = _sources(env, item)
            terminals = [source for source in sources if source.after.status == "submitted"]
            assert len(terminals) == 2
            assert terminals[0].after.last_checked_at == terminals[1].after.last_checked_at
            assert terminals[0].after.successor_reason_code is None
            assert terminals[1].after.successor_reason_code == "NEXT_COVERAGE_MISSING"
            assert terminal.historical is True
            _capture_page(client, env, document, limit=20)
            cash = _seed(env, monkeypatch, cash=True)
            _resume(env, cash, monkeypatch)
            _publish(env, cash, monkeypatch)
            no_order = _dispatch(env, cash)
            assert no_order["orders"] == [] and no_order["revision"] == 2
            _drain(env)
            result = _transition(env, cash)
            assert result.assessment == "terminal_verified", result.result
            assert result.result.outcome == "no_trade"
            assert result.result.reference.receipt_sequence > 0
            for current_item, expected in ((item, terminal.result), (cash, result.result)):
                with Session(env.engine) as session, session.begin():
                    session.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
                    with _sql(env.engine):
                        proof = results.prove_decision_result(
                            session,
                            _sources(env, current_item),
                            checked_at=datetime.now(UTC),
                        )
                    assert proof == expected
                    assert not session.dirty and not session.new and not session.deleted
            rows = _capture_page(client, env, document, limit=20)
            for target_item in (item, cash):
                head = _head(env, "decision_window", target_item.window_id)
                target = next(row for row in rows if row["incident_id"] == head.incident_id)
                _capture_timeline(client, env, document, target, limit=20)
            command = dict(
                scope="fixture", expected_event_id=target["event_id"], request_id=str(uuid4())
            )
            payload = _post(client, env.engine, target["incident_id"], command)
            document["acknowledgements"].append({"command": command, "payload": payload})
            previous = target
            target = next(
                row
                for row in _capture_page(client, env, document, limit=20)
                if row["incident_id"] == previous["incident_id"]
            )
            assert target["event_id"] == payload["event_id"]
            assert target["version"] == previous["version"] + 1
            assert target["acknowledgement"]["acknowledged_event_id"] == previous["event_id"]
            assert (
                target["snapshot"] == previous["snapshot"] and target["state"] == previous["state"]
            )
            _capture_timeline(client, env, document, target, limit=20)
            _capture_page(client, env, document, status="unacknowledged", limit=20)
    encoded = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert len(encoded.encode()) < 4 * 1024 * 1024
    assert env.engine.url.database not in encoded
    assert not any(
        identifier in encoded
        for current in (item, cash)
        for identifier in (current.window_id, _sources(env, current)[0].context.resume_fact_id)
    )
    artifact = (
        Path(__file__).resolve().parents[2]
        / "artifacts"
        / (
            "decision-source-public-api-limit20-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + uuid4().hex
            + ".json"
        )
    )
    artifact.parent.mkdir(parents=True, exist_ok=True)
    with artifact.open("x", encoding="utf-8") as output:
        output.write(encoded + "\n")
    record_property("public_http_capture", artifact.as_posix())
    record_property("public_http_request_page_size", 20)


def _unavailable(*_args):
    raise RuntimeError("PRIVATE_DECISION_PROVIDER_FAILURE_NEVER_PUBLIC")


def _fault(env, item, monkeypatch, *, session=None):
    _activate(item, monkeypatch)
    monkeypatch.setattr(resume_gate, "PROVIDERS", {item.instrument_id: _unavailable})
    if session is None:
        _dispatch(env, item)
    else:
        dispatch(session, item, session.get(SimulationDecisionWindow, item.window_id))


def _fault_candidate(env, monkeypatch):
    item = _seed(env, monkeypatch)
    _resume(env, item, monkeypatch)
    _publish(env, item, monkeypatch)
    _fault(env, item, monkeypatch)
    return item


def _sequence_values(engine):
    with Session(engine) as session:
        names = list(
            session.scalars(
                text(
                    "SELECT sequencename FROM pg_sequences "
                    "WHERE schemaname='public' ORDER BY sequencename"
                )
            )
        )
        assert all(re.fullmatch(r"[a-z_0-9]+", name) for name in names)
        return {
            name: tuple(session.execute(text(f'SELECT last_value,is_called FROM "{name}"')).one())
            for name in names
        }


@pytest.mark.parametrize("outcome", ["superseded", "missed"])
def test_normal_terminal_diagnosis_has_binding_scope_without_consumption_claim(
    env, monkeypatch, outcome
):
    item = _seed(env, monkeypatch, extra_sessions=2)
    _resume(env, item, monkeypatch)
    if outcome == "superseded":
        item.clock.now += timedelta(seconds=1)
        with Session(env.engine) as session, session.begin():
            accounts.set_state(
                session,
                item.account_id,
                state="paused",
                expected_revision=2,
                key="before-window-pause-" + uuid4().hex,
                test_scope=True,
            )
        assert item.clock.now < item.window_start
    else:
        item.clock.now = item.window_end
    _dispatch(env, item)
    _drain(env)
    proof = _transition(env, item)
    assert proof.assessment == "terminal_verified", proof.result
    assert proof.result.outcome == outcome and proof.result.reference is None
    assert proof.result.verification == "captured_terminal_and_binding"
    assert (proof.missed is not None) == (outcome == "missed")
    if outcome == "missed":
        old = _head(env, "decision_window", item.window_id)
        with Session(env.engine) as session:
            successors = list(
                session.scalars(
                    select(SimulationDecisionWindow).where(
                        SimulationDecisionWindow.account_id == item.account_id,
                        SimulationDecisionWindow.id != item.window_id,
                    )
                )
            )
        assert len(successors) == 1 and successors[0].status == "waiting"
        assert successors[0].resume_fact_id == _sources(env, item)[0].context.resume_fact_id
        assert _head(env, "decision_window", successors[0].id) is None
        _drain(env)
        assert _head(env, "decision_window", item.window_id).snapshot == old.snapshot


@pytest.mark.parametrize("cash", [False, True])
def test_interrupted_projection_reuses_original_consumption_after_end_without_new_fact(
    env, monkeypatch, cash
):
    item = _seed(env, monkeypatch, cash=cash)
    _resume(env, item, monkeypatch)
    _publish(env, item, monkeypatch)
    # Explicit interruption injection, not the unmodified normal-write scenario:
    # leave only the scheduling projection active; immutable writer/command and
    # SQL protections remain intact. Never rewrite a terminal row to active.
    with monkeypatch.context() as patch:
        patch.setattr(decision_jobs, "finish", lambda *_args, **_kwargs: None)
        original = _dispatch(env, item)
    with Session(env.engine) as session:
        assert session.get(SimulationDecisionWindow, item.window_id).status == "waiting"
    assert len(_sources(env, item)) == 1
    item.clock.now = item.window_end + timedelta(seconds=1)

    def forbidden(*_args, **_kwargs):
        pytest.fail("ORIGINAL_CONSUMPTION_MUST_NOT_REPLAN")

    with monkeypatch.context() as patch:
        patch.setattr(signals, "build_registered_decision", forbidden)
        patch.setattr(resume_gate, "evaluate_submission", forbidden)
        repaired = _dispatch(env, item)
    assert repaired["revision"] == original["revision"]
    assert repaired["state_hash"] == original["state_hash"]
    assert repaired["orders"] == original["orders"]
    _drain(env)
    current = _transition(env, item)
    assert current.assessment == "terminal_verified", current.result
    assert current.result.outcome == ("no_trade" if cash else "submitted")
    assert current.result.reference.original_processed_at < item.window_end
    assert current.result.source_checked_at > item.window_end
    assert current.result.prefix.revision == original["revision"]


@pytest.mark.parametrize("stage", ["resume", "no_trade"])
def test_deadline_after_normal_immutable_insert_rolls_back_all_uncommitted_capture(
    env, monkeypatch, stage
):
    item = _seed(env, monkeypatch, cash=True)
    if stage == "resume":
        original_writer = decision_jobs.register_resume

        def delayed_resume(session, **kwargs):
            result = original_writer(session, **kwargs)
            head = session.get(SimulationAccount, item.account_id).revision
            sources = list(
                session.execute(
                    text(
                        "SELECT context FROM platform_task_source_events "
                        "WHERE contract='platform-decision-source/v1'"
                    )
                ).scalars()
            )
            assert head == 1 and len(sources) == 1 and sources[0]["prefix_revision"] == 2
            item.clock.now = item.close
            return result

        target_module, function, delayed = decision_jobs, "register_resume", delayed_resume
    else:
        _resume(env, item, monkeypatch)
        _publish(env, item, monkeypatch)
        original_writer = decision_receipts.record_no_trade

        def delayed_no_trade(*args, **kwargs):
            result = original_writer(*args, **kwargs)
            item.clock.now = item.window_end
            return result

        target_module, function, delayed = decision_receipts, "record_no_trade", delayed_no_trade
    before, sequences = fingerprint(env.engine), _sequence_values(env.engine)
    with monkeypatch.context() as patch:
        patch.setattr(target_module, function, delayed)
        with (
            pytest.raises(accounts.AccountConflict),
            Session(env.engine) as session,
            session.begin(),
        ):
            if stage == "resume":
                resume(session, item)
            else:
                dispatch(session, item, session.get(SimulationDecisionWindow, item.window_id))
    after = fingerprint(env.engine)
    assert {name: value for name, value in before.items() if name != "schema"} == {
        name: value for name, value in after.items() if name != "schema"
    }
    # Sequence allocations may leave gaps; never rewind them or equate IDs to a
    # committed prefix. All rows and financial commands really rolled back.
    assert before["schema"]["trigger_count"] == after["schema"]["trigger_count"]
    assert (
        set(before["schema"]) == set(after["schema"]) == {"sha256", "trigger_count", "components"}
    )
    assert set(before["schema"]["components"]) == set(after["schema"]["components"])
    assert all(
        after["schema"]["components"][name] == value
        for name, value in before["schema"]["components"].items()
        if name != "sequences"
    )
    # The aggregate schema hash includes sequence *values*. All other structural
    # component hashes are exact; only this one rejected insert allocated an ID.
    allocated = (
        "platform_task_source_events_id_seq"
        if stage == "resume"
        else "decision_receipts_sequence_seq"
    )
    value, called = sequences[allocated]
    assert _sequence_values(env.engine) == {
        **sequences,
        allocated: (value + 1 if called else value, True),
    }


def test_v6_flush_failure_and_unknown_commit_leave_one_atomic_receipt_per_source(env, monkeypatch):
    _fault_candidate(env, monkeypatch)
    original_record = delivery._record_delivery
    for name, original in (
        ("_append_finding", delivery._append_finding),
        ("_record_delivery", original_record),
    ):
        injected = {"fired": False}

        def fail_after(*args, _name=name, _original=original, _injected=injected, **kwargs):
            result = _original(*args, **kwargs)
            target = (
                isinstance(args[1].snapshot, DecisionTransitionSnapshot)
                if _name == "_append_finding"
                else isinstance(args[1], DecisionSourceEvent) and kwargs["outcome"] == "observed"
            )
            if target:
                if _name == "_record_delivery":
                    assert (
                        args[0].scalar(
                            text(
                                "SELECT contract FROM platform_task_source_deliveries "
                                "WHERE source_event_id=:id"
                            ),
                            {"id": args[1].id},
                        )
                        == "platform-task-delivery/v6"
                    )
                _injected["fired"] = True
                raise RuntimeError("PRIVATE_DECISION_TRANSACTION_FAILURE")
            return result

        with monkeypatch.context() as patch, _business_preserved(env.engine), _sql(env.engine):
            patch.setattr(delivery, name, fail_after)
            with pytest.raises(IncidentError) as caught:
                delivery.consume_once(env.engine, env.settings)
        assert caught.value.code == "TASK_SOURCE_DELIVERY_UNAVAILABLE" and injected["fired"]
        assert _receipts(env.engine) == [] and _raw_platform_events(env.engine) == []
    armed = {"connection": None, "fired": False}
    original_commit = psycopg.Connection.commit

    def record_and_arm(session, *args, **kwargs):
        result = original_record(session, *args, **kwargs)
        armed["connection"] = session.connection().connection.driver_connection
        return result

    def commit_then_lose_response(connection):
        original_commit(connection)
        if connection is armed["connection"] and not armed["fired"]:
            armed["fired"] = True
            raise psycopg.OperationalError("PRIVATE_DECISION_COMMIT_UNKNOWN")

    with monkeypatch.context() as patch, _business_preserved(env.engine), _sql(env.engine):
        patch.setattr(delivery, "_record_delivery", record_and_arm)
        patch.setattr(psycopg.Connection, "commit", commit_then_lose_response)
        with pytest.raises(IncidentError):
            delivery.consume_once(env.engine, env.settings)
    assert armed["fired"]
    receipts, events = _receipts(env.engine), _raw_platform_events(env.engine)
    assert len(receipts) == len(_events(env.engine))
    assert any(row["contract"] == "platform-task-delivery/v6" for row in receipts)
    _drain(env)
    assert _receipts(env.engine) == receipts and _raw_platform_events(env.engine) == events


def test_two_consumers_serialize_v6_without_reading_or_locking_live_decision_windows(
    env, monkeypatch
):
    item = _fault_candidate(env, monkeypatch)
    entered, release = Event(), Event()
    original = delivery._append_finding

    def hold(*args, **kwargs):
        result = original(*args, **kwargs)
        if isinstance(
            args[1].snapshot, DecisionTransitionSnapshot
        ) and current_thread().name.endswith("_0"):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("DECISION_CONSUMER_RELEASE_TIMEOUT")
        return result

    with (
        monkeypatch.context() as patch,
        _safe_pg(),
        _business_preserved(env.engine),
        _sql(env.engine),
    ):
        patch.setattr(delivery, "_append_finding", hold)
        with ThreadPoolExecutor(max_workers=2, thread_name_prefix="decision-consumer") as pool:
            first = pool.submit(delivery.consume_once, env.engine, env.settings)
            try:
                assert entered.wait(2)
                other = pool.submit(delivery.consume_once, env.engine, env.settings).result(
                    timeout=3
                )
                assert other["status"] == "busy" and other["consumed"] == 0
            finally:
                release.set()
            assert first.result(timeout=5)["consumed"] == len(_events(env.engine))
    receipts = _receipts(env.engine)
    assert len(receipts) == len({row["source_event_id"] for row in receipts})
    assert _transition(env, item).assessment == "fault"


@pytest.mark.parametrize("during_batch", [False, True])
def test_late_low_decision_id_is_delivered_individually_after_higher_commit(
    env, monkeypatch, during_batch
):
    low_item = _seed(env, monkeypatch, offset=2)
    _resume(env, low_item, monkeypatch)
    _publish(env, low_item, monkeypatch)
    high_item = _seed(env, monkeypatch)
    _resume(env, high_item, monkeypatch)
    _publish(env, high_item, monkeypatch)
    _drain(env)
    before = {row["source_event_id"] for row in _receipts(env.engine)}
    with Session(env.engine) as low:
        transaction = low.begin()
        try:
            _fault(env, low_item, monkeypatch, session=low)
            low_ids = (
                set(
                    low.scalars(
                        text(
                            "SELECT id FROM platform_task_source_events "
                            "WHERE contract='platform-decision-source/v1' AND run_id=:id"
                        ),
                        {"id": low_item.window_id},
                    )
                )
                - before
            )
            _fault(env, high_item, monkeypatch)
            high_ids = {row.id for row in _sources(env, high_item)} - before
            assert low_ids and high_ids and max(low_ids) < min(high_ids)
            if during_batch:
                original_record, committed = delivery._record_delivery, False

                def commit_low(*args, **kwargs):
                    nonlocal committed
                    result = original_record(*args, **kwargs)
                    if not committed:
                        transaction.commit()
                        committed = True
                    return result

                with monkeypatch.context() as patch, _sql(env.engine):
                    patch.setattr(delivery, "_record_delivery", commit_low)
                    result = delivery.consume_once(env.engine, env.settings)
                assert committed and result["has_more"] is True
            else:
                with _business_preserved(env.engine), _sql(env.engine):
                    result = delivery.consume_once(env.engine, env.settings)
                assert result["has_more"] is False
                transaction.commit()
            assert result["consumed"] == len(high_ids)
            assert {row["source_event_id"] for row in _receipts(env.engine)} == before | high_ids
        finally:
            if transaction.is_active:
                transaction.rollback()
    _drain(env)
    assert {row["source_event_id"] for row in _receipts(env.engine)} == before | low_ids | high_ids
    assert (
        _transition(env, low_item).assessment == _transition(env, high_item).assessment == "fault"
    )


def test_decision_marker_journal_and_v6_receipts_reject_rewrite_without_trigger_bypass(
    env, monkeypatch
):
    _fault_candidate(env, monkeypatch)
    _drain(env)
    before = fingerprint(env.engine)
    statements = (
        "UPDATE platform_decision_source_capture SET started_at=started_at",
        "DELETE FROM platform_decision_source_capture",
        "TRUNCATE platform_decision_source_capture",
        "UPDATE platform_task_source_events SET captured_at=captured_at "
        "WHERE contract='platform-decision-source/v1'",
        "DELETE FROM platform_task_source_events WHERE contract='platform-decision-source/v1'",
        "UPDATE platform_task_source_deliveries SET recorded_at=recorded_at "
        "WHERE contract='platform-task-delivery/v6'",
        "DELETE FROM platform_task_source_deliveries WHERE contract='platform-task-delivery/v6'",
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
    assert fingerprint(env.engine) == before


def test_current_sampler_absence_and_read_only_overdue_do_not_replace_journal_history(
    env, monkeypatch
):
    item = _seed(env, monkeypatch)
    _resume(env, item, monkeypatch)
    _drain(env)
    item.clock.now = item.window_start + timedelta(seconds=1)
    _dispatch(env, item)
    before_receipts = _receipts(env.engine)
    with _business_preserved(env.engine):
        sampled = incident_collection.publish_once(env.engine, env.settings)
    assert sampled["status"] == "recorded"
    assert sampled["delivery_results"]["fixture"] == "pending"
    assert _receipts(env.engine) == before_receipts
    assert _head(env, "decision_window", item.window_id) is None
    _drain(env)
    head = _head(env, "decision_window", item.window_id)
    snapshot = head.snapshot
    before_derived = fingerprint(env.engine)
    with env.engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin(), Session(connection, autoflush=False) as session:
            session.execute(text("SET TRANSACTION READ ONLY"))
            notices = decision_window_alerts.load_decision_window_alerts(
                session, scope="fixture", checked_at=datetime.now(UTC)
            )
            notice = next(
                row for row in notices if row["decision_window"]["window_id"] == item.window_id
            )
            assert notice["reason_code"] == "DECISION_WINDOW_OVERDUE"
            assert notice["source_status"] == "waiting_input"
            assert notice["decision_window"]["last_checked_at"] < item.window_end
    assert fingerprint(env.engine) == before_derived
    with _business_preserved(env.engine):
        assert incident_collection.publish_once(env.engine, env.settings)["status"] == "recorded"
    assert _head(env, "decision_window", item.window_id).snapshot == snapshot
    with monkeypatch.context() as patch:
        from fastapi.testclient import TestClient

        patch.setattr(main, "create_database_engine", lambda _settings: env.engine)
        with TestClient(main.create_app(env.settings), base_url="http://127.0.0.1:8000") as client:
            document = {"incident_pages": []}
            before = fingerprint(env.engine)
            rows = _capture_page(client, env, document, limit=20)
            row = next(row for row in rows if row["incident_id"] == head.incident_id)
            assert row["snapshot"] == snapshot
            assert fingerprint(env.engine) == before
    assert _transition(env, item).assessment == "waiting"
