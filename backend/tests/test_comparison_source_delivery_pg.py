"""Owned PG pair-check lifecycle: historical TEST clocks, actual SQL/ASGI capture.

Normal financial writers produce every check and report. No retained database,
Worker, listening API, external provider, journal fabrication or history rewrite.
"""

import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, current_thread
from uuid import uuid4

import psycopg
import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from sqlalchemy import event, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_confirmation_source_delivery_pg import _capture_page, _capture_timeline
from test_corporate_source_delivery_pg import _sql as corporate_sql
from test_corporate_source_delivery_pg import env as env  # noqa: F401
from test_incidents_http_pg import _post
from test_task_source_capture_pg import FLAGS, _events, _safe_pg
from test_task_source_capture_pg import captured as captured  # noqa: F401
from test_task_source_delivery_pg import _business_preserved, _head, _raw_platform_events, _receipts
from test_valuation_source_delivery_pg import _seed_benchmark

from laicai import main
from laicai.execution import (
    comparison_service,
    valuation_jobs,
    valuation_service,
    valuation_sources,
)
from laicai.execution.comparison_models import SimulationComparisonReport
from laicai.execution.valuation_models import SimulationValuationReport
from laicai.platform import comparison_source_results as results
from laicai.platform import task_source_delivery as delivery
from laicai.platform.comparison_source_contract import (
    ComparisonSourceEvent,
    validate_comparison_source_event,
)
from laicai.platform.comparison_transition_contract import ComparisonTransitionSnapshot
from laicai.platform.incident_contract import IncidentError

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit task-source capture acceptance and isolation flags required",
    ),
]
MUTABLE = re.compile(r"\b(?:FROM|JOIN)\s+(?:PUBLIC\.)?COMPARISON_JOBS\b")


