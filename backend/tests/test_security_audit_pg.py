"""Four opted-in owned PG/ASGI cases, never a TCP server or source/Worker.

The private admin URL is a strict logical placeholder. Only the reviewed lease
helper connects to postgres and its own newly marked random database. Default
collection/skips do not create artifacts or inspect any retained database.
"""

import hashlib
import json
import os
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from pydantic import SecretStr
from restore_test_support import fingerprint
from sqlalchemy import insert, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from laicai.market.watchlist_routes import router as watchlist_router
from laicai.platform import security_audit_pages as pages
from laicai.platform import security_audit_store as store
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response
from laicai.platform.security_audit_contract import Event, Record, record_id
from laicai.platform.security_audit_models import SecurityAuditEvent as AuditRow
from laicai.platform.security_audit_routes import router as audit_router

FLAGS = ("LAICAI_SECURITY_AUDIT_PG", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN_ENV = "LAICAI_SECURITY_AUDIT_TEST_ADMIN_URL"
ADMIN_PLACEHOLDER = "laicai_test_security_audit_admin"
TABLE = "platform_security_audit_events"
ROOT = Path(__file__).resolve().parents[2]
PRIVATE = "PRIVATE_SECURITY_AUDIT_REQUEST_TEXT"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit security audit PG and owned TEST isolation flags required",
    ),
]


