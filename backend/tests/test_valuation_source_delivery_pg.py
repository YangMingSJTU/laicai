"""Owned PostgreSQL normal-writer valuation lifecycle, with historical TEST clocks.

SQL capture, delivery receipts and HTTP reads use actual UTC. Report/account
business clocks are explicitly past synthetic anchors, not market performance.
No retained database, Worker, API listener, public source or history rewrite.
"""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from threading import Event, current_thread
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
import test_execution_accounts_postgres as account_fixtures
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_confirmation_source_delivery_pg import (
    _capture_page,
    _capture_timeline,
    _opening,
)
from test_confirmation_source_delivery_pg import (
    _seed as seed_benchmark,
)
from test_confirmation_source_delivery_pg import (
    _sql as confirmation_sql,
)
from test_incidents_http_pg import _post
from test_task_source_capture_pg import FLAGS, _events, _safe_pg
from test_task_source_capture_pg import captured as captured  # noqa: F401
from test_task_source_delivery_pg import (
    _business_preserved,
    _head,
    _raw_platform_events,
    _receipts,
)
from valuation_fixtures import approve, seed

from laicai import main
from laicai.execution import (
    accounts,
    kernel,
    replay,
    valuation,
    valuation_service,
    valuation_sources,
)
from laicai.market.models import BarRevision, DataSnapshot, SnapshotBar
from laicai.platform import task_source_delivery as delivery
from laicai.platform import valuation_source_results as results
from laicai.platform.incident_contract import IncidentError
from laicai.platform.valuation_source_contract import validate_valuation_source_event
from laicai.platform.valuation_transition_contract import ValuationTransitionSnapshot
from laicai.research.pipeline import commit_observation, prepare_batch
from laicai.research.strategies import service as strategies

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]


@pytest.fixture
def env(captured, record_property):
    with Session(captured.engine) as session:
        identity = session.execute(
            text("SELECT current_database(),oid FROM pg_database WHERE datname=current_database()")
        ).one()
        record_property("owned_database_name", identity[0])
        record_property("owned_database_oid", identity[1])
        assert (
            session.scalar(text("SELECT version_num FROM alembic_version"))
            == "0046_forward_simulation"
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
    return SimpleNamespace(engine=captured.engine, settings=settings)


def _seed_strategy(env, monkeypatch, *, mode="complete"):
    past = (datetime.now(UTC) - timedelta(days=8)).replace(
        hour=16, minute=0, second=0, microsecond=0
    )

    class HistoricalTestDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return past.astimezone(tz)

    # These existing test builders intentionally derive future dates relative
    # to their explicit clock; anchor them in the past without editing builders
    # or any financial runtime, so business occurrence precedes real capture.
    monkeypatch.setattr(account_fixtures, "datetime", HistoricalTestDateTime)
    monkeypatch.setattr(strategies, "datetime", HistoricalTestDateTime)
    with Session(env.engine) as session, session.begin():
        item = seed(session, monkeypatch, mode=mode)
    assert item.clock.now < datetime.now(UTC)
    item.full_input = item.valuation_input
    item.full_registry = deepcopy(valuation_sources.TRUSTED_REGISTRY)
    return item


def _seed_benchmark(env, monkeypatch):
    item = seed_benchmark(env, monkeypatch)
    item.clock.now += timedelta(seconds=1)
    identifier = _opening(env, item)
    with Session(env.engine) as session, session.begin():
        accounts.confirm_order(
            session,
            item.account_id,
            order_id=item.order["id"],
            evidence_id=identifier,
            key="valuation-benchmark-confirm-" + uuid4().hex,
            test_scope=True,
        )
    batch = item.batch
    delta = item.closes_at - batch.bars[-1].completed_at
    days = item.closes_at.date() - batch.decision_date
    shifted = batch.model_copy(
        update={
            "decision_date": item.closes_at.date(),
            "cutoff": item.closes_at + timedelta(hours=1),
            "calendar": batch.calendar.model_copy(
                update={
                    "covered_start": batch.calendar.covered_start + days,
                    "covered_end": batch.calendar.covered_end + days,
                    "as_of": batch.calendar.as_of + delta,
                    "sessions": tuple(
                        value.model_copy(
                            update={
                                "trading_date": value.trading_date + days,
                                "close_at": value.close_at + delta,
                            }
                        )
                        for value in batch.calendar.sessions
                    ),
                }
            ),
            "source": batch.source.model_copy(
                update={
                    "reviewed_at": batch.source.reviewed_at + delta,
                    "covered_start": batch.source.covered_start + days,
                    "covered_end": batch.source.covered_end + days,
                }
            ),
            "bars": tuple(
                value.model_copy(
                    update={
                        "trading_date": value.trading_date + days,
                        "completed_at": value.completed_at + delta,
                        "received_at": value.completed_at + delta + timedelta(minutes=2),
                    }
                )
                for value in batch.bars
            ),
        }
    )
    with Session(env.engine) as session, session.begin():
        publication = commit_observation(
            session,
            prepare_batch(shifted),
            run_id="valuation-source-" + uuid4().hex,
            attempt=1,
            observed_at=shifted.cutoff + timedelta(seconds=1),
        )
        snapshot = session.get(DataSnapshot, publication.snapshot_id)
        bar = session.scalar(
            select(BarRevision)
            .join(SnapshotBar)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position.desc())
            .limit(1)
        )
        price = valuation.PriceReceipt(
            bar.source_id,
            snapshot.id,
            bar.id,
            snapshot.input_hash,
            kernel.Price(
                item.instrument_id,
                bar.currency,
                bar.close,
                bar.completed_at,
                bar.source_published_at or bar.received_at,
                "raw",
            ),
            bar.received_at,
        )
    item.clock.now = shifted.cutoff + timedelta(seconds=2)
    calendar = valuation_sources.CalendarReceipt(
        "fixture-valuation-calendar",
        replay.digest(replay.encode(item.calendar)),
        item.calendar,
        item.calendar.available_at,
        "UTC",
    )
    actions = valuation.ActionCoverage(
        "fixture-valuation-actions",
        "d" * 64,
        item.instrument_id,
        "CNY",
        item.calendar.covers_from,
        item.calendar.covers_through,
        item.clock.now - timedelta(seconds=1),
        item.clock.now - timedelta(seconds=1),
        True,
        (),
    )
    item.valuation_input = valuation_sources.ValuationInput(
        item.closes_at, calendar, (price,), actions
    )
    item.full_input = item.valuation_input
    monkeypatch.setattr(valuation_service, "utc_now", lambda: item.clock.now)
    approve(item, monkeypatch)
    item.full_registry = deepcopy(valuation_sources.TRUSTED_REGISTRY)
    return item


