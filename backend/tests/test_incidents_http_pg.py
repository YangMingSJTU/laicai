"""Opt-in real ASGI/PG reads and local ACK writes in a new owned TEST DB.

Findings are controlled store fixtures, not source collection or financial
dispatch. Monitoring is explicitly disabled. No API/Worker process is launched;
only the reviewed helper normally migrates and drops its marked random DB.
"""

import os
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from accept_account_matrix import fingerprint
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from sqlalchemy import event, text
from sqlalchemy.orm import Session
from test_extended_alerts_nonempty_pg import _actual_identity
from test_incidents_pg import FLAGS, PRIVATE, _append, _shared_scan, _source_settings, _task_finding

from laicai import main
from laicai.platform import incident_store as store
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.platform.incident_contract import binding_id
from laicai.platform.incident_schemas import AcknowledgeReceipt, IncidentPage

PATH = "/api/v1/system/incidents"
ORIGIN = "http://127.0.0.1:8000"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit incident acceptance and isolation flags required",
    ),
]


@contextmanager
def _sql_phase(engine, phase):
    calls = []

    def guard(connection, _cursor, statement, _parameters, *_args):
        normalized = " ".join(statement.upper().split())
        calls.append(normalized)
        if phase == "get":
            assert (
                normalized.startswith(("SELECT ", "SHOW "))
                or normalized == "SET TRANSACTION READ ONLY"
            )
            assert not any(
                marker in normalized
                for marker in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY", "SKIP LOCKED")
            )
            if any(
                marker in normalized
                for marker in (
                    " FROM PLATFORM_INCIDENTS",
                    " FROM PLATFORM_INCIDENT_EVENTS",
                    " JOIN PLATFORM_INCIDENTS",
                    " JOIN PLATFORM_INCIDENT_EVENTS",
                )
            ):
                assert connection.get_isolation_level() == "REPEATABLE READ"
                assert connection.exec_driver_sql("SHOW transaction_read_only").scalar_one() == "on"
        else:
            assert normalized.startswith(
                (
                    "SELECT ",
                    "SHOW ",
                    "SET LOCAL STATEMENT_TIMEOUT",
                    "INSERT INTO PLATFORM_INCIDENTS ",
                    "INSERT INTO PLATFORM_INCIDENT_EVENTS ",
                )
            )
            assert not any(
                marker in normalized for marker in ("UPDATE ", "DELETE ", "ALTER ", "TRUNCATE ")
            )

    event.listen(engine, "before_cursor_execute", guard)
    try:
        yield calls
    finally:
        event.remove(engine, "before_cursor_execute", guard)


def _business_preserved(before, after):
    assert set(after) == set(before)
    # Sequence state in the schema fingerprint changes on an append. All actual
    # old business/financial/queue/metadata table contents must remain identical.
    assert all(
        after[key] == value
        for key, value in before.items()
        if key not in {"schema", "platform_incidents", "platform_incident_events"}
    )


def _get(client, engine, *, scope="real", status="unacknowledged", limit=20, cursor=None):
    before = fingerprint(engine)
    params = {"scope": scope, "status": status, "limit": limit}
    if cursor is not None:
        params["cursor"] = cursor
    with _sql_phase(engine, "get") as calls:
        response = client.get(PATH, params=params)
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    page = IncidentPage.model_validate(body)
    assert page.scope == scope and page.history_complete is False
    assert set(body) == {
        "scope",
        "checked_at",
        "history_complete",
        "watermark",
        "counts",
        "filtered_count",
        "items",
        "next_cursor",
    }
    assert len(page.items) <= limit
    assert PRIVATE not in response.text and engine.url.database not in response.text
    assert all(row.binding.source_scope in {scope, "shared"} for row in page.items)
    assert [(row.first_detected_at, row.incident_id) for row in page.items] == sorted(
        [(row.first_detected_at, row.incident_id) for row in page.items], reverse=True
    )
    assert any("PLATFORM_INCIDENT" in query for query in calls)
    assert fingerprint(engine) == before
    return body


def _post(client, engine, incident_id, command, *, status=200, code=None):
    before = fingerprint(engine)
    with _sql_phase(engine, "post") as calls:
        response = client.post(
            PATH + f"/{incident_id}/acknowledgements", json=command, headers={"Origin": ORIGIN}
        )
    assert response.status_code == status
    assert response.headers["cache-control"] == "no-store"
    assert PRIVATE not in response.text and engine.url.database not in response.text
    after = fingerprint(engine)
    _business_preserved(before, after)
    if status != 200:
        assert response.json()["detail"]["code"] == code
        assert set(response.json()) == {"detail"}
        assert not any(query.startswith("INSERT ") for query in calls)
        assert after == before
        return response.json()
    receipt = AcknowledgeReceipt.model_validate(response.json())
    assert receipt.incident_id == incident_id
    assert receipt.acknowledged_event_id == command["expected_event_id"]
    assert receipt.request_id == command["request_id"] and receipt.scope == command["scope"]
    assert receipt.acknowledged_at.utcoffset() == timedelta(0)
    inserts = [query for query in calls if query.startswith("INSERT ")]
    assert all(query.startswith("INSERT INTO PLATFORM_INCIDENT_EVENTS ") for query in inserts)
    assert len(inserts) <= 1
    return response.json()


