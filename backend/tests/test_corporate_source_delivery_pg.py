"""Owned PG action lifecycle with historical TEST business and actual capture clocks.

Normal financial/source writers and actual ASGI bodies are used, never retained
databases, a Worker, listening API, remote provider or invented delivery rows.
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
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
import test_execution_accounts_postgres as account_fixtures
from accept_account_matrix import fingerprint
from corporate_fixtures import install, seed
from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_confirmation_source_delivery_pg import (
    _capture_page,
    _capture_timeline,
    _opening,
)
from test_confirmation_source_delivery_pg import _seed as seed_benchmark
from test_confirmation_source_delivery_pg import _sql as confirmation_sql
from test_incidents_http_pg import _post
from test_task_source_capture_pg import FLAGS, _events, _safe_pg
from test_task_source_capture_pg import captured as captured  # noqa: F401
from test_task_source_delivery_pg import _business_preserved, _head, _raw_platform_events, _receipts

from laicai import main
from laicai.execution import (
    accounts,
    corporate_jobs,
    corporate_service,
    corporate_sources,
    kernel,
    readiness,
)
from laicai.platform import corporate_source_results as results
from laicai.platform import task_source_delivery as delivery
from laicai.platform.corporate_source_contract import validate_corporate_source_event
from laicai.platform.corporate_transition_contract import CorporateTransitionSnapshot
from laicai.platform.incident_contract import IncidentError
from laicai.research.strategies import service as strategies

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]
MUTABLE = re.compile(r"\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?(?:ACTION_JOBS|VALUATION_JOBS)\b")


@pytest.fixture
def env(captured, record_property):
    with Session(captured.engine) as session:
        identity = session.execute(
            text("SELECT current_database(),oid FROM pg_database WHERE datname=current_database()")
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
    gates = {
        name: False
        for name in (
            "market_collection_enabled",
            "fund_distributions_enabled",
            "fund_profiles_enabled",
            "fund_cash_sources_enabled",
            "stock_profiles_enabled",
            "incident_monitor_enabled",
        )
    }
    settings = captured.market[5].model_copy(update={**gates, "static_dir": None})
    assert all(getattr(settings, name) is False for name in gates)
    record_property("source_gates", json.dumps(gates, sort_keys=True, separators=(",", ":")))
    record_property("static_dir", "null")
    return SimpleNamespace(engine=captured.engine, settings=settings)


def _seed(env, monkeypatch, *, benchmark=False, cash=False):
    if benchmark:
        item = seed_benchmark(env, monkeypatch)
        item.clock.now += timedelta(seconds=1)
        identifier = _opening(env, item)
        with Session(env.engine) as session, session.begin():
            accounts.confirm_order(
                session,
                item.account_id,
                order_id=item.order["id"],
                evidence_id=identifier,
                key="corporate-benchmark-confirm-" + uuid4().hex,
                test_scope=True,
            )
        item.clock.now += timedelta(hours=1)
        at = item.clock.now
        item.actions = (
            kernel.Dividend(
                "corporate-lifecycle-dividend",
                item.instrument_id,
                "CNY",
                at - timedelta(minutes=40),
                at - timedelta(minutes=30),
                at - timedelta(minutes=20),
                at - timedelta(days=1),
                Decimal("1"),
                Decimal("0.1"),
                Decimal("0.01"),
            ),
            readiness.SplitEvent(
                "corporate-lifecycle-split",
                item.instrument_id,
                "CNY",
                at - timedelta(minutes=10),
                at - timedelta(days=1),
                Decimal("2"),
            ),
        )
        monkeypatch.setattr(corporate_service, "utc_now", lambda: item.clock.now)
        monkeypatch.setattr(corporate_jobs, "utc_now", lambda: item.clock.now)
        install(item, monkeypatch, paid=False)
        return item
    past = (datetime.now(UTC) - timedelta(days=8)).replace(
        hour=16, minute=0, second=0, microsecond=0
    )

    class HistoricalTestDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return past.astimezone(tz)

    monkeypatch.setattr(account_fixtures, "datetime", HistoricalTestDateTime)
    monkeypatch.setattr(strategies, "datetime", HistoricalTestDateTime)
    with Session(env.engine) as session, session.begin():
        item = seed(
            session, monkeypatch, mode="cash" if cash else "complete", paid=False, split=not cash
        )
    if cash:
        item.actions = ()
        install(item, monkeypatch)
    assert item.clock.now < datetime.now(UTC)
    return item


@contextmanager
def _sql(engine):
    def guard(_connection, _cursor, statement, *_args):
        normalized = " ".join(statement.upper().replace('"', "").split())
        assert not MUTABLE.search(normalized), "DELIVERY_READ_CURRENT_ACCOUNT_JOB"

    event.listen(engine, "before_cursor_execute", guard)
    try:
        with confirmation_sql(engine):
            yield
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _drain(env):
    for _ in range(50):
        with _safe_pg(), _business_preserved(env.engine), _sql(env.engine):
            result = delivery.consume_once(env.engine, env.settings)
        assert result["status"] == "recorded"
        if not result["has_more"]:
            return
    pytest.fail("CORPORATE_DELIVERY_DRAIN_BOUND_EXCEEDED")


def _refresh(env, item):
    item.clock.now += timedelta(seconds=1)
    with Session(env.engine) as session, session.begin():
        return corporate_service.refresh(session, item.account_id, test_scope=True)


def _transition(env, item):
    head = _head(env, "corporate_action", item.account_id)
    assert head is not None
    return CorporateTransitionSnapshot.model_validate(head.snapshot).corporate_transition


def _fault(env, item, monkeypatch, *, consume=True):
    def fail(*_args):
        raise RuntimeError("PRIVATE_CORPORATE_SOURCE_DIAGNOSTIC_NEVER_PUBLIC")

    monkeypatch.setattr(corporate_sources, "PROVIDERS", {item.instrument_id: fail})
    assert _refresh(env, item) == {
        "more_due": False,
        "status": "blocked",
        "reason_code": "RESUME_PROVIDER_UNAVAILABLE",
    }
    if consume:
        _drain(env)
        assert _transition(env, item).assessment == "fault"


def _activate(item, monkeypatch):
    monkeypatch.setattr(corporate_service, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(corporate_jobs, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(corporate_sources, "TRUSTED_REGISTRY", item.corporate_registry)
    monkeypatch.setattr(corporate_sources, "FINALIZATION_APPROVALS", item.corporate_final_approvals)
    monkeypatch.setattr(
        corporate_sources, "PROVIDERS", {item.instrument_id: lambda *_args: item.corporate_input}
    )


def test_actual_api_captures_record_accrue_unpaid_pay_split_reuse_and_hidden_benchmark(
    env, monkeypatch, record_property
):
    document = dict(
        contract="corporate-transition-http-capture/v1",
        scope="fixture",
        incident_pages=[],
        timeline_pages=[],
        acknowledgements=[],
    )
    hidden = []
    with monkeypatch.context() as patch:
        patch.setattr(main, "create_database_engine", lambda _settings: env.engine)
        with TestClient(
            main.create_app(env.settings),
            base_url="http://127.0.0.1:8000",
            client=("127.0.0.1", 50000),
        ) as client:
            for benchmark in (False, True):
                item = _seed(env, monkeypatch, benchmark=benchmark)
                if benchmark:
                    hidden.extend((item.account_id, item.pair_id, item.submit_fact_id))
                _fault(env, item, monkeypatch)
                _capture_page(client, env, document, limit=20)
                monkeypatch.setattr(
                    corporate_sources,
                    "PROVIDERS",
                    {item.instrument_id: lambda *_args, _item=item: _item.corporate_input},
                )
                for expected in ("record", "accrue"):
                    assert _refresh(env, item)["more_due"] is True
                    _drain(env)
                    value = _transition(env, item)
                    assert value.assessment == "progress_verified", value.result
                    assert value.result.latest_phase.phase == expected
                    assert value.fault is not None
                    _capture_page(client, env, document, limit=20)
                assert _refresh(env, item)["reason_code"] == "ACTION_PAYMENT_UNCONFIRMED"
                _drain(env)
                assert _transition(env, item).assessment == "continuing"
                _capture_page(client, env, document, limit=20)
                install(item, monkeypatch, paid=True)
                for expected in ("pay", "split"):
                    result = _refresh(env, item)
                    assert result["more_due"] is (expected == "pay")
                    _drain(env)
                    value = _transition(env, item)
                    assert value.assessment == (
                        "progress_verified" if expected == "pay" else "ready_verified"
                    ), value.result
                    assert value.result.latest_phase.phase == expected
                    _capture_page(client, env, document, limit=20)
                assert value.result.phase_counts.model_dump() == {
                    "record": 1,
                    "accrue": 1,
                    "pay": 1,
                    "split": 1,
                }
                original = value.result.model_copy(deep=True)
                assert _refresh(env, item) == {"more_due": False, "status": "ready"}
                _drain(env)
                value = _transition(env, item)
                assert value.assessment == "ready_verified"
                assert value.result.reference_change == "unchanged"
                assert value.result.receipt == original.receipt
                assert value.result.phase_counts == original.phase_counts
                assert value.result.latest_phase == original.latest_phase
                assert value.result.phases_fingerprint == original.phases_fingerprint
                assert value.result.prefix_fingerprint == original.prefix_fingerprint
                rows = _capture_page(client, env, document, limit=20)
                head = _head(env, "corporate_action", item.account_id)
                target = next(row for row in rows if row["incident_id"] == head.incident_id)
                _capture_timeline(client, env, document, target, limit=20)
            command = dict(
                scope="fixture", expected_event_id=target["event_id"], request_id=str(uuid4())
            )
            payload = _post(client, env.engine, target["incident_id"], command)
            document["acknowledgements"].append({"command": command, "payload": payload})
            original_target = target
            target = next(
                row
                for row in _capture_page(client, env, document, limit=20)
                if row["incident_id"] == target["incident_id"]
            )
            assert target["event_id"] == payload["event_id"]
            assert target["version"] == original_target["version"] + 1
            assert target["snapshot"] == original_target["snapshot"]
            assert target["state"] == original_target["state"]
            _capture_timeline(client, env, document, target, limit=20)
            _capture_page(client, env, document, status="unacknowledged", limit=20)
    serialized = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert not any(value in serialized for value in hidden)
    assert env.engine.url.database not in serialized and "PRIVATE_CORPORATE" not in serialized
    assert not any(
        key in serialized for key in ('"account_payload"', '"submit_fact_id"', '"pair_id"')
    )
    artifact = (
        Path(__file__).resolve().parents[2]
        / "artifacts"
        / (
            "corporate-source-public-api-limit20-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + uuid4().hex
            + ".json"
        )
    )
    artifact.parent.mkdir(parents=True, exist_ok=True)
    with artifact.open("x", encoding="utf-8") as output:
        output.write(serialized + "\n")
    record_property("public_http_capture", artifact.as_posix())
    record_property("public_http_request_page_size", 20)


def test_empty_h0_same_receipt_recovers_after_fault_and_offset8_read_is_identical(env, monkeypatch):
    item = _seed(env, monkeypatch, cash=True)
    _fault(env, item, monkeypatch)
    _activate(item, monkeypatch)
    assert _refresh(env, item) == {"more_due": False, "status": "ready"}
    _drain(env)
    original = _transition(env, item)
    assert original.assessment == "ready_verified"
    assert original.result.checked_revision == 0 and original.result.latest_phase is None
    assert original.result.phase_counts.model_dump() == dict.fromkeys(
        ("record", "accrue", "pay", "split"), 0
    )
    _fault(env, item, monkeypatch)
    _activate(item, monkeypatch)
    assert _refresh(env, item) == {"more_due": False, "status": "ready"}
    _drain(env)
    later = _transition(env, item)
    assert later.assessment == "ready_verified"
    assert later.result.receipt == original.result.receipt
    assert later.result.source_checked_at > original.result.source_checked_at
    assert later.result.reference_change == "unchanged"
    sources = [
        validate_corporate_source_event(row)
        for row in _events(env.engine, item.account_id)
        if row["contract"] == "platform-corporate-source/v1"
    ]
    with Session(env.engine) as session, session.begin():
        session.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
        proof = results.prove_corporate_result(
            session, sources, fault=later.fault, checked_at=datetime.now(UTC)
        )
        assert proof == later.result
        assert not session.dirty and not session.new and not session.deleted
    before = fingerprint(env.engine)
    _drain(env)
    assert fingerprint(env.engine) == before


def test_v4_receipt_and_incident_rollback_and_unknown_commit_retry_are_atomic(env, monkeypatch):
    item = _seed(env, monkeypatch, cash=True)
    _fault(env, item, monkeypatch, consume=False)
    original_record = delivery._record_delivery
    for name, original in (
        ("_append_finding", delivery._append_finding),
        ("_record_delivery", original_record),
    ):

        def fail_after(*args, _original=original, **kwargs):
            _original(*args, **kwargs)
            raise RuntimeError("PRIVATE_CORPORATE_TRANSACTION_FAILURE")

        with _business_preserved(env.engine), monkeypatch.context() as patch:
            patch.setattr(delivery, name, fail_after)
            with pytest.raises(IncidentError) as caught, _sql(env.engine):
                delivery.consume_once(env.engine, env.settings)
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
            raise psycopg.OperationalError("PRIVATE_CORPORATE_COMMIT_UNKNOWN")

    with _business_preserved(env.engine), monkeypatch.context() as patch:
        patch.setattr(delivery, "_record_delivery", record_and_arm)
        patch.setattr(psycopg.Connection, "commit", commit_then_lose_response)
        with pytest.raises(IncidentError), _sql(env.engine):
            delivery.consume_once(env.engine, env.settings)
    assert armed["fired"] is True
    receipts, events = _receipts(env.engine), _raw_platform_events(env.engine)
    assert len(receipts) == len(_events(env.engine)) and len(events) == 1
    assert {receipt["contract"] for receipt in receipts} == {"platform-task-delivery/v4"}
    before = fingerprint(env.engine)
    _drain(env)
    assert _receipts(env.engine) == receipts and _raw_platform_events(env.engine) == events
    assert fingerprint(env.engine) == before


def test_two_real_consumers_serialize_v4_without_mutable_job_or_account_locks(env, monkeypatch):
    item = _seed(env, monkeypatch, cash=True)
    _fault(env, item, monkeypatch, consume=False)
    entered, release = Event(), Event()
    original = delivery._append_finding

    def hold(*args, **kwargs):
        value = original(*args, **kwargs)
        if current_thread().name.endswith("_0") and not entered.is_set():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("CORPORATE_CONSUMER_RELEASE_TIMEOUT")
        return value

    with _safe_pg(), _business_preserved(env.engine), _sql(env.engine):
        with monkeypatch.context() as patch:
            patch.setattr(delivery, "_append_finding", hold)
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="corporate-consumer") as pool:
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
    assert len(receipts) == len({receipt["source_event_id"] for receipt in receipts})
    assert len(_raw_platform_events(env.engine)) == 1
    _drain(env)


@pytest.mark.parametrize("during_batch", [False, True])
def test_late_low_corporate_ids_own_receipts_after_higher_committed_ids(
    env, monkeypatch, during_batch
):
    low_item = _seed(env, monkeypatch, cash=True)
    high_item = _seed(env, monkeypatch, cash=True)
    _drain(env)
    old_receipts = {row["source_event_id"] for row in _receipts(env.engine)}
    with Session(env.engine) as low:
        transaction = low.begin()
        try:
            _activate(low_item, monkeypatch)
            assert corporate_service.refresh(low, low_item.account_id, test_scope=True) == {
                "more_due": False,
                "status": "ready",
            }
            low_ids = set(
                low.scalars(
                    text(
                        "SELECT id FROM platform_task_source_events "
                        "WHERE contract='platform-corporate-source/v1' AND run_id=:id"
                    ),
                    {"id": low_item.account_id},
                )
            )
            _activate(high_item, monkeypatch)
            assert _refresh(env, high_item) == {"more_due": False, "status": "ready"}
            high_ids = {row["id"] for row in _events(env.engine, high_item.account_id)}
            assert low_ids and high_ids and max(low_ids) < min(high_ids)
            if during_batch:
                original, committed = delivery._record_delivery, False

                def commit_low(*args, **kwargs):
                    nonlocal committed
                    value = original(*args, **kwargs)
                    if not committed:
                        transaction.commit()
                        committed = True
                    return value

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
            assert {
                row["source_event_id"] for row in _receipts(env.engine)
            } == old_receipts | high_ids
        finally:
            if transaction.is_active:
                transaction.rollback()
    _drain(env)
    assert {
        row["source_event_id"] for row in _receipts(env.engine)
    } == old_receipts | high_ids | low_ids
    assert _raw_platform_events(env.engine) == []


def test_corporate_capture_marker_and_v4_receipts_are_immutable(env, monkeypatch):
    item = _seed(env, monkeypatch, cash=True)
    _fault(env, item, monkeypatch)
    before = fingerprint(env.engine)
    statements = (
        "UPDATE platform_corporate_source_capture SET started_at=started_at",
        "DELETE FROM platform_corporate_source_capture",
        "TRUNCATE platform_corporate_source_capture",
        "UPDATE platform_task_source_deliveries SET recorded_at=recorded_at "
        "WHERE contract='platform-task-delivery/v4'",
        "DELETE FROM platform_task_source_deliveries WHERE contract='platform-task-delivery/v4'",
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
