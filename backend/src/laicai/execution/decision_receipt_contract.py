"""Deterministic no-trade proof, separate from monetary facts and revisions.

Storage additionally binds source rows and the latest resume fact to the validated
financial prefix. This module never reads a clock, database, or mutable job state.
"""

from datetime import timedelta
from decimal import ROUND_HALF_UP, Context, DecimalException, localcontext

from laicai.execution import kernel, replay, subjects
from laicai.execution.registered_signal_contract import validate_frozen_registered_signal
from laicai.research.strategies.schemas import StrategyConfig

CONTRACT = "no-trade-consumption/v1"
REASONS = frozenset({"TARGET_ALREADY_MET", "CASH_RESERVE_LIMIT", "BELOW_LOT_SIZE"})
FIELDS = {
    "command_key",
    "contract",
    "account_id",
    "binding_hash",
    "account_revision",
    "state_hash",
    "head_fact_id",
    "window",
    "consumed_at",
    "plan",
    "readiness_proof",
}
WINDOW_FIELDS = {
    "id",
    "account_id",
    "resume_fact_id",
    "release_id",
    "decision_close",
    "window_start",
    "window_end",
    "opens_at",
    "execution_closes_at",
    "calendar_hash",
}
PROVENANCE_FIELDS = {
    "kind",
    "release_id",
    "release_config",
    "config_hash",
    "strategy_code_hash",
    "snapshot_id",
    "snapshot_input_hash",
    "observation_id",
    "source_observed_at",
    "decision_generated_at",
    "calendar_id",
    "bar_ids",
    "input_cutoff",
    "decision_close_at",
    "direction",
    "target_weight",
    "cash_weight",
    "trade_mapping",
    "submission_deadline_at",
    "execution_opens_at",
    "submission_cutoff_at",
    "confirmed_due_at",
    "planning",
    "limitations",
    "registered_observation",
    "resume_fact_id",
    "decision_window_id",
    "readiness_proof",
}
PROOF_FIELDS = {
    "contract",
    "account_id",
    "release_id",
    "instrument_id",
    "currency",
    "data_mode",
    "revision",
    "state_hash",
    "binding_hash",
    "checked_at",
    "valid_until",
    "calendar",
    "decision",
    "evidence_hashes",
    "registry_hash",
    "execution_code_hash",
}


class DecisionReceiptRejected(ValueError):
    def __init__(self, code="DECISION_RECEIPT_INVALID"):
        self.code = code
        super().__init__(code)


def _field(value, name):
    return value[name] if isinstance(value, dict) else getattr(value, name)


def _hash(value):
    if type(value) is not str or not replay._HASH.fullmatch(value):
        raise DecisionReceiptRejected()
    return value


