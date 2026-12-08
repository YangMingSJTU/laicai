"""A bounded daily trend/pullback screen, not an ETF strategy or execution adapter."""

import hashlib
from decimal import ROUND_HALF_UP, Decimal, localcontext
from pathlib import Path
from zoneinfo import ZoneInfo

from laicai.market.opportunities_contract import (
    STRATEGY,
    Analysis,
    Candidate,
    Coverage,
    InputSnapshot,
    Metrics,
    UseReview,
    digest,
    instant,
)

ZONE = ZoneInfo("Asia/Shanghai")
D = Decimal
MIN_AMOUNT = D("20000000")


def text(value):
    value = value.quantize(D("0.00000001"), rounding=ROUND_HALF_UP)
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def _mean(values):
    return sum(values, D(0)) / len(values)


def _metrics(security):
    closes = [D(x.close) for x in security.bars[-61:]]
    changes = [right / left - 1 for left, right in zip(closes[-21:-1], closes[-20:], strict=True)]
    mean = _mean(changes)
    volatility = (_mean([(x - mean) ** 2 for x in changes])).sqrt()
    peak, drawdown = closes[1], D(0)
    for value in closes[-60:]:
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    return {
        "ma20": _mean(closes[-20:]),
        "ma60": _mean(closes[-60:]),
        "return20": closes[-1] / closes[-21] - 1,
        "return60": closes[-1] / closes[-61] - 1,
        "volatility20": volatility,
        "max_drawdown60": drawdown,
        "average_amount20": _mean([D(x.amount) for x in security.bars[-20:]]),
    }


def _check_security(security, snapshot, sessions):
    if security.listed is None or security.risk_warning is None or security.suspended is None:
        return "RISK_STATUS_UNKNOWN", True
    if (
        not snapshot.as_of <= security.status_as_of <= snapshot.cutoff.astimezone(ZONE).date()
        or security.status_received_at > snapshot.cutoff
    ):
        return "RISK_STATUS_UNKNOWN", True
    if not security.listed or security.listed_at > snapshot.as_of:
        return "NOT_LISTED", False
    if security.risk_warning:
        return "RISK_WARNING", False
    if security.suspended:
        return "SUSPENDED", False
    dates = [x.trading_date for x in security.bars]
    if dates != sorted(set(dates)) or not dates or dates[-1] != snapshot.as_of:
        return "INSUFFICIENT_DATA", True
    required = [x.trading_date for x in sessions[-61:]]
    if len(dates) < 61 or dates[-61:] != required:
        return "INSUFFICIENT_DATA", True
    session_map = {x.trading_date: x for x in snapshot.sessions}
    for bar in security.bars:
        session = session_map.get(bar.trading_date)
        if (
            session is None
            or not bar.is_complete
            or not session.close_at <= bar.completed_at <= bar.received_at <= snapshot.cutoff
        ):
            return "INSUFFICIENT_DATA", True
    closes = [D(x.close) for x in security.bars[-61:]]
    if any(
        abs(right / left - 1) > D("0.25")
        for left, right in zip(closes[:-1], closes[1:], strict=True)
    ):
        return "PRICE_DISCONTINUITY", True
    return None, False