def _seed(engine):
    now = datetime.now(UTC) - timedelta(minutes=1)
    findings = {"real": _task_finding(1, now, scope="real"), "shared": _shared_scan(now)}
    findings.update({number: _task_finding(number, now) for number in range(100, 121)})
    saved = {key: _append(store, engine, value, now) for key, value in findings.items()}
    assert all(value is not None and value.ordinal == 1 for value in saved.values())
    return findings, saved


def _http_checks(client, engine, findings, saved, progress):
    progress["stage"] = "actual-scoped-readonly-http"
    real = _get(client, engine)
    ids = {key: binding_id(value.binding) for key, value in findings.items()}
    assert {row["incident_id"] for row in real["items"]} == {ids["real"], ids["shared"]}
    baseline = fingerprint(engine)
    with _sql_phase(engine, "get"):
        default = client.get(PATH)
    assert default.status_code == 200 and default.headers["cache-control"] == "no-store"
    default_body = default.json()
    assert default_body["scope"] == "real" and default_body["items"] == real["items"]
    assert default_body["watermark"] == real["watermark"]
    assert fingerprint(engine) == baseline

    first = _get(client, engine, scope="fixture")
    assert first["counts"] == {
        "total": 22,
        "unacknowledged": 22,
        "acknowledged": 0,
        "open": 22,
        "waiting": 0,
        "recovered": 0,
        "closed": 0,
        "unverified": 0,
        "historical": 0,
    }
    assert first["filtered_count"] == 22 and len(first["items"]) == 20
    assert first["next_cursor"] is not None
    original_last = _get(client, engine, scope="fixture", cursor=first["next_cursor"])
    assert original_last["checked_at"] == first["checked_at"]
    assert original_last["watermark"] == first["watermark"]
    assert len(original_last["items"]) == 2 and original_last["next_cursor"] is None
    initial_rows = first["items"] + original_last["items"]
    assert len({row["incident_id"] for row in initial_rows}) == 22
    assert {row["incident_id"] for row in initial_rows} == {
        value for key, value in ids.items() if key != "real"
    }
    shared_real = next(row for row in real["items"] if row["incident_id"] == ids["shared"])
    assert next(row for row in initial_rows if row["incident_id"] == ids["shared"]) == shared_real

    target = next(row for row in first["items"] if row["binding"]["source_scope"] == "fixture")
    target_id = target["incident_id"]
    command = {
        "scope": "fixture",
        "expected_event_id": target["event_id"],
        "request_id": str(uuid4()),
    }
    progress["stage"] = "real-local-acknowledgement-and-idempotency"
    _post(
        client,
        engine,
        target_id,
        command | {"expected_event_id": "f" * 64},
        status=409,
        code="INCIDENT_HEAD_CHANGED",
    )
    _post(
        client,
        engine,
        target_id,
        command | {"scope": "real", "request_id": str(uuid4())},
        status=404,
        code="INCIDENT_NOT_FOUND",
    )
    before = fingerprint(engine)
    receipt = _post(client, engine, target_id, command)
    after_ack = fingerprint(engine)
    assert after_ack["platform_incidents"] == before["platform_incidents"]
    assert (
        after_ack["platform_incident_events"]["count"]
        == before["platform_incident_events"]["count"] + 1
    )
    assert receipt["version"] == 2
    assert _post(client, engine, target_id, command) == receipt
    assert fingerprint(engine) == after_ack
    _post(
        client,
        engine,
        target_id,
        command | {"request_id": str(uuid4())},
        status=409,
        code="INCIDENT_HEAD_CHANGED",
    )
    _post(
        client,
        engine,
        target_id,
        command | {"expected_event_id": receipt["event_id"]},
        status=409,
        code="INCIDENT_REQUEST_CONFLICT",
    )

    progress["stage"] = "acknowledgement-keeps-current-open-source"
    all_now = _get(client, engine, scope="fixture", status="all")
    all_tail = _get(client, engine, scope="fixture", status="all", cursor=all_now["next_cursor"])
    acknowledged = next(
        row for row in all_now["items"] + all_tail["items"] if row["incident_id"] == target_id
    )
    assert acknowledged["state"] == "open"
    assert acknowledged["snapshot"] == target["snapshot"]
    assert acknowledged["acknowledgement"]["acknowledged_event_id"] == target["event_id"]
    assert all_now["counts"]["acknowledged"] == 1 and all_now["counts"]["open"] == 22
    fresh = _get(client, engine, scope="fixture")
    assert fresh["filtered_count"] == 21 and fresh["counts"]["unacknowledged"] == 21
    assert target_id not in {row["incident_id"] for row in fresh["items"]}

    progress["stage"] = "immutable-pagination-after-ack-and-new-observation"
    changed_number = next(number for number in range(100, 121) if ids[number] != target_id)
    now = datetime.now(UTC)
    changed = _task_finding(changed_number, now - timedelta(seconds=1), attempt=2)
    appended = _append(store, engine, changed, now)
    assert appended is not None and appended.ordinal == 2
    old_last = _get(client, engine, scope="fixture", cursor=first["next_cursor"])
    assert old_last == original_last
    refreshed = _get(client, engine, scope="fixture", status="all")
    refreshed_tail = _get(
        client, engine, scope="fixture", status="all", cursor=refreshed["next_cursor"]
    )
    refreshed_rows = refreshed["items"] + refreshed_tail["items"]
    assert refreshed["watermark"] > first["watermark"]
    changed_row = next(row for row in refreshed_rows if row["incident_id"] == ids[changed_number])
    assert changed_row["event_id"] == appended.id and changed_row["version"] == 2
    assert any(row["event_id"] == saved[changed_number].id for row in initial_rows)

    progress["stage"] = "fixture-actual-identity-http-refusal"
    baseline = fingerprint(engine)
    original_url = engine.url
    try:
        engine.url = engine.url.set(database="laicai_preview")
        with _sql_phase(engine, "get"):
            response = client.get(PATH, params={"scope": "fixture"})
        assert response.status_code == 403 and response.headers["cache-control"] == "no-store"
        assert response.json()["detail"]["code"] == "INCIDENTS_FIXTURE_ISOLATION_REQUIRED"
        _post(
            client,
            engine,
            target_id,
            command,
            status=403,
            code="INCIDENTS_FIXTURE_ISOLATION_REQUIRED",
        )
    finally:
        engine.url = original_url
    assert fingerprint(engine) == baseline

    progress["stage"] = "http-invalid-query-and-no-business-mutation"
    baseline = fingerprint(engine)
    with _sql_phase(engine, "get") as calls:
        for params, status in (
            ({"scope": "fixture", "private": PRIVATE}, 400),
            ({"scope": PRIVATE}, 422),
            ({"scope": "fixture", "cursor": PRIVATE}, 400),
        ):
            response = client.get(PATH, params=params)
            assert (
                response.status_code == status and response.headers["cache-control"] == "no-store"
            )
            assert PRIVATE not in response.text and set(response.json()) == {"detail"}
        for method in (client.post, client.put, client.patch, client.delete):
            assert method(PATH).status_code == 405
        assert calls == []
    assert fingerprint(engine) == baseline
    with Session(engine) as session:
        for table in (
            "simulation_accounts",
            "simulation_facts",
            "simulation_commands",
            "decision_receipts",
        ):
            assert session.scalar(text(f"SELECT count(*) FROM {table}")) == 0


