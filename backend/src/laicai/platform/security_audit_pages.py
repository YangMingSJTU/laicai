"""Bounded page/anchor verification, not a claim to replay all audit history."""

import base64
import re
from datetime import datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_serializer,
    model_validator,
)
from sqlalchemy import select

from laicai.platform.security_audit_contract import Record, utc_clock, utc_text
from laicai.platform.security_audit_models import SecurityAuditEvent
from laicai.platform.security_audit_store import AuditError, record_from_row

TTL = timedelta(minutes=15)
MAX_SAFE = 9007199254740991
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
Clock = Annotated[datetime, BeforeValidator(utc_clock)]
Count = Annotated[StrictInt, Field(ge=0, le=MAX_SAFE)]
Positive = Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]


class StrictModel(BaseModel):
    model_config = ConfigDict(
        extra="forbid", frozen=True, strict=True, revalidate_instances="always"
    )

    @field_serializer("*", when_used="json", check_fields=False)
    def serialize_clocks(self, value):
        return utc_text(value) if type(value) is datetime else value


class Watermark(StrictModel):
    ordinal: Count
    head_id: Hash | None

    @model_validator(mode="after")
    def checked(self):
        if (self.ordinal == 0) != (self.head_id is None):
            raise ValueError
        return self


class Cursor(StrictModel):
    contract: Literal["platform-security-audit-cursor/v1"]
    database: Hash
    watermark: Watermark
    snapshot_at: Clock
    limit: Annotated[StrictInt, Field(ge=1, le=20)]
    before_ordinal: Positive
    expected_id: Hash

    @model_validator(mode="after")
    def checked(self):
        if (
            self.before_ordinal >= self.watermark.ordinal
            or (self.watermark.ordinal - self.before_ordinal) % self.limit
        ):
            raise ValueError
        return self


class Page(StrictModel):
    contract: Literal["platform-security-audit-page/v1"]
    checked_at: Clock
    snapshot_at: Clock
    expires_at: Clock
    watermark: Watermark
    items: Annotated[list[Record], Field(max_length=20)]
    has_more: bool
    next_cursor: Annotated[StrictStr, Field(min_length=1, max_length=2048)] | None
    verification: Literal["page_and_anchor"]

    @model_validator(mode="after")
    def checked(self):
        if (
            not self.snapshot_at <= self.checked_at < self.expires_at
            or self.expires_at != self.snapshot_at + TTL
            or self.has_more != (self.next_cursor is not None)
            or (not self.items) != (self.watermark.ordinal == 0)
        ):
            raise ValueError
        for index, record in enumerate(self.items):
            if record.ordinal > self.watermark.ordinal or record.recorded_at > self.snapshot_at:
                raise ValueError
            if index and (
                self.items[index - 1].ordinal != record.ordinal + 1
                or self.items[index - 1].previous_id != record.id
                or self.items[index - 1].recorded_at < record.recorded_at
            ):
                raise ValueError
        if self.items and not self.has_more and self.items[-1].ordinal != 1:
            raise ValueError
        return self


def encode_cursor(value):
    raw = value.model_dump_json().encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(value, *, limit, now, database=None):
    if value is None:
        return None
    try:
        now = utc_clock(now)
        if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", value) is None:
            raise ValueError
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        result = Cursor.model_validate_json(raw)
        if encode_cursor(result) != value or result.limit != limit:
            raise ValueError
        if not timedelta(0) <= now - result.snapshot_at < TTL:
            raise AuditError("SECURITY_AUDIT_CURSOR_EXPIRED", 409)
        if database is not None and result.database != database:
            raise ValueError
        return result
    except AuditError:
        raise
    except Exception:
        raise AuditError("SECURITY_AUDIT_CURSOR_INVALID", 400) from None


def read_page(session, *, limit, cursor, now, database):
    """At most one head anchor plus limit+1 rows; caller owns RR/read-only."""
    try:
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError
        if type(database) is not str or re.fullmatch(r"[0-9a-f]{64}", database) is None:
            raise ValueError
        now = utc_clock(now)
        context = decode_cursor(cursor, limit=limit, now=now, database=database)
        if context is None:
            row = session.scalar(
                select(SecurityAuditEvent).order_by(SecurityAuditEvent.ordinal.desc()).limit(1)
            )
            head = record_from_row(row) if row is not None else None
            watermark = Watermark(
                ordinal=head.ordinal if head else 0, head_id=head.id if head else None
            )
            snapshot_at = now
            before = watermark.ordinal
            expected = watermark.head_id
        else:
            watermark, snapshot_at = context.watermark, context.snapshot_at
            before, expected = context.before_ordinal, context.expected_id
            row = session.scalar(
                select(SecurityAuditEvent).where(SecurityAuditEvent.ordinal == watermark.ordinal)
            )
            head = record_from_row(row) if row is not None else None
            if head is None or head.id != watermark.head_id:
                raise AuditError()
        if head is not None and head.recorded_at > snapshot_at:
            raise AuditError()
        rows = list(
            session.scalars(
                select(SecurityAuditEvent)
                .where(SecurityAuditEvent.ordinal <= before)
                .order_by(SecurityAuditEvent.ordinal.desc())
                .limit(limit + 1)
            )
        )
        values = [record_from_row(row) for row in rows]
        if not values:
            if watermark.ordinal:
                raise AuditError()
        elif values[0].id != expected or values[0].ordinal != before:
            raise AuditError()
        for left, right in zip(values, values[1:], strict=False):
            if (
                left.ordinal != right.ordinal + 1
                or left.previous_id != right.id
                or left.recorded_at < right.recorded_at
            ):
                raise AuditError()
        if any(value.recorded_at > snapshot_at for value in values):
            raise AuditError()
        more = len(values) > limit
        items = values[:limit]
        next_cursor = None
        if more:
            last = items[-1]
            next_cursor = encode_cursor(
                Cursor(
                    contract="platform-security-audit-cursor/v1",
                    database=database,
                    watermark=watermark,
                    snapshot_at=snapshot_at,
                    limit=limit,
                    before_ordinal=last.ordinal - 1,
                    expected_id=last.previous_id,
                )
            )
        elif items and (items[-1].ordinal != 1 or items[-1].previous_id is not None):
            raise AuditError()
        return {
            "contract": "platform-security-audit-page/v1",
            "snapshot_at": snapshot_at,
            "expires_at": snapshot_at + TTL,
            "watermark": watermark,
            "items": items,
            "has_more": more,
            "next_cursor": next_cursor,
            "verification": "page_and_anchor",
        }
    except AuditError:
        raise
    except Exception:
        raise AuditError() from None
