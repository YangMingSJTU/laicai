"""Opt-in timeline HTTP/PG acceptance in one owned, normally migrated TEST DB.

Controlled Findings create platform event history only: this is not continuous
source sampling, financial dispatch or historical-recovery proof. No API/Worker
process is launched. Only the reviewed ownership helper creates/migrates/drops
its random database; the configured 0028 source is fingerprinted and untouched.
"""

import os
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from sqlalchemy import event, func, select, text
from sqlalchemy.orm import Session
from test_extended_alerts_nonempty_pg import _actual_identity
from test_incidents_http_pg import ORIGIN, PATH, _business_preserved, _sql_phase
from test_incidents_pg import FLAGS as INCIDENT_FLAGS
from test_incidents_pg import PRIVATE, _shared_scan, _source_settings, _task_finding

from laicai import main
from laicai.platform import incident_store as store
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.incident_models import PlatformIncidentEvent
from laicai.platform.incident_schemas import AcknowledgeCommand
from laicai.platform.incident_timeline_schemas import TimelinePage

FLAGS = (*INCIDENT_FLAGS, "LAICAI_INCIDENT_TIMELINE_ACCEPTANCE")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit timeline, incident acceptance and database isolation flags required",
    ),
]


def _settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise RuntimeError("INCIDENT_TIMELINE_EXPLICIT_ISOLATION_REQUIRED")
    return _source_settings()


def _shanghai_connection(connection, _record):
    # Only owned-DB connection setup uses SET. HTTP readers themselves remain
    # SELECT/SHOW + SET TRANSACTION READ ONLY, checked by the existing SQL guard.
    with connection.cursor() as cursor:
        cursor.execute("SET TIME ZONE 'Asia/Shanghai'")
    connection.commit()


def _ack(session, previous, now):
    return store.acknowledge(
        session,
        incident_id=previous.incident_id,
        command=AcknowledgeCommand(
            scope="fixture" if previous.snapshot["task"] is not None else "real",
            expected_event_id=previous.id,
            request_id=str(uuid4()),
        ),
        now=now,
    )


def _seed(engine):
    now = datetime.now(UTC) - timedelta(minutes=1)
    with _sql_phase(engine, "post"), Session(engine, expire_on_commit=False) as session:
        with session.begin():
            first = store.append_finding(
                session, _task_finding(100, now), detected_at=now, recorded_at=now
            )
            _ack(session, first, now)
            for attempt in range(2, 21):
                store.append_finding(
                    session,
                    _task_finding(100, now, attempt=attempt),
                    detected_at=now,
                    recorded_at=now,
                )
            missing = store.append_not_reported(
                session, first.incident_id, detected_at=now, recorded_at=now
            )
            fixture_ack = _ack(session, missing, now)
            real = store.append_finding(
                session,
                _task_finding(1, now, scope="real"),
                detected_at=now,
                recorded_at=now,
            )
            shared = store.append_finding(
                session, _shared_scan(now), detected_at=now, recorded_at=now
            )
            shared_missing = store.append_not_reported(
                session, shared.incident_id, detected_at=now, recorded_at=now
            )
            shared_ack = _ack(session, shared_missing, now)
            watermark = session.scalar(select(func.max(PlatformIncidentEvent.sequence)))
    assert fixture_ack.version == 23 and shared_ack.version == 3
    return {
        "fixture": (first.incident_id, fixture_ack.event_id),
        "real": (real.incident_id, real.id),
        "shared": (shared.incident_id, shared_ack.event_id),
        "watermark": watermark,
        "time": now,
    }


def _request(client, engine, incident_id, *, scope, head, watermark, cursor=None):
    params = {"scope": scope, "head_event_id": head, "watermark": watermark, "limit": 20}
    if cursor is not None:
        params["cursor"] = cursor
    before = fingerprint(engine)
    with _sql_phase(engine, "get") as calls:
        response = client.get(f"{PATH}/{incident_id}/events", params=params)
    assert response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text and engine.url.database not in response.text
    assert fingerprint(engine) == before
    return response, calls