def _settings():
    try:
        value = make_url(os.environ.get(ADMIN_ENV, ""))
        valid = (
            value.drivername == "postgresql+psycopg"
            and (value.host, value.port, value.username, value.database)
            == ("127.0.0.1", 15432, "laicai", ADMIN_PLACEHOLDER)
            and not value.query
            and bool(value.password)
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("SECURITY_AUDIT_TEST_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(os.environ[ADMIN_ENV]), static_dir=None)


@contextmanager
def _safe_pg():
    try:
        yield
    except (DBAPIError, psycopg.Error):
        raise RuntimeError("SECURITY_AUDIT_TEST_DATABASE_OPERATION_FAILED") from None


def _write_json(path, value):
    with path.open("x", encoding="utf-8") as target:
        json.dump(value, target, ensure_ascii=False, sort_keys=True, indent=2)


def _fingerprint(engine):
    with engine.connect() as connection:
        return fingerprint(connection.connection.driver_connection)


@pytest.fixture
def audit_env(record_property):
    output = ROOT / "artifacts" / ("security-audit-pg-" + uuid4().hex)
    output.mkdir(exist_ok=False)
    record_property("artifact_directory", str(output))
    descriptor = {}
    with _safe_pg(), isolated_process_database(_settings()) as lease:
        engine = create_database_engine(lease.settings)
        try:
            with engine.connect() as connection:
                descriptor.update(
                    dict(
                        connection.execute(
                            text(
                                "SELECT current_database() AS database,d.oid,"
                                "d.datdba::bigint AS owner,"
                                "shobj_description(d.oid,'pg_database') AS marker "
                                "FROM pg_database d WHERE d.datname=current_database()"
                            )
                        )
                        .mappings()
                        .one()
                    )
                )
                descriptor["schema_revision"] = connection.scalar(
                    text("SELECT version_num FROM public.alembic_version")
                )
                descriptor["table_count"] = connection.scalar(
                    text("SELECT count(*) FROM pg_tables WHERE schemaname='public'")
                )
                descriptor["protection_count"] = connection.scalar(
                    text(
                        "SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
                        "JOIN pg_namespace n ON n.oid=c.relnamespace "
                        "WHERE n.nspname='public' AND NOT t.tgisinternal"
                    )
                )
                descriptor["sequence_count"] = connection.scalar(
                    text("SELECT count(*) FROM pg_sequences WHERE schemaname='public'")
                )
                assert descriptor["database"] == lease.name
                assert descriptor["schema_revision"] == SCHEMA_REVISION == "0046_forward_simulation"
                assert (
                    descriptor["table_count"],
                    descriptor["protection_count"],
                    descriptor["sequence_count"],
                ) == (69, 106, 13)
                assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
            _write_json(output / "resource.json", descriptor)
            _write_json(output / "fingerprint-initial.json", _fingerprint(engine))
            yield SimpleNamespace(
                engine=engine,
                output=output,
                lease=lease,
                fixture_time=datetime.now(UTC) - timedelta(hours=1),
            )
            _write_json(output / "fingerprint-final.json", _fingerprint(engine))
        finally:
            engine.dispose()
    descriptor["owned_database_cleanup_confirmed"] = True
    _write_json(output / "cleanup.json", descriptor)


def _event(env, *, occurrence=None, reason="WRITE_HOST_REJECTED", seconds=0):
    return Event(
        contract="platform-security-audit-event/v1",
        occurrence_id=occurrence or uuid4().hex,
        actor="unidentified_request",
        action="write_rejected",
        object_kind="local_write_boundary",
        object_id=None,
        before_version=None,
        after_version=None,
        reason=reason,
        occurred_at=env.fixture_time + timedelta(seconds=seconds),
    )


def _append(env, value, *, recorded_at=None):
    return store.persist_event(env.engine, value, recorded_at=recorded_at or value.occurred_at)


def _rows(env):
    with Session(env.engine, autoflush=False) as session:
        return [
            store.record_from_row(row)
            for row in session.scalars(select(AuditRow).order_by(AuditRow.ordinal))
        ]


def _only_audit_changed(before, after):
    assert len(before) == len(after) == 70  # 69 tables and the full schema/sequence witness.
    assert set(before) == set(after)
    assert {name for name in before if before[name] != after[name]} == {TABLE}


def _lock(session):
    session.execute(
        text("SELECT pg_advisory_xact_lock(:class_id,:object_id)"),
        {"class_id": store.LOCK_KEY[0], "object_id": store.LOCK_KEY[1]},
    )


def _row_values(value):
    return {
        "id": value.id,
        "ordinal": value.ordinal,
        "previous_id": value.previous_id,
        "occurrence_id": value.event.occurrence_id,
        "occurred_at": value.event.occurred_at,
        "recorded_at": value.recorded_at,
        "payload": value.event.model_dump(mode="json"),
    }


def test_current_schema_append_idempotency_rollback_and_timezone(audit_env):
    env = audit_env
    before = _fingerprint(env.engine)
    assert _rows(env) == []
    value = _event(env)
    original = _append(env, value)
    after_first = _fingerprint(env.engine)
    _only_audit_changed(before, after_first)
    assert original.ordinal == 1 and original.previous_id is None
    assert _append(env, value, recorded_at=value.occurred_at + timedelta(seconds=10)) == original
    assert _fingerprint(env.engine) == after_first
    with pytest.raises(store.AuditError) as raised:
        _append(env, value.model_copy(update={"reason": "WRITE_ORIGIN_REJECTED"}))
    assert raised.value.code == "SECURITY_AUDIT_IDEMPOTENCY_CONFLICT"
    assert _fingerprint(env.engine) == after_first

    pending = _event(env, seconds=1)
    with Session(env.engine, autoflush=False) as session:
        result = store.append_event(session, pending, recorded_at=pending.occurred_at)
        assert result.ordinal == 2 and result.previous_id == original.id
        session.rollback()
    assert _fingerprint(env.engine) == after_first
    final = _append(env, pending)
    assert final.ordinal == 2 and final.previous_id == original.id
    with Session(env.engine, autoflush=False) as session, session.begin():
        session.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
        raw = session.get(AuditRow, original.id)
        assert raw.occurred_at.utcoffset() == timedelta(hours=8)
        assert raw.recorded_at.utcoffset() == timedelta(hours=8)
        assert store.record_from_row(raw) == original
    assert _rows(env) == [original, final]
    _only_audit_changed(before, _fingerprint(env.engine))


def test_database_insert_guards_and_immutable_history(audit_env):
    env = audit_env
    first = _append(env, _event(env))
    before = _fingerprint(env.engine)
    value = _event(env, seconds=1)
    next_record = Record(
        contract="platform-security-audit-record/v1",
        id=record_id(2, first.id, value, value.occurred_at),
        ordinal=2,
        previous_id=first.id,
        event=value,
        recorded_at=value.occurred_at,
    )
    valid = _row_values(next_record)
    with pytest.raises(DBAPIError), Session(env.engine) as session, session.begin():
        session.execute(insert(AuditRow).values(**valid))  # No append lock, even valid fields.
    bad = []
    for field, replacement in (
        ("actor", "identified_attacker"),
        ("action", "attack_detected"),
        ("object_kind", "account"),
        ("reason", "REQUEST_VALIDATION_FAILED"),
        ("object_id", "f" * 64),
        ("before_version", 0),
        ("after_version", False),
        ("occurrence_id", "f" * 32),
        ("occurred_at", "2026-02-30T00:00:00+00:00"),
        ("occurred_at", "2026-10-24T00:00:00.1234567Z"),
        ("occurred_at", "2026-10-24T08:00:00+08:00"),
        ("occurred_at", True),
        ("body", PRIVATE),
    ):
        row = deepcopy(valid)
        row["payload"][field] = replacement
        bad.append(row)
    row = deepcopy(valid)
    del row["payload"]["object_id"]
    bad.append(row)
    for field, replacement in (
        ("id", "z" * 64),
        ("ordinal", 3),
        ("previous_id", "f" * 64),
        ("recorded_at", first.recorded_at - timedelta(seconds=1)),
        ("occurrence_id", first.event.occurrence_id),
    ):
        bad.append({**deepcopy(valid), field: replacement})
    with Session(env.engine) as session, session.begin():
        _lock(session)
        for row in bad:
            with pytest.raises(DBAPIError), session.begin_nested():
                session.execute(insert(AuditRow).values(**row))
        for statement in (
            f"UPDATE {TABLE} SET recorded_at = recorded_at",
            f"UPDATE {TABLE} SET payload = payload",
            f"DELETE FROM {TABLE}",
            f"TRUNCATE {TABLE}",
        ):
            with pytest.raises(DBAPIError), session.begin_nested():
                session.execute(text(statement))
        # DB validates shape/chain, while application readers independently admit
        # hashes. A well-shaped counterfeit hash must never revive an older head.
        with session.begin_nested() as provisional:
            forged = {**valid, "id": "f" * 64}
            session.execute(insert(AuditRow).values(**forged))
            with pytest.raises(store.AuditError):
                store.record_from_row(session.get(AuditRow, "f" * 64))
            with pytest.raises(store.AuditError):
                pages.read_page(
                    session,
                    limit=20,
                    cursor=None,
                    now=datetime.now(UTC),
                    database=store.database_identity(session),
                )
            provisional.rollback()
    assert _fingerprint(env.engine) == before

    path = ROOT / "backend/migrations/versions/0043_security_audit.py"
    spec = spec_from_file_location("owned_security_audit_migration", path)
    migration = module_from_spec(spec)
    spec.loader.exec_module(migration)
    with pytest.raises(DBAPIError), env.engine.begin() as connection:
        migration.op = Operations(MigrationContext.configure(connection))
        migration.downgrade()  # Nonempty append-only history must refuse deletion.
    assert _fingerprint(env.engine) == before


def test_append_lock_serializes_and_rollback_leaves_no_gap(audit_env):
    env = audit_env
    before = _fingerprint(env.engine)
    first = _event(env)
    second = _event(env, seconds=1)
    with Session(env.engine, autoflush=False) as owner:
        uncommitted = store.append_event(owner, first, recorded_at=first.occurred_at)
        assert uncommitted.ordinal == 1
        with pytest.raises(store.AuditError):
            with Session(env.engine, autoflush=False) as contender, contender.begin():
                contender.execute(text("SET LOCAL lock_timeout = '250ms'"))
                contender.execute(text("SET LOCAL statement_timeout = '1500ms'"))
                store.append_event(contender, second, recorded_at=second.occurred_at)
        owner.rollback()
    assert _fingerprint(env.engine) == before
    committed = _append(env, second)
    assert committed.ordinal == 1 and committed.previous_id is None
    assert _rows(env) == [committed]
    _only_audit_changed(before, _fingerprint(env.engine))


def _response_file(output, name, response):
    raw = response.content
    with (output / name).open("xb") as target:
        target.write(raw)
    return {
        "path": name,
        "status": response.status_code,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "cache_control": response.headers.get("cache-control"),
    }


def test_real_guard_capture_and_twenty_row_readonly_pagination(audit_env):
    env = audit_env
    initial = _fingerprint(env.engine)
    for index in range(21):
        _append(env, _event(env, seconds=index))
    app = FastAPI()
    app.state.engine = env.engine
    app.add_middleware(HttpSafetyMiddleware)
    app.add_exception_handler(RequestValidationError, validation_error_response)
    app.include_router(watchlist_router, prefix="/api/v1")
    app.include_router(audit_router, prefix="/api/v1")
    evidence = []
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        cases = (
            (
                {"Host": "outside.invalid", "Origin": "http://outside.invalid"},
                "WRITE_HOST_REJECTED",
            ),
            ({"Sec-Fetch-Site": "cross-site"}, "CROSS_SITE_WRITE_REJECTED"),
            ({"Origin": "https://outside.invalid"}, "WRITE_ORIGIN_REJECTED"),
        )
        occurrences = []
        for index, (headers, reason) in enumerate(cases, 1):
            response = client.put(
                "/api/v1/watchlist/XSHG:510300",
                headers={"Authorization": PRIVATE, "X-Request-ID": PRIVATE, **headers},
                content=PRIVATE,
            )
            evidence.append(_response_file(env.output, f"guard-{index}.json", response))
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "ORIGIN_NOT_ALLOWED"
            assert response.headers["X-Laicai-Security-Audit-Status"] == "recorded"
            occurrence = response.headers["X-Laicai-Security-Audit-ID"]
            occurrences.append(occurrence)
            newest = _rows(env)[-1]
            assert newest.event.occurrence_id == occurrence and newest.event.reason == reason
            assert newest.event.actor == "unidentified_request"
            assert (
                newest.event.object_id
                is newest.event.before_version
                is newest.event.after_version
                is None
            )
        assert len(set(occurrences)) == 3
        assert len(_rows(env)) == 24
        _only_audit_changed(initial, _fingerprint(env.engine))
        before_get = _fingerprint(env.engine)
        _write_json(env.output / "fingerprint-before-get.json", before_get)
        first_response = client.get("/api/v1/system/security-audit", params={"limit": 20})
        evidence.append(_response_file(env.output, "page-1.json", first_response))
        assert first_response.status_code == 200
        first = pages.Page.model_validate(first_response.json())
        assert len(first.items) == 20 and first.has_more
        assert first.watermark.ordinal == 24 and first.verification == "page_and_anchor"
        second_response = client.get(
            "/api/v1/system/security-audit", params={"limit": 20, "cursor": first.next_cursor}
        )
        evidence.append(_response_file(env.output, "page-2.json", second_response))
        assert second_response.status_code == 200
        second = pages.Page.model_validate(second_response.json())
        assert len(second.items) == 4 and not second.has_more and second.next_cursor is None
        assert second.watermark == first.watermark and second.snapshot_at == first.snapshot_at
        combined = first.items + second.items
        assert [value.ordinal for value in combined] == list(range(24, 0, -1))
        assert list(reversed(combined)) == _rows(env)
        assert PRIVATE not in first_response.text + second_response.text
        assert all(item["cache_control"] == "no-store" for item in evidence)
        invalid = client.get("/api/v1/system/security-audit", params={"limit": 0})
        assert invalid.status_code == 422
        after_get = _fingerprint(env.engine)
        _write_json(env.output / "fingerprint-after-get.json", after_get)
        assert after_get == before_get
    _write_json(env.output / "responses.json", evidence)
    _write_json(
        env.output / "checks.json",
        {
            "contract": "security-audit-pg-checks/v1",
            "transport": "in_process_asgi_not_tcp",
            "guard_denials": 3,
            "page_counts": [20, 4],
            "watermark": 24,
            "get_full_fingerprint_unchanged": True,
        },
    )
