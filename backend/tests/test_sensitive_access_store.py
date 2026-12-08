"""Mirror admission and real QueuePool lifecycle with entirely closed DBAPI doubles."""

import asyncio
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest
from sqlalchemy import event as sql_event
from sqlalchemy.orm import Session as RealSession
from test_resume_command_pool_read import closed_engine
from test_sensitive_access_contract import NOW, event, record

from laicai.platform import sensitive_access_store as store
from laicai.platform.sensitive_access_models import SensitiveAccessEvent


def row(value=None):
    value = record() if value is None else value
    return NS(
        id=value.id,
        ordinal=value.ordinal,
        payload=value.event.model_dump(mode="json"),
        occurrence_id=value.event.occurrence_id,
        source_kind=value.event.source_kind,
        occurred_at=value.event.occurred_at,
        recorded_at=value.recorded_at,
    )


def test_complete_row_mirrors_and_SQL_timezone_normalize_without_app_clock_order():
    value = record(ordinal=41, recorded_at=NOW - timedelta(seconds=2))
    saved = row(value)
    from datetime import timezone

    saved.recorded_at = saved.recorded_at.astimezone(timezone(timedelta(hours=8)))
    assert store.record_from_row(saved) == value


@pytest.mark.parametrize(
    "field,value",
    [
        ("id", "f" * 64),
        ("ordinal", True),
        ("ordinal", 2),
        ("occurrence_id", "2" * 32),
        ("source_kind", "original_command"),
        ("occurred_at", NOW + timedelta(microseconds=1)),
        ("recorded_at", NOW + timedelta(microseconds=1)),
        ("occurred_at", NOW.replace(tzinfo=None)),
    ],
)
def test_no_mirror_can_disagree_with_the_full_original_record(field, value):
    saved = row()
    setattr(saved, field, value)
    with pytest.raises(store.SensitiveAccessError):
        store.record_from_row(saved)


def test_detached_event_mutation_is_not_a_cached_validated_result():
    saved = row()
    store.record_from_row(saved)
    saved.payload["context"]["source_fingerprint"] = "c" * 64
    with pytest.raises(store.SensitiveAccessError):
        store.record_from_row(saved)


@pytest.fixture
def admitted_schema(monkeypatch):
    monkeypatch.setattr(store, "SCHEMA_REVISION", store.HEAD)


def closed_write(monkeypatch, *, reset_fails=False, failure=None, stage=None):
    case = closed_engine(failing_phase="access" if reset_fails else None)
    case.phase["value"] = "access"
    logger = getattr(case.engine.pool.logger, "logger", case.engine.pool.logger)
    monkeypatch.setattr(logger, "disabled", True)
    trace = []

    class Session(RealSession):
        def flush(self, objects=None):
            trace.append("flush")
            if stage == "flush":
                raise failure
            # The PostgreSQL seal is tested separately; this double isolates the
            # actual Session/connection/QueuePool commit and return mechanics.
            for saved in list(self.new):
                assert type(saved) is SensitiveAccessEvent
                saved.ordinal, saved.recorded_at = 17, NOW - timedelta(seconds=1)
                saved.id = record(ordinal=17, value=event(), recorded_at=saved.recorded_at).id
                self.expunge(saved)

        def close(self):
            super().close()
            trace.append("session_close")
            if stage == "session_close":
                raise failure

    def identity(session):
        assert session.get_bind().engine is case.engine
        trace.append("identity")
        return "a" * 64

    monkeypatch.setattr(store, "Session", Session)
    monkeypatch.setattr(store, "database_identity", identity)
    if stage == "commit":

        def commit(_connection):
            trace.append("commit_error")
            raise failure

        sql_event.listen(case.engine, "commit", commit)
    try:
        try:
            result = store.persist_event(case.engine, event())
        except BaseException as error:
            result = error
        assert case.engine.pool.checkedout() == 0
        return result, trace, deepcopy(case.observations)
    finally:
        case.engine.dispose()


def test_fresh_connection_transaction_session_and_pool_return_precede_success(
    monkeypatch, admitted_schema
):
    result, trace, observed = closed_write(monkeypatch)
    assert result == record(ordinal=17, recorded_at=NOW - timedelta(seconds=1))
    assert trace == ["identity", "flush", "session_close"]
    assert ("commit", "access") in observed
    assert ("rollback", "access", True) in observed
    assert [entry[2] for entry in observed if entry[0] == "statement"] == [
        "SET LOCAL statement_timeout = '500ms'",
        "SET LOCAL lock_timeout = '100ms'",
    ]


def test_swallowed_reset_after_commit_is_unconfirmed_with_muted_logger(
    monkeypatch, admitted_schema
):
    result, trace, observed = closed_write(monkeypatch, reset_fails=True)
    assert isinstance(result, store.SensitiveAccessError)
    assert trace[-1] == "session_close"
    assert ("commit", "access") in observed and ("swallowed-reset-error", "access") in observed


@pytest.mark.parametrize("stage", ["flush", "commit", "session_close"])
def test_every_uncertain_exit_withholds_record(monkeypatch, admitted_schema, stage):
    result, _, _ = closed_write(
        monkeypatch, stage=stage, failure=RuntimeError("controlled_private")
    )
    assert isinstance(result, store.SensitiveAccessError)
    assert str(result) == "SENSITIVE_ACCESS_UNAVAILABLE"


@pytest.mark.parametrize(
    "failure",
    [store.SensitiveAccessError("PRIMARY_UNKNOWN"), KeyboardInterrupt(), asyncio.CancelledError()],
)
def test_primary_survives_secondary_pool_return_failure(monkeypatch, admitted_schema, failure):
    result, _, observed = closed_write(
        monkeypatch, reset_fails=True, stage="flush", failure=failure
    )
    assert result is failure
    assert ("swallowed-reset-error", "access") in observed


@pytest.mark.parametrize(
    "physical_database,physical_revision",
    [
        ("test_other", store.HEAD),
        ("test_expected", "0049_operation_audit"),
    ],
)
def test_wrong_physical_target_or_schema_is_rejected_before_insert(
    monkeypatch, admitted_schema, physical_database, physical_revision
):
    class Session:
        def get_bind(self):
            return NS(engine=NS(url=NS(database="test_expected")))

        def execute(self, statement):
            assert "SELECT current_database()" in str(statement)
            return NS(
                one=lambda: (physical_database, "role", 123, "127.0.0.1", 15432, physical_revision)
            )

    with pytest.raises(store.SensitiveAccessError):
        store.database_identity(Session())


def test_old_code_or_wrong_startup_schema_cannot_open_a_connection(monkeypatch):
    engine = NS(connect=lambda: pytest.fail("pre-admission must reject before pool or connection"))
    monkeypatch.setattr(store, "SCHEMA_REVISION", "0049_operation_audit")
    with pytest.raises(store.SensitiveAccessError):
        store.persist_event(engine, event())
    monkeypatch.setattr(store, "SCHEMA_REVISION", store.HEAD)
    value = event(
        context={
            "schema_revision": "0049_operation_audit",
            "source_fingerprint": "a" * 64,
            "access_policy_fingerprint": "b" * 64,
        }
    )
    with pytest.raises(store.SensitiveAccessError):
        store.persist_event(engine, value)