def _validate(payload, *, binding, prefix_account, head_fact):
    from laicai.execution import readiness, signals

    replay._object(payload, FIELDS, "decision receipt")
    window = replay._object(payload["window"], WINDOW_FIELDS, "receipt window")
    plan = replay._object(
        payload["plan"],
        {"outcome", "reason_code", "rules", "calendar", "provenance"},
        "no-trade plan",
    )
    provenance = replay._object(plan["provenance"], PROVENANCE_FIELDS, "decision provenance")
    proof = replay._object(payload["readiness_proof"], PROOF_FIELDS, "readiness proof")
    account = prefix_account
    mode = subjects.require_mode(binding["instrument_id"], binding["data_mode"])
    state_hash = replay.account_hash(account)
    for name in ("binding_hash", "state_hash", "head_fact_id"):
        _hash(payload[name])
    for name in ("id", "resume_fact_id", "calendar_hash"):
        _hash(window[name])
    if (
        payload["contract"] != CONTRACT
        or type(payload["command_key"]) is not str
        or not 1 <= len(payload["command_key"].strip()) <= 128
        or type(payload["account_revision"]) is not int
        or payload["account_revision"] < 1
        or payload["account_revision"] != _field(head_fact, "sequence")
        or payload["head_fact_id"] != _field(head_fact, "id")
        or payload["account_id"] != _field(head_fact, "account_id")
        or payload["state_hash"] != _field(head_fact, "result_hash")
        or payload["state_hash"] != state_hash
        or payload["binding_hash"] != replay.digest(binding)
        or payload["account_id"] != account.account_id
        or window["account_id"] != account.account_id
        or binding["role"] != "strategy"
        or binding["release_id"] != window["release_id"]
        or binding["currency"] != account.currency
        or replay._timestamp(binding["created_at"]) != account.created_at
        or replay._decimal(binding["initial_cash"]) != account.initial_cash
        or account.desired_state != "running"
        or account.issues
        or any(order.status in ("accepted", "pending") for order in account.orders)
        or plan["outcome"] != "no_trade"
        or plan["reason_code"] not in REASONS
    ):
        raise DecisionReceiptRejected()
    consumed = replay._timestamp(payload["consumed_at"])
    if payload["consumed_at"] != replay.encode(consumed):
        raise DecisionReceiptRejected()
    head_time = _field(head_fact, "processed_at")
    head_time = (
        replay._timestamp(head_time) if isinstance(head_time, str) else replay._aware(head_time)
    )
    if head_time > consumed or any(event.booked_at > consumed for event in account.events):
        raise DecisionReceiptRejected()
    rules = replay.decode_rules(plan["rules"])
    calendar = replay.decode_calendar(plan["calendar"])
    config = StrategyConfig.model_validate(binding["config"])
    times = {
        name: replay._timestamp(window[name])
        for name in (
            "decision_close",
            "window_start",
            "window_end",
            "opens_at",
            "execution_closes_at",
        )
    }
    close = times["decision_close"]
    opening = kernel.next_legal_session(close, calendar)
    if (
        plan["rules"] != binding["rules"]
        or rules.currency != account.currency
        or config.instrument_ids != (binding["instrument_id"],)
        or replay.digest(binding["config"]) != binding["config_hash"]
        or window["calendar_hash"] != replay.digest(plan["calendar"])
        or window["id"]
        != replay.digest(
            {
                "account_id": account.account_id,
                "epoch": window["resume_fact_id"],
                "decision_close": close,
            }
        )
        or not any(session.closes_at == close for session in calendar.sessions)
        or times["window_start"] != close + timedelta(minutes=config.timing.delay_minutes)
        or times["window_end"]
        != min(
            close + timedelta(minutes=config.timing.deadline_minutes),
            opening.opens_at - timedelta(minutes=rules.cutoff_minutes),
        )
        or times["opens_at"] != opening.opens_at
        or times["execution_closes_at"] != opening.closes_at
        or not calendar.available_at
        <= close
        < times["window_start"]
        <= consumed
        < times["window_end"]
    ):
        raise DecisionReceiptRejected()
    for name, expected in {
        "kind": subjects.submission_kind(mode),
        "release_id": binding["release_id"],
        "release_config": binding["config"],
        "config_hash": binding["config_hash"],
        "strategy_code_hash": binding["strategy_code_hash"],
        "trade_mapping": config.trade_mapping,
        "resume_fact_id": window["resume_fact_id"],
        "decision_window_id": window["id"],
        "readiness_proof": proof,
    }.items():
        if provenance[name] != expected:
            raise DecisionReceiptRejected()
    expected_times = {
        "decision_generated_at": consumed,
        "decision_close_at": close,
        "execution_opens_at": opening.opens_at,
        "confirmed_due_at": opening.closes_at,
        "submission_deadline_at": close + timedelta(minutes=config.timing.deadline_minutes),
        "submission_cutoff_at": opening.opens_at - timedelta(minutes=rules.cutoff_minutes),
    }
    if any(replay._timestamp(provenance[name]) != value for name, value in expected_times.items()):
        raise DecisionReceiptRejected()
    registered = provenance["registered_observation"]
    validate_frozen_registered_signal(
        registered,
        release_id=binding["release_id"],
        snapshot_id=provenance["snapshot_id"],
        source_observation_id=provenance["observation_id"],
        decision_close_at=close,
        submitted_at=consumed,
        expected_mode=mode,
        expected_instrument_id=binding["instrument_id"],
    )
    resumed = max(
        (
            event.booked_at
            for event in account.events
            if event.kind == "desired_state" and event.reason == "running"
        ),
        default=None,
    )
    if (
        resumed is None
        or not account.created_at <= resumed < close
        or replay._timestamp(registered["account_created_at"]) != account.created_at
        or replay._timestamp(registered["resumed_at"]) != resumed
        or not resumed < replay._timestamp(registered["generated_at"]) <= consumed
        or not resumed < replay._timestamp(provenance["input_cutoff"]) <= consumed
        or registered["config_hash"] != provenance["config_hash"]
        or registered["code_hash"] != provenance["strategy_code_hash"]
        or registered["direction"] != provenance["direction"]
        or any(
            replay._decimal(registered[name]) != replay._decimal(provenance[name])
            for name in ("target_weight", "cash_weight")
        )
        or provenance["bar_ids"] != registered["input_refs"]["bar_ids"]
        or provenance["calendar_id"] != registered["input_refs"]["calendar_snapshot_id"]
        or replay._timestamp(provenance["input_cutoff"])
        != replay._timestamp(registered["input_refs"]["cutoff"])
        or replay._timestamp(provenance["source_observed_at"])
        != replay._timestamp(registered["source_observed_at"])
        or provenance["limitations"] != subjects.submission_limitations(mode)
    ):
        raise DecisionReceiptRejected()
    _hash(provenance["snapshot_input_hash"])
    if (
        proof["contract"] != "account-resume/v1"
        or proof["account_id"] != account.account_id
        or proof["release_id"] != binding["release_id"]
        or proof["instrument_id"] != binding["instrument_id"]
        or proof["currency"] != account.currency
        or proof["data_mode"] != mode
        or type(proof["revision"]) is not int
        or proof["revision"] != payload["account_revision"]
        or proof["state_hash"] != state_hash
        or proof["binding_hash"] != payload["binding_hash"]
        or proof["calendar"] != plan["calendar"]
        or proof["execution_code_hash"] != readiness.EXECUTION_CODE_HASH
        or replay._timestamp(proof["checked_at"]) < times["window_start"]
        or replay._timestamp(registered["recorded_at"]) > replay._timestamp(proof["checked_at"])
        or not head_time
        <= replay._timestamp(proof["checked_at"])
        <= consumed
        < replay._timestamp(proof["valid_until"])
    ):
        raise DecisionReceiptRejected()
    _hash(proof["registry_hash"])
    hashes = replay._object(
        proof["evidence_hashes"], {"market", "calendar", "actions", "rules"}, "evidence hashes"
    )
    for value in hashes.values():
        _hash(value)
    decision = replay._object(
        proof["decision"],
        {"closes_at", "window_start", "window_end", "opens_at", "execution_closes_at"},
        "decision proof",
    )
    if any(
        replay._timestamp(value) != times["decision_close" if name == "closes_at" else name]
        for name, value in decision.items()
    ):
        raise DecisionReceiptRejected()
    planning = replay._object(
        provenance["planning"],
        {
            "reference_close",
            "reference_equity",
            "target_value_gap",
            "required_cash_reserve",
            "price_role",
        },
        "planning",
    )
    actual = signals.plan_quantity(
        account,
        rules,
        binding["instrument_id"],
        replay._decimal(planning["reference_close"]),
        replay._decimal(registered["target_weight"]),
        config.risk.min_cash_weight,
    )
    if actual["outcome"] != "no_trade" or actual["reason_code"] != plan["reason_code"]:
        raise DecisionReceiptRejected()
    if actual["planning"]["price_role"] != planning["price_role"] or any(
        replay._decimal(actual["planning"][name]) != replay._decimal(planning[name])
        for name in (
            "reference_close",
            "reference_equity",
            "target_value_gap",
            "required_cash_reserve",
        )
    ):
        raise DecisionReceiptRejected()


def validate_receipt(payload, *, binding, prefix_account, head_fact) -> None:
    """Reject altered semantics even when an outer content hash is recomputed."""
    try:
        with localcontext(Context(prec=50, rounding=ROUND_HALF_UP)):
            _validate(payload, binding=binding, prefix_account=prefix_account, head_fact=head_fact)
    except DecisionReceiptRejected:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, DecimalException, OverflowError):
        raise DecisionReceiptRejected() from None
