"""Complete fixed-watermark operation admission before any filtered projection."""

import base64
import hashlib
import json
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
from sqlalchemy import select, text

from laicai.execution import subjects
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.operation_audit_contract import Record, digest, utc_clock, utc_text
from laicai.platform.operation_audit_models import OperationAuditEvent
from laicai.platform.operation_audit_sources import record_from_row

TTL = timedelta(minutes=15)
MAX_SAFE = 2**53 - 1
Scope = Literal["real", "fixture"]
Kind = Literal["all", "strategy", "account"]
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$", min_length=64, max_length=64)]
Clock = Annotated[datetime, BeforeValidator(utc_clock)]
Count = Annotated[StrictInt, Field(ge=0, le=MAX_SAFE)]
Positive = Annotated[StrictInt, Field(ge=1, le=MAX_SAFE)]
Limit = Annotated[StrictInt, Field(ge=1, le=20)]


class OperationAuditReadError(ValueError):
    def __init__(self, code="OPERATION_AUDIT_UNAVAILABLE"):
        self.code = code
        super().__init__(code)


class _Closed(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        revalidate_instances="always",
        validate_default=True,
        hide_input_in_errors=True,
    )

    @model_validator(mode="before")
    @classmethod
    def original_fields(cls, value):
        if isinstance(value, BaseModel):
            if type(value) is not cls or value.__pydantic_private__ is not None:
                raise ValueError
            fields = dict(value.__dict__)
            extra = value.__pydantic_extra__
            if set(fields) != set(cls.model_fields) or extra:
                raise ValueError
            return fields
        return value

    @field_serializer("*", when_used="json", check_fields=False)
    def serialize_clocks(self, value):
        return utc_text(value) if type(value) is datetime else value


class Watermark(_Closed):
    ordinal: Count
    head_id: Hash | None

    @model_validator(mode="after")
    def checked(self):
        if (self.ordinal == 0) != (self.head_id is None):
            raise ValueError
        return self


class Cursor(_Closed):
    contract: Literal["operation-audit-cursor/v1"]
    database: Hash
    scope: Scope
    kind: Kind
    limit: Limit
    snapshot_at: Clock
    watermark: Watermark
    member_count: Positive
    member_hash: Hash
    last_ordinal: Positive

    @model_validator(mode="after")
    def checked(self):
        if (
            self.last_ordinal > self.watermark.ordinal
            or self.member_count > self.watermark.ordinal
            or self.member_count <= self.limit
        ):
            raise ValueError
        return self


class Page(_Closed):
    contract: Literal["operation-audit/v1"]
    scope: Scope
    kind: Kind
    checked_at: Clock
    snapshot_at: Clock
    expires_at: Clock
    watermark: Watermark
    member_count: Count
    member_hash: Hash
    items: Annotated[list[Record], Field(max_length=20)]
    has_more: bool
    next_cursor: Annotated[StrictStr, Field(min_length=1, max_length=2048)] | None
    coverage: Literal["strategy_and_simulation_commands"]
    verification: Literal["full_watermark_prefix"]

    @model_validator(mode="after")
    def checked(self):
        if (
            not self.snapshot_at <= self.checked_at < self.expires_at
            or self.expires_at != self.snapshot_at + TTL
            or self.has_more != (self.next_cursor is not None)
            or (self.member_count == 0) != (self.watermark.ordinal == 0)
            or self.member_count > self.watermark.ordinal
            or len(self.items) > self.member_count
            or (self.has_more and not self.items)
        ):
            raise ValueError
        for index, record in enumerate(self.items):
            if (
                record.scope != self.scope
                or record.ordinal > self.watermark.ordinal
                or not _matches(record, self.kind)
                or (index and self.items[index - 1].ordinal <= record.ordinal)
            ):
                raise ValueError
        return self


def _clean(session):
    if session.new or session.dirty or session.deleted:
        raise OperationAuditReadError()


def database_identity(session, *, scope):
    """Admit the actual configured/scope target, publishing only an identity hash."""
    try:
        _clean(session)
        subjects.require_database(session, scope)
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
        configured = session.get_bind().engine.url.database
        if (
            type(configured) is not str
            or not configured
            or len(identity) != 6
            or identity[0] != configured
            or type(identity[1]) is not str
            or not identity[1]
            or type(identity[2]) is not int
            or identity[2] <= 0
            or identity[-1] != SCHEMA_REVISION
            or (identity[3] is not None and type(identity[3]) is not str)
            or (
                identity[4] is not None
                and (type(identity[4]) is not int or not 1 <= identity[4] <= 65535)
            )
        ):
            raise ValueError
        _clean(session)
        return hashlib.sha256(
            ("operation-audit-database/v1:" + json.dumps(identity, separators=(",", ":"))).encode()
        ).hexdigest()
    except subjects.SubjectRejected:
        code = (
            "OPERATION_AUDIT_FIXTURE_ISOLATION_REQUIRED"
            if scope == "fixture"
            else "OPERATION_AUDIT_UNAVAILABLE"
        )
        raise OperationAuditReadError(code) from None
    except OperationAuditReadError:
        raise
    except Exception:
        raise OperationAuditReadError() from None