def _seed(env, monkeypatch):
    item = _seed_benchmark(env, monkeypatch)
    assert item.clock.now < datetime.now(UTC)
    monkeypatch.setattr(comparison_service, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(valuation_jobs, "utc_now", lambda: item.clock.now)
    # Both frozen inputs and approvals were sealed once by the normal builder.
    # Never call approve again while testing the same report's real reuse.
    assert item.full_input == item.valuation_input
    return item


def _activate(item, monkeypatch):
    monkeypatch.setattr(comparison_service, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(valuation_service, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(valuation_jobs, "utc_now", lambda: item.clock.now)
    monkeypatch.setattr(valuation_sources, "TRUSTED_REGISTRY", item.full_registry)
    monkeypatch.setattr(
        valuation_sources, "PROVIDERS", {item.instrument_id: lambda *_args: item.full_input}
    )


@contextmanager
def _sql(engine):
    def guard(_connection, _cursor, statement, *_args):
        normalized = " ".join(statement.upper().replace('"', "").split())
        assert not MUTABLE.search(normalized), "DELIVERY_READ_LIVE_COMPARISON_JOB"

    event.listen(engine, "before_cursor_execute", guard)
    try:
        with corporate_sql(engine):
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
    pytest.fail("COMPARISON_DELIVERY_DRAIN_BOUND_EXCEEDED")


def _refresh(env, item, *, valuation_account=None):
    item.clock.now += timedelta(seconds=1)
    with Session(env.engine) as session, session.begin():
        if valuation_account is not None:
            return valuation_service.refresh(session, valuation_account, test_scope=True)
        return comparison_service.refresh(session, item.strategy_account_id, test_scope=True)


def _transition(env, item):
    head = _head(env, "account_comparison", item.pair_id)
    assert head is not None
    return ComparisonTransitionSnapshot.model_validate(head.snapshot).comparison_transition


def _fault(env, item, monkeypatch, *, consume=True):
    def fail(*_args):
        raise RuntimeError("PRIVATE_COMPARISON_PROVIDER_DIAGNOSTIC_NEVER_PUBLIC")

    monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: fail})
    assert _refresh(env, item) == {
        "status": "blocked",
        "reason_code": "COMPARISON_PROVIDER_UNAVAILABLE",
        "report_id": None,
    }
    if consume:
        _drain(env)
        assert _transition(env, item).assessment == "fault"


def _sources(env, item):
    return [
        validate_comparison_source_event(row)
        for row in _events(env.engine, item.pair_id)
        if row["contract"] == "platform-comparison-source/v1"
    ]


def test_actual_api_complete_incomplete_restore_old_report_recheck_ack_and_privacy(
    env, monkeypatch, record_property
):
    document = dict(
        contract="comparison-transition-http-capture/v1",
        scope="fixture",
        incident_pages=[],
        timeline_pages=[],
        acknowledgements=[],
    )
    item = _seed(env, monkeypatch)
    hidden = (item.benchmark_account_id, item.pair_id, item.submit_fact_id)
    with monkeypatch.context() as patch:
        patch.setattr(main, "create_database_engine", lambda _settings: env.engine)
        with TestClient(
            main.create_app(env.settings),
            base_url="http://127.0.0.1:8000",
            client=("127.0.0.1", 50000),
        ) as client:
            _drain(env)
            _fault(env, item, monkeypatch)
            _capture_page(client, env, document, limit=20)
            _activate(item, monkeypatch)
            valuation_ids = {}
            for side in ("strategy", "benchmark"):
                value = _refresh(env, item, valuation_account=getattr(item, side + "_account_id"))
                assert value["status"] == "complete"
                valuation_ids[side] = value["report_id"]
            ready = _refresh(env, item)
            assert ready["status"] == "complete"
            _drain(env)
            first = _transition(env, item)
            assert first.assessment == "ready_verified", first.result
            assert first.result.strategy.head_revision == 0
            assert first.result.benchmark.head_revision == 2
            assert first.result.quality.point_count == first.result.quality.comparable_points == 2
            _capture_page(client, env, document, limit=20)
            saved = first.result.model_copy(deep=True)

            # Fail only the valuation check. Restore the calendar provider before
            # comparison refresh, leaving the real valuation job blocked.
            def fail(*_args):
                raise RuntimeError("PRIVATE_COMPARISON_VALUATION_FAILURE")

            monkeypatch.setattr(valuation_sources, "PROVIDERS", {item.instrument_id: fail})
            blocked = _refresh(env, item, valuation_account=item.benchmark_account_id)
            assert blocked["status"] == "blocked" and blocked["report_id"] is None
            _activate(item, monkeypatch)
            incomplete = _refresh(env, item)
            assert (
                incomplete["status"] == "incomplete"
                and incomplete["report_id"] != ready["report_id"]
            )
            _drain(env)
            progress = _transition(env, item)
            assert progress.assessment == "incomplete_verified", progress.result
            assert progress.result.outcome == "incomplete_report"
            assert progress.result.quality.benchmark.invalid == 1
            assert progress.result.quality.comparable_points == 1
            assert progress.fault is not None
            assert progress.result.strategy.valuation_sequence == saved.strategy.valuation_sequence
            assert (
                progress.result.benchmark.valuation_sequence == saved.benchmark.valuation_sequence
            )
            _capture_page(client, env, document, limit=20)
            # Same approval and original payload restore the old valuation ID and
            # old comparison A, even though historical report B has higher seq.
            restored_value = _refresh(env, item, valuation_account=item.benchmark_account_id)
            assert restored_value == {
                "status": "complete",
                "report_id": valuation_ids["benchmark"],
                "created": False,
            }
            restored = _refresh(env, item)
            assert restored == {**ready, "created": False}
            _drain(env)
            current = _transition(env, item)
            assert current.assessment == "ready_verified", current.result
            assert current.result.reference_change == "changed"
            assert current.result.report == saved.report and current.result.quality == saved.quality
            with Session(env.engine) as session:
                latest = session.scalar(
                    select(SimulationComparisonReport)
                    .where(SimulationComparisonReport.pair_id == item.pair_id)
                    .order_by(SimulationComparisonReport.sequence.desc())
                    .limit(1)
                )
                assert latest.id == incomplete["report_id"] != current.result.report.report_id
                assert (
                    session.scalar(
                        select(SimulationValuationReport.id)
                        .where(SimulationValuationReport.account_id == item.benchmark_account_id)
                        .order_by(SimulationValuationReport.sequence.desc())
                        .limit(1)
                    )
                    == valuation_ids["benchmark"]
                )
            assert _refresh(env, item) == {**ready, "created": False}
            _drain(env)
            later = _transition(env, item)
            assert (
                later.result.reference_change == "unchanged" and later.result.report == saved.report
            )
            assert later.result.source_checked_at > current.result.source_checked_at
            sources = _sources(env, item)
            with Session(env.engine) as session, _sql(env.engine):
                assert (
                    results.prove_comparison_result(
                        session, sources, fault=later.fault, checked_at=datetime.now(UTC)
                    )
                    == later.result
                )
            rows = _capture_page(client, env, document, limit=20)
            head = _head(env, "account_comparison", item.pair_id)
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
            assert (
                target["snapshot"] == original_target["snapshot"]
                and target["state"] == original_target["state"]
            )
            _capture_timeline(client, env, document, target, limit=20)
            _capture_page(client, env, document, status="unacknowledged", limit=20)
    serialized = json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert not any(identifier in serialized for identifier in hidden)
    assert env.engine.url.database not in serialized and "PRIVATE_COMPARISON" not in serialized
    assert not any(
        key in serialized for key in ('"pair_id"', '"submit_fact_id"', '"account_payload"')
    )
    assert len(serialized.encode()) < 4 * 1024 * 1024
    artifact = (
        Path(__file__).resolve().parents[2]
        / "artifacts"
        / (
            "comparison-source-public-api-limit20-"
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


@pytest.mark.parametrize("mode", ["empty", "missing"])
def test_h0_and_missing_price_report_are_verified_incomplete_without_zero_or_fallback(
    env, monkeypatch, mode
):
    item = _seed(env, monkeypatch)
    if mode == "missing":
        item.full_input = replace(item.full_input, prices=())
    _fault(env, item, monkeypatch)
    _activate(item, monkeypatch)
    if mode == "missing":
        for side in ("strategy", "benchmark"):
            value = _refresh(env, item, valuation_account=getattr(item, side + "_account_id"))
            assert value["status"] == ("complete" if side == "strategy" else "incomplete")
    value = _refresh(env, item)
    assert value["status"] == "incomplete"
    _drain(env)
    current = _transition(env, item)
    assert current.assessment == "incomplete_verified", current.result
    assert current.result.outcome == "incomplete_report"
    assert current.result.strategy.head_revision == 0
    assert current.result.benchmark.head_revision == 2
    assert current.fault is not None
    assert _head(env, "account_comparison", item.pair_id).state == "waiting"
    if mode == "empty":
        assert current.result.strategy.valuation_sequence == 0
        assert current.result.benchmark.valuation_sequence == 0
        assert (
            current.result.quality.strategy.missing == current.result.quality.benchmark.missing == 1
        )
    else:
        assert current.result.quality.benchmark.incomplete == 1
        with Session(env.engine) as session:
            row = session.get(SimulationComparisonReport, value["report_id"])
            assert row.payload["points"][-1]["benchmark"]["nav"] is None
            valuation = row.inputs["points"][-1]["benchmark"]["valuation"]
            assert valuation["components"]["equity"] is None
            assert "PRICE_MISSING" in {item["code"] for item in valuation["reasons"]}
    sources = _sources(env, item)
    with Session(env.engine) as session, session.begin():
        session.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
        with _sql(env.engine):
            proof = results.prove_comparison_result(
                session, sources, fault=current.fault, checked_at=datetime.now(UTC)
            )
        assert proof == current.result
        assert not session.dirty and not session.new and not session.deleted
    before = fingerprint(env.engine)
    _drain(env)
    assert fingerprint(env.engine) == before


def test_v5_receipt_and_incident_rollback_and_unknown_commit_retry_are_atomic(env, monkeypatch):
    item = _seed(env, monkeypatch)
    _fault(env, item, monkeypatch, consume=False)
    original_record = delivery._record_delivery
    for name, original in (
        ("_append_finding", delivery._append_finding),
        ("_record_delivery", original_record),
    ):
        injected = {"fired": False}

        def fail_after(*args, _original=original, _name=name, _injected=injected, **kwargs):
            value = _original(*args, **kwargs)
            target = (
                isinstance(args[1].snapshot, ComparisonTransitionSnapshot)
                if _name == "_append_finding"
                else isinstance(args[1], ComparisonSourceEvent) and kwargs["outcome"] == "observed"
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
                        == "platform-task-delivery/v5"
                    )
                _injected["fired"] = True
                raise RuntimeError("PRIVATE_COMPARISON_TRANSACTION_FAILURE")
            return value

        with _business_preserved(env.engine), monkeypatch.context() as patch:
            patch.setattr(delivery, name, fail_after)
            with pytest.raises(IncidentError) as caught, _sql(env.engine):
                delivery.consume_once(env.engine, env.settings)
        assert str(caught.value) == "TASK_SOURCE_DELIVERY_UNAVAILABLE"
        assert injected["fired"] is True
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
            raise psycopg.OperationalError("PRIVATE_COMPARISON_COMMIT_UNKNOWN")

    with _business_preserved(env.engine), monkeypatch.context() as patch:
        patch.setattr(delivery, "_record_delivery", record_and_arm)
        patch.setattr(psycopg.Connection, "commit", commit_then_lose_response)
        with pytest.raises(IncidentError), _sql(env.engine):
            delivery.consume_once(env.engine, env.settings)
    assert armed["fired"] is True
    receipts, events = _receipts(env.engine), _raw_platform_events(env.engine)
    assert len(receipts) == len(_events(env.engine)) and len(events) == 1
    assert any(receipt["contract"] == "platform-task-delivery/v5" for receipt in receipts)
    before = fingerprint(env.engine)
    _drain(env)
    assert _receipts(env.engine) == receipts and _raw_platform_events(env.engine) == events
    assert fingerprint(env.engine) == before


def test_two_real_consumers_serialize_v5_without_mutable_jobs_or_account_locks(env, monkeypatch):
    item = _seed(env, monkeypatch)
    _fault(env, item, monkeypatch, consume=False)
    entered, release = Event(), Event()
    original = delivery._append_finding

    def hold(*args, **kwargs):
        value = original(*args, **kwargs)
        if current_thread().name.endswith("_0") and not entered.is_set():
            entered.set()
            if not release.wait(5):
                raise RuntimeError("COMPARISON_CONSUMER_RELEASE_TIMEOUT")
        return value

    with _safe_pg(), _business_preserved(env.engine), _sql(env.engine):
        with monkeypatch.context() as patch:
            patch.setattr(delivery, "_append_finding", hold)
            with ThreadPoolExecutor(
                max_workers=2, thread_name_prefix="comparison-consumer"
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
    assert len(receipts) == len({receipt["source_event_id"] for receipt in receipts})
    assert len(_raw_platform_events(env.engine)) == 1
    _drain(env)


@pytest.mark.parametrize("during_batch", [False, True])
def test_late_low_comparison_ids_keep_individual_receipts_after_higher_commit(
    env, monkeypatch, during_batch
):
    low_item = _seed(env, monkeypatch)
    high_item = _seed(env, monkeypatch)
    _drain(env)
    old_receipts = {row["source_event_id"] for row in _receipts(env.engine)}
    with Session(env.engine) as low:
        transaction = low.begin()
        try:
            _activate(low_item, monkeypatch)
            low_item.clock.now += timedelta(seconds=1)
            assert (
                comparison_service.refresh(low, low_item.strategy_account_id, test_scope=True)[
                    "status"
                ]
                == "incomplete"
            )
            low_ids = set(
                low.scalars(
                    text(
                        "SELECT id FROM platform_task_source_events "
                        "WHERE contract='platform-comparison-source/v1' AND run_id=:id"
                    ),
                    {"id": low_item.pair_id},
                )
            )
            _activate(high_item, monkeypatch)
            assert _refresh(env, high_item)["status"] == "incomplete"
            high_ids = {row["id"] for row in _events(env.engine, high_item.pair_id)}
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
    assert _transition(env, low_item).assessment == "incomplete_verified"
    assert _transition(env, high_item).assessment == "incomplete_verified"


def test_comparison_capture_marker_journal_and_v5_receipts_remain_immutable(env, monkeypatch):
    item = _seed(env, monkeypatch)
    _fault(env, item, monkeypatch)
    before = fingerprint(env.engine)
    statements = (
        "UPDATE platform_comparison_source_capture SET started_at=started_at",
        "DELETE FROM platform_comparison_source_capture",
        "TRUNCATE platform_comparison_source_capture",
        "UPDATE platform_task_source_events SET captured_at=captured_at "
        "WHERE contract='platform-comparison-source/v1'",
        "DELETE FROM platform_task_source_events WHERE contract='platform-comparison-source/v1'",
        "UPDATE platform_task_source_deliveries SET recorded_at=recorded_at "
        "WHERE contract='platform-task-delivery/v5'",
        "DELETE FROM platform_task_source_deliveries WHERE contract='platform-task-delivery/v5'",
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
