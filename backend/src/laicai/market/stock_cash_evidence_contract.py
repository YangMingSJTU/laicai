"""Independent issuer cash evidence, never economic coverage or permission.

Private receipts retain original bytes/text and clocks. Public projections keep
notice terms and the independently matched report confirmation distinct.
"""

import hashlib
import json
import re
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

from laicai.market.providers.moutai_cash_confirmation import (
    ReportedCashConfirmation,
    match_confirmation,
)
from laicai.market.providers.moutai_cash_evidence_collection import (
    MAX_PDF_BYTES,
    CollectionBundle,
    parse_sources,
    validate_bundle,
)
from laicai.market.stock_cash_notice_contract import StockCashNotice
from laicai.market.stock_cash_revision_contract import StockCashRevision, match_notice

INSTRUMENT_ID = "XSHG:600519"
MAX_PAYLOAD_BYTES = 8 * 1024 * 1024 + 4096
MAX_ORDINAL = 9_007_199_254_740_991
TICKS_PER_SECOND = 10_000_000
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]


class StockCashEvidenceRejected(ValueError):
    def __init__(self, suffix="INPUT_INVALID"):
        allowed = {"INPUT_INVALID", "DIGEST_INVALID", "TIME_INVALID", "EXPIRED"}
        suffix = suffix if type(suffix) is str and suffix in allowed else "INPUT_INVALID"
        self.code = "STOCK_CASH_EVIDENCE_" + suffix
        super().__init__(self.code)


def received_ticks(value):
    """Compare exact 100ns UTC instants without rewriting original strings."""
    try:
        if type(value) is datetime:
            if value.utcoffset() != timedelta(0):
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
        seconds = ((parsed.date().toordinal() * 24 + parsed.hour) * 60 + parsed.minute) * 60
        return (seconds + parsed.second) * TICKS_PER_SECOND + int((match[1] or "").ljust(7, "0"))
    except Exception:
        raise StockCashEvidenceRejected("TIME_INVALID") from None


def _plain(value, depth=0):
    if depth > 32:
        raise ValueError
    if isinstance(value, BaseModel):
        # model_dump would silently discard model_copy's unknown __dict__ keys.
        fields = type(value).model_fields
        raw = dict(value.__dict__)
        extras = value.__pydantic_extra__
        if set(raw) != set(fields) or extras:
            raise ValueError
        return {key: _plain(item, depth + 1) for key, item in raw.items()}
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
    if value is None or type(value) in (str, int, bool):
        if type(value) is str and len(value) > MAX_PAYLOAD_BYTES:
            raise ValueError
        return value
    raise ValueError


def _canonical(value):
    raw = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    if not 0 < len(raw) <= MAX_PAYLOAD_BYTES:
        raise StockCashEvidenceRejected()
    return raw


