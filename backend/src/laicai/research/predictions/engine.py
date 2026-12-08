"""Pure point-in-time target resolution and direction scoring, never account P&L."""

import hashlib
import json
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Context, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import ValidationError

from laicai.research.pipeline import CalendarInput
from laicai.research.predictions import schemas, use_review
from laicai.research.predictions.schemas import (
    FrozenPrediction,
    PredictionEvaluation,
    PredictionTarget,
    PriceEvidence,
    ResolvedTarget,
)


class PredictionRejected(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def digest(value) -> str:
    if hasattr(value, "model_dump"):
        value = value.model_dump(mode="json")
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode()
    ).hexdigest()


def _time(value: datetime) -> None:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise PredictionRejected("AWARE_TIMESTAMP_REQUIRED")


def _validated(value, kind):
    if not isinstance(value, kind):
        raise PredictionRejected("INVALID_INPUT_CONTRACT")
    try:
        # Pydantic model_copy(update=...) bypasses validation, including nested values.
        # Review objects must be checked before the outer dump: serializers
        # otherwise silently drop unknown fields attached to nested instances.
        if kind is FrozenPrediction:
            use_review.validate_review_instances(value.use_review)
            if value.data_mode == "real":
                use_review.validate_prediction_review(
                    value.use_review,
                    instrument_id=value.instrument_id,
                    generated_at=value.generated_at,
                    resolved_target=value.resolved_target,
                )
        return kind.model_validate(value.model_dump(mode="python"))
    except (ValidationError, ValueError, TypeError, AttributeError):
        raise PredictionRejected("INVALID_INPUT_CONTRACT") from None


