"""Frozen, one-shot independent buy-and-hold planning; never a strategy signal."""

from datetime import timedelta
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Context, localcontext

from laicai.execution import kernel, replay

POLICY = {
    "kind": "independent_buy_and_hold",
    "residual": "retain_cash_no_retry",
    "dividends": "cash_no_reinvestment",
    "strategy_lifecycle": "independent",
}
_REFERENCE = {
    "snapshot_id",
    "input_hash",
    "bar_id",
    "source_id",
    "close",
    "closes_at",
    "available_at",
    "recorded_at",
    "volume",
}
_PLAN = {
    "contract",
    "policy",
    "instrument_id",
    "currency",
    "created_at",
    "planned_at",
    "rules",
    "calendar",
    "opens_at",
    "closes_at",
    "cutoff_at",
    "quantity",
    "cash_budget",
    "reference",
    "proof",
}


class BenchmarkRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _object(value, names):
    if type(value) is not dict or set(value) != names:
        raise BenchmarkRejected("BENCHMARK_PLAN_INVALID")
    return value


def plan(
    account,
    rules,
    prepared,
    *,
    planned_at=None,
    expected_mode="fixture",
    expected_instrument_id=None,
):
    """Freeze the first opportunity at activation, never using its future price."""
    try:
        from laicai.execution import benchmark_sources

        benchmark_sources.verify_prepared(
            prepared, expected_mode=expected_mode, expected_instrument_id=expected_instrument_id
        )
        planned_at = account.created_at if planned_at is None else replay._aware(planned_at)
        if planned_at < account.created_at:
            raise BenchmarkRejected("BENCHMARK_INPUT_TIME_OR_IDENTITY_INVALID")
        if account.orders or account.events or account.entitlements:
            raise BenchmarkRejected("BENCHMARK_FRESH_ACCOUNT_REQUIRED")
        calendar = replay.decode_calendar(prepared["calendar"])
        reference = _object(prepared["reference"], _REFERENCE)
        proof = prepared["proof"]
        close, volume = replay._decimal(reference["close"]), replay._decimal(reference["volume"])
        if close <= 0 or volume < 0 or account.currency != rules.currency:
            raise BenchmarkRejected("BENCHMARK_PLAN_INVALID")
        for name in ("snapshot_id", "input_hash", "bar_id", "source_id"):
            replay._text(reference[name], name)
        if not (
            replay._timestamp(reference["closes_at"])
            <= replay._timestamp(reference["available_at"])
            <= replay._timestamp(reference["recorded_at"])
            <= planned_at
            and replay._timestamp(proof["checked_at"])
            == planned_at
            < replay._timestamp(proof["valid_until"])
            and proof["currency"] == account.currency
            and proof["data_mode"] == expected_mode
            and (expected_instrument_id is None or proof["instrument_id"] == expected_instrument_id)
            and proof["snapshot_id"] == reference["snapshot_id"]
            and proof["snapshot_hash"] == reference["input_hash"]
            and replay.encode(
                replay.decode_rules(prepared["proof"]["inputs"]["bundle"]["rules"]["rules"])
            )
            == replay.encode(rules)
        ):
            raise BenchmarkRejected("BENCHMARK_INPUT_TIME_OR_IDENTITY_INVALID")
        opening = kernel.next_legal_session(planned_at, calendar)
        cutoff = opening.opens_at - timedelta(minutes=rules.cutoff_minutes)
        if planned_at >= cutoff:
            raise BenchmarkRejected("BENCHMARK_INITIAL_CUTOFF_PASSED")
        with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
            budget = (account.initial_cash - rules.cash_buffer).quantize(
                rules.money_quantum, rounding=ROUND_FLOOR
            )
            if budget <= 0:
                raise BenchmarkRejected("BENCHMARK_BUDGET_INVALID")
            price = (close * (1 + rules.slippage_bps / 10000) / rules.tick_size).to_integral_value(
                rounding=ROUND_CEILING
            ) * rules.tick_size
            maximum = (budget / price / rules.lot_size).to_integral_value(
                rounding=ROUND_FLOOR
            ) * rules.lot_size
            quantity = kernel._affordable(maximum, price, budget, rules)
        if quantity <= 0:
            raise BenchmarkRejected("BENCHMARK_BUDGET_BELOW_LOT")
        return replay.encode(
            {
                "contract": "benchmark-plan/v2",
                "policy": POLICY,
                "instrument_id": proof["instrument_id"],
                "currency": account.currency,
                "created_at": account.created_at,
                "planned_at": planned_at,
                "rules": rules,
                "calendar": calendar,
                "opens_at": opening.opens_at,
                "closes_at": opening.closes_at,
                "cutoff_at": cutoff,
                "quantity": quantity,
                "cash_budget": budget,
                "reference": reference,
                "proof": proof,
            }
        )
    except BenchmarkRejected:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        raise BenchmarkRejected("BENCHMARK_PLAN_INVALID") from None