def _hash(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _unique(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError
        value[key] = item
    return value


def _no_number(_):
    raise ValueError


def _wire(value):
    raw = value.encode("utf-8") if type(value) is str else value
    if type(raw) is not bytes:
        raw = _canonical(_plain(value))
    if not 0 < len(raw) <= MAX_PAYLOAD_BYTES:
        raise ValueError
    parsed = json.loads(
        raw.decode("utf-8"),
        object_pairs_hook=_unique,
        parse_float=_no_number,
        parse_constant=_no_number,
    )
    if type(parsed) is not dict:
        raise ValueError
    return raw


def _semantic_facts(facts):
    for fact in facts.values():
        fact.pop("received_at")
    return _hash(
        {
            "contract": "stock-cash-evidence-semantic/v1",
            "instrument_id": INSTRUMENT_ID,
            "facts": facts,
        }
    )


def _semantic(bundle):
    return _semantic_facts(parse_sources(bundle).model_dump(mode="json"))


def _receipt(bundle, semantic):
    return _hash(
        {
            "contract": "stock-cash-evidence-receipt/v1",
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
    )

    @model_validator(mode="wrap")
    @classmethod
    def original_fields(cls, value, handler):
        if isinstance(value, BaseModel):
            if type(value) is not cls:
                raise ValueError
            value = _plain(value)
        return handler(value)


class StockCashEvidenceBatch(_Closed):
    contract: Literal["stock-cash-evidence-source/v1"] = "stock-cash-evidence-source/v1"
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
            raise StockCashEvidenceRejected("TIME_INVALID")
        semantic = _semantic(self.bundle)
        if self.semantic_digest != semantic or self.receipt_digest != _receipt(
            self.bundle, semantic
        ):
            raise StockCashEvidenceRejected("DIGEST_INVALID")
        _canonical(_plain(self))
        return self


def assemble(bundle):
    try:
        verified = validate_bundle(bundle)
        semantic = _semantic(verified)
        return StockCashEvidenceBatch(
            bundle=verified, semantic_digest=semantic, receipt_digest=_receipt(verified, semantic)
        )
    except StockCashEvidenceRejected:
        raise
    except Exception:
        raise StockCashEvidenceRejected() from None


def validate_frozen(value):
    try:
        return StockCashEvidenceBatch.model_validate_json(_wire(value))
    except StockCashEvidenceRejected:
        raise
    except Exception:
        raise StockCashEvidenceRejected() from None


def admit(value, *, now):
    batch = validate_frozen(value)
    age = received_ticks(now) - received_ticks(batch.bundle.completed_at)
    if age < 0:
        raise StockCashEvidenceRejected("TIME_INVALID")
    if age > 300 * TICKS_PER_SECOND:
        raise StockCashEvidenceRejected("EXPIRED")
    return batch


class StockCashEvidenceProjection(_Closed):
    contract: Literal["stock-cash-evidence-projection/v1"] = "stock-cash-evidence-projection/v1"
    purpose: Literal["display_only"] = "display_only"
    interim_notice: StockCashNotice
    annual_notice: StockCashNotice
    revision: StockCashRevision
    confirmation: ReportedCashConfirmation
    economic_coverage: Literal["unverified"] = "unverified"
    yield_ttm: Literal[None] = None

    @field_validator("interim_notice", "annual_notice", "revision", "confirmation", mode="before")
    @classmethod
    def raw_fact(cls, value):
        return _plain(value)

    @model_validator(mode="after")
    def matched(self):
        if (
            self.interim_notice.fiscal_period != "interim"
            or self.annual_notice.fiscal_period != "annual"
        ):
            raise StockCashEvidenceRejected()
        match_confirmation(self.interim_notice, self.confirmation)
        match_notice(self.revision, self.annual_notice)
        return self


def public_evidence(value):
    batch = validate_frozen(value)
    return StockCashEvidenceProjection(
        **parse_sources(batch.bundle).model_dump(mode="json")
    ).model_dump(mode="json")


class StockCashEvidenceRead(_Closed):
    contract: Literal["stock-cash-evidence-read/v1"] = "stock-cash-evidence-read/v1"
    scope: Literal["real"] = "real"
    instrument_id: Literal["XSHG:600519"] = INSTRUMENT_ID
    checked_at: StrictStr
    state: Literal["not_collected", "stored"]
    snapshot_id: Hash | None
    receipt_id: Hash | None
    receipt_ordinal: Annotated[StrictInt, Field(ge=1, le=MAX_ORDINAL)] | None
    recorded_at: StrictStr | None
    started_at: StrictStr | None
    completed_at: StrictStr | None
    evidence: StockCashEvidenceProjection | None

    @field_validator("evidence", mode="before")
    @classmethod
    def raw_evidence(cls, value):
        return None if value is None else _plain(value)

    @model_validator(mode="after")
    def boundary(self):
        checked = received_ticks(self.checked_at)
        fields = (
            self.snapshot_id,
            self.receipt_id,
            self.receipt_ordinal,
            self.recorded_at,
            self.started_at,
            self.completed_at,
            self.evidence,
        )
        if self.state == "not_collected":
            if any(value is not None for value in fields):
                raise StockCashEvidenceRejected()
            return self
        if any(value is None for value in fields):
            raise StockCashEvidenceRejected()
        if self.snapshot_id != _semantic_facts(
            {
                key: getattr(self.evidence, key).model_dump(mode="json")
                for key in ("interim_notice", "annual_notice", "revision", "confirmation")
            }
        ):
            raise StockCashEvidenceRejected("DIGEST_INVALID")
        start, end, recorded = (
            received_ticks(value)
            for value in (
                self.started_at,
                self.completed_at,
                self.recorded_at,
            )
        )
        if not start <= end <= recorded <= checked or end - start > 55 * TICKS_PER_SECOND:
            raise StockCashEvidenceRejected("TIME_INVALID")
        if recorded - end > 300 * TICKS_PER_SECOND:
            raise StockCashEvidenceRejected("TIME_INVALID")
        previous, size = start, 0
        for fact in (
            self.evidence.interim_notice,
            self.evidence.annual_notice,
            self.evidence.revision,
            self.evidence.confirmation,
        ):
            received = received_ticks(fact.received_at)
            if not previous <= received <= end:
                raise StockCashEvidenceRejected("TIME_INVALID")
            previous = received
            size += fact.document_size
        if size > MAX_PDF_BYTES:
            raise StockCashEvidenceRejected()
        return self


def database_stamp(value):
    if type(value) is not datetime or value.utcoffset() is None:
        raise StockCashEvidenceRejected("TIME_INVALID")
    return value.astimezone(UTC).isoformat()
