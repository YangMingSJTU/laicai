"""Closed original use-review facts and pure current-issuance admission.

The original receipt strings are deliberately preserved: changing ``+00:00``
to ``Z`` would change the independently recorded review digest. Historical
validation never consults today's approval maps or replaces frozen receipts.
"""

import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    ValidationError,
    field_validator,
    model_validator,
)

from laicai.market import baostock_prediction_review as current
from laicai.market import source_policy

ORIGINAL_REVIEW_HASH = "a578f1a17285842c2ef292c90b7c84da4386c3d682cd0e0cc87f9facf620cf9c"
Hash = Annotated[StrictStr, Field(pattern=r"^[0-9a-f]{64}$")]
Text = Annotated[StrictStr, Field(min_length=1, max_length=2000)]
Timestamp = Annotated[StrictStr, Field(min_length=20, max_length=64)]


def digest(value) -> str:
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode()
    ).hexdigest()


def _moment(value: str) -> datetime:
    moment = datetime.fromisoformat(value)
    if moment.utcoffset() is None:
        raise ValueError("An aware original receipt timestamp is required")
    return moment


class ReviewModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", revalidate_instances="always")

    @classmethod
    def model_validate(cls, obj, **kwargs):
        # Pydantic's instance revalidation may normalize private storage before
        # its before validators. Check the actual supplied object first.
        validate_review_instances(obj)
        return super().model_validate(obj, **kwargs)

    @model_validator(mode="before")
    @classmethod
    def closed_original_instances(cls, value):
        validate_review_instances(value)
        return value


class ReviewDocument(ReviewModel):
    name: Literal["home.md", "DailyUpdates.md", "agreement", "disclaimer"]
    method: Literal["GET", "POST"]
    url: Annotated[StrictStr, Field(min_length=1, max_length=512)]
    byte_length: Annotated[StrictInt, Field(ge=1, le=4 * 1024 * 1024)]
    sha256: Hash
    received_at: Timestamp

    @field_validator("received_at")
    @classmethod
    def aware_original_string(cls, value):
        _moment(value)
        return value


class ReviewScope(ReviewModel):
    personal_local_only: StrictBool
    direction_research: StrictBool
    public_hosting: StrictBool
    redistribution: StrictBool
    derived_export: StrictBool
    commercial_use: StrictBool
    order_submission: StrictBool
    simulation: StrictBool

    @model_validator(mode="after")
    def private_direction_only(self):
        if any(
            value is not (key in {"personal_local_only", "direction_research"})
            for key, value in self.model_dump().items()
        ):
            raise ValueError("Only the original private direction scope is supported")
        return self


class ReviewPayload(ReviewModel):
    contract: Literal["baostock-local-prediction-use-review/v1"]
    reviewed_at: Timestamp
    source_id: Annotated[StrictStr, Field(min_length=1, max_length=128)]
    source_evidence_hash: Hash
    instrument_id: Annotated[StrictStr, Field(min_length=1, max_length=64)]
    calendar_year: Annotated[StrictInt, Field(ge=1, le=9999)]
    purpose: Literal["personal_local_direction_research"]
    documents: tuple[ReviewDocument, ReviewDocument, ReviewDocument, ReviewDocument]
    scope: ReviewScope
    basis: Text
    remaining_ambiguity: Text
    official_authorization_letter: StrictBool

    @field_validator("reviewed_at")
    @classmethod
    def aware_original_string(cls, value):
        _moment(value)
        return value

    @model_validator(mode="after")
    def original_receipt_order(self):
        clocks = [_moment(item.received_at) for item in self.documents]
        if (
            clocks != sorted(clocks)
            or clocks[-1] > _moment(self.reviewed_at)
            or self.official_authorization_letter is not False
        ):
            raise ValueError("Original ordered receipts and bounded review are required")
        return self


class PredictionUseReview(ReviewModel):
    review_hash: Hash
    payload: ReviewPayload

    @model_validator(mode="after")
    def original_frozen_review(self):
        # This fixed historical digest is independent of the live module/map.
        if (
            self.review_hash != ORIGINAL_REVIEW_HASH
            or digest(self.payload.model_dump(mode="json")) != self.review_hash
        ):
            raise ValueError("The complete original independent use review is required")
        return self


class UseReviewRejected(ValueError):
    def __init__(self, code="PREDICTION_USE_REVIEW_INVALID"):
        self.code = code
        super().__init__(code)


