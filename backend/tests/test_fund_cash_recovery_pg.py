"""Opted-in owned PostgreSQL/real guard transactions, synthetic source and clocks.

The seventh case adds an in-process ASGI GET, never a TCP API or Worker.
No source child, financial permission or retained database is used. The runtime's
exact normal lease, guard and journal writer are exercised with synthetic clocks.
"""

import hashlib
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from accept_account_matrix import fingerprint
from current_worker_restore_checks import snapshot as protected_fingerprint
from fastapi import FastAPI
from fastapi.testclient import TestClient
from process_database_support import isolated_process_database
from sqlalchemy import event, select, text
from sqlalchemy.engine import RootTransaction
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session
from test_fund_cash_source_contract import changed_clock
from test_fund_cash_source_pg import _settings
from test_sse_fund_cash_collection import NOW, bundle
from test_task_source_capture_pg import _safe_pg

from laicai.market import fund_cash_recovery as recovery
from laicai.market import fund_cash_recovery_contract as recovery_contract
from laicai.market import fund_cash_recovery_store as journal
from laicai.market import fund_cash_refresh as refresh
from laicai.market import fund_cash_refresh_read as refresh_read
from laicai.market import fund_cash_sources as storage
from laicai.market.fund_cash_recovery_contract import RecoveryRejected
from laicai.market.fund_cash_recovery_models import FundCashRecoveryEvent as Event
from laicai.market.fund_cash_refresh_contract import KEYS, RefreshStatusV2, decode_record
from laicai.market.providers import _fund_cash_process_guard as guards
from laicai.market.providers import sse_fund_cash_collection as provider
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.models import PlatformMetadata

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LAICAI_FUND_CASH_RECOVERY_PG") != "1"
        or os.environ.get("LAICAI_E2E_DATABASE_ISOLATED") != "1",
        reason="Explicit recovery and owned TEST isolation required",
    ),
]


@pytest.fixture
def env(monkeypatch, record_property):
    output = (
        Path(__file__).resolve().parents[2] / "artifacts" / ("fund-cash-recovery-pg-" + uuid4().hex)
    )
    output.mkdir(exist_ok=False)
    guard_root = output / "guards"
    guard_root.mkdir()
    monkeypatch.setenv("LAICAI_FUND_CASH_GUARD_DIR", str(guard_root))
    monkeypatch.setattr(provider, "_QUARANTINE", None)
    record_property("artifact_directory", str(output))
    descriptor = {}
    with _safe_pg(), isolated_process_database(_settings()) as lease:
        engine = create_database_engine(lease.settings)
        value = SimpleNamespace(engine=engine, now=NOW, calls=0, root=guard_root, output=output)
        monkeypatch.setattr(refresh, "utc_now", lambda: value.now)
        monkeypatch.setattr(recovery, "utc_now", lambda: value.now)
        monkeypatch.setattr(storage, "utc_now", lambda: value.now)
        try:
            with engine.connect() as connection:
                name, oid = connection.execute(
                    text(
                        "SELECT current_database(),oid FROM pg_database "
                        "WHERE datname=current_database()"
                    )
                ).one()
                assert (
                    connection.scalar(text("SELECT version_num FROM alembic_version"))
                    == SCHEMA_REVISION
                )
                descriptor.update(database=name, oid=oid, schema_revision=SCHEMA_REVISION)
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
                assert (
                    descriptor["table_count"],
                    descriptor["protection_count"],
                    descriptor["sequence_count"],
                ) == (69, 106, 13)
            with (output / "resource.json").open("x", encoding="utf-8") as target:
                json.dump(descriptor, target, sort_keys=True)
            yield value
        finally:
            engine.dispose()
    descriptor["owned_database_cleanup_confirmed"] = True
    with (output / "cleanup.json").open("x", encoding="utf-8") as target:
        json.dump(descriptor, target, sort_keys=True)


def _record(env):
    with Session(env.engine, autoflush=False) as session:
        return decode_record(
            dict(
                session.execute(
                    select(PlatformMetadata.key, PlatformMetadata.value).where(
                        PlatformMetadata.key.in_(KEYS)
                    )
                ).all()
            )
        )


def _journal(env):
    with Session(env.engine, autoflush=False) as session:
        return journal.load_state(session, now=env.now)


def _interrupted(env):
    def stop_before_source():
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        refresh.sweep(env.engine, now=env.now, collect=stop_before_source)
    assert _record(env).outcome == "in_progress"
    assert _journal(env).ordinal == 1


def _permit(env):
    preview = recovery.preview(env.engine, now=env.now)
    identifier = uuid4().hex
    output = recovery.apply(
        env.engine, token=preview["preview"]["token"], request_id=identifier, now=env.now
    )
    assert output["status"] == "rearmed"
    return identifier, output


