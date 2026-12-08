"""Read-only pagination: changed task facts require a new snapshot, not a mixed list."""

import base64
import hashlib
import json
import re
from datetime import UTC, datetime, timedelta
from ipaddress import ip_address
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import AwareDatetime, Field, StrictInt, ValidationError, field_validator

from laicai.platform.alert_schemas import (
    AlertItem,
    AlertPage,
    AttentionItem,
    Identifier,
    PublicModel,
    Scope,
    Status,
)

if TYPE_CHECKING:
    from laicai.platform.alert_attention import AttentionBatch

COVERAGE = (
    "market_research",
    "registered_observation",
    "backtest",
    "order_confirmation",
    "corporate_action",
    "account_valuation",
    "account_comparison",
    "prediction_maturity",
    "decision_window",
)
CURSOR_TTL = timedelta(minutes=15)


class AlertPageError(Exception):
    def __init__(self, code: str, status: int):
        self.code = code
        self.status = status
        super().__init__(code)


class Cursor(PublicModel):
    version: Literal[2]
    database: Identifier
    scope: Scope
    status: Status
    limit: Annotated[StrictInt, Field(ge=1, le=20)]
    offset: Annotated[StrictInt, Field(ge=1, le=9007199254740991)]
    checked_at: AwareDatetime
    digest: Identifier

    @field_validator("version", mode="before")
    @classmethod
    def integer_version(cls, value):
        if type(value) is not int:
            raise ValueError("Cursor version must be an integer")
        return value


def database_identity(session, *, scope: Scope) -> str:
    """Pin actual database/role/socket identity, never publish connection settings."""
    from sqlalchemy import text

    from laicai.execution import subjects

    try:
        subjects.require_database(session, scope)
    except subjects.SubjectRejected:
        if scope == "fixture":
            raise AlertPageError("ALERTS_FIXTURE_ISOLATION_REQUIRED", 403) from None
        raise AlertPageError("ALERTS_STORAGE_UNAVAILABLE", 503) from None
    try:
        configured = session.get_bind().engine.url
        identity = tuple(
            session.execute(
                text(
                    "SELECT current_database(), current_user, "
                    "host(inet_server_addr()), inet_server_port()"
                )
            ).one()
        )
        if len(identity) != 4:
            raise ValueError
        database, role, address, port = identity
        if (
            type(database) is not str
            or not database
            or type(role) is not str
            or not role
            or type(configured.database) is not str
            or configured.database != database
            or (configured.username is not None and configured.username != role)
            or ((address is None) != (port is None))
        ):
            raise ValueError
        if address is not None:
            if type(address) is not str or type(port) is not int or not 1 <= port <= 65535:
                raise ValueError
            ip_address(address)
        # Hostnames/NAT/proxy addresses need not equal the configured host/port.
        # Their actual values are pinned without DNS resolution or exposure.
        return hashlib.sha256(("alerts-database/v2:" + _json(identity)).encode()).hexdigest()
    except Exception:
        raise AlertPageError("ALERTS_STORAGE_UNAVAILABLE", 503) from None


def _json(value) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )


def encode_cursor(cursor: Cursor) -> str:
    return (
        base64.urlsafe_b64encode(_json(cursor.model_dump(mode="json")).encode())
        .decode()
        .rstrip("=")
    )


def decode_cursor(
    value: str | None,
    *,
    scope: Scope,
    status: Status,
    limit: int,
    now: datetime,
    database: str | None = None,
) -> Cursor | None:
    if value is None:
        return None
    try:
        if (
            type(value) is not str
            or not 1 <= len(value) <= 2048
            or re.fullmatch(r"[A-Za-z0-9_-]+", value) is None
        ):
            raise ValueError("Invalid cursor encoding")
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        decoded = Cursor.model_validate_json(raw)
        if encode_cursor(decoded) != value:
            raise ValueError("Non-canonical cursor")
        if (
            decoded.scope != scope
            or decoded.status != status
            or decoded.limit != limit
            or (database is not None and decoded.database != database)
            or decoded.offset % limit
            or decoded.checked_at.utcoffset() != timedelta(0)
            or not timedelta(0) <= now - decoded.checked_at <= CURSOR_TTL
        ):
            raise ValueError("Invalid cursor context")
        return decoded
    except (ValueError, TypeError, ValidationError, OverflowError):
        raise AlertPageError("ALERTS_CURSOR_INVALID", 400) from None


