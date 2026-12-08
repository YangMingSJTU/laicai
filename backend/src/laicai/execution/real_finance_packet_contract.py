"""Closed engineering candidate, not an approval or a financial provider.

Intrinsic consistency does not authenticate supplied mappings. Only the separate
fixed-snapshot reader establishes where they were read. No read/export clock is
part of the content hash; original source clocks remain part of that hash.
"""

import hashlib
import json
import re
from datetime import date, datetime, timedelta
from decimal import Context, Decimal, localcontext
from typing import Annotated, Literal

from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from laicai.execution import real_session_close_projection as close
from laicai.market import calendar_receipt_contract as calendar_capture
from laicai.research.moving_average import DailyClose, observe_trend
from laicai.research.pipeline import digest

CONTRACT = "real-finance-review-candidate/v2"
MAX_BYTES = 16 * 1024 * 1024
BLOCKERS = (
    "OPENING_SESSION_EVIDENCE_NOT_ESTABLISHED",
    "ACTUAL_OPENING_PRICE_AND_AVAILABILITY_NOT_ESTABLISHED",
    "CORPORATE_ACTION_ASOF_COVERAGE_NOT_ESTABLISHED",
    "EXECUTION_RULES_NOT_REVIEWED",
    "FINANCIAL_USE_REQUIRES_INDEPENDENT_EXACT_PAYLOAD_REVIEW",
)
_CONTEXT = re.compile(r"v1:([0-9a-f]{64}):(none|[0-9a-f]{64}):([1-9][0-9]{0,18})\Z", re.ASCII)
_NAME = Annotated[str, StringConstraints(pattern=r"\A[A-Za-z_][A-Za-z0-9_]{0,62}\z", strict=True)]


class PacketRejected(ValueError):
    def __init__(self):
        self.code = "REAL_FINANCE_PACKET_INVALID"
        super().__init__(self.code)


def fixed_selection(view_context, snapshot_id):
    """Parse an explicit original view; no empty/latest/fallback representation."""
    match = _CONTEXT.fullmatch(view_context) if type(view_context) is str else None
    if (
        match is None
        or type(snapshot_id) is not str
        or match[1] != snapshot_id
        or int(match[3]) > 2**63 - 1
    ):
        raise PacketRejected()
    return match[1], None if match[2] == "none" else match[2], int(match[3])


class DatabaseIdentity(close.Closed):
    database: _NAME
    oid: int = Field(ge=1, le=2**32 - 1)
    owner: _NAME
    owner_oid: int = Field(ge=1, le=2**32 - 1)
    marker: Annotated[str, StringConstraints(max_length=4096, strict=True)] | None
    system_identifier: Annotated[
        str, StringConstraints(pattern=r"\A[1-9][0-9]{0,19}\z", strict=True)
    ]

    @field_validator("system_identifier")
    @classmethod
    def uint64(cls, value):
        if int(value) > 2**64 - 1:
            raise ValueError("uint64 cluster identity required")
        return value


class Selection(close.Closed):
    view_context: Annotated[str, StringConstraints(max_length=160, strict=True)]
    snapshot_id: close.Hash
    watermark: int = Field(ge=1, le=2**63 - 1)
    strategy_result_id: close.Hash | None

    @model_validator(mode="after")
    def exact_context(self):
        if fixed_selection(self.view_context, self.snapshot_id) != (
            self.snapshot_id,
            self.strategy_result_id,
            self.watermark,
        ):
            raise ValueError("original fixed context mismatch")
        return self


class StrategyParameters(close.Closed):
    fast_period: Literal[5]
    slow_period: Literal[20]
    price_basis: Literal["unadjusted"]


class OriginalStrategy(close.Closed):
    id: Annotated[str, StringConstraints(min_length=1, max_length=128, strict=True)]
    code_hash: close.Hash
    parameters: StrategyParameters
    output_type: Literal["trend_observation"]


class Publication(close.Closed):
    id: close.Hash
    sequence: int = Field(ge=1, le=2**63 - 1)
    instrument_id: Literal["XSHG:510300"]
    strategy_version_id: Annotated[
        str, StringConstraints(min_length=1, max_length=128, strict=True)
    ]
    snapshot_id: close.Hash
    input_hash: close.Hash
    decision_date: date
    observed_at: close.Clock
    kind: Literal["formal", "initialization", "backfill", "revision"]
    status: Literal["bullish", "neutral"]
    reason_code: Annotated[str, StringConstraints(min_length=1, max_length=64, strict=True)] | None
    ma5: Annotated[Decimal, Field(gt=0, max_digits=38, decimal_places=20)]
    ma20: Annotated[Decimal, Field(gt=0, max_digits=38, decimal_places=20)]
    run_id: Annotated[str, StringConstraints(min_length=1, max_length=64, strict=True)]
    attempt: int = Field(ge=1, le=2**31 - 1)
    revises_id: close.Hash | None

    @field_validator("ma5", "ma20", mode="before")
    @classmethod
    def original_decimal(cls, value):
        if type(value) not in (str, Decimal):
            raise ValueError("original decimal required")
        result = Decimal(value)
        if not result.is_finite() or result <= 0:
            raise ValueError("finite positive original result required")
        return result

    @model_validator(mode="after")
    def original_id(self):
        if (
            self.id
            != digest(
                {"input_hash": self.input_hash, "instrument": self.instrument_id, "kind": self.kind}
            )
            or self.revises_id == self.id
        ):
            raise ValueError("original publication identity mismatch")
        return self


