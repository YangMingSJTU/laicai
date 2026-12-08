"""Immutable 510300 source batches; no price, yield or economic permission.

Semantic identity excludes collection clocks and raw listing formatting, not
report document facts. Receipt identity binds the complete original bundle.
"""

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, model_validator

from laicai.market.fund_cash_report_contract import (
    FundCashReport,
    FundCashReportEvent,
    FundUnitMovement,
)
from laicai.market.providers.sse_fund_cash_collection import CollectionBundle, ListingFrame
from laicai.market.providers.sse_fund_cash_listing import parse_listing_page, validate_two_rounds

MAX_PAYLOAD_BYTES = 8 * 1024 * 1024 + 4096
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
TICKS_PER_SECOND = 10_000_000


class FundCashSourceRejected(ValueError):
    def __init__(self, code="FUND_CASH_SOURCE_INPUT_INVALID"):
        allowed = {
            "FUND_CASH_SOURCE_INPUT_INVALID",
            "FUND_CASH_SOURCE_DIGEST_INVALID",
            "FUND_CASH_SOURCE_TIME_INVALID",
            "FUND_CASH_SOURCE_EXPIRED",
        }
        self.code = (
            code if type(code) is str and code in allowed else "FUND_CASH_SOURCE_INPUT_INVALID"
        )
        super().__init__(self.code)


class FundCashSourceBatch(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        validate_default=True,
        revalidate_instances="always",
    )
    contract: Literal["fund-cash-source/v1"] = "fund-cash-source/v1"
    instrument_id: Literal["XSHG:510300"] = "XSHG:510300"
    bundle: CollectionBundle
    semantic_digest: Hash
    receipt_digest: Hash

    @model_validator(mode="after")
    def checked(self):
        _duration(self.bundle)
        expected_semantic = _semantic(self.bundle)
        if self.semantic_digest != expected_semantic or self.receipt_digest != _receipt(
            self.bundle, expected_semantic
        ):
            raise FundCashSourceRejected("FUND_CASH_SOURCE_DIGEST_INVALID")
        _canonical(self.model_dump(mode="json"))
        return self


def received_ticks(value):
    """UTC 100ns ordering only; preserve the caller's original receipt string."""
    try:
        if type(value) is datetime:
            if value.tzinfo is None or value.utcoffset() != timedelta(0):
                raise ValueError
            value = value.isoformat()
        if type(value) is not str:
            raise ValueError
        match = re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.([0-9]{1,7}))?(?:Z|\+00:00)",
            value,
        )
        if match is None:
            raise ValueError
        parsed = datetime.fromisoformat(value)
        seconds = (
            (parsed.date().toordinal() * 24 + parsed.hour) * 60 + parsed.minute
        ) * 60 + parsed.second
        return seconds * TICKS_PER_SECOND + int((match[1] or "").ljust(7, "0"))
    except Exception:
        raise FundCashSourceRejected("FUND_CASH_SOURCE_TIME_INVALID") from None


def _duration(bundle):
    duration = received_ticks(bundle.completed_at) - received_ticks(bundle.started_at)
    if not 0 <= duration <= 55 * TICKS_PER_SECOND:
        raise FundCashSourceRejected("FUND_CASH_SOURCE_TIME_INVALID")


def _canonical(value):
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise FundCashSourceRejected()
    return raw


def _hash(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _plain(value, depth=0):
    if depth > 32:
        raise ValueError
    if isinstance(value, BaseModel):
        known = (
            FundCashSourceBatch,
            CollectionBundle,
            ListingFrame,
            FundCashReport,
            FundCashReportEvent,
            FundUnitMovement,
        )
        if type(value) not in known:
            raise ValueError
        # In particular, do not dump model_copy's unknown keys before validation.
        return type(value).model_validate(value).model_dump(mode="json")
    if type(value) is dict:
        if len(value) > 10_000 or any(type(key) is not str for key in value):
            raise ValueError
        return {key: _plain(item, depth + 1) for key, item in value.items()}
    if type(value) in (list, tuple):
        if len(value) > 10_000:
            raise ValueError
        return [_plain(item, depth + 1) for item in value]
    if type(value) is date:
        return value.isoformat()
    if value is None or type(value) in (str, int, bool, float):
        if type(value) is str and len(value) > MAX_PAYLOAD_BYTES:
            raise ValueError
        return value
    raise ValueError


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError
        value[key] = item
    return value


def _no_number(_value):
    raise ValueError


def _wire(value):
    if type(value) is str:
        raw = value.encode("utf-8")
    elif type(value) is bytes:
        raw = value
    else:
        raw = _canonical(_plain(value))
    if not 0 < len(raw) <= MAX_PAYLOAD_BYTES:
        raise ValueError
    parsed = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_unique,
        parse_constant=_no_number,
        parse_float=_no_number,
    )
    if type(parsed) is not dict:
        raise ValueError
    return raw, parsed