def _subject_clocks(item):
    """Observed source clocks, never future retry plans or invented incidents."""
    clocks = []
    if item.comparison_job is not None:
        clocks.extend(
            side.valuation_checked_at
            for side in (item.comparison_job.strategy, item.comparison_job.benchmark)
            if side.valuation_checked_at is not None
        )
    if item.prediction is not None:
        clocks.append(item.prediction.matures_at)
        if item.prediction.evaluation is not None:
            clocks.extend(
                (item.prediction.evaluation.evaluated_at, item.prediction.evaluation.recorded_at)
            )
        if item.prediction.issue is not None:
            clocks.append(item.prediction.issue.recorded_at)
        if item.prediction.revision_recovery is not None:
            clocks.append(item.prediction.revision_recovery.recorded_at)
    if item.decision_window is not None and item.decision_window.last_checked_at is not None:
        clocks.append(item.decision_window.last_checked_at)
    return clocks


def validate_batch(rows: list[dict], *, scope: Scope, now: datetime) -> list[AlertItem]:
    """Validate every source candidate before filtering; no current attention side effects."""
    if (
        scope not in {"real", "fixture"}
        or not isinstance(now, datetime)
        or now.utcoffset() != timedelta(0)
    ):
        raise ValueError("Alert reads require a UTC clock")
    items = [AlertItem.model_validate(row) for row in rows]
    if len({item.id for item in items}) != len(items):
        raise ValueError("Duplicate alert identities")
    if any(
        item.instrument_id is not None
        and item.instrument_id.startswith("TEST:") != (scope == "fixture")
        for item in items
    ):
        raise ValueError("Instrument identity does not match the requested scope")
    if any(
        item.occurred_at.utcoffset() != timedelta(0)
        or item.occurred_at > now
        or (
            item.recovery is not None
            and (
                item.recovery.occurred_at.utcoffset() != timedelta(0)
                or item.recovery.occurred_at > now
            )
        )
        or (
            item.confirmation is not None
            and (
                item.confirmation.due_at.utcoffset() != timedelta(0)
                or (
                    item.confirmation.next_attempt_at is not None
                    and item.confirmation.next_attempt_at.utcoffset() != timedelta(0)
                )
            )
        )
        or (
            item.account_job is not None
            and item.account_job.next_check_at.utcoffset() != timedelta(0)
        )
        or (
            item.comparison_job is not None
            and item.comparison_job.next_check_at.utcoffset() != timedelta(0)
        )
        or any(
            moment.utcoffset() != timedelta(0) or moment > now for moment in _subject_clocks(item)
        )
        or (
            item.decision_window is not None
            and any(
                moment.utcoffset() != timedelta(0)
                for moment in (
                    item.decision_window.decision_close,
                    item.decision_window.window_start,
                    item.decision_window.window_end,
                    item.decision_window.opens_at,
                    item.decision_window.execution_closes_at,
                    *(
                        [item.decision_window.next_check_at]
                        if item.decision_window.next_check_at is not None
                        else []
                    ),
                )
            )
        )
        for item in items
    ):
        raise ValueError("Invalid alert clock")
    items.sort(key=lambda item: (item.occurred_at, item.id), reverse=True)
    return items


def _attention_clocks(items):
    for item in items:
        evidence = item.evidence
        if evidence is None:
            continue
        if evidence.control_processed_at is not None:
            yield evidence.control_processed_at
        for window in (evidence.frontier, evidence.successor):
            if window is not None:
                yield window.created_at