def validate_review_instances(value, _ancestors=None) -> None:
    """Reject hidden instance fields before model_dump can silently omit them.

    Frozen Pydantic models are shallow: model_copy may attach unknown fields to
    __dict__ even when extra=forbid. Walk the actual four closed model types and
    nested containers before serializing any part of this evidence.
    """
    if not isinstance(value, (BaseModel, dict, tuple, list)):
        return
    ancestors = set() if _ancestors is None else _ancestors
    identity = id(value)
    if identity in ancestors:
        raise UseReviewRejected()
    ancestors.add(identity)
    try:
        if isinstance(value, BaseModel):
            if (
                type(value) not in {PredictionUseReview, ReviewPayload, ReviewScope, ReviewDocument}
                or set(vars(value)) != set(type(value).model_fields)
                or getattr(value, "__pydantic_extra__", None)
                or getattr(value, "__pydantic_private__", None)
            ):
                raise UseReviewRejected()
            children = vars(value).values()
        else:
            children = value.values() if isinstance(value, dict) else value
        for child in children:
            validate_review_instances(child, ancestors)
    finally:
        ancestors.remove(identity)


def _validated(value) -> PredictionUseReview:
    try:
        validate_review_instances(value)
        raw = value.model_dump(mode="python") if isinstance(value, PredictionUseReview) else value
        return PredictionUseReview.model_validate(raw)
    except (ValidationError, TypeError, ValueError, AttributeError):
        raise UseReviewRejected() from None


def validate_prediction_review(
    value, *, instrument_id, generated_at, resolved_target
) -> PredictionUseReview:
    """Revalidate the original frozen fact, without any live approval lookup."""
    review = _validated(value)
    try:
        payload = review.payload
        if (
            not isinstance(generated_at, datetime)
            or generated_at.utcoffset() is None
            or _moment(payload.reviewed_at) > generated_at
            or instrument_id != payload.instrument_id
            or any(
                type(day) is not date or day.year != payload.calendar_year
                for day in (resolved_target.start_date, resolved_target.end_date)
            )
        ):
            raise ValueError
    except (ValueError, TypeError, AttributeError):
        raise UseReviewRejected() from None
    return review


def _source_matches(review, bar, *, instrument_id, trading_date) -> bool:
    evidence = getattr(bar, "source_evidence", None)
    return (
        instrument_id == review.payload.instrument_id
        and getattr(bar, "instrument_id", None) == instrument_id
        and getattr(bar, "data_mode", None) == "real"
        and getattr(bar, "source_id", None) == review.payload.source_id
        and isinstance(evidence, dict)
        and evidence.get("evidence_hash") == review.payload.source_evidence_hash
        and type(trading_date) is date
        and trading_date.year == review.payload.calendar_year
        and getattr(bar, "trading_date", None) == trading_date
    )


def validate_maturity_source(value, bar, *, instrument_id, trading_date) -> None:
    """A new price may only use the source and subject in the original review."""
    review = _validated(value)
    if not _source_matches(review, bar, instrument_id=instrument_id, trading_date=trading_date):
        raise UseReviewRejected("REAL_PREDICTION_NOT_APPROVED")


def current_review(*, instrument_id, calendar, resolved_target, bars, generated_at):
    """Admit one new real computation; never authorizes export or finance."""
    try:
        review = PredictionUseReview.model_validate(
            {"review_hash": current.REVIEW_EVIDENCE_HASH, "payload": current.review_payload()}
        )
        if resolved_target is not None:
            review = validate_prediction_review(
                review,
                instrument_id=instrument_id,
                generated_at=generated_at,
                resolved_target=resolved_target,
            )
        elif (
            instrument_id != review.payload.instrument_id
            or not isinstance(generated_at, datetime)
            or generated_at.utcoffset() is None
            or _moment(review.payload.reviewed_at) > generated_at
        ):
            raise ValueError
        if any(
            type(day) is not date or day.year != review.payload.calendar_year
            for day in (calendar.covered_start, calendar.covered_end)
        ):
            raise ValueError
        bars = tuple(bars)
        if not bars or any(
            not _source_matches(
                review, bar, instrument_id=instrument_id, trading_date=bar.trading_date
            )
            or source_policy.REAL_PREDICTION_APPROVALS.get(bar.source_id)
            != review.payload.source_evidence_hash
            for bar in bars
        ):
            raise ValueError
    except (ValidationError, ValueError, TypeError, AttributeError, KeyError):
        raise UseReviewRejected("REAL_PREDICTION_NOT_APPROVED") from None
    return review


CODE_HASH = hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode()).hexdigest()
REVIEW_CODE_HASH = hashlib.sha256(
    Path(current.__file__).read_text(encoding="utf-8").encode()
).hexdigest()
POLICY_CODE_HASH = hashlib.sha256(
    Path(source_policy.__file__).read_text(encoding="utf-8").encode()
).hexdigest()