def _read(model, value):
    try:
        if type(value) is model:
            result = model.model_validate(value)
            _canonical(result.model_dump(mode="json"))
        else:
            raw, _data = _wire(value)
            result = model.model_validate_json(raw)
        return result
    except FundCashSourceRejected:
        raise
    except Exception:
        raise FundCashSourceRejected() from None


def _semantic(bundle):
    rounds = []
    for frames in (bundle.round_one, bundle.round_two):
        rounds.append(
            tuple(
                parse_listing_page(
                    frame.raw_utf8.encode("utf-8"),
                    start=frame.start,
                    end=frame.end,
                    page=frame.page,
                    received_at=frame.received_at,
                )
                for frame in frames
            )
        )
    validate_two_rounds(*rounds)
    pages = [
        {
            "start": page.start.isoformat(),
            "end": page.end.isoformat(),
            "source_url": page.source_url,
            "page": page.page,
            "total_records": page.total_records,
            "total_pages": page.total_pages,
            "page_size": page.page_size,
            "metadata": json.loads(page.raw_metadata),
            "rows": [dict(row.raw_fields) for row in page.rows],
        }
        for page in rounds[0]
    ]
    return _hash(
        {
            "contract": "fund-cash-source-semantic/v1",
            "instrument_id": "XSHG:510300",
            "pages": pages,
            "reports": [
                report.model_dump(mode="json", exclude={"received_at"}) for report in bundle.reports
            ],
        }
    )


def _receipt(bundle, semantic):
    return _hash(
        {
            "contract": "fund-cash-source-receipt/v1",
            "instrument_id": "XSHG:510300",
            "semantic_digest": semantic,
            "bundle": bundle.model_dump(mode="json"),
        }
    )


def assemble(bundle):
    """Seal a wholly re-admitted source bundle, without imposing current freshness."""
    try:
        verified = _read(CollectionBundle, bundle)
        _duration(verified)
        semantic = _semantic(verified)
        return FundCashSourceBatch(
            bundle=verified,
            semantic_digest=semantic,
            receipt_digest=_receipt(verified, semantic),
        )
    except FundCashSourceRejected:
        raise
    except Exception:
        raise FundCashSourceRejected() from None


def validate_frozen(value):
    """Historical replay validates original evidence/digests, never today's age."""
    return _read(FundCashSourceBatch, value)


def admit(value, *, now):
    """A new publication must register within the original 300-second receipt window."""
    batch = validate_frozen(value)
    completed, current = received_ticks(batch.bundle.completed_at), received_ticks(now)
    if current < completed:
        raise FundCashSourceRejected("FUND_CASH_SOURCE_TIME_INVALID")
    if current - completed > 300 * TICKS_PER_SECOND:
        raise FundCashSourceRejected("FUND_CASH_SOURCE_EXPIRED")
    return batch


def _bundle_for_digest(value):
    if type(value) is FundCashSourceBatch:
        return validate_frozen(value).bundle
    if type(value) is CollectionBundle:
        bundle = _read(CollectionBundle, value)
    else:
        try:
            raw, parsed = _wire(value)
        except FundCashSourceRejected:
            raise
        except Exception:
            raise FundCashSourceRejected() from None
        if parsed.get("contract") == "fund-cash-source/v1":
            return validate_frozen(raw).bundle
        bundle = _read(CollectionBundle, raw)
    _duration(bundle)
    return bundle


def semantic_digest(value):
    return _semantic(_bundle_for_digest(value))


def receipt_digest(value):
    bundle = _bundle_for_digest(value)
    return _receipt(bundle, _semantic(bundle))
