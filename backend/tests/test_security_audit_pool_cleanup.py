"""Actual QueuePool counterexamples with closed DBAPI doubles and no server."""

import asyncio
import logging
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from test_resume_command_pool_read import closed_engine

from laicai.platform import security_audit_capture as capture
from laicai.platform import security_audit_store as store
from laicai.platform.security_audit_contract import Event, Record, record_id

NOW = datetime(2026, 10, 27, 2, 3, 4, tzinfo=UTC)


def event():
    return Event(
        contract="platform-security-audit-event/v1",
        occurrence_id="1" * 32,
        actor="unidentified_request",
        action="write_rejected",
        object_kind="local_write_boundary",
        object_id=None,
        before_version=None,
        after_version=None,
        reason="WRITE_ORIGIN_REJECTED",
        occurred_at=NOW,
    )


def closed_record(value, *, recorded_at):
    return Record(
        contract="platform-security-audit-record/v1",
        ordinal=1,
        previous_id=None,
        id=record_id(1, None, value, recorded_at),
        event=value,
        recorded_at=recorded_at,
    )


@pytest.mark.parametrize("muted", [None, "pool", "manager"])
@pytest.mark.parametrize("failing", [False, True])
def test_recorded_requires_original_pool_reset_not_merely_successful_session_exit(
    monkeypatch, muted, failing
):
    case = closed_engine(failing_phase="audit" if failing else None)
    case.phase["value"] = "audit"
    logger = getattr(case.engine.pool.logger, "logger", case.engine.pool.logger)
    previous_disable = logging.root.manager.disable
    if muted == "pool":
        monkeypatch.setattr(logger, "disabled", True)
    elif muted == "manager":
        logging.disable(logging.CRITICAL)
    monkeypatch.setattr(
        store, "append_event", lambda _session, value, **kw: closed_record(value, **kw)
    )
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=case.engine)))
    try:
        headers = capture.audit_write_rejection(request, "WRITE_ORIGIN_REJECTED")
        assert headers["X-Laicai-Security-Audit-Status"] == (
            "unconfirmed" if failing else "recorded"
        )
        assert ("commit", "audit") in case.observations
        assert (("swallowed-reset-error", "audit") in case.observations) is failing
        assert case.engine.pool.checkedout() == 0
    finally:
        logging.disable(previous_disable)
        case.engine.dispose()


@pytest.mark.parametrize(
    "primary",
    [store.AuditError("PRIMARY_UNCONFIRMED"), KeyboardInterrupt(), asyncio.CancelledError()],
)
def test_original_primary_survives_owned_pool_reset_failure(monkeypatch, primary):
    case = closed_engine(failing_phase="audit")
    case.phase["value"] = "audit"
    logger = getattr(case.engine.pool.logger, "logger", case.engine.pool.logger)
    monkeypatch.setattr(logger, "disabled", True)

    def fail(*_args, **_kwargs):
        raise primary

    monkeypatch.setattr(store, "append_event", fail)
    try:
        with pytest.raises(type(primary)) as caught:
            store.persist_event(case.engine, event(), recorded_at=NOW)
        assert caught.value is primary
        assert ("swallowed-reset-error", "audit") in case.observations
    finally:
        case.engine.dispose()
