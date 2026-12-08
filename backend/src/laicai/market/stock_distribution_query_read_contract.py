"""One closed, fixed-receipt page of source-reported distribution query rows."""

import base64
import binascii
import json
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import AwareDatetime, BeforeValidator, Field, model_validator

from laicai.market import stock_distribution_query_contract as source

CONTRACT = "stock-distribution-query-read/v1"
CURSOR_CONTRACT = "stock-distribution-query-cursor/v1"
SCOPE_CONTRACT = "stock-distribution-query-scope/v1"
REAL_REASON = "仅完整枚举本次固定查询的来源记录；实施、支付、完整经济历史及TTM覆盖均未核验。"
EMPTY_REASON = "尚未保存独立分红查询；空列表不代表无分红或完整历史。"
QUERY_SCOPE_HASH = source._digest(
    {
        "contract": SCOPE_CONTRACT,
        "instrument_id": source.INSTRUMENT_ID,
        "source_contract": source.CONTRACT,
        "parser_version": source.PARSER_VERSION,
        "query_scope": source.QUERY_SCOPE,
    }
)
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_CURSOR = re.compile(r"[A-Za-z0-9_-]{1,2048}\Z")


class StockDistributionQueryReadRejected(ValueError):
    def __init__(self, code="STOCK_DISTRIBUTION_QUERY_READ_INVALID", status=503):
        self.code = code
        self.status = status
        super().__init__(code)


def _utc(value):
    # Read checks can occur after the source's reviewed 2026 collection year.
    if isinstance(value, str):
        if not re.fullmatch(
            r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value
        ):
            raise ValueError("QUERY_READ_TIME_INVALID")
        value = datetime.fromisoformat(value)
    if not isinstance(value, datetime) or value.utcoffset() != timedelta(0):
        raise ValueError("QUERY_READ_TIME_INVALID")
    return value.astimezone(UTC)


def _complete(value):
    if value is not True:
        raise ValueError("QUERY_READ_COVERAGE_INVALID")
    return value


def _stored_utc(value):
    """DB timestamptz may arrive in the connection's non-UTC session zone."""
    if not isinstance(value, datetime) or value.utcoffset() is None:
        raise ValueError("QUERY_READ_STORAGE_TIME_INVALID")
    return value.astimezone(UTC)


Instant = Annotated[AwareDatetime, BeforeValidator(_utc)]
Limit = Annotated[int, Field(strict=True, ge=1, le=20)]
Offset = Annotated[int, Field(strict=True, ge=0, le=39)]