def resolve_target(
    calendar: CalendarInput,
    decision_date: date,
    cutoff: datetime,
    target: PredictionTarget,
) -> ResolvedTarget:
    """Count explicit, verified exchange sessions; never substitute business weekdays."""
    calendar = _validated(calendar, CalendarInput)
    target = _validated(target, PredictionTarget)
    _time(cutoff)
    if type(decision_date) is not date:
        raise PredictionRejected("TRADING_DATE_REQUIRED")
    if not calendar.verified:
        raise PredictionRejected("CALENDAR_UNVERIFIED")
    if calendar.as_of > cutoff:
        raise PredictionRejected("CALENDAR_NOT_YET_KNOWN")
    if not calendar.covered_start <= decision_date <= calendar.covered_end:
        raise PredictionRejected("CALENDAR_COVERAGE_INCOMPLETE")
    if not 1 <= len(calendar.sessions) <= 10000:
        raise PredictionRejected("CALENDAR_SESSIONS_INVALID")
    try:
        zone = ZoneInfo(calendar.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise PredictionRejected("CALENDAR_TIMEZONE_INVALID") from None
    days = [session.trading_date for session in calendar.sessions]
    closes = [session.close_at for session in calendar.sessions]
    if days != sorted(set(days)) or closes != sorted(set(closes)):
        raise PredictionRejected("CALENDAR_ORDER_INVALID")
    for session in calendar.sessions:
        if not calendar.covered_start <= session.trading_date <= calendar.covered_end:
            raise PredictionRejected("SESSION_OUTSIDE_COVERAGE")
        if session.close_at.astimezone(zone).date() != session.trading_date:
            raise PredictionRejected("CALENDAR_SESSION_DATE_MISMATCH")
    if decision_date not in days:
        raise PredictionRejected("DECISION_NOT_TRADING_DAY")
    index = days.index(decision_date)
    start = calendar.sessions[index]
    if start.close_at > cutoff:
        raise PredictionRejected("START_CLOSE_NOT_YET_COMPLETE")
    end_index = index + target.horizon_sessions
    if end_index >= len(calendar.sessions):
        raise PredictionRejected("FUTURE_CALENDAR_INCOMPLETE")
    end = calendar.sessions[end_index]
    return ResolvedTarget(
        calendar_id=calendar.calendar_id,
        calendar_evidence_hash=calendar.evidence_hash,
        calendar_hash=digest(calendar),
        venue=calendar.venue,
        timezone=calendar.timezone,
        calendar_as_of=calendar.as_of,
        cutoff=cutoff,
        horizon_sessions=target.horizon_sessions,
        start_date=start.trading_date,
        end_date=end.trading_date,
        start_close_at=start.close_at,
        end_close_at=end.close_at,
    )


def evaluate_maturity(
    prediction: FrozenPrediction,
    end_price: PriceEvidence | None,
    *,
    evaluated_at: datetime,
    evaluation_id: str,
    replaces_evaluation_id: str | None = None,
    revision_reason: str | None = None,
) -> PredictionEvaluation:
    """Appendable result; revised evidence never mutates the original prediction.

    Future evidence is rejected rather than read early. Missing and anomalous
    evidence produces no price return or success indicator, so it cannot be scored.
    """
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        return _evaluate(
            prediction,
            end_price,
            evaluated_at,
            evaluation_id,
            replaces_evaluation_id,
            revision_reason,
        )


def _evaluate(prediction, end_price, at, evaluation_id, replaces, revision_reason):
    prediction = _validated(prediction, FrozenPrediction)
    end_price = _validated(end_price, PriceEvidence) if end_price is not None else None
    _time(at)
    if (
        prediction.evaluation_code_hash != CODE_HASH
        or prediction.schema_code_hash != SCHEMA_CODE_HASH
    ):
        raise PredictionRejected("EVALUATION_VERSION_UNAVAILABLE")
    if at < prediction.recorded_at:
        raise PredictionRejected("EVALUATION_BEFORE_PREDICTION")
    if (replaces is None) != (revision_reason is None) or (
        replaces is not None
        and (
            replaces == evaluation_id
            or not isinstance(revision_reason, str)
            or not revision_reason.strip()
        )
    ):
        raise PredictionRejected("REVISION_CONTEXT_REQUIRED")
    if (
        end_price is not None
        and max(end_price.completed_at, end_price.available_at, end_price.recorded_at) > at
    ):
        raise PredictionRejected("EVIDENCE_NOT_YET_AVAILABLE")
    status, reason = "evaluated", None
    if at < prediction.valid_until:
        status, reason = "pending", "TARGET_NOT_MATURED"
    elif end_price is None:
        status, reason = "missing", "END_PRICE_MISSING"
    elif (
        not end_price.close_at
        <= end_price.completed_at
        <= end_price.available_at
        <= end_price.recorded_at
    ):
        status, reason = "anomalous", "EVIDENCE_TIME_ORDER_INVALID"
    elif end_price.instrument_id != prediction.instrument_id:
        status, reason = "anomalous", "EVIDENCE_INSTRUMENT_MISMATCH"
    elif (
        end_price.trading_date != prediction.resolved_target.end_date
        or end_price.close_at != prediction.valid_until
    ):
        status, reason = "anomalous", "EVIDENCE_TARGET_MISMATCH"
    elif end_price.price_basis != prediction.target.price_basis:
        status, reason = "anomalous", "EVIDENCE_PRICE_BASIS_MISMATCH"
    elif end_price.status == "anomalous":
        status, reason = "anomalous", "EVIDENCE_REPORTED_ANOMALOUS"
    elif end_price.status == "missing" and end_price.close is not None:
        status, reason = "anomalous", "EVIDENCE_STATUS_MISMATCH"
    elif end_price.close is None:
        status, reason = "missing", "END_PRICE_MISSING"
    elif end_price.close <= 0:
        status, reason = "anomalous", "END_PRICE_NOT_POSITIVE"
    actual, price_return, matched, end_close = None, None, None, None
    if status == "evaluated":
        end_close = end_price.close
        price_return = end_close / prediction.start_close - 1
        actual = (
            "bullish"
            if price_return >= prediction.target.up_threshold
            else "bearish"
            if price_return <= prediction.target.down_threshold
            else "neutral"
        )
        matched = actual == prediction.direction
    values = {
        "evaluation_id": evaluation_id,
        "prediction_id": prediction.prediction_id,
        "prediction_hash": digest(prediction),
        "evaluation_code_hash": CODE_HASH,
        "schema_code_hash": SCHEMA_CODE_HASH,
        "evaluated_at": at,
        "status": status,
        "reason_code": reason,
        "predicted_direction": prediction.direction,
        "actual_direction": actual,
        "start_close": prediction.start_close,
        "end_close": end_close,
        "price_return": price_return,
        "matched": matched,
        "end_price_evidence_id": end_price.evidence_id if end_price is not None else None,
        "end_price_evidence_hash": digest(end_price) if end_price is not None else None,
        "replaces_evaluation_id": replaces,
        "revision_reason": revision_reason,
        "report_hash": "0" * 64,
    }
    try:
        result = PredictionEvaluation(**values)
    except ValidationError:
        raise PredictionRejected("INVALID_EVALUATION_CONTEXT") from None
    hashed = result.model_dump(mode="json", exclude={"report_hash"})
    return result.model_copy(update={"report_hash": digest(hashed)})


SCHEMA_CODE_HASH = hashlib.sha256(
    Path(schemas.__file__).read_text(encoding="utf-8").encode()
).hexdigest()
CODE_HASH = hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode()).hexdigest()
