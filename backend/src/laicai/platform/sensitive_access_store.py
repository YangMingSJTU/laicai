"""Confirmed independent appends; credential verification never depends on this store."""

from datetime import UTC, datetime

from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.pool_read_guard import pool_read_guard
from laicai.platform.security_audit_store import preserving_exit
from laicai.platform.sensitive_access_contract import Event, Record, digest, require
from laicai.platform.sensitive_access_models import SensitiveAccessEvent

HEAD = "0051_intraday_monitor"


class SensitiveAccessError(ValueError):
    def __init__(self, code="SENSITIVE_ACCESS_UNAVAILABLE", status=503):
        self.code, self.status = code, status
        super().__init__(code)


def database_identity(session):
    """Admit the actual configured database and this code's schema, exposing only a hash."""
    try:
        configured = session.get_bind().engine.url.database
        row = tuple(
            session.execute(
                text(
                    "SELECT current_database(), current_user, "
                    "(SELECT oid FROM pg_database WHERE datname=current_database()), "
                    "host(inet_server_addr()), inet_server_port(), "
                    "(SELECT version_num FROM public.alembic_version)"
                )
            ).one()
        )
        require(type(configured) is str and configured and row[0] == configured)
        require(SCHEMA_REVISION == HEAD and row[-1] == HEAD)
        return digest({"contract": "sensitive-access-database/v1", "identity": row})
    except Exception:
        raise SensitiveAccessError() from None


def _database_clock(value):
    require(type(value) is datetime and value.tzinfo is not None and value.utcoffset() is not None)
    return value.astimezone(UTC)


def record_from_row(row):
    try:
        require(type(row.payload) is dict and type(row.ordinal) is int)
        event = Event.model_validate(row.payload)
        record = Record(
            contract="sensitive-access-record/v1",
            id=row.id,
            ordinal=row.ordinal,
            event=event,
            recorded_at=_database_clock(row.recorded_at),
        )
        require(type(row.occurrence_id) is str and row.occurrence_id == event.occurrence_id)
        require(type(row.source_kind) is str and row.source_kind == event.source_kind)
        require(_database_clock(row.occurred_at) == event.occurred_at)
        return record
    except Exception:
        raise SensitiveAccessError() from None


def persist_event(engine, event):
    """Release a Record only after commit, owned Session/connection and pool cleanup.

    The caller separately disposes its short-lived engine before reporting
    recorded. An error never implies rollback or absence of a committed row.
    """
    try:
        event = Event.model_validate(event)
        require(event.context.schema_revision == HEAD and SCHEMA_REVISION == HEAD)
        with pool_read_guard(engine):
            with preserving_exit(engine.connect()) as connection:
                with preserving_exit(Session(connection, autoflush=False)) as session:
                    with preserving_exit(session.begin()):
                        session.execute(text("SET LOCAL statement_timeout = '500ms'"))
                        session.execute(text("SET LOCAL lock_timeout = '100ms'"))
                        database_identity(session)
                        require(not session.new and not session.dirty and not session.deleted)
                        row = SensitiveAccessEvent(
                            occurrence_id=event.occurrence_id,
                            source_kind=event.source_kind,
                            occurred_at=event.occurred_at,
                            payload=event.model_dump(mode="json"),
                        )
                        session.add(row)
                        session.flush([row])
                        result = record_from_row(row)
        return result
    except SensitiveAccessError:
        raise
    except Exception:
        raise SensitiveAccessError() from None