def _cursor_encode(body):
    payload = {**body, "checksum": source._digest(body)}
    return (
        base64.urlsafe_b64encode(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        .decode("ascii")
        .rstrip("=")
    )


def encode_cursor(*, snapshot_id, receipt_id, limit, offset):
    try:
        if (
            not isinstance(snapshot_id, str)
            or not _HASH.fullmatch(snapshot_id)
            or not isinstance(receipt_id, str)
            or not _HASH.fullmatch(receipt_id)
            or type(limit) is not int
            or not 1 <= limit <= 20
            or type(offset) is not int
            or not 1 <= offset <= 39
        ):
            raise ValueError
        return _cursor_encode(
            {
                "contract": CURSOR_CONTRACT,
                "instrument_id": source.INSTRUMENT_ID,
                "snapshot_id": snapshot_id,
                "receipt_id": receipt_id,
                "query_scope_hash": QUERY_SCOPE_HASH,
                "limit": limit,
                "offset": offset,
            }
        )
    except (ValueError, TypeError, ArithmeticError):
        raise StockDistributionQueryReadRejected(
            "STOCK_DISTRIBUTION_QUERY_CURSOR_INVALID", 422
        ) from None


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError
        value[key] = item
    return value


def decode_cursor(value, *, limit):
    """Canonical position/checksum, not a signature or authorization token."""
    try:
        if not isinstance(value, str) or not _CURSOR.fullmatch(value):
            raise ValueError
        raw = base64.b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
        payload = json.loads(raw, object_pairs_hook=_unique)
        if not isinstance(payload, dict) or set(payload) != {
            "contract",
            "instrument_id",
            "snapshot_id",
            "receipt_id",
            "query_scope_hash",
            "limit",
            "offset",
            "checksum",
        }:
            raise ValueError
        body = {key: item for key, item in payload.items() if key != "checksum"}
        if (
            body["contract"] != CURSOR_CONTRACT
            or any(
                not isinstance(body[key], str) or not _HASH.fullmatch(body[key])
                for key in ("snapshot_id", "receipt_id", "query_scope_hash")
            )
            or not isinstance(body["instrument_id"], str)
            or type(body["limit"]) is not int
            or not 1 <= body["limit"] <= 20
            or type(body["offset"]) is not int
            or not 1 <= body["offset"] <= 39
            or payload["checksum"] != source._digest(body)
            or _cursor_encode(body) != value
        ):
            raise ValueError
    except (ValueError, TypeError, UnicodeError, binascii.Error, RecursionError):
        raise StockDistributionQueryReadRejected(
            "STOCK_DISTRIBUTION_QUERY_CURSOR_INVALID", 422
        ) from None
    if (
        type(limit) is not int
        or body["limit"] != limit
        or body["instrument_id"] != source.INSTRUMENT_ID
        or body["query_scope_hash"] != QUERY_SCOPE_HASH
    ):
        raise StockDistributionQueryReadRejected("STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH", 409)
    return body


class QueryQuality(source.QueryModel):
    status: Literal["partial", "not_collected"]
    reason_code: Literal[
        "STOCK_DISTRIBUTION_QUERY_LISTING", "STOCK_DISTRIBUTION_QUERY_NOT_COLLECTED"
    ]
    reason: str


class QueryContext(source.QueryModel):
    snapshot_id: source.Hash
    receipt_id: source.Hash
    query_scope_hash: source.Hash
    limit: Limit
    offset: Offset

    @model_validator(mode="after")
    def checked(self):
        if self.query_scope_hash != QUERY_SCOPE_HASH:
            raise ValueError("QUERY_READ_SCOPE_INVALID")
        return self


class QuerySnapshot(source.QueryModel):
    id: source.Hash
    source_contract: Literal["sse-stock-distribution-query/v1"]
    parser_version: Literal["600519-distribution-query/v1"]
    query_scope: tuple[tuple[str, str], ...]
    total_reported: source.Position
    started_at: Instant
    completed_at: Instant
    recorded_at: Instant
    listing_complete_for_query: Annotated[Literal[True], BeforeValidator(_complete)]
    economic_history_complete: Literal["unverified"]
    ttm_coverage: Literal["unverified"]
    ttm_cash_per_share: None
    ttm_yield: None
    server_snapshot_atomicity: Literal["unverified"]

    @model_validator(mode="after")
    def checked(self):
        if (
            self.query_scope != source.QUERY_SCOPE
            or self.started_at.year != 2026
            or self.completed_at.year != 2026
            or not self.started_at <= self.completed_at <= self.recorded_at
            or (self.completed_at - self.started_at).total_seconds() > source.MAX_PARENT_SECONDS
            or (self.recorded_at - self.completed_at).total_seconds() > source.MAX_ADMISSION_SECONDS
        ):
            raise ValueError("QUERY_READ_SNAPSHOT_INVALID")
        return self


class QueryPageEvidence(source.QueryModel):
    page_no: Annotated[int, Field(strict=True, ge=1, le=source.MAX_PAGES)]
    total: source.Position
    request_url: str
    raw_sha256: source.Hash
    raw_size: Annotated[int, Field(strict=True, ge=1, le=source.MAX_HTTP_BYTES)]
    received_at: Instant
    metadata_digest: source.Hash

    @model_validator(mode="after")
    def checked(self):
        if (
            self.request_url != source.request_url(self.page_no)
            or self.page_no > (self.total + source.PAGE_SIZE - 1) // source.PAGE_SIZE
            or self.metadata_digest
            != source._digest(source.stable_metadata(self.page_no, self.total))
        ):
            raise ValueError("QUERY_READ_EVIDENCE_INVALID")
        return self


class QueryRoundEvidence(source.QueryModel):
    number: Annotated[int, Field(strict=True, ge=1, le=2)]
    pages: tuple[QueryPageEvidence, ...] = Field(min_length=1, max_length=source.MAX_PAGES)


class QueryReceipt(source.QueryModel):
    id: source.Hash
    ordinal: Annotated[int, Field(strict=True, ge=1, le=9_223_372_036_854_775_807)]
    started_at: Instant
    completed_at: Instant
    recorded_at: Instant
    rounds: tuple[QueryRoundEvidence, QueryRoundEvidence]

    @model_validator(mode="after")
    def checked(self):
        pages = tuple(page for turn in self.rounds for page in turn.pages)
        times = tuple(page.received_at for page in pages)
        total = pages[0].total
        count = (total + source.PAGE_SIZE - 1) // source.PAGE_SIZE
        if (
            tuple(turn.number for turn in self.rounds) != (1, 2)
            or self.started_at.year != 2026
            or self.completed_at.year != 2026
            or any(at.year != 2026 for at in times)
            or any(
                tuple(page.page_no for page in turn.pages) != tuple(range(1, count + 1))
                for turn in self.rounds
            )
            or any(page.total != total for page in pages)
            or sum(page.raw_size for page in pages) > source.MAX_TOTAL_BYTES
            or not self.started_at <= times[0] <= times[-1] <= self.completed_at <= self.recorded_at
            or times != tuple(sorted(times))
            or (self.completed_at - self.started_at).total_seconds() > source.MAX_PARENT_SECONDS
            or (self.recorded_at - self.completed_at).total_seconds() > source.MAX_ADMISSION_SECONDS
        ):
            raise ValueError("QUERY_READ_RECEIPT_INVALID")
        return self


class QueryRecord(source.StockDistributionQueryRecord):
    status: Literal["reported"]
    implementation_status: Literal["unverified"]
    payment_status: Literal["unverified"]


class StockDistributionQueryRead(source.QueryModel):
    contract: Literal["stock-distribution-query-read/v1"]
    instrument_id: Literal["XSHG:600519"]
    data_mode: Literal["real", "unavailable"]
    checked_at: Instant
    quality: QueryQuality
    context: QueryContext | None
    snapshot: QuerySnapshot | None
    receipt: QueryReceipt | None
    items: tuple[QueryRecord, ...] = Field(max_length=20)
    next_cursor: str | None

    @model_validator(mode="after")
    def checked(self):
        if self.data_mode == "unavailable":
            if (
                self.context is not None
                or self.snapshot is not None
                or self.receipt is not None
                or self.items
                or self.next_cursor is not None
                or self.quality.model_dump()
                != {
                    "status": "not_collected",
                    "reason_code": "STOCK_DISTRIBUTION_QUERY_NOT_COLLECTED",
                    "reason": EMPTY_REASON,
                }
            ):
                raise ValueError("QUERY_READ_EMPTY_INVALID")
            return self
        context, snapshot, receipt = self.context, self.snapshot, self.receipt
        if context is None or snapshot is None or receipt is None:
            raise ValueError("QUERY_READ_ANCHORS_INVALID")
        end = min(context.offset + context.limit, snapshot.total_reported)
        positions = tuple(range(context.offset + 1, end + 1))
        pages = tuple(page for turn in receipt.rounds for page in turn.pages)
        if (
            self.quality.model_dump()
            != {
                "status": "partial",
                "reason_code": "STOCK_DISTRIBUTION_QUERY_LISTING",
                "reason": REAL_REASON,
            }
            or context.snapshot_id != snapshot.id
            or context.receipt_id != receipt.id
            or context.offset >= snapshot.total_reported
            or tuple(row.position for row in self.items) != positions
            or snapshot.started_at > receipt.started_at
            or snapshot.completed_at > receipt.completed_at
            or snapshot.recorded_at > receipt.recorded_at
            or receipt.recorded_at > self.checked_at
            or any(page.total != snapshot.total_reported for page in pages)
            or any(
                row.ex_date > page.received_at.astimezone(source.ZONE).date()
                for row in self.items
                for page in pages
                if page.page_no == (row.position - 1) // source.PAGE_SIZE + 1
            )
            or any(
                row.ex_date > snapshot.completed_at.astimezone(source.ZONE).date()
                for row in self.items
            )
            or tuple(row.ex_date for row in self.items)
            != tuple(sorted((row.ex_date for row in self.items), reverse=True))
        ):
            raise ValueError("QUERY_READ_PAGE_INVALID")
        expected = (
            encode_cursor(
                snapshot_id=snapshot.id, receipt_id=receipt.id, limit=context.limit, offset=end
            )
            if end < snapshot.total_reported
            else None
        )
        if self.next_cursor != expected:
            raise ValueError("QUERY_READ_CURSOR_INVALID")
        return self


def admit_read(value, *, now):
    try:
        raw = (
            value.model_dump(mode="json", warnings=False)
            if isinstance(value, StockDistributionQueryRead)
            else value
        )
        result = StockDistributionQueryRead.model_validate(raw)
        if result.checked_at != _utc(now):
            raise ValueError("QUERY_READ_CLOCK_INVALID")
        return result
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError, RecursionError):
        raise StockDistributionQueryReadRejected() from None