def _collect(env):
    env.calls += 1
    value = changed_clock(bundle(), seconds=int((env.now - NOW).total_seconds()) + 1)
    env.now += timedelta(seconds=4)
    return value


def test_rearm_does_not_rewrite_pending_and_due_consumes_once_before_collection(env):
    _interrupted(env)
    original, before = _record(env), fingerprint(env.engine)
    request, output = _permit(env)
    assert _record(env) == original
    after = fingerprint(env.engine)
    assert {name for name in before if before[name] != after[name]} == {"fund_cash_recovery_events"}
    assert recovery.result(env.engine, request_id=request, now=env.now) == output
    assert fingerprint(env.engine) == after
    assert refresh.sweep(env.engine, now=env.now, collect=lambda: pytest.fail("EARLY_SOURCE")) == {
        "status": "not_due"
    }
    assert fingerprint(env.engine) == after
    env.now = journal.contract._moment(output["rearm"]["next_attempt_at"])
    assert (
        refresh.sweep(env.engine, now=env.now, collect=lambda: _collect(env))["status"]
        == "published"
    )
    saved, current = _record(env), _journal(env)
    assert saved.attempt > original.attempt and current.ordinal == 4 and current.rearm is None
    with Session(env.engine, autoflush=False) as session:
        request_state = journal.find_request_state(session, request_id=request, now=env.now)
        assert request_state.consumed is not None
        assert request_state.new_started.attempt_id == current.started.attempt_id
    assert recovery.result(env.engine, request_id=request, now=env.now) == output
    final = fingerprint(env.engine)
    assert refresh.sweep(
        env.engine, now=env.now, collect=lambda: pytest.fail("REPEATED_SOURCE")
    ) == {"status": "not_due"}
    assert fingerprint(env.engine) == final and env.calls == 1


def test_guard_busy_and_expired_preview_never_append_a_permit(env):
    _interrupted(env)
    state = _journal(env)
    held = guards.probe_guard(env.root, state.started.guard.model_dump(mode="json"))
    before = fingerprint(env.engine)
    try:
        with pytest.raises(guards.GuardRejected):
            recovery.preview(env.engine, now=env.now)
    finally:
        held.close()
    assert fingerprint(env.engine) == before
    preview = recovery.preview(env.engine, now=env.now)
    env.now += timedelta(seconds=60)
    with pytest.raises(RecoveryRejected):
        recovery.apply(
            env.engine, token=preview["preview"]["token"], request_id=uuid4().hex, now=env.now
        )
    assert fingerprint(env.engine) == before


def test_unknown_apply_commit_is_resolved_by_original_request_read_without_mutation(
    env, monkeypatch
):
    _interrupted(env)
    preview = recovery.preview(env.engine, now=env.now)
    request, original = uuid4().hex, RootTransaction.commit
    armed = [False]

    def detect(_connection, _cursor, statement, *_args):
        if statement.lstrip().startswith("INSERT INTO fund_cash_recovery_events"):
            armed[0] = True

    def commit(transaction):
        original(transaction)
        if armed[0]:
            armed[0] = False
            raise RuntimeError("SYNTHETIC_COMMIT_ACK_LOST")

    event.listen(env.engine, "before_cursor_execute", detect)
    monkeypatch.setattr(RootTransaction, "commit", commit)
    try:
        with pytest.raises(RuntimeError, match="SYNTHETIC_COMMIT_ACK_LOST"):
            recovery.apply(
                env.engine, token=preview["preview"]["token"], request_id=request, now=env.now
            )
    finally:
        event.remove(env.engine, "before_cursor_execute", detect)
        monkeypatch.setattr(RootTransaction, "commit", original)
    before = fingerprint(env.engine)
    output = recovery.result(env.engine, request_id=request, now=env.now)
    assert output["status"] == "rearmed" and output["rearm"]["request_id"] == request
    assert fingerprint(env.engine) == before and _record(env).outcome == "in_progress"


def test_journal_is_immutable_and_session_timezone_does_not_change_identity(env):
    _interrupted(env)
    before, saved = fingerprint(env.engine), _journal(env)
    with env.engine.connect() as connection, connection.begin():
        connection.execute(text("SET LOCAL TIME ZONE 'Asia/Shanghai'"))
        with Session(connection, autoflush=False) as session:
            assert journal.load_state(session, now=env.now) == saved
    for statement in (
        "UPDATE fund_cash_recovery_events SET payload=payload",
        "DELETE FROM fund_cash_recovery_events",
        "TRUNCATE fund_cash_recovery_events",
    ):
        with env.engine.connect() as connection:
            with pytest.raises(DBAPIError):
                connection.execute(text(statement))
            connection.rollback()
    assert fingerprint(env.engine) == before
    with Session(env.engine) as session:
        assert list(session.scalars(select(Event.kind))) == ["started"]