class OriginalAvailability(close.Closed):
    market_raw_response: Literal["not_loaded_or_located"]
    market_receipts: Literal["original_bar_received_at_only"]
    calendar_source_receipt: Literal["included_exact_original_receipt"]
    public_documents: Literal["reference_hashes_only_not_reopened"]


class UseLimits(close.Closed):
    scope: Literal["private_engineering_review_only"]
    financial_use: Literal["not_approved_by_packet"]
    derived_business_export: Literal["not_granted_by_packet"]
    source_terms: Literal["original_access_retention_and_purpose_restrictions_preserved"]


class ProposedOpportunity(close.Closed):
    decision_date: date
    minimum_history: Literal[20]
    execution_session: Literal["not_established"]
    opening_price: Literal["not_established"]
    strategy_result: Literal["original_sealed_reference_only"]


class OriginalCalendarReceipt(close.Closed):
    id: close.Hash
    calendar_snapshot_id: close.Hash
    registered_at: close.Clock
    payload: dict

    @field_validator("registered_at")
    @classmethod
    def utc_registered_clock(cls, value):
        if value.utcoffset() != timedelta(0):
            raise ValueError("original UTC insert clock required")
        return value


def _calendar_receipt_originals(projection, receipt):
    """Rebuild retained metadata, not source IO, approval or historical commit proof.

    The reader separately bounds registered_at by its actual checked clock. A
    later INSERT clock is allowed here; matching evidence does not assert it was
    registered or committed at the original snapshot cutoff.
    """
    from laicai.market.collection import calendar_for_capture

    capture = calendar_capture.capture_from_payload(receipt.payload)
    calendar = calendar_for_capture(capture)
    expected_id = digest({"mode": "real", **calendar.model_dump(mode="json")})
    expected = close.SealedCalendar.model_validate(
        {
            "id": expected_id,
            "venue": calendar.venue,
            "timezone": calendar.timezone,
            "data_mode": "real",
            "covered_start": calendar.covered_start,
            "covered_end": calendar.covered_end,
            "as_of": calendar.as_of,
            "verified": calendar.verified,
            "sessions": [item.model_dump(mode="json") for item in calendar.sessions],
            "evidence": calendar.model_dump(mode="json", exclude={"sessions"}),
        }
    )
    if (
        receipt.id != calendar_capture.capture_id(capture)
        or receipt.calendar_snapshot_id != expected_id
        or projection.snapshot.calendar_id != expected_id
        or projection.calendar.model_dump(mode="json") != expected.model_dump(mode="json")
        or capture.received_at > receipt.registered_at
    ):
        raise ValueError("exact calendar capture and original snapshot required")


def _fixed_ma_originals(projection, publication):
    """Check the declared fixed rule; never execute or replace historical code.

    The same pure kernel and exact Decimal comparison serve the normal MA
    reader. All original projection members have already been seal-validated;
    pass the complete input and let that kernel choose its final 5/20 window.
    """
    bars, snapshot, calendar = projection.rows, projection.snapshot, projection.calendar
    result = observe_trend(
        [
            DailyClose(
                row.bar.trading_date,
                row.bar.close,
                row.bar.completed_at,
                row.bar.received_at,
                True,
            )
            for row in bars
        ],
        expected_trading_dates=[
            item.trading_date
            for item in calendar.sessions
            if bars[0].bar.trading_date <= item.trading_date <= snapshot.decision_date
        ],
        decision_date=snapshot.decision_date,
        cutoff=snapshot.cutoff,
        calendar_verified=True,
        market_timezone=calendar.timezone,
        session_close_by_date={item.trading_date: item.close_at for item in calendar.sessions},
    )
    if (
        result.status not in ("bullish", "neutral")
        or publication.status != result.status
        or publication.reason_code != result.reason_code
        or publication.ma5 != result.ma5
        or publication.ma20 != result.ma20
    ):
        raise ValueError("original fixed MA formula mismatch")