def request_for(
    account, frozen, *, submitted_at, pair_id, expected_mode="fixture", expected_instrument_id=None
):
    """Recompute the frozen quantity/budget, but never replace its original opportunity."""
    _object(frozen, _PLAN)
    expected = plan(
        account,
        replay.decode_rules(frozen["rules"]),
        {
            "calendar": frozen["calendar"],
            "reference": frozen["reference"],
            "proof": frozen["proof"],
        },
        planned_at=replay._timestamp(frozen["planned_at"]),
        expected_mode=expected_mode,
        expected_instrument_id=expected_instrument_id,
    )
    if frozen != expected:
        raise BenchmarkRejected("BENCHMARK_PLAN_CHANGED")
    if (
        not account.created_at
        <= replay._timestamp(frozen["planned_at"])
        <= submitted_at
        < min(
            replay._timestamp(frozen["cutoff_at"]),
            replay._timestamp(frozen["proof"]["valid_until"]),
        )
    ):
        raise BenchmarkRejected("BENCHMARK_INITIAL_WINDOW_EXPIRED")
    reference = frozen["reference"]
    return kernel.Request(
        order_id=replay.digest({"pair_id": pair_id, "kind": "benchmark-first-order"}),
        intent_id=replay.digest({"pair_id": pair_id, "kind": "benchmark-first-intent"}),
        instrument_id=frozen["instrument_id"],
        side="buy",
        quantity=replay._decimal(frozen["quantity"]),
        cash_budget=replay._decimal(frozen["cash_budget"]),
        decision_at=replay._timestamp(frozen["planned_at"]),
        data_available_at=replay._timestamp(reference["recorded_at"]),
        submitted_at=submitted_at,
        historical_volume=replay._decimal(reference["volume"]),
        historical_volume_at=replay._timestamp(reference["closes_at"]),
        historical_volume_available_at=replay._timestamp(reference["recorded_at"]),
    )


def submission(
    account,
    frozen,
    *,
    pair_id,
    policy_hash,
    submitted_at,
    expected_mode="fixture",
    expected_instrument_id=None,
):
    request = request_for(
        account,
        frozen,
        submitted_at=submitted_at,
        pair_id=pair_id,
        expected_mode=expected_mode,
        expected_instrument_id=expected_instrument_id,
    )
    return {
        "request": replay.encode(request),
        "rules": frozen["rules"],
        "calendar": frozen["calendar"],
        "provenance": {
            "benchmark": {
                "contract": "benchmark-initial-submit/v2",
                "pair_id": pair_id,
                "policy_hash": policy_hash,
                "plan": frozen,
                "plan_hash": replay.digest(frozen),
            }
        },
    }


def apply_initial(account, payload, at, *, expected_mode="fixture", expected_instrument_id=None):
    """Strict provenance and one-shot semantics are checked during every replay."""
    try:
        provenance = _object(payload["provenance"], {"benchmark"})
        bound = _object(
            provenance["benchmark"],
            {
                "contract",
                "pair_id",
                "policy_hash",
                "plan",
                "plan_hash",
            },
        )
        if (
            bound["contract"] != "benchmark-initial-submit/v2"
            or any(
                type(bound[name]) is not str or replay._HASH.fullmatch(bound[name]) is None
                for name in ("pair_id", "policy_hash", "plan_hash")
            )
            or bound["plan_hash"] != replay.digest(bound["plan"])
        ):
            raise BenchmarkRejected("BENCHMARK_PROVENANCE_INVALID")
        expected = submission(
            account,
            bound["plan"],
            pair_id=bound["pair_id"],
            policy_hash=bound["policy_hash"],
            submitted_at=at,
            expected_mode=expected_mode,
            expected_instrument_id=expected_instrument_id,
        )
        if payload != expected:
            raise BenchmarkRejected("BENCHMARK_PROVENANCE_INVALID")
        return kernel.submit_buy_and_hold(
            account,
            replay.decode_request(payload["request"]),
            replay.decode_rules(payload["rules"]),
            replay.decode_calendar(payload["calendar"]),
            activated_at=replay._timestamp(bound["plan"]["planned_at"])
            if account.desired_state == "created"
            else None,
        )
    except BenchmarkRejected:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        raise BenchmarkRejected("BENCHMARK_PROVENANCE_INVALID") from None