def encode_cursor(cursor):
    admitted = Cursor.model_validate(cursor)
    return base64.urlsafe_b64encode(admitted.model_dump_json().encode()).decode().rstrip("=")


def decode_cursor(value, *, scope, kind, limit, now, database=None):
    try:
        now = utc_clock(now)
        if (
            type(scope) is not str
            or scope not in {"real", "fixture"}
            or type(kind) is not str
            or kind not in {"all", "strategy", "account"}
            or type(limit) is not int
            or not 1 <= limit <= 20
            or (
                database is not None
                and (type(database) is not str or re.fullmatch(r"[0-9a-f]{64}", database) is None)
            )
        ):
            raise ValueError
        if value is None:
            return None
        if type(value) is not str or re.fullmatch(r"[A-Za-z0-9_-]{1,2048}", value) is None:
            raise ValueError
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        cursor = Cursor.model_validate_json(raw)
        if (
            encode_cursor(cursor) != value
            or (cursor.scope, cursor.kind, cursor.limit) != (scope, kind, limit)
            or (database is not None and cursor.database != database)
        ):
            raise ValueError
        if not timedelta(0) <= now - cursor.snapshot_at < TTL:
            raise OperationAuditReadError("OPERATION_AUDIT_CURSOR_EXPIRED")
        return cursor
    except OperationAuditReadError:
        raise
    except Exception:
        raise OperationAuditReadError("OPERATION_AUDIT_CURSOR_INVALID") from None


def _matches(record, kind):
    return kind == "all" or record.action.startswith(kind + ".")


def _member_hash(records, *, scope, watermark):
    return digest(
        {
            "contract": "operation-audit-members/v1",
            "scope": scope,
            "watermark": watermark.model_dump(mode="json"),
            "members": [{"ordinal": record.ordinal, "id": record.id} for record in records],
        }
    )


def read_page(session, *, scope, kind, limit, cursor, now, database):
    """Re-admit every original scoped member and command before slicing at most20."""
    try:
        _clean(session)
        context = decode_cursor(
            cursor, scope=scope, kind=kind, limit=limit, now=now, database=database
        )
        now = utc_clock(now)
        if context is None:
            head = session.scalar(
                select(OperationAuditEvent)
                .where(OperationAuditEvent.scope == scope)
                .order_by(OperationAuditEvent.ordinal.desc())
                .limit(1)
            )
            watermark = Watermark(
                ordinal=head.ordinal if head is not None else 0,
                head_id=head.id if head is not None else None,
            )
            snapshot_at = now
        else:
            watermark, snapshot_at = context.watermark, context.snapshot_at
        rows = list(
            session.scalars(
                select(OperationAuditEvent)
                .where(
                    OperationAuditEvent.scope == scope,
                    OperationAuditEvent.ordinal <= watermark.ordinal,
                )
                .order_by(OperationAuditEvent.ordinal)
            )
        )
        records = []
        for row in rows:
            record = Record.model_validate(record_from_row(session, row))
            if (
                record.scope != scope
                or record.ordinal > watermark.ordinal
                or (records and records[-1].ordinal >= record.ordinal)
            ):
                raise OperationAuditReadError()
            records.append(record)
        _clean(session)
        if (not records) != (watermark.ordinal == 0) or (
            records
            and (records[-1].ordinal, records[-1].id) != (watermark.ordinal, watermark.head_id)
        ):
            raise OperationAuditReadError("OPERATION_AUDIT_PREFIX_CHANGED")
        fingerprint = _member_hash(records, scope=scope, watermark=watermark)
        if context is not None and (
            context.member_count != len(records) or context.member_hash != fingerprint
        ):
            raise OperationAuditReadError("OPERATION_AUDIT_PREFIX_CHANGED")
        filtered = [record for record in reversed(records) if _matches(record, kind)]
        offset = 0
        if context is not None:
            positions = [
                index
                for index, record in enumerate(filtered)
                if record.ordinal == context.last_ordinal
            ]
            if len(positions) != 1 or (positions[0] + 1) % limit:
                raise OperationAuditReadError("OPERATION_AUDIT_CURSOR_INVALID")
            offset = positions[0] + 1
            if offset >= len(filtered):
                raise OperationAuditReadError("OPERATION_AUDIT_CURSOR_INVALID")
        items = filtered[offset : offset + limit]
        more = offset + len(items) < len(filtered)
        next_cursor = None
        if more:
            next_cursor = encode_cursor(
                Cursor(
                    contract="operation-audit-cursor/v1",
                    database=database,
                    scope=scope,
                    kind=kind,
                    limit=limit,
                    snapshot_at=snapshot_at,
                    watermark=watermark,
                    member_count=len(records),
                    member_hash=fingerprint,
                    last_ordinal=items[-1].ordinal,
                )
            )
        return {
            "contract": "operation-audit/v1",
            "scope": scope,
            "kind": kind,
            "snapshot_at": snapshot_at,
            "expires_at": snapshot_at + TTL,
            "watermark": watermark,
            "member_count": len(records),
            "member_hash": fingerprint,
            "items": items,
            "has_more": more,
            "next_cursor": next_cursor,
            "coverage": "strategy_and_simulation_commands",
            "verification": "full_watermark_prefix",
        }
    except OperationAuditReadError:
        raise
    except Exception:
        raise OperationAuditReadError() from None
