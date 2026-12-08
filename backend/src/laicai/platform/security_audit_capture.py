"""Capture only explicit existing write-origin guard branches, never HTTP status."""

from datetime import UTC, datetime
from uuid import uuid4

from laicai.platform.security_audit_contract import Event, Record
from laicai.platform.security_audit_store import persist_event


def audit_write_rejection(request, reason):
    """Never grant the rejected operation or claim an uncertain audit committed.

    Called by the existing synchronous dependency, not a detached background
    task. The event deliberately identifies neither a person nor an uninspected
    business object. The caller retains its original 403/body.
    """
    occurrence_id = uuid4().hex
    headers = {
        "Cache-Control": "no-store",
        "X-Laicai-Security-Audit-ID": occurrence_id,
        "X-Laicai-Security-Audit-Status": "unconfirmed",
    }
    try:
        event = Event(
            contract="platform-security-audit-event/v1",
            occurrence_id=occurrence_id,
            actor="unidentified_request",
            action="write_rejected",
            object_kind="local_write_boundary",
            object_id=None,
            before_version=None,
            after_version=None,
            reason=reason,
            occurred_at=datetime.now(UTC),
        )
        engine = getattr(request.app.state, "engine", None)
        if engine is None:
            return headers
        result = Record.model_validate(persist_event(engine, event, recorded_at=datetime.now(UTC)))
        if result.event != event:
            return headers
        headers["X-Laicai-Security-Audit-Status"] = "recorded"
    except Exception:
        # No raw exception, request headers/body, path, client address or DSN.
        # In particular, do not infer rollback from a failed commit/Session exit.
        pass
    return headers