def _acceptance(monkeypatch, progress):
    source = create_database_engine(_source_settings())
    try:
        _actual_identity(source)
        original = fingerprint(source)
        try:
            with isolated_process_database(_source_settings()) as lease:
                engine = create_database_engine(lease.settings)
                try:
                    progress["stage"] = "owned-migrated-identity"
                    _actual_identity(engine)
                    assert database_health(engine).status == "ready"
                    findings, saved = _seed(engine)
                    baseline = fingerprint(engine)
                    settings = lease.settings.model_copy(update={"incident_monitor_enabled": False})
                    assert settings.incident_monitor_enabled is False
                    with monkeypatch.context() as patch:
                        patch.setattr(main, "create_database_engine", lambda _settings: engine)
                        with TestClient(
                            main.create_app(settings), base_url=ORIGIN, client=("127.0.0.1", 50000)
                        ) as client:
                            _http_checks(client, engine, findings, saved, progress)
                    progress["stage"] = "owned-business-history-preservation"
                    _business_preserved(baseline, fingerprint(engine))
                finally:
                    engine.dispose()
        finally:
            previous = progress["stage"]
            progress["stage"] = "source-history-preservation"
            assert fingerprint(source) == original
            progress["stage"] = previous
    finally:
        source.dispose()


def test_real_incident_http_read_acknowledgement_and_fixed_history(monkeypatch):
    progress = {"stage": "source-isolation-guard"}
    failed_stage = None
    try:
        _acceptance(monkeypatch, progress)
    except Exception:
        failed_stage = progress["stage"]
    if failed_stage is not None:
        pytest.fail("INCIDENTS_HTTP_ACCEPTANCE_FAILED: " + failed_stage, pytrace=False)