@contextmanager
def _sql(engine):
    def guard(_connection, _cursor, statement, *_args):
        assert "valuation_jobs" not in statement.lower(), "DELIVERY_READ_LIVE_VALUATION_JOB"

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
    pytest.fail("VALUATION_DELIVERY_DRAIN_BOUND_EXCEEDED")


def _refresh(env, item):
    item.clock.now += timedelta(seconds=1)
    with Session(env.engine) as session, session.begin():
        return valuation_service.refresh(session, item.account_id, test_scope=True)


def _blocked(env, item, monkeypatch, *, consume=True):
    def fail(*_args):
        raise RuntimeError("PRIVATE_VALUATION_PROVIDER_DIAGNOSTIC_NEVER_PUBLIC")

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: fail})
    result = _refresh(env, item)
    assert result == {
        "status": "blocked",
        "reason_code": "VALUATION_PROVIDER_UNAVAILABLE",
        "report_id": None,
    }
    if consume:
        _drain(env)
        assert _transition(env, item).assessment == "fault"


def _transition(env, item):
    head = _head(env, "account_valuation", item.account_id)
    return ValuationTransitionSnapshot.model_validate(head.snapshot).valuation_transition


def _ready(env, item, monkeypatch):
    item.valuation_input = item.full_input
    # Reinstall the once-sealed original policy, not a newly retimed approval
    # whose different hash would incorrectly manufacture another report.
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", item.full_registry)
    monkeypatch.setattr(
        valuation_sources, "PROVIDERS", {item.instrument_id: lambda *_args: item.full_input}
    )
    result = _refresh(env, item)
    assert result["status"] == "complete"
    _drain(env)
    value = _transition(env, item)
    assert value.assessment == "ready_verified", value.result
    assert value.result.report.report_id == result["report_id"]
    assert (
        value.result.report.known_at
        <= value.result.report.recorded_at
        <= value.result.source_checked_at
    )
    return result, value