def build_page(
    rows: list[dict],
    *,
    scope: Scope,
    status: Status,
    limit: int,
    now: datetime,
    cursor: Cursor | None,
    attention: "AttentionBatch",
    database: str,
) -> dict:
    from laicai.platform.alert_attention import AttentionBatch

    items = validate_batch(rows, scope=scope, now=now)
    if (
        status not in {"active", "all"}
        or type(limit) is not int
        or not 1 <= limit <= 20
        or type(database) is not str
        or re.fullmatch(r"[0-9a-f]{64}", database) is None
        or not isinstance(attention, AttentionBatch)
        or type(attention.items) is not tuple
        or type(attention.observed_at) is not tuple
        or type(attention.context_digest) is not str
        or re.fullmatch(r"[0-9a-f]{64}", attention.context_digest) is None
    ):
        raise ValueError("Invalid alert attention batch or database identity")
    projections = [AttentionItem.model_validate(item) for item in attention.items]
    by_id = {item.alert_id: item for item in projections}
    if len(by_id) != len(projections) or set(by_id) != {item.id for item in items}:
        raise ValueError("Attention must match the complete validated source batch")
    projections = [by_id[item.id] for item in items]
    observed = (*attention.observed_at, *_attention_clocks(projections))
    if any(
        not isinstance(moment, datetime) or moment.utcoffset() != timedelta(0) or moment > now
        for moment in observed
    ):
        raise ValueError("Invalid attention observation clock")
    digest = hashlib.sha256(
        _json(
            {
                "scope": scope,
                "coverage": COVERAGE,
                "database": database,
                "items": [item.model_dump(mode="json") for item in items],
                "attention": [item.model_dump(mode="json") for item in projections],
                "attention_context": attention.context_digest,
                "attention_observed_at": sorted(moment.isoformat() for moment in observed),
            }
        ).encode()
    ).hexdigest()
    if cursor is not None and cursor.database != database:
        raise AlertPageError("ALERTS_CURSOR_INVALID", 400)
    if cursor is not None and cursor.digest != digest:
        raise AlertPageError("ALERTS_CONTEXT_CHANGED", 409)
    if cursor is not None and (
        any(moment > cursor.checked_at for moment in observed)
        or any(
            item.occurred_at > cursor.checked_at
            or (item.recovery is not None and item.recovery.occurred_at > cursor.checked_at)
            or any(moment > cursor.checked_at for moment in _subject_clocks(item))
            for item in items
        )
    ):
        raise AlertPageError("ALERTS_CURSOR_INVALID", 400)
    counts = {
        state: sum(item.state == state for item in items)
        for state in ("active", "recovered", "closed", "waiting")
    }
    filtered = (
        items if status == "all" else [item for item in items if by_id[item.id].state is not None]
    )
    offset = cursor.offset if cursor is not None else 0
    if cursor is not None and offset >= len(filtered):
        raise AlertPageError("ALERTS_CURSOR_INVALID", 400)
    checked_at = cursor.checked_at if cursor is not None else now.astimezone(UTC)
    end = offset + limit
    next_cursor = (
        encode_cursor(
            Cursor(
                version=2,
                database=database,
                scope=scope,
                status=status,
                limit=limit,
                offset=end,
                checked_at=checked_at,
                digest=digest,
            )
        )
        if end < len(filtered)
        else None
    )
    return AlertPage(
        scope=scope,
        checked_at=checked_at,
        coverage=COVERAGE,
        counts=counts,
        attention={
            "contract": "platform-alert-attention/v1",
            "counts": {
                "active": sum(item.state == "active" for item in projections),
                "waiting": sum(item.state == "waiting" for item in projections),
                "historical_missed": sum(item.historical_missed for item in projections),
            },
            "items": [by_id[item.id] for item in filtered[offset:end]],
        },
        filtered_count=len(filtered),
        items=filtered[offset:end],
        next_cursor=next_cursor,
    ).model_dump(mode="json")
