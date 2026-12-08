"""Shared no-lock immutable account prefix proof for platform result families.

Only immutable identity, commands, facts and receipts are selected. Callers bind
the recorded-time upper bound and the fixed revision; no current projection,
account lock, source adapter, write or flush is used. Positive revisions remain
mandatory in _facts; a caller needing H=0 must handle it explicitly.
"""

from copy import deepcopy
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from laicai.execution import (
    accounts,
    benchmark_service,
    corporate_service,
    evidence,
    kernel,
    replay,
    subjects,
)
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import (
    SimulationAccount,
    SimulationCommand,
    SimulationFact,
    SimulationOpenEvidence,
)
from laicai.research.pipeline import digest as config_digest
from laicai.research.strategies.models import StrategyRelease

MAX_FACTS = 10_000
_ACCOUNT_FIELDS = (
    "id",
    "release_id",
    "instrument_id",
    "currency",
    "data_mode",
    "role",
    "initial_cash",
    "created_at",
    "binding",
    "binding_hash",
)


class _Rejected(ValueError):
    def __init__(self, reason):
        self.reason = reason


def _reject(reason):
    raise _Rejected(reason)


def _account(session, identifier):
    row = (
        session.execute(
            select(*(getattr(SimulationAccount, name) for name in _ACCOUNT_FIELDS)).where(
                SimulationAccount.id == identifier
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        _reject("MISSING_REFERENCE")
    return SimpleNamespace(**deepcopy(dict(row)))


def _facts(session, account_id, revision):
    if type(revision) is not int or not 1 <= revision <= MAX_FACTS:
        _reject("PREFIX_UNAVAILABLE")
    values = list(
        session.scalars(
            select(SimulationFact)
            .where(SimulationFact.account_id == account_id, SimulationFact.sequence <= revision)
            .order_by(SimulationFact.sequence)
            .limit(MAX_FACTS + 1)
        )
    )
    if len(values) != revision or any(
        fact.account_id != account_id or fact.sequence != index
        for index, fact in enumerate(values, 1)
    ):
        _reject("PREFIX_UNAVAILABLE")
    return values


def _binding(session, row, context):
    binding = row.binding
    try:
        subjects.require_mode(row.instrument_id, row.data_mode)
        frozen_subject = subjects.frozen_subject(row)
    except subjects.SubjectRejected:
        _reject("IDENTITY_MISMATCH")
    if any(
        hasattr(context, key) and getattr(context, key) != frozen_subject[key]
        for key in ("venue", "timezone")
    ):
        _reject("IDENTITY_MISMATCH")
    if (
        row.id != context.account_id
        or row.role != context.account_role
        or row.instrument_id != context.instrument_id
        or row.currency != context.currency
        or row.data_mode != context.data_mode
        or row.binding_hash != context.binding_hash
        or not isinstance(row.initial_cash, Decimal)
        or not row.initial_cash.is_finite()
        or row.initial_cash <= 0
        or type(binding) is not dict
    ):
        _reject("IDENTITY_MISMATCH")
    if replay.digest(binding) != row.binding_hash:
        _reject("HASH_MISMATCH")
    if any(
        binding.get(key) != value
        for key, value in {
            "role": row.role,
            "release_id": row.release_id,
            "instrument_id": row.instrument_id,
            "currency": row.currency,
            "data_mode": row.data_mode,
            "initial_cash": replay.encode(row.initial_cash),
            "created_at": replay.encode(row.created_at),
        }.items()
    ):
        _reject("IDENTITY_MISMATCH")
    if binding.get("environment") != accounts.environment_manifest():
        _reject("SOURCE_UNRECOGNIZED")
    release = session.get(StrategyRelease, row.release_id)
    if release is None:
        _reject("MISSING_REFERENCE")
    if (
        release.config != binding.get("config")
        or release.config_hash != binding.get("config_hash")
        or release.code_hash != binding.get("strategy_code_hash")
        or config_digest(release.config) != release.config_hash
    ):
        _reject("HASH_MISMATCH")
    pair_id = binding.get("pair_id")
    if row.role == "strategy" and context.visible_account_id != row.id:
        _reject("IDENTITY_MISMATCH")
    if pair_id is None:
        if (
            row.role != "strategy"
            or context.pair_id is not None
            or binding.get("benchmark") != {"kind": "buy_and_hold", "status": "not_configured"}
        ):
            _reject("IDENTITY_MISMATCH")
        return
    pair = session.get(SimulationBenchmarkPair, pair_id)
    if pair is None:
        _reject("MISSING_REFERENCE")
    if (
        (row.role == "benchmark" and context.pair_id != pair_id)
        or pair.strategy_account_id != context.visible_account_id
        or (pair.benchmark_account_id if row.role == "benchmark" else pair.strategy_account_id)
        != row.id
    ):
        _reject("IDENTITY_MISMATCH")
    strategy = row if row.role == "strategy" else _account(session, pair.strategy_account_id)
    benchmark = row if row.role == "benchmark" else _account(session, pair.benchmark_account_id)
    # v8 freezes the pair before activation. Consult the original first fact,
    # never a mutable projected revision, to distinguish its pending plan.
    if pair.policy.get("contract") == "benchmark-pair/v2":
        first = list(
            session.scalars(
                select(SimulationFact)
                .where(SimulationFact.account_id == benchmark.id, SimulationFact.sequence == 1)
                .limit(2)
            )
        )
        if len(first) > 1 or any(
            value.account_id != benchmark.id
            or type(value.sequence) is not int
            or value.sequence != 1
            for value in first
        ):
            _reject("PREFIX_UNAVAILABLE")
    else:
        first = _facts(session, benchmark.id, 1)
    benchmark_service.verify_pair(pair, strategy, benchmark, first)


def _opening(session, row, initial):
    values = list(
        session.scalars(
            select(SimulationCommand)
            .where(SimulationCommand.account_id == row.id, SimulationCommand.operation == "open")
            .limit(2)
        )
    )
    if not values:
        _reject("MISSING_REFERENCE")
    if len(values) != 1:
        _reject("IDENTITY_MISMATCH")
    command = values[0]
    expected = accounts._summary(
        SimpleNamespace(
            **vars(row), revision=0, state_hash=replay.account_hash(initial), archived=False
        ),
        initial,
        row.created_at,
    )
    if command.created_at != row.created_at or any(
        command.response.get(key) != value for key, value in expected.items()
    ):
        _reject("HASH_MISMATCH")


def _prefix(session, row, facts, *, recorded_through):
    initial = kernel.Account(
        row.id,
        row.currency,
        row.initial_cash,
        row.created_at,
        desired_state=row.binding["initial_state"],
    )
    _opening(session, row, initial)
    keys = {fact.command_key for fact in facts}
    commands = list(
        session.scalars(
            select(SimulationCommand).where(SimulationCommand.key.in_(keys)).limit(MAX_FACTS + 1)
        )
    )
    indexed = {value.key: value for value in commands}
    if len(keys) != len(facts) or len(indexed) != len(commands) or set(indexed) != keys:
        _reject("MISSING_REFERENCE")
    for fact in facts:
        recorded = getattr(fact, "recorded_at", None)
        # PostgreSQL transaction time can precede business processing time. It
        # must nevertheless precede both captured success edges, not merely a
        # later verification request. Never consult facts beyond fixed R.
        if (
            not isinstance(recorded, datetime)
            or recorded.utcoffset() is None
            or recorded.astimezone(UTC) > recorded_through
        ):
            _reject("PREFIX_UNAVAILABLE")
        command = indexed[fact.command_key]
        value = accounts.fact_dict(fact)
        if (
            fact.id != replay.digest({"account_id": row.id, **value})
            or fact.event_id
            != "command:" + replay.digest({"key": fact.command_key, "account_id": row.id})
            or command.account_id != row.id
            or command.operation != fact.operation
            or command.response.get("revision") != fact.sequence
            or command.response.get("state_hash") != fact.result_hash
            or command.created_at != fact.processed_at
        ):
            _reject("HASH_MISMATCH")
        if fact.operation == "action":
            corporate_service.validate_fact_receipt(session, row, fact)
        if fact.operation in {"submit", "confirm"}:
            corporate_service.validate_guard_receipt(session, row, fact)
        if fact.operation == "confirm" and fact.payload.get("receipt") is not None:
            record = session.get(SimulationOpenEvidence, fact.payload["receipt"]["id"])
            if record is None:
                _reject("MISSING_REFERENCE")
            frozen = evidence.payload_for(record)
            if (
                any(fact.payload.get(key) != value for key, value in frozen.items())
                or record.recorded_at > fact.processed_at
            ):
                _reject("HASH_MISMATCH")
        if fact.operation == "resume" and any(
            fact.payload["proof"][key] != expected
            for key, expected in {
                "binding_hash": row.binding_hash,
                "release_id": row.release_id,
                "revision": fact.sequence - 1,
            }.items()
        ):
            _reject("IDENTITY_MISMATCH")
        if fact.operation == "submit":
            if replay.decode_request(fact.payload["request"]).instrument_id != row.instrument_id:
                _reject("IDENTITY_MISMATCH")
            provenance = fact.payload.get("provenance", {})
            if any(
                key in provenance for key in ("registered_observation", "decision_window_id")
            ) and any(
                provenance.get(key) != expected
                for key, expected in {
                    "release_id": row.release_id,
                    "release_config": row.binding["config"],
                    "config_hash": row.binding["config_hash"],
                    "strategy_code_hash": row.binding["strategy_code_hash"],
                }.items()
            ):
                _reject("IDENTITY_MISMATCH")
    return initial, replay.replay(
        initial,
        [accounts.fact_dict(fact) for fact in facts],
        expected_mode=row.data_mode,
        expected_instrument_id=row.instrument_id,
    )