def _later_submit(env, item):
    batch = item.valuation_batch
    calendar = kernel.Calendar(
        tuple(
            kernel.Session(value.close_at - timedelta(hours=6), value.close_at)
            for value in batch.calendar.sessions
        ),
        datetime.combine(batch.calendar.covered_start, time.min, UTC),
        datetime.combine(batch.calendar.covered_end, time(23, 59), UTC),
        batch.calendar.as_of,
    )
    with Session(env.engine) as session, session.begin():
        publication = commit_observation(
            session,
            prepare_batch(batch),
            run_id="valuation-next-submit-" + uuid4().hex,
            attempt=1,
            observed_at=batch.cutoff + timedelta(seconds=1),
        )
        result = accounts.submit_snapshot(
            session,
            item.account_id,
            snapshot_id=publication.snapshot_id,
            calendar=calendar,
            expected_revision=2,
            key="valuation-next-order-" + uuid4().hex,
            test_scope=True,
        )
    assert result["revision"] == 3 and result["frozen_cash"] != "0"


def test_actual_public_http_reports_wait_fault_recovery_reuse_and_hidden_benchmark(
    env, monkeypatch, record_property
):
    document = dict(
        contract="valuation-transition-http-capture/v1",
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
                item = (
                    _seed_benchmark(env, monkeypatch)
                    if benchmark
                    else _seed_strategy(env, monkeypatch)
                )
                if benchmark:
                    hidden.extend((item.account_id, item.pair_id, item.submit_fact_id))
                _blocked(env, item, monkeypatch)
                _capture_page(client, env, document, limit=20)
                from dataclasses import replace

                item.valuation_input = replace(item.full_input, prices=())
                approve(item, monkeypatch)
                assert _refresh(env, item)["status"] == "incomplete"
                _drain(env)
                assert _transition(env, item).assessment == "continuing"
                _capture_page(client, env, document, limit=20)
                first, proof = _ready(env, item, monkeypatch)
                assert first["created"] is True
                _capture_page(client, env, document, limit=20)
                original = proof.result.report.model_copy(deep=True)
                _blocked(env, item, monkeypatch)
                _capture_page(client, env, document, limit=20)
                repeated, proof = _ready(env, item, monkeypatch)
                assert repeated["created"] is False and proof.result.reference_change == "unchanged"
                assert proof.result.report == original
                assert proof.result.source_checked_at > original.recorded_at
                if not benchmark:
                    _later_submit(env, item)
                    final, proof = _ready(env, item, monkeypatch)
                    assert final["created"] is False and final["report_id"] == first["report_id"]
                    assert (
                        proof.result.report.account_revision
                        == 2
                        < proof.result.checked_revision
                        == 3
                    )
                rows = _capture_page(client, env, document, limit=20)
                head = _head(env, "account_valuation", item.account_id)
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
    assert env.engine.url.database not in serialized and "PRIVATE_VALUATION" not in serialized
    assert not any(
        key in serialized for key in ('"account_payload"', '"submit_fact_id"', '"pair_id"')
    )
    artifact = (
        Path(__file__).resolve().parents[2]
        / "artifacts"
        / (
            "valuation-source-public-api-limit20-"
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


def test_cash_revision_zero_normal_source_proves_same_old_report_after_later_fault(
    env, monkeypatch
):
    item = _seed_strategy(env, monkeypatch, mode="cash")
    _blocked(env, item, monkeypatch)
    first, proof = _ready(env, item, monkeypatch)
    assert proof.result.checked_revision == proof.result.report.account_revision == 0
    _blocked(env, item, monkeypatch)
    repeated, result = _ready(env, item, monkeypatch)
    assert repeated["created"] is False and repeated["report_id"] == first["report_id"]
    assert result.result.report == proof.result.report
    assert result.result.source_checked_at > proof.result.source_checked_at
    source = [validate_valuation_source_event(row) for row in _events(env.engine, item.account_id)]
    with Session(env.engine) as session:
        assert (
            results.prove_valuation_result(session, source, checked_at=datetime.now(UTC)).status
            == "verified"
        )
    before = fingerprint(env.engine)
    _drain(env)
    assert fingerprint(env.engine) == before


def test_v3_receipt_and_incident_rollback_and_unknown_commit_retry_without_duplicate(
    env, monkeypatch
):
    item = _seed_strategy(env, monkeypatch)
    _blocked(env, item, monkeypatch, consume=False)
    original_append, original_record = delivery._append_finding, delivery._record_delivery
    for name, original in (
        ("_append_finding", original_append),
        ("_record_delivery", original_record),
    ):

        def fail_after(*args, _original=original, **kwargs):
            _original(*args, **kwargs)
            raise RuntimeError("PRIVATE_VALUATION_TRANSACTION_FAILURE")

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
            raise psycopg.OperationalError("PRIVATE_VALUATION_COMMIT_UNKNOWN")

    with _business_preserved(env.engine), monkeypatch.context() as patch:
        patch.setattr(delivery, "_record_delivery", record_and_arm)
        patch.setattr(psycopg.Connection, "commit", commit_then_lose_response)
        with pytest.raises(IncidentError), _sql(env.engine):
            delivery.consume_once(env.engine, env.settings)
    assert armed["fired"] is True
    receipts, events = _receipts(env.engine), _raw_platform_events(env.engine)
    assert len(receipts) == len(_events(env.engine)) and len(events) == 1
    assert {value["contract"] for value in receipts} == {
        "platform-task-delivery/v2",
        "platform-task-delivery/v3",
    }
    before = fingerprint(env.engine)
    _drain(env)
    assert _receipts(env.engine) == receipts and _raw_platform_events(env.engine) == events
    assert fingerprint(env.engine) == before


def test_two_real_consumers_serialize_v3_without_live_job_or_account_locks(env, monkeypatch):
    item = _seed_strategy(env, monkeypatch)
    _blocked(env, item, monkeypatch, consume=False)
    entered, release = Event(), Event()
    original = delivery._append_finding

    def hold(*args, **kwargs):
        value = original(*args, **kwargs)
        if current_thread().name.endswith("_0") and not entered.is_set():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("VALUATION_CONSUMER_RELEASE_TIMEOUT")
        return value

    with _safe_pg(), _business_preserved(env.engine), _sql(env.engine):
        with monkeypatch.context() as patch:
            patch.setattr(delivery, "_append_finding", hold)
            with ThreadPoolExecutor(max_workers=2, thread_name_prefix="valuation-consumer") as pool:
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
    assert len(receipts) == len({value["source_event_id"] for value in receipts})
    assert len(_raw_platform_events(env.engine)) == 1
    _drain(env)


@pytest.mark.parametrize("during_batch", [False, True])
def test_late_low_valuation_ids_own_receipts_even_after_high_id_is_delivered(
    env, monkeypatch, during_batch
):
    # Both seeds commit before holding a source transaction, avoiding unrelated
    # shared-calendar ON-CONFLICT contention in fixture publication.
    low_item = _seed_strategy(env, monkeypatch, mode="cash")
    high_item = _seed_strategy(env, monkeypatch, mode="cash")
    _drain(env)
    old_receipts = {row["source_event_id"] for row in _receipts(env.engine)}
    with Session(env.engine) as low:
        transaction = low.begin()
        try:
            monkeypatch.setattr(valuation_service, "utc_now", lambda: low_item.clock.now)
            monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", low_item.full_registry)
            monkeypatch.setattr(
                valuation_sources,
                "PROVIDERS",
                {low_item.instrument_id: lambda *_args: low_item.full_input},
            )
            assert (
                valuation_service.refresh(low, low_item.account_id, test_scope=True)["status"]
                == "complete"
            )
            low_ids = set(
                low.scalars(
                    text(
                        "SELECT id FROM platform_task_source_events "
                        "WHERE contract='platform-valuation-source/v1' AND run_id=:id"
                    ),
                    {"id": low_item.account_id},
                )
            )
            monkeypatch.setattr(valuation_service, "utc_now", lambda: high_item.clock.now)
            monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", high_item.full_registry)
            monkeypatch.setattr(
                valuation_sources,
                "PROVIDERS",
                {high_item.instrument_id: lambda *_args: high_item.full_input},
            )
            assert _refresh(env, high_item)["status"] == "complete"
            high_ids = {row["id"] for row in _events(env.engine, high_item.account_id)}
            assert low_ids and high_ids and max(low_ids) < min(high_ids)
            if during_batch:
                original = delivery._record_delivery
                committed = False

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


def test_valuation_capture_marker_and_v3_receipts_reject_rewrites(env, monkeypatch):
    item = _seed_strategy(env, monkeypatch, mode="cash")
    _blocked(env, item, monkeypatch)
    before = fingerprint(env.engine)
    statements = (
        "UPDATE platform_valuation_source_capture SET started_at=started_at",
        "DELETE FROM platform_valuation_source_capture",
        "TRUNCATE platform_valuation_source_capture",
        "UPDATE platform_task_source_deliveries SET recorded_at=recorded_at "
        "WHERE contract='platform-task-delivery/v3'",
        "DELETE FROM platform_task_source_deliveries WHERE contract='platform-task-delivery/v3'",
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