def test_partial_consume_rolls_back_both_journal_events_and_new_pending(env):
    _interrupted(env)
    _request, output = _permit(env)
    env.now = journal.contract._moment(output["rearm"]["next_attempt_at"])
    before = fingerprint(env.engine)

    def fail_new_started(_connection, _cursor, statement, parameters, *_args):
        if (
            statement.lstrip().startswith("INSERT INTO fund_cash_recovery_events")
            and parameters["kind"] == "started"
        ):
            raise RuntimeError("SYNTHETIC_SECOND_EVENT_REJECTED")

    event.listen(env.engine, "before_cursor_execute", fail_new_started)
    try:
        with pytest.raises(RuntimeError, match="SYNTHETIC_SECOND_EVENT_REJECTED"):
            refresh.sweep(env.engine, now=env.now, collect=lambda: pytest.fail("EARLY_SOURCE"))
    finally:
        event.remove(env.engine, "before_cursor_execute", fail_new_started)
    assert fingerprint(env.engine) == before and _journal(env).ordinal == 2
    assert (
        refresh.sweep(env.engine, now=env.now, collect=lambda: _collect(env))["status"]
        == "published"
    )
    assert env.calls == 1 and _journal(env).ordinal == 4


def test_concurrent_apply_can_commit_only_one_permit(env):
    _interrupted(env)
    preview = recovery.preview(env.engine, now=env.now)

    def apply_one(_index):
        try:
            return recovery.apply(
                env.engine,
                token=preview["preview"]["token"],
                request_id=uuid4().hex,
                now=env.now,
            )["status"]
        except RecoveryRejected:
            return "rejected"

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(apply_one, range(2)))
    assert sorted(outcomes) in (["busy", "rearmed"], ["rearmed", "rejected"])
    assert _journal(env).ordinal == 2 and _record(env).outcome == "in_progress"


def _save_new(path, value):
    with path.open("x", encoding="utf-8") as target:
        json.dump(value, target, sort_keys=True, allow_nan=False)


def _read_asgi_stage(env, monkeypatch, phase, *, enabled=True):
    directory = env.output / phase
    directory.mkdir(exist_ok=False)
    before = protected_fingerprint(env.engine)
    _save_new(directory / "before.json", before)
    witnesses, statements = [], []

    def sql_guard(connection, _cursor, statement, _parameters, *_args):
        sql = " ".join(statement.upper().split())
        assert sql.startswith(("SELECT ", "SHOW ")) or sql == "SET TRANSACTION READ ONLY"
        assert not any(item in sql for item in ("FOR UPDATE", "FOR SHARE", "PG_ADVISORY"))
        statements.append(sql)
        if (
            sql.startswith("SELECT ")
            and not sql.startswith("SELECT TO_REGCLASS(")
            and sql != "SELECT VALUE FROM PLATFORM_METADATA WHERE KEY = 'QUEUE_SCHEMA_VERSION'"
            and ("FUND_CASH_" in sql or "PLATFORM_METADATA" in sql)
        ):
            read_only = connection.exec_driver_sql("SHOW transaction_read_only").scalar_one()
            isolation = connection.exec_driver_sql("SHOW transaction_isolation").scalar_one()
            witnesses.append(dict(sql=sql, read_only=read_only, isolation=isolation))
            assert (read_only, isolation) == ("on", "repeatable read")

    def forbidden(*_args, **_kwargs):
        pytest.fail("ASGI_GET_CANNOT_COLLECT_PROVE_GUARDS_OR_WRITE")

    app = FastAPI()
    app.state.engine = env.engine
    app.state.settings = SimpleNamespace(fund_cash_sources_enabled=enabled)
    app.include_router(refresh_read.router, prefix="/api/v1")
    event.listen(env.engine, "before_cursor_execute", sql_guard)
    try:
        with monkeypatch.context() as scoped:
            for name in ("preview", "apply", "prepare_attempt"):
                scoped.setattr(recovery, name, forbidden)
            for name in ("preview", "apply", "consume_gate"):
                scoped.setattr(recovery_contract, name, forbidden)
            for name in ("create_guard", "probe_guard"):
                scoped.setattr(guards, name, forbidden)
            for name in ("append_started", "append_rearm", "append_consumed"):
                scoped.setattr(journal, name, forbidden)
            for name in ("publish", "collect_and_publish"):
                scoped.setattr(storage, name, forbidden)
            scoped.setattr(provider, "collect_bounded", forbidden)
            scoped.setattr(refresh, "sweep", forbidden)
            with TestClient(app) as client:
                response = client.get("/api/v1/instruments/XSHG:510300/fund-cash-refresh")
    finally:
        event.remove(env.engine, "before_cursor_execute", sql_guard)
    raw = response.content
    with (directory / "response.body").open("xb") as target:
        target.write(raw)
    headers = [
        [name.decode("latin-1"), value.decode("latin-1")] for name, value in response.headers.raw
    ]
    _save_new(directory / "response-headers.json", headers)
    after = protected_fingerprint(env.engine)
    _save_new(directory / "after.json", after)
    _save_new(directory / "sql-witnesses.json", dict(statements=statements, reads=witnesses))
    descriptor = dict(
        contract="fund-cash-recovery-asgi-stage/v1",
        phase=phase,
        synthetic_checked_at=env.now.isoformat(),
        collection_enabled=enabled,
        transport="in-process-asgi",
        tcp=False,
        worker=False,
        source_child=False,
        status_code=response.status_code,
        body_bytes=len(raw),
        body_sha256=hashlib.sha256(raw).hexdigest(),
        complete_database_fingerprint_unchanged=before == after,
        read_witness_count=len(witnesses),
    )
    _save_new(directory / "stage.json", descriptor)
    # Original body bytes are already saved before any semantic success claim.
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert before == after and witnesses
    assert 0 < len(raw) <= 16384
    assert env.engine.url.database.encode() not in raw
    value = RefreshStatusV2.model_validate_json(raw)
    assert value.checked_at == env.now and value.collection_enabled is enabled
    assert len(value.model_dump()) == 17
    return value


