"""Synthetic pure receipts use genuine sealing/publication and shared planning."""

from copy import deepcopy
from datetime import datetime, time, timedelta
from decimal import Decimal, Inexact, localcontext
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from test_registered_execution_replay import PlanningSession
from test_registered_signal_contract import published_values

from laicai.execution import decision_jobs, kernel, readiness, replay, signals
from laicai.execution import decision_receipt_contract as contract
from laicai.market.models import Instrument
from laicai.research.strategies.schemas import StrategyConfig


def valid_receipt(*, algorithm="dual-ma", decreasing=True, capital="100000"):
    env = published_values(algorithm=algorithm, decreasing=decreasing)
    env.session = PlanningSession(env.session.objects, env.bars)
    identity = Instrument(
        id=env.snapshot.instrument_id,
        symbol="RECEIPT",
        venue="TEST",
        name="Synthetic receipt contract",
        asset_type="etf",
        currency="CNY",
        timezone=env.calendar.timezone,
        verification_status="fixture",
        capabilities={},
    )
    env.session.objects[(Instrument, identity.id)] = identity
    account = kernel.Account("TEST:receipt-account", "CNY", Decimal(capital), env.created)
    account = kernel.set_desired_state(account, "paused", env.created, "synthetic-pause")
    env.resumed = env.created + timedelta(minutes=1)
    account = kernel.set_desired_state(account, "running", env.resumed, "synthetic-resume")
    rules = kernel.Rules(
        currency="CNY",
        lot_size=Decimal("100"),
        tick_size=Decimal("0.01"),
        buy_fee_rate=Decimal("0.001"),
        sell_fee_rate=Decimal("0.001"),
        minimum_fee=Decimal("0"),
        buy_tax_rate=Decimal("0"),
        sell_tax_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
        money_quantum=Decimal("0.01"),
        participation=Decimal("0.1"),
        cash_buffer=Decimal("0"),
    )
    calendar = kernel.Calendar(
        tuple(
            kernel.Session(close - timedelta(hours=5, minutes=30), close)
            for close in (
                datetime.fromisoformat(item["close_at"]) for item in env.calendar.sessions
            )
        ),
        datetime.combine(env.calendar.covered_start, time.min, ZoneInfo(env.calendar.timezone)),
        datetime.combine(env.calendar.covered_end, time.max, ZoneInfo(env.calendar.timezone)),
        env.calendar.as_of,
    )
    with env.session.no_autoflush:
        plan = signals.build_registered_decision(
            env.session,
            account=account,
            release=env.release,
            registered_observation_id=env.fact.id,
            rules=rules,
            calendar=calendar,
            submitted_at=env.submitted,
        )
    assert plan["outcome"] == "no_trade"
    binding = {
        "subject": {
            "id": identity.id,
            "venue": "TEST",
            "currency": "CNY",
            "timezone": "UTC",
            "data_mode": "fixture",
        },
        "data_mode": "fixture",
        "initial_state": "running",
        "name": "Detached decision TEST",
        "role": "strategy",
        "release_id": env.release.id,
        "config": env.release.config,
        "config_hash": env.release.config_hash,
        "strategy_code_hash": env.release.code_hash,
        "instrument_id": identity.id,
        "currency": account.currency,
        "created_at": replay.encode(account.created_at),
        "initial_cash": replay.encode(account.initial_cash),
        "rules": replay.encode(rules),
    }
    decision = decision_jobs.window_values(
        calendar,
        StrategyConfig.model_validate(binding["config"]),
        rules,
        env.close,
    )
    epoch = "a" * 64
    window_id = replay.digest(
        {"account_id": account.account_id, "epoch": epoch, "decision_close": env.close}
    )
    window = {
        "id": window_id,
        "account_id": account.account_id,
        "resume_fact_id": epoch,
        "release_id": env.release.id,
        "decision_close": replay.encode(env.close),
        **{key: replay.encode(value) for key, value in decision.items() if key != "closes_at"},
        "calendar_hash": replay.digest(replay.encode(calendar)),
    }
    head = SimpleNamespace(
        account_id=account.account_id,
        id="b" * 64,
        sequence=2,
        result_hash=replay.account_hash(account),
        processed_at=env.resumed,
    )
    proof = {
        "contract": "account-resume/v1",
        "account_id": account.account_id,
        "release_id": env.release.id,
        "instrument_id": identity.id,
        "currency": account.currency,
        "data_mode": "fixture",
        "revision": head.sequence,
        "state_hash": head.result_hash,
        "binding_hash": replay.digest(binding),
        "checked_at": replay.encode(env.submitted),
        "valid_until": replay.encode(decision["window_end"]),
        "calendar": replay.encode(calendar),
        "decision": replay.encode(decision),
        "evidence_hashes": {key: "c" * 64 for key in readiness.CATEGORIES},
        "registry_hash": "d" * 64,
        "execution_code_hash": readiness.EXECUTION_CODE_HASH,
    }
    plan["provenance"].update(
        decision_generated_at=replay.encode(env.submitted),
        resume_fact_id=epoch,
        decision_window_id=window_id,
        readiness_proof=deepcopy(proof),
    )
    payload = {
        "command_key": "synthetic-decision-command",
        "contract": contract.CONTRACT,
        "account_id": account.account_id,
        "binding_hash": replay.digest(binding),
        "account_revision": head.sequence,
        "state_hash": head.result_hash,
        "head_fact_id": head.id,
        "window": window,
        "consumed_at": replay.encode(env.submitted),
        "plan": plan,
        "readiness_proof": proof,
    }
    return SimpleNamespace(env=env, account=account, binding=binding, head=head, payload=payload)


