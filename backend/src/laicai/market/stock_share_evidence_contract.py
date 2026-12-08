"""Independent share-source batches, source receipts and display-only projection."""

import hashlib
import json
from datetime import UTC, datetime, timedelta
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_validator, model_validator

from laicai.market.providers.moutai_share_evidence_collection import (
    CollectionBundle,
    parse_sources,
    validate_bundle,
)
from laicai.market.stock_share_fact_contract import (
    INSTRUMENT_ID,
    Hash,
    MatchedStockShareFacts,
    ReportedStockShares,
    StockShareCancellationConfirmation,
)
from laicai.market.stock_share_fact_contract import (
    received_ticks as _source_ticks,
)

MAX_PAYLOAD_BYTES = 6 * 1024 * 1024
MAX_ORDINAL = 9_007_199_254_740_991
TICKS_PER_SECOND = 10_000_000


class StockShareEvidenceRejected(ValueError):
    def __init__(self, suffix="INPUT_INVALID"):
        allowed = {"INPUT_INVALID", "DIGEST_INVALID", "TIME_INVALID", "EXPIRED"}
        suffix = suffix if type(suffix) is str and suffix in allowed else "INPUT_INVALID"
        self.code = "STOCK_SHARE_EVIDENCE_" + suffix
        super().__init__(self.code)


def database_stamp(value):
    if type(value) is not datetime or value.utcoffset() != timedelta(0):
        raise StockShareEvidenceRejected("TIME_INVALID")
    return value.astimezone(UTC).isoformat()


def received_ticks(value):
    try:
        return _source_ticks(database_stamp(value) if type(value) is datetime else value)
    except Exception:
        raise StockShareEvidenceRejected("TIME_INVALID") from None


def _canonical(value):
    try:
        raw = json.dumps(
            value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
        if not 0 < len(raw) <= MAX_PAYLOAD_BYTES:
            raise ValueError
        return raw
    except Exception:
        raise StockShareEvidenceRejected() from None


def _hash(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _semantic_facts(facts):
    # Fresh JSON-native copies only: do not mutate or trust any cached model.
    selected = {name: facts[name] for name in ("cancellation", "report")}
    for fact in selected.values():
        fact.pop("received_at")
    return _hash(
        {
            "contract": "stock-share-evidence-semantic/v1",
            "instrument_id": INSTRUMENT_ID,
            "facts": selected,
        }
    )


def _semantic(bundle):
    return _semantic_facts(parse_sources(bundle).model_dump(mode="json"))


def _receipt(bundle, semantic):
    return _hash(
        {
            "contract": "stock-share-evidence-receipt/v1",
            "instrument_id": INSTRUMENT_ID,
            "semantic_digest": semantic,
            "bundle": bundle.model_dump(mode="json"),
        }
    )


class _Closed(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        validate_default=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )

    @model_validator(mode="wrap")
    @classmethod
    def original_fields(cls, value, handler):
        if isinstance(value, BaseModel):
            if type(value) is not cls:
                raise StockShareEvidenceRejected()
            fields, extra = dict(value.__dict__), value.__pydantic_extra__
            if set(fields) != set(cls.model_fields) or value.__pydantic_private__ is not None:
                raise StockShareEvidenceRejected()
            if extra is not None and type(extra) is not dict:
                raise StockShareEvidenceRejected()
            extra = extra or {}
            if fields.keys() & extra.keys():
                raise StockShareEvidenceRejected()
            value = fields | extra
        return handler(value)


class StockShareEvidenceBatch(_Closed):
    contract: Literal["stock-share-evidence-source/v1"] = "stock-share-evidence-source/v1"
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    bundle: CollectionBundle
    semantic_digest: Hash
    receipt_digest: Hash

    @field_validator("bundle", mode="before")
    @classmethod
    def source(cls, value):
        return validate_bundle(value)

    @model_validator(mode="after")
    def checked(self):
        duration = received_ticks(self.bundle.completed_at) - received_ticks(self.bundle.started_at)
        if not 0 <= duration <= 55 * TICKS_PER_SECOND:
            raise StockShareEvidenceRejected("TIME_INVALID")
        semantic = _semantic(self.bundle)
        if self.semantic_digest != semantic or self.receipt_digest != _receipt(
            self.bundle, semantic
        ):
            raise StockShareEvidenceRejected("DIGEST_INVALID")
        _canonical(self.model_dump(mode="json"))
        return self


def make(bundle):
    try:
        verified = validate_bundle(bundle)
        semantic = _semantic(verified)
        return StockShareEvidenceBatch(
            bundle=verified, semantic_digest=semantic, receipt_digest=_receipt(verified, semantic)
        )
    except StockShareEvidenceRejected:
        raise
    except Exception:
        raise StockShareEvidenceRejected() from None


assemble = make


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _no_number(_):
    raise ValueError


def validate_frozen(value):
    try:
        if type(value) in (str, bytes):
            raw = value.encode("utf-8") if type(value) is str else value
            if not 0 < len(raw) <= MAX_PAYLOAD_BYTES:
                raise ValueError
            value = json.loads(
                raw.decode("utf-8"),
                object_pairs_hook=_unique,
                parse_float=_no_number,
                parse_constant=_no_number,
            )
        if type(value) is not dict and type(value) is not StockShareEvidenceBatch:
            raise ValueError
        return StockShareEvidenceBatch.model_validate(value)
    except StockShareEvidenceRejected:
        raise
    except Exception:
        raise StockShareEvidenceRejected() from None


def admit(value, *, now):
    batch = validate_frozen(value)
    age = received_ticks(now) - received_ticks(batch.bundle.completed_at)
    if age < 0:
        raise StockShareEvidenceRejected("TIME_INVALID")
    if age > 300 * TICKS_PER_SECOND:
        raise StockShareEvidenceRejected("EXPIRED")
    return batch


class StockShareEvidenceProjection(_Closed):
    contract: Literal["stock-share-evidence-projection/v1"] = "stock-share-evidence-projection/v1"
    purpose: Literal["display_only"] = "display_only"
    cancellation: StockShareCancellationConfirmation
    report: ReportedStockShares
    share_history_coverage: Literal["unverified"] = "unverified"
    holder_conversion_coverage: Literal["unverified"] = "unverified"

    @model_validator(mode="after")
    def checked(self):
        MatchedStockShareFacts(cancellation=self.cancellation, report=self.report)
        return self


def public_evidence(value):
    batch = validate_frozen(value)
    matched = parse_sources(batch.bundle)
    return StockShareEvidenceProjection(
        cancellation=matched.cancellation,
        report=matched.report,
    ).model_dump(mode="json")