def empty_query(*, checked_at):
    return admit_read(
        {
            "contract": CONTRACT,
            "instrument_id": source.INSTRUMENT_ID,
            "data_mode": "unavailable",
            "checked_at": checked_at,
            "quality": {
                "status": "not_collected",
                "reason_code": "STOCK_DISTRIBUTION_QUERY_NOT_COLLECTED",
                "reason": EMPTY_REASON,
            },
            "context": None,
            "snapshot": None,
            "receipt": None,
            "items": [],
            "next_cursor": None,
        },
        now=checked_at,
    ).model_dump(mode="json")


def project_query(loaded, *, checked_at, limit, offset):
    """Validate full bounded batches first; only then emit the requested slice."""
    try:
        original = source.validate_frozen(loaded["original_batch"])
        batch = source.validate_frozen(loaded["batch"])
        snapshot, receipt = loaded["snapshot"], loaded["receipt"]
        if (
            snapshot["id"] != original.semantic_digest
            or receipt["id"] != batch.receipt_digest
            or receipt["snapshot_id"] != snapshot["id"]
            or batch.semantic_digest != snapshot["id"]
            or any(row["instrument_id"] != source.INSTRUMENT_ID for row in (snapshot, receipt))
            or snapshot["started_at"] != original.started_at
            or snapshot["completed_at"] != original.completed_at
            or receipt["started_at"] != batch.started_at
            or receipt["completed_at"] != batch.completed_at
        ):
            raise ValueError
        if (
            type(limit) is not int
            or not 1 <= limit <= 20
            or type(offset) is not int
            or not 0 <= offset < batch.total_reported
        ):
            raise StockDistributionQueryReadRejected(
                "STOCK_DISTRIBUTION_QUERY_CONTEXT_MISMATCH", 409
            )
        end = min(offset + limit, batch.total_reported)
        value = {
            "contract": CONTRACT,
            "instrument_id": source.INSTRUMENT_ID,
            "data_mode": "real",
            "checked_at": checked_at,
            "quality": {
                "status": "partial",
                "reason_code": "STOCK_DISTRIBUTION_QUERY_LISTING",
                "reason": REAL_REASON,
            },
            "context": {
                "snapshot_id": snapshot["id"],
                "receipt_id": receipt["id"],
                "query_scope_hash": QUERY_SCOPE_HASH,
                "limit": limit,
                "offset": offset,
            },
            "snapshot": {
                "id": snapshot["id"],
                "source_contract": original.contract,
                "parser_version": original.parser_version,
                "query_scope": original.query_scope,
                "total_reported": original.total_reported,
                **{
                    key: _stored_utc(snapshot[key])
                    for key in ("started_at", "completed_at", "recorded_at")
                },
                **{
                    key: getattr(original, key)
                    for key in (
                        "listing_complete_for_query",
                        "economic_history_complete",
                        "ttm_coverage",
                        "ttm_cash_per_share",
                        "ttm_yield",
                        "server_snapshot_atomicity",
                    )
                },
            },
            "receipt": {
                "id": receipt["id"],
                "ordinal": receipt["ordinal"],
                **{
                    key: _stored_utc(receipt[key])
                    for key in ("started_at", "completed_at", "recorded_at")
                },
                "rounds": [
                    {
                        "number": turn.number,
                        "pages": [
                            page.model_dump(mode="json", exclude={"records"}) for page in turn.pages
                        ],
                    }
                    for turn in batch.rounds
                ],
            },
            "items": [
                {
                    **row.model_dump(mode="json"),
                    "status": "reported",
                    "implementation_status": "unverified",
                    "payment_status": "unverified",
                }
                for row in batch.records[offset:end]
            ],
            "next_cursor": encode_cursor(
                snapshot_id=snapshot["id"], receipt_id=receipt["id"], limit=limit, offset=end
            )
            if end < batch.total_reported
            else None,
        }
        return admit_read(value, now=checked_at).model_dump(mode="json")
    except StockDistributionQueryReadRejected:
        raise
    except (ValueError, TypeError, AttributeError, KeyError, ArithmeticError, RecursionError):
        raise StockDistributionQueryReadRejected() from None
