"""Fixed-watermark pagination for one immutable incident event stream."""

import base64
import re
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field, StrictInt, ValidationError, field_validator

from laicai.platform.incident_pages import TTL, IncidentPageError, encode_cursor
from laicai.platform.incident_schemas import (
    MAX_SAFE,
    Count,
    Identifier,
    PublicModel,
    Scope,
    Version,
)
from laicai.platform.incident_timeline_schemas import TimelineEntry, TimelinePage, consecutive


class TimelineCursor(PublicModel):
    version: Literal[1]
    database: Identifier
    scope: Scope
    incident_id: Identifier
    head_event_id: Identifier
    watermark: Count
    total_events: Version
    checked_at: AwareDatetime
    limit: Annotated[StrictInt, Field(ge=1, le=20)]
    offset: Version

    @field_validator("version", mode="before")
    @classmethod
    def strict_version(cls, value):
        if type(value) is not int:
            raise ValueError("Version must be an integer")
        return value


def decode_cursor(
    value, *, scope, incident_id, head_event_id, watermark, limit, now, database=None
):
    if value is None:
        return None
    try:
        if (
            type(value) is not str
            or not 1 <= len(value) <= 2048
            or re.fullmatch(r"[A-Za-z0-9_-]+", value) is None
        ):
            raise ValueError
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = TimelineCursor.model_validate_json(raw)
        if (
            encode_cursor(cursor) != value
            or (
                cursor.scope,
                cursor.incident_id,
                cursor.head_event_id,
                cursor.watermark,
                cursor.limit,
            )
            != (scope, incident_id, head_event_id, watermark, limit)
            or cursor.offset % limit
            or cursor.offset >= cursor.total_events
            or cursor.total_events > cursor.watermark
            or not isinstance(now, datetime)
            or now.utcoffset() != timedelta(0)
            or not timedelta(0) <= now - cursor.checked_at <= TTL
            or (database is not None and cursor.database != database)
        ):
            raise ValueError
        return cursor
    except (ValueError, TypeError, ValidationError, OverflowError, RecursionError):
        raise IncidentPageError() from None


def build_page(
    entries, *, scope, incident_id, head_event_id, watermark, limit, now, database, cursor
):
    try:
        if (
            scope not in {"real", "fixture"}
            or type(limit) is not int
            or not 1 <= limit <= 20
            or type(watermark) is not int
            or not 1 <= watermark <= MAX_SAFE
            or not isinstance(now, datetime)
            or now.utcoffset() != timedelta(0)
            or not entries
        ):
            raise ValueError
        checked = cursor.checked_at if cursor else now
        values = [
            TimelineEntry.model_validate(entry.model_dump(mode="python")) for entry in entries
        ]
        total = len(values)
        binding = values[0].record.binding
        first = values[0].record.first_detected_at
        if (
            values[0].record.event_id != head_event_id
            or values[0].record.version != total
            or values[-1].record.version != 1
            or total > watermark
            or (
                cursor is not None
                and (
                    cursor.watermark != watermark
                    or cursor.total_events != total
                    or cursor.scope != scope
                    or cursor.database != database
                    or cursor.incident_id != incident_id
                    or cursor.head_event_id != head_event_id
                    or cursor.limit != limit
                )
            )
        ):
            raise ValueError
        previous = None
        for entry in values:
            row = entry.record
            if (
                row.incident_id != incident_id
                or row.binding != binding
                or row.first_detected_at != first
                or row.binding.source_scope not in {scope, "shared"}
                or entry.sequence > watermark
                or row.recorded_at > checked
                or (previous is not None and not consecutive(previous, entry))
            ):
                raise ValueError
            previous = entry
        offset = cursor.offset if cursor else 0
        if cursor and (offset >= total or offset % limit):
            raise ValueError
        end = offset + limit
        return _assemble_page(
            values[offset:end],
            total=total,
            scope=scope,
            incident_id=incident_id,
            head_event_id=head_event_id,
            watermark=watermark,
            limit=limit,
            now=now,
            database=database,
            cursor=cursor,
        )
    except (ValueError, TypeError, AttributeError, ValidationError, OverflowError):
        raise IncidentPageError("INCIDENTS_STORAGE_UNAVAILABLE", 503) from None


def _assemble_page(
    entries, *, total, scope, incident_id, head_event_id, watermark, limit, now, database, cursor
):
    """Assemble a window only after the caller's complete prefix admission.

    Both callers verify the whole prefix within this request. Revalidate the
    selected DTOs too: Pydantic's frozen models do not freeze nested payloads.
    This private helper is neither a public reader nor an admission capability.
    """
    try:
        if (
            scope not in {"real", "fixture"}
            or type(limit) is not int
            or not 1 <= limit <= 20
            or type(watermark) is not int
            or not 1 <= watermark <= MAX_SAFE
            or type(total) is not int
            or not 1 <= total <= watermark
            or not isinstance(now, datetime)
            or now.utcoffset() != timedelta(0)
        ):
            raise ValueError
        context = (
            TimelineCursor.model_validate(cursor.model_dump(mode="python"))
            if cursor is not None
            else None
        )
        checked = context.checked_at if context is not None else now
        offset = context.offset if context is not None else 0
        if context is not None and (
            context.watermark != watermark
            or context.total_events != total
            or context.scope != scope
            or context.database != database
            or context.incident_id != incident_id
            or context.head_event_id != head_event_id
            or context.limit != limit
            or offset >= total
            or offset % limit
            or not timedelta(0) <= now - checked <= TTL
        ):
            raise ValueError
        values = [
            TimelineEntry.model_validate(entry.model_dump(mode="python")) for entry in entries
        ]
        if (
            len(values) != min(limit, total - offset)
            or values[0].record.version != total - offset
            or values[-1].record.version != max(1, total - offset - limit + 1)
            or (offset == 0 and values[0].record.event_id != head_event_id)
        ):
            raise ValueError
        end = offset + limit
        return TimelinePage(
            scope=scope,
            incident_id=incident_id,
            head_event_id=head_event_id,
            checked_at=checked,
            watermark=watermark,
            total_events=total,
            items=values,
            next_cursor=encode_cursor(
                TimelineCursor(
                    version=1,
                    database=database,
                    scope=scope,
                    incident_id=incident_id,
                    head_event_id=head_event_id,
                    watermark=watermark,
                    total_events=total,
                    checked_at=checked,
                    limit=limit,
                    offset=end,
                )
            )
            if end < total
            else None,
        )
    except (ValueError, TypeError, AttributeError, IndexError, ValidationError, OverflowError):
        raise IncidentPageError("INCIDENTS_STORAGE_UNAVAILABLE", 503) from None