def _get(client, engine, incident_id, *, scope, head, watermark, cursor=None):
    response, calls = _request(
        client, engine, incident_id, scope=scope, head=head, watermark=watermark, cursor=cursor
    )
    assert response.status_code == 200
    body = response.json()
    page = TimelinePage.model_validate(body)
    assert set(body) == {
        "scope",
        "incident_id",
        "head_event_id",
        "checked_at",
        "watermark",
        "total_events",
        "items",
        "next_cursor",
    }
    assert (page.scope, page.incident_id, page.head_event_id, page.watermark) == (
        scope,
        incident_id,
        head,
        watermark,
    )
    assert any(" FROM PLATFORM_INCIDENT_EVENTS" in sql for sql in calls)
    assert page.checked_at.utcoffset() == timedelta(0)
    for entry in page.items:
        record = entry.record
        assert record.binding.source_scope in {scope, "shared"}
        assert record.first_detected_at.utcoffset() == timedelta(0)
        assert record.detected_at.utcoffset() == record.recorded_at.utcoffset() == timedelta(0)
        if record.acknowledgement is not None:
            assert record.acknowledgement.acknowledged_at.utcoffset() == timedelta(0)
        else:
            assert entry.event_type != "acknowledged"
    return response, body


def _error(client, engine, incident_id, *, scope, head, watermark, status, code):
    response, _calls = _request(
        client, engine, incident_id, scope=scope, head=head, watermark=watermark
    )
    assert response.status_code == status
    body = response.json()
    assert set(body) == {"detail"}
    assert set(body["detail"]) == {"code", "message"}
    assert body["detail"]["code"] == code
    assert type(body["detail"]["message"]) is str and body["detail"]["message"]


def _http_checks(client, engine, saved, progress):
    fixture_id, fixture_head = saved["fixture"]
    real_id, real_head = saved["real"]
    shared_id, shared_head = saved["shared"]
    watermark = saved["watermark"]
    progress["stage"] = "equal-clock-23-event-readonly-prefix"
    _, first = _get(
        client, engine, fixture_id, scope="fixture", head=fixture_head, watermark=watermark
    )
    assert first["total_events"] == 23 and len(first["items"]) == 20
    assert first["next_cursor"] is not None
    tail_response, tail = _get(
        client,
        engine,
        fixture_id,
        scope="fixture",
        head=fixture_head,
        watermark=watermark,
        cursor=first["next_cursor"],
    )
    assert tail["checked_at"] == first["checked_at"]
    assert tail["total_events"] == 23 and len(tail["items"]) == 3
    assert tail["next_cursor"] is None
    entries = first["items"] + tail["items"]
    assert [entry["record"]["version"] for entry in entries] == list(range(23, 0, -1))
    assert len({entry["record"]["event_id"] for entry in entries}) == 23
    assert len({entry["record"]["detected_at"] for entry in entries}) == 1
    assert len({entry["record"]["recorded_at"] for entry in entries}) == 1
    assert [entry["event_type"] for entry in entries[:3]] == [
        "acknowledged",
        "not_reported",
        "observed",
    ]
    assert entries[0]["record"]["state"] == "unverified"
    for entry in entries:
        record = entry["record"]
        assert record["history_terminal"] is False
        if entry["event_type"] == "acknowledged":
            assert record["acknowledgement"]["event_id"] == record["event_id"]
            assert record["acknowledgement"]["acknowledged_event_id"] == entry["previous_event_id"]
        else:
            assert record["acknowledgement"] is None
    assert entries[-1]["record"]["snapshot"]["task"]["attempt"] == 1
    assert entries[2]["record"]["snapshot"]["task"]["attempt"] == 20

    progress["stage"] = "actual-real-fixture-shared-isolation"
    _, real = _get(client, engine, real_id, scope="real", head=real_head, watermark=watermark)
    assert real["total_events"] == 1
    _, shared_real = _get(
        client, engine, shared_id, scope="real", head=shared_head, watermark=watermark
    )
    _, shared_fixture = _get(
        client, engine, shared_id, scope="fixture", head=shared_head, watermark=watermark
    )
    assert shared_real["items"] == shared_fixture["items"]
    assert shared_real["total_events"] == shared_fixture["total_events"] == 3
    for incident_id, head, scope in (
        (fixture_id, fixture_head, "real"),
        (real_id, real_head, "fixture"),
    ):
        _error(
            client,
            engine,
            incident_id,
            scope=scope,
            head=head,
            watermark=watermark,
            status=404,
            code="INCIDENT_NOT_FOUND",
        )

    progress["stage"] = "new-event-cannot-change-fixed-watermark-pages"
    now = datetime.now(UTC)
    with _sql_phase(engine, "post"), Session(engine, expire_on_commit=False) as session:
        with session.begin():
            changed = store.append_finding(
                session,
                _task_finding(100, now, attempt=21),
                detected_at=now,
                recorded_at=now,
            )
    assert changed.ordinal == 24
    repeated, _ = _get(
        client,
        engine,
        fixture_id,
        scope="fixture",
        head=fixture_head,
        watermark=watermark,
        cursor=first["next_cursor"],
    )
    assert repeated.content == tail_response.content
    # A new first request captures a new checked_at. Its fixed prefix is the
    # same; only cursor-backed pages promise byte-for-byte clock preservation.
    _, old_first = _get(
        client, engine, fixture_id, scope="fixture", head=fixture_head, watermark=watermark
    )
    assert old_first["items"] == first["items"] and old_first["total_events"] == 23
    _error(
        client,
        engine,
        fixture_id,
        scope="fixture",
        head=changed.id,
        watermark=watermark,
        status=409,
        code="INCIDENT_HEAD_CHANGED",
    )
    _, latest = _get(
        client, engine, fixture_id, scope="fixture", head=changed.id, watermark=changed.sequence
    )
    assert latest["total_events"] == 24
    assert latest["items"][0]["record"]["state"] == "open"
    assert latest["items"][0]["record"]["acknowledgement"] is None

    progress["stage"] = "actual-fixture-database-mismatch-refused"
    baseline = fingerprint(engine)
    original_url = engine.url
    try:
        engine.url = engine.url.set(database="laicai_preview")
        _error(
            client,
            engine,
            fixture_id,
            scope="fixture",
            head=fixture_head,
            watermark=watermark,
            status=403,
            code="INCIDENTS_FIXTURE_ISOLATION_REQUIRED",
        )
    finally:
        engine.url = original_url
    assert fingerprint(engine) == baseline


