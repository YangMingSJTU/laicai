"""Independent append-only security observations, never financial permissions."""

import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.pool_read_guard import pool_read_guard
from laicai.platform.security_audit_contract import Event, Record, record_id, utc_clock
from laicai.platform.security_audit_models import SecurityAuditEvent

LOCK_KEY = (91817, 20261024)
MAX_SAFE = 9007199254740991


class AuditError(ValueError):
    def __init__(self, code="SECURITY_AUDIT_STORAGE_UNAVAILABLE", status=503):
        self.code, self.status = code, status
        super().__init__(code)


def database_identity(session):
    """Check the actual configured target before writes; expose only its hash."""
    configured = session.get_bind().engine.url.database
    identity = tuple(
        session.execute(
            text(
                "SELECT current_database(), current_user, "
                "(SELECT oid FROM pg_database WHERE datname=current_database()), "
                "host(inet_server_addr()), inet_server_port(), "
                "(SELECT version_num FROM public.alembic_version)"
            )
        ).one()
    )
    if (
        type(configured) is not str
        or not configured
        or identity[0] != configured
        or identity[-1] != SCHEMA_REVISION
    ):
        raise AuditError()
    return hashlib.sha256(
        ("security-audit-database/v1:" + json.dumps(identity, separators=(",", ":"))).encode()
    ).hexdigest()


def record_from_row(row):
    try:
        if any(
            type(value) is not datetime or value.tzinfo is None or value.utcoffset() is None
            for value in (row.occurred_at, row.recorded_at)
        ):
            raise ValueError
        event = Event.model_validate(row.payload)
        value = Record(
            contract="platform-security-audit-record/v1",
            id=row.id,
            ordinal=row.ordinal,
            previous_id=row.previous_id,
            event=event,
            recorded_at=row.recorded_at.astimezone(UTC),
        )
        if (
            row.occurrence_id != event.occurrence_id
            or row.occurred_at.astimezone(UTC) != event.occurred_at
        ):
            raise ValueError
        return value
    except Exception:
        raise AuditError() from None


def append_event(session, event, *, recorded_at):
    """Caller owns commit. One lock serializes the complete committed chain."""
    try:
        event = Event.model_validate(event)
        recorded_at = utc_clock(recorded_at)
        with session.no_autoflush:
            database_identity(session)
            session.execute(
                text("SELECT pg_advisory_xact_lock(:class_id,:object_id)"),
                {"class_id": LOCK_KEY[0], "object_id": LOCK_KEY[1]},
            )
            existing = session.scalar(
                select(SecurityAuditEvent).where(
                    SecurityAuditEvent.occurrence_id == event.occurrence_id
                )
            )
            if existing is not None:
                original = record_from_row(existing)
                if original.event != event:
                    raise AuditError("SECURITY_AUDIT_IDEMPOTENCY_CONFLICT", 409)
                return original
            head = session.scalar(
                select(SecurityAuditEvent).order_by(SecurityAuditEvent.ordinal.desc()).limit(1)
            )
            previous = record_from_row(head) if head is not None else None
            ordinal = previous.ordinal + 1 if previous is not None else 1
            if (
                ordinal > MAX_SAFE
                or recorded_at < event.occurred_at
                or (previous is not None and recorded_at < previous.recorded_at)
            ):
                raise AuditError()
            previous_id = previous.id if previous is not None else None
            value = Record(
                contract="platform-security-audit-record/v1",
                id=record_id(ordinal, previous_id, event, recorded_at),
                ordinal=ordinal,
                previous_id=previous_id,
                event=event,
                recorded_at=recorded_at,
            )
            row = SecurityAuditEvent(
                id=value.id,
                ordinal=value.ordinal,
                previous_id=value.previous_id,
                occurrence_id=event.occurrence_id,
                occurred_at=event.occurred_at,
                recorded_at=value.recorded_at,
                payload=event.model_dump(mode="json"),
            )
            session.add(row)
            session.flush([row])
            return record_from_row(row)
    except AuditError:
        raise
    except Exception:
        raise AuditError() from None


def persist_event(engine, event, *, recorded_at):
    """Success means transaction and owned Session exit both returned normally.

    SQL/lock budgets are not a promise about network failure latency. Any
    uncertain commit or cleanup must stay unconfirmed at the HTTP guard.
    """
    try:
        with pool_read_guard(engine):
            with preserving_exit(Session(engine, autoflush=False)) as session:
                with preserving_exit(session.begin()):
                    session.execute(text("SET LOCAL statement_timeout = '1500ms'"))
                    session.execute(text("SET LOCAL lock_timeout = '250ms'"))
                    result = append_event(session, event, recorded_at=recorded_at)
        return result
    except AuditError:
        raise
    except Exception:
        raise AuditError() from None


@contextmanager
def preserving_exit(context):
    """Attempt owned cleanup without replacing an original failure/interruption.

    A clean body still requires a clean exit. No exception text is retained and
    no rollback or successful cleanup is inferred from an uncertain exit.
    """
    value = context.__enter__()
    try:
        yield value
    except BaseException as primary:
        try:
            context.__exit__(type(primary), primary, primary.__traceback__)
        except BaseException:
            pass
        raise
    else:
        context.__exit__(None, None, None)