def calculate(raw_input, raw_review, *, created_at):
    """Complete deterministic record, including every exclusion and original criterion."""
    snapshot = InputSnapshot.model_validate(raw_input)
    review = UseReview.model_validate(raw_review)
    at = instant(created_at)
    if snapshot.source_id != review.source_id or snapshot.review_id != digest(
        review.model_dump(mode="json")
    ):
        raise ValueError("Review does not bind this source")
    if snapshot.cutoff > at or review.reviewed_at > at or not snapshot.calendar_verified:
        raise ValueError("Unknown/future input cannot be screened")
    for session in snapshot.sessions:
        if session.close_at.astimezone(ZONE).date() != session.trading_date:
            raise ValueError("Calendar date/close mismatch")
    past = [x for x in snapshot.sessions if x.close_at <= snapshot.cutoff]
    future = [x for x in snapshot.sessions if x.close_at > snapshot.cutoff]
    if len(past) < 61 or not future or past[-1].trading_date != snapshot.as_of:
        raise ValueError("Latest completed session and next verified session required")
    valid_until = future[0].close_at
    if at >= valid_until:
        raise ValueError("Old daily input is not a current opportunity")
    input_hash = digest(snapshot.model_dump(mode="json"))
    analysis_id = digest(
        {
            "input_hash": input_hash,
            "strategy_id": STRATEGY,
            "review": snapshot.review_id,
            "created_at": at.isoformat(),
        }
    )
    eligible, exclusions = [], []
    insufficient = evaluated = 0
    blocked = (
        "SOURCE_USE_DENIED"
        if review.decision == "denied"
        else "SOURCE_USE_UNVERIFIED"
        if review.decision != "approved" or not review.local_analysis
        else None
    )
    with localcontext() as context:
        context.prec = 50
        for security in snapshot.securities:
            error, unknown = _check_security(security, snapshot, past)
            if blocked is not None:
                error, unknown = blocked, True
            if error:
                insufficient += int(unknown)
                evaluated += int(not unknown)
                exclusions.append(
                    {
                        "instrument_id": security.instrument_id,
                        "reason_code": error,
                        "insufficient": unknown,
                    }
                )
                continue
            evaluated += 1
            metrics = _metrics(security)
            close = D(security.bars[-1].close)
            if metrics["average_amount20"] < MIN_AMOUNT:
                error = "LIQUIDITY_TOO_LOW"
            elif metrics["volatility20"] > D("0.04") or metrics["max_drawdown60"] > D("0.25"):
                error = "RISK_TOO_HIGH"
            elif (
                not close > metrics["ma60"]
                or not metrics["ma20"] > metrics["ma60"]
                or not metrics["return20"] > 0
                or close > metrics["ma20"] * D("1.08")
            ):
                error = "TREND_NOT_QUALIFIED"
            if error:
                exclusions.append(
                    {
                        "instrument_id": security.instrument_id,
                        "reason_code": error,
                        "insufficient": False,
                    }
                )
                continue
            low, high, invalidation = (
                text(metrics["ma20"] * D("0.99")),
                text(metrics["ma20"] * D("1.02")),
                text(metrics["ma60"] * D("0.98")),
            )
            if not D(invalidation) < D(low) <= D(high):
                evaluated -= 1
                insufficient += 1
                exclusions.append(
                    {
                        "instrument_id": security.instrument_id,
                        "reason_code": "INSUFFICIENT_DATA",
                        "insufficient": True,
                    }
                )
                continue
            eligible.append(
                (
                    abs(close / metrics["ma20"] - 1),
                    -metrics["return20"],
                    security.instrument_id,
                    security,
                    metrics,
                    low,
                    high,
                    invalidation,
                )
            )
        eligible.sort(key=lambda value: value[:3])
        candidates = []
        for rank, (_, _, _, security, metrics, low, high, invalidation) in enumerate(
            eligible[:5], 1
        ):
            candidates.append(
                Candidate(
                    id=digest(
                        {"analysis_id": analysis_id, "instrument_id": security.instrument_id}
                    ),
                    instrument_id=security.instrument_id,
                    name=security.name,
                    rank=rank,
                    reference_close=security.bars[-1].close,
                    entry_low=low,
                    entry_high=high,
                    invalidation_below=invalidation,
                    metrics=Metrics(**{k: text(v) for k, v in metrics.items()}),
                    reasons=(
                        "TREND_ABOVE_MA60",
                        "MA20_ABOVE_MA60",
                        "POSITIVE_20_SESSION_RETURN",
                        "LIQUIDITY_SCREEN_PASSED",
                        "RISK_SCREEN_PASSED",
                    ),
                    risk_flags=(
                        "UNADJUSTED_PRICES",
                        "RULE_BASED_NOT_PROBABILITY",
                        "SAMPLED_QUOTES_NOT_TICKS",
                    ),
                    state="waiting_quote",
                    state_reason="QUOTE_NOT_CONFIGURED",
                    quote=None,
                    state_valid_until=None,
                ).model_dump(mode="json")
            )
    coverage = Coverage(
        universe_count=len(snapshot.securities),
        evaluated_count=evaluated,
        eligible_count=len(eligible),
        insufficient_count=insufficient,
        excluded_count=evaluated - len(eligible),
    )
    analysis = Analysis(
        id=analysis_id,
        as_of=snapshot.as_of,
        created_at=at,
        valid_until=valid_until,
        universe_id=snapshot.universe_id,
        universe_version=snapshot.universe_version,
        strategy_id=STRATEGY,
        input_hash=input_hash,
        public_eligible=snapshot.data_mode == "real"
        and review.decision == "approved"
        and review.public_display,
        coverage=coverage,
    )
    return {
        "analysis": analysis.model_dump(mode="json"),
        "candidates": candidates,
        "exclusions": exclusions,
        "reason_code": blocked
        or (
            None
            if candidates
            else "INSUFFICIENT_DATA"
            if insufficient
            else "NO_QUALIFIED_CANDIDATES"
        ),
    }


CODE_HASH = hashlib.sha256(Path(__file__).read_text(encoding="utf-8").encode()).hexdigest()