class Candidate(close.Closed):
    contract: Literal["real-finance-review-candidate/v2"]
    purpose: Literal["candidate_only"]
    database_identity: DatabaseIdentity
    selection: Selection
    source_strategy: OriginalStrategy
    source_publication: Publication
    close_projection: close.Projection
    calendar_receipt: OriginalCalendarReceipt
    original_availability: OriginalAvailability
    proposed_opportunity: ProposedOpportunity
    use_limits: UseLimits
    blockers: tuple[str, ...] = Field(min_length=5, max_length=5)

    @model_validator(mode="after")
    def original_bindings(self):
        projection, publication = self.close_projection, self.source_publication
        snapshot, strategy = projection.snapshot, self.source_strategy
        if (
            self.blockers != BLOCKERS
            or self.selection.snapshot_id != snapshot.id
            or publication.sequence > self.selection.watermark
            or publication.instrument_id != snapshot.instrument_id
            or publication.snapshot_id != snapshot.id
            or publication.input_hash != snapshot.input_hash
            or publication.decision_date != snapshot.decision_date
            or publication.observed_at < snapshot.cutoff
            or publication.strategy_version_id != strategy.id
            or projection.source_strategy.id != strategy.id
            or projection.source_strategy.code_hash != strategy.code_hash
            or self.proposed_opportunity.decision_date != snapshot.decision_date
            or len(projection.rows) < self.proposed_opportunity.minimum_history
        ):
            raise ValueError("complete fixed original bindings required")
        _fixed_ma_originals(projection, publication)
        _calendar_receipt_originals(projection, self.calendar_receipt)
        return self


def _plain(value, depth=0):
    if depth > 40:
        raise PacketRejected()
    if isinstance(value, BaseModel):
        value_dict = dict(vars(value))
        extras = value.__pydantic_extra__
        if extras:
            if value_dict.keys() & extras.keys():
                raise PacketRejected()
            value_dict.update(extras)
        return _plain(value_dict, depth + 1)
    if type(value) is dict:
        if any(type(key) is not str for key in value):
            raise PacketRejected()
        return {key: _plain(item, depth + 1) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [_plain(item, depth + 1) for item in value]
    if isinstance(value, datetime):
        if value.utcoffset() is None:
            raise PacketRejected()
        return value.isoformat()
    if type(value) is date:
        return value.isoformat()
    if type(value) is Decimal:
        if not value.is_finite():
            raise PacketRejected()
        return str(value)
    if value is None or type(value) in (str, int, bool):
        return value
    raise PacketRejected()


def _bytes(value):
    raw = json.dumps(
        _plain(value), sort_keys=True, ensure_ascii=True, allow_nan=False, separators=(",", ":")
    ).encode("ascii")
    if not 0 < len(raw) <= MAX_BYTES:
        raise PacketRejected()
    return raw


def admit_candidate(value) -> Candidate:
    try:
        with localcontext(Context(prec=50)):
            return Candidate.model_validate_json(_bytes(value))
    except (ValueError, TypeError, ArithmeticError, KeyError, AttributeError, RecursionError):
        raise PacketRejected() from None


def candidate_bytes(value) -> bytes:
    return _bytes(admit_candidate(value))


def candidate_id(value) -> str:
    return hashlib.sha256(candidate_bytes(value)).hexdigest()


def decode_candidate(raw: bytes) -> Candidate:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise PacketRejected()
            result[key] = value
        return result

    try:
        if type(raw) is not bytes or not 0 < len(raw) <= MAX_BYTES:
            raise PacketRejected()
        value = json.loads(
            raw,
            object_pairs_hook=pairs,
            parse_constant=lambda _: (_ for _ in ()).throw(PacketRejected()),
        )
        return admit_candidate(value)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        raise PacketRejected() from None


def build_candidate(
    *, database_identity, view_context, source_strategy, publication, projection, calendar_receipt
):
    original = close.admit_projection(projection)
    _, selected, watermark = fixed_selection(view_context, original.snapshot.id)
    return admit_candidate(
        {
            "contract": CONTRACT,
            "purpose": "candidate_only",
            "database_identity": database_identity,
            "selection": {
                "view_context": view_context,
                "snapshot_id": original.snapshot.id,
                "watermark": watermark,
                "strategy_result_id": selected,
            },
            "source_strategy": source_strategy,
            "source_publication": publication,
            "close_projection": original,
            "calendar_receipt": calendar_receipt,
            "original_availability": {
                "market_raw_response": "not_loaded_or_located",
                "market_receipts": "original_bar_received_at_only",
                "calendar_source_receipt": "included_exact_original_receipt",
                "public_documents": "reference_hashes_only_not_reopened",
            },
            "proposed_opportunity": {
                "decision_date": original.snapshot.decision_date,
                "minimum_history": 20,
                "execution_session": "not_established",
                "opening_price": "not_established",
                "strategy_result": "original_sealed_reference_only",
            },
            "use_limits": {
                "scope": "private_engineering_review_only",
                "financial_use": "not_approved_by_packet",
                "derived_business_export": "not_granted_by_packet",
                "source_terms": "original_access_retention_and_purpose_restrictions_preserved",
            },
            "blockers": BLOCKERS,
        }
    )