def _acceptance(monkeypatch, progress):
    settings = _settings()
    source = create_database_engine(settings)
    try:
        _actual_identity(source)
        with source.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
            with connection.begin():
                connection.execute(text("SET TRANSACTION READ ONLY"))
                assert connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalars().all() == ["0028_decision_receipts"]
        original = fingerprint(source)
        try:
            with isolated_process_database(settings) as lease:
                engine = create_database_engine(lease.settings)
                event.listen(engine, "connect", _shanghai_connection)
                try:
                    progress["stage"] = "owned-current-identity-and-shanghai-presentation"
                    _actual_identity(engine)
                    assert lease.name != source.url.database
                    assert database_health(engine).status == "ready"
                    with engine.connect() as connection:
                        assert connection.scalar(text("SHOW TimeZone")) == "Asia/Shanghai"
                        assert connection.scalar(
                            text("SELECT version_num FROM alembic_version")
                        ) == ("0046_forward_simulation")
                    empty = fingerprint(engine)
                    progress["stage"] = "controlled-platform-only-fixture-history"
                    saved = _seed(engine)
                    baseline = fingerprint(engine)
                    _business_preserved(empty, baseline)
                    config = lease.settings.model_copy(
                        update={
                            "incident_monitor_enabled": False,
                            "market_collection_enabled": False,
                            "fund_distributions_enabled": False,
                        }
                    )
                    with monkeypatch.context() as patch:
                        patch.setattr(main, "create_database_engine", lambda _settings: engine)
                        with TestClient(
                            main.create_app(config), base_url=ORIGIN, client=("127.0.0.1", 50000)
                        ) as client:
                            _http_checks(client, engine, saved, progress)
                    progress["stage"] = "owned-business-history-preservation"
                    _business_preserved(baseline, fingerprint(engine))
                finally:
                    engine.dispose()
        finally:
            previous = progress["stage"]
            progress["stage"] = "source-0028-history-preservation"
            assert fingerprint(source) == original
            progress["stage"] = previous
    finally:
        source.dispose()


def test_incident_timeline_http_pg_fixed_prefix_and_scoped_readonly_history(monkeypatch):
    progress = {"stage": "source-isolation-guard"}
    failed_stage = None
    try:
        _acceptance(monkeypatch, progress)
    except Exception:
        failed_stage = progress["stage"]
    if failed_stage is not None:
        pytest.fail("INCIDENT_TIMELINE_HTTP_PG_FAILED: " + failed_stage, pytrace=False)