def validate(value):
    return contract.validate_receipt(
        value.payload, binding=value.binding, prefix_account=value.account, head_fact=value.head
    )


@pytest.mark.parametrize("algorithm", ["dual-ma", "price-momentum"])
@pytest.mark.parametrize(
    "decreasing,capital,reason",
    [
        (True, "100000", "TARGET_ALREADY_MET"),
        (False, "100", "BELOW_LOT_SIZE"),
    ],
)
def test_receipt_preserves_exact_decision_without_a_financial_change(
    algorithm, decreasing, capital, reason
):
    value = valid_receipt(algorithm=algorithm, decreasing=decreasing, capital=capital)
    before = replay.account_hash(value.account)
    original = deepcopy(value.payload)
    assert value.payload["plan"]["reason_code"] == reason
    assert validate(value) is None
    assert validate(value) is None
    assert value.payload == original and replay.account_hash(value.account) == before
    assert value.account.orders == () and kernel.project(value.account).frozen == 0


@pytest.mark.parametrize(
    "path,replacement",
    [
        (("contract",), "other/v1"),
        (("account_id",), "TEST:other"),
        (("account_revision",), True),
        (("account_revision",), 1),
        (("binding_hash",), "e" * 64),
        (("state_hash",), "e" * 64),
        (("head_fact_id",), "e" * 64),
        (("window", "id"), "e" * 64),
        (("window", "resume_fact_id"), "e" * 64),
        (("window", "calendar_hash"), "e" * 64),
        (("window", "account_id"), "TEST:other"),
        (("plan", "outcome"), "trade"),
        (("plan", "reason_code"), "CASH_RESERVE_LIMIT"),
        (("plan", "reason_code"), "SIGNAL_OUTPUT_UNAVAILABLE"),
        (("plan", "provenance", "kind"), "formal_fixture_submission"),
        (("plan", "provenance", "target_weight"), "0.5"),
        (("plan", "provenance", "cash_weight"), "0.5"),
        (("plan", "provenance", "bar_ids"), ["e" * 64]),
        (("plan", "provenance", "limitations"), []),
        (("plan", "provenance", "planning", "reference_equity"), "1"),
        (("plan", "provenance", "planning", "reference_close"), "0"),
        (("plan", "provenance", "planning", "target_value_gap"), "1"),
        (("plan", "provenance", "planning", "required_cash_reserve"), "1"),
        (("plan", "provenance", "planning", "price_role"), "execution_price"),
        (("plan", "provenance", "registered_observation", "status"), "invalid"),
        (("readiness_proof", "data_mode"), "real"),
        (("readiness_proof", "revision"), 0),
        (("readiness_proof", "registry_hash"), ""),
    ],
)
def test_recomputed_outer_hash_cannot_authorize_altered_receipt_semantics(path, replacement):
    value = valid_receipt()
    obj = value.payload
    for key in path[:-1]:
        obj = obj[key]
    obj[path[-1]] = replacement
    replay.digest(value.payload)  # A hash is not semantic validation.
    with pytest.raises(contract.DecisionReceiptRejected, match="DECISION_RECEIPT_INVALID"):
        validate(value)


@pytest.mark.parametrize(
    "path",
    [
        (),
        ("window",),
        ("plan",),
        ("plan", "provenance"),
        ("plan", "provenance", "planning"),
        ("readiness_proof",),
    ],
)
def test_frozen_objects_reject_additional_keys(path):
    value = valid_receipt()
    obj = value.payload
    for key in path:
        obj = obj[key]
    obj["unexpected"] = True
    with pytest.raises(contract.DecisionReceiptRejected):
        validate(value)


@pytest.mark.parametrize(
    "boundary", ["window_end", "registered_end", "readiness_end", "before_start", "before_head"]
)
def test_actual_consumption_must_fit_all_original_deadlines(boundary):
    value = valid_receipt()
    payload = value.payload
    at = {
        "window_end": replay._timestamp(payload["window"]["window_end"]),
        "registered_end": replay._timestamp(
            payload["plan"]["provenance"]["registered_observation"]["valid_until"]
        ),
        "readiness_end": replay._timestamp(payload["readiness_proof"]["valid_until"]),
        "before_start": replay._timestamp(payload["window"]["window_start"])
        - timedelta(microseconds=1),
        "before_head": value.head.processed_at - timedelta(microseconds=1),
    }[boundary]
    payload["consumed_at"] = payload["plan"]["provenance"]["decision_generated_at"] = replay.encode(
        at
    )
    with pytest.raises(contract.DecisionReceiptRejected):
        validate(value)


def test_consumption_cannot_borrow_another_resume_epoch():
    value = valid_receipt()
    value.account = kernel.set_desired_state(
        value.account, "paused", value.env.resumed + timedelta(seconds=1), "pause-again"
    )
    value.account = kernel.set_desired_state(
        value.account, "running", value.env.resumed + timedelta(seconds=2), "resume-again"
    )
    value.payload["state_hash"] = value.head.result_hash = replay.account_hash(value.account)
    value.payload["readiness_proof"]["state_hash"] = value.head.result_hash
    value.payload["plan"]["provenance"]["readiness_proof"] = deepcopy(
        value.payload["readiness_proof"]
    )
    with pytest.raises(contract.DecisionReceiptRejected):
        validate(value)


def test_low_ambient_decimal_precision_does_not_change_receipt_validation():
    value = valid_receipt(decreasing=False, capital="100")
    with localcontext() as ctx:
        ctx.prec = 3
        ctx.traps[Inexact] = True
        validate(value)