def test_v2_asgi_get_keeps_recovery_separate_and_every_database_fingerprint_unchanged(
    env, monkeypatch
):
    empty = _read_asgi_stage(env, monkeypatch, "empty")
    assert empty.state == "not_recorded"
    assert empty.current_attempt_id is empty.recovery is None
    _interrupted(env)
    original, original_started = _record(env), _journal(env).started
    pending = _read_asgi_stage(env, monkeypatch, "pending")
    assert pending.state == "in_progress" and pending.recovery is None
    assert pending.current_attempt_id == original_started.attempt_id
    env.now += timedelta(seconds=90)
    unknown = _read_asgi_stage(env, monkeypatch, "unconfirmed")
    assert unknown.state == "unconfirmed" and unknown.last_finished_at is None
    request, output = _permit(env)
    scheduled = _read_asgi_stage(env, monkeypatch, "scheduled")
    assert _record(env) == original
    assert scheduled.state == "unconfirmed" and scheduled.next_attempt_at is None
    assert scheduled.last_finished_at is None and scheduled.outcome == "in_progress"
    assert scheduled.recovery.state == "scheduled"
    assert scheduled.recovery.request_id == request
    due = journal.contract._moment(output["rearm"]["next_attempt_at"])
    env.now = due - timedelta(microseconds=1)
    disabled = _read_asgi_stage(env, monkeypatch, "disabled-near-next", enabled=False)
    assert disabled.state == "disabled" and disabled.recovery.state == "scheduled"
    assert disabled.expires_at == due and disabled.next_attempt_at is None
    env.now = due
    due_status = _read_asgi_stage(env, monkeypatch, "due")
    assert due_status.state == "unconfirmed" and due_status.recovery.state == "due"
    assert due_status.expires_at == due + timedelta(seconds=60)
    assert _record(env) == original
    assert (
        refresh.sweep(env.engine, now=env.now, collect=lambda: _collect(env))["status"]
        == "published"
    )
    saved, new_started = _record(env), _journal(env).started
    consumed = _read_asgi_stage(env, monkeypatch, "consumed-success")
    assert consumed.outcome == "published" and consumed.state == "scheduled"
    assert consumed.last_attempt_at == due and consumed.last_success_at == saved.success
    assert consumed.current_attempt_id == new_started.attempt_id != original_started.attempt_id
    assert consumed.recovery.state == "consumed" and consumed.recovery.consumed_at == due
    assert consumed.recovery.original_attempt_at == original.attempt
    assert consumed.recovery.new_attempt_id == new_started.attempt_id
    env.now = saved.next_attempt
    assert refresh.sweep(env.engine, now=env.now, collect=lambda: _collect(env))["status"] in {
        "published",
        "unchanged",
    }
    ordinary = _read_asgi_stage(env, monkeypatch, "later-ordinary")
    assert ordinary.current_attempt_id == _journal(env).started.attempt_id
    assert ordinary.current_attempt_id not in {original_started.attempt_id, new_started.attempt_id}
    assert ordinary.recovery == consumed.recovery
    assert ordinary.last_attempt_at > due and env.calls == 2
