"""Fixed committed-watermark history, independent of live task pagination."""

import base64
import hashlib
import json
import re
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictInt, ValidationError, field_validator

from laicai.platform.incident_schemas import (
    Count,
    HistoryFilter,
    Identifier,
    IncidentCounts,
    IncidentPage,
    PublicModel,
    Scope,
)

TTL = timedelta(minutes=15)


class IncidentPageError(ValueError):
    def __init__(self, code="INCIDENTS_CURSOR_INVALID", status=400):
        self.code, self.status = code, status
        super().__init__(code)


class Cursor(PublicModel):
    version: Literal[1]
    database: Identifier
    scope: Scope
    status: HistoryFilter
    limit: Annotated[StrictInt, Field(ge=1, le=20)]
    offset: Annotated[StrictInt, Field(ge=1, le=9007199254740991)]
    watermark: Count
    checked_at: AwareDatetime

    @field_validator("version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Version must be an integer")
        return value


def database_identity(session, *, scope):
    from sqlalchemy import text

    from laicai.execution import subjects

    try:
        subjects.require_database(session, scope)
    except subjects.SubjectRejected:
        if scope == "fixture":
            raise IncidentPageError("INCIDENTS_FIXTURE_ISOLATION_REQUIRED", 403) from None
        raise IncidentPageError("INCIDENTS_STORAGE_UNAVAILABLE", 503) from None

    configured = session.get_bind().engine.url.database
    identity = tuple(
        session.execute(
            text(
                "SELECT current_database(), current_user, "
                "host(inet_server_addr()), inet_server_port()"
            )
        ).one()
    )
    if type(configured) is not str or configured != identity[0]:
        raise IncidentPageError("INCIDENTS_STORAGE_UNAVAILABLE", 503)
    # Never expose a configured URL or raw database name in the public cursor.
    return hashlib.sha256(
        ("incident-database/v1:" + json.dumps(identity, separators=(",", ":"))).encode()
    ).hexdigest()


def encode_cursor(cursor):
    value = json.dumps(cursor.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))
    return base64.urlsafe_b64encode(value.encode()).decode().rstrip("=")


def decode_cursor(value, *, scope, status, limit, now, database=None):
    if value is None:
        return None
    try:
        if (
            type(value) is not str
            or not 1 <= len(value) <= 2048
            or not re.fullmatch(r"[A-Za-z0-9_-]+", value)
        ):
            raise ValueError
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = Cursor.model_validate_json(raw)
        if (
            encode_cursor(cursor) != value
            or (cursor.scope, cursor.status, cursor.limit) != (scope, status, limit)
            or cursor.offset % limit
            or not timedelta(0) <= now - cursor.checked_at <= TTL
            or (database is not None and cursor.database != database)
        ):
            raise ValueError
        return cursor
    except (ValueError, TypeError, ValidationError, OverflowError, RecursionError):
        raise IncidentPageError() from None


def build_page(rows, *, scope, status, limit, now, watermark, database, cursor):
    if (
        scope not in ("real", "fixture")
        or status not in ("unacknowledged", "all")
        or type(limit) is not int
        or not 1 <= limit <= 20
        or not isinstance(now, datetime)
        or now.utcoffset() != timedelta(0)
    ):
        raise IncidentPageError("INCIDENTS_STORAGE_UNAVAILABLE", 503)
    checked = cursor.checked_at if cursor else now
    if cursor is not None and cursor.watermark != watermark:
        raise IncidentPageError("INCIDENTS_STORAGE_UNAVAILABLE", 503)
    if len({row.incident_id for row in rows}) != len(rows) or any(
        row.recorded_at > checked or row.binding.source_scope not in {scope, "shared"}
        for row in rows
    ):
        raise IncidentPageError("INCIDENTS_STORAGE_UNAVAILABLE", 503)
    rows = sorted(rows, key=lambda row: (row.first_detected_at, row.incident_id), reverse=True)
    counts = IncidentCounts(
        total=len(rows),
        unacknowledged=sum(row.acknowledgement is None for row in rows),
        acknowledged=sum(row.acknowledgement is not None for row in rows),
        **{
            state: sum(row.state == state for row in rows)
            for state in (
                "open",
                "waiting",
                "recovered",
                "closed",
                "unverified",
            )
        },
        historical=sum(row.history_terminal for row in rows),
    )
    filtered = rows if status == "all" else [row for row in rows if row.acknowledgement is None]
    offset = cursor.offset if cursor else 0
    if cursor and offset >= len(filtered):
        raise IncidentPageError()
    end = offset + limit
    return IncidentPage(
        scope=scope,
        checked_at=checked,
        history_complete=False,
        watermark=watermark,
        counts=counts,
        filtered_count=len(filtered),
        items=filtered[offset:end],
        next_cursor=encode_cursor(
            Cursor(
                version=1,
                database=database,
                scope=scope,
                status=status,
                limit=limit,
                offset=end,
                watermark=watermark,
                checked_at=checked,
            )
        )
        if end < len(filtered)
        else None,
    )
