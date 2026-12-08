"""Atomic prospective experiment creation, with independently replayable cash ledgers."""

from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select

from laicai.execution import benchmark, benchmark_sources, kernel, replay, subjects
from laicai.execution.benchmark_models import SimulationBenchmarkPair
from laicai.execution.models import SimulationAccount, SimulationFact
from laicai.market.models import Instrument
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig

PENDING_DEFINITION = {
    "kind": "independent_buy_and_hold",
    "activation": "first_legal_session_after_explicit_enable",
    "same_initial_cash": True,
}


def _plan_subject(row, frozen):
    subject = subjects.frozen_subject(row)
    request = frozen["proof"]["inputs"]["request"]
    if {
        key: request[key] for key in ("instrument_id", "venue", "currency", "timezone", "data_mode")
    } != {
        "instrument_id": subject["id"],
        "venue": subject["venue"],
        "currency": subject["currency"],
        "timezone": subject["timezone"],
        "data_mode": subject["data_mode"],
    }:
        raise ValueError("benchmark source does not retain the original subject")


def _verify_pending_pair(pair, strategy_row, benchmark_row, benchmark_facts):
    from laicai.execution.accounts import AccountConflict

    try:
        if (
            pair.strategy_account_id != strategy_row.id
            or pair.benchmark_account_id != benchmark_row.id
            or strategy_row.id == benchmark_row.id
            or strategy_row.role != "strategy"
            or benchmark_row.role != "benchmark"
            or any(
                getattr(strategy_row, key) != getattr(benchmark_row, key)
                for key in (
                    "release_id",
                    "instrument_id",
                    "currency",
                    "data_mode",
                    "initial_cash",
                    "created_at",
                )
            )
            or pair.created_at != strategy_row.created_at
            or pair.policy_hash != replay.digest(pair.policy)
            or pair.policy
            != {
                "contract": "benchmark-pair/v2",
                "strategy_binding_hash": strategy_row.binding_hash,
                "benchmark_binding_hash": benchmark_row.binding_hash,
                "definition": PENDING_DEFINITION,
            }
            or replay.digest(pair.policy)
            != replay.digest(
                {
                    "contract": "benchmark-pair/v2",
                    "strategy_binding_hash": strategy_row.binding_hash,
                    "benchmark_binding_hash": benchmark_row.binding_hash,
                    "definition": PENDING_DEFINITION,
                }
            )
            or strategy_row.binding["rules"] != benchmark_row.binding["rules"]
            or benchmark_row.binding["benchmark"]["strategy_decision"] is not False
            or any(
                row.binding["initial_state"] != "created"
                or row.binding["data_mode"] != row.data_mode
                or row.binding["pair_id"] != pair.id
                or replay.digest(row.binding) != row.binding_hash
                or row.binding["benchmark"]["definition"] != PENDING_DEFINITION
                or replay.digest(row.binding["benchmark"]["definition"])
                != replay.digest(PENDING_DEFINITION)
                or row.binding["benchmark"]["pair_id"] != pair.id
                or row.binding["benchmark"]["status"] != "configured"
                for row in (strategy_row, benchmark_row)
            )
            or benchmark_row.binding["benchmark"]["plan"] is not None
        ):
            raise ValueError
        if not benchmark_facts:
            return None
        submissions = [fact for fact in benchmark_facts if fact.operation == "submit"]
        if (
            len(submissions) != 1
            or submissions[0].sequence != 1
            or any(
                fact.operation not in ("submit", "confirm", "action") for fact in benchmark_facts
            )
        ):
            raise ValueError
        first = submissions[0]
        bound = first.payload["provenance"]["benchmark"]
        if bound["pair_id"] != pair.id or bound["policy_hash"] != pair.policy_hash:
            raise ValueError
        _plan_subject(benchmark_row, bound["plan"])
        initial = kernel.Account(
            benchmark_row.id,
            benchmark_row.currency,
            benchmark_row.initial_cash,
            benchmark_row.created_at,
            desired_state="created",
        )
        expected = benchmark.submission(
            initial,
            bound["plan"],
            pair_id=pair.id,
            policy_hash=pair.policy_hash,
            submitted_at=first.processed_at,
            expected_mode=benchmark_row.data_mode,
            expected_instrument_id=benchmark_row.instrument_id,
        )
        if first.payload != expected:
            raise ValueError
        benchmark.apply_initial(
            initial,
            expected,
            first.processed_at,
            expected_mode=benchmark_row.data_mode,
            expected_instrument_id=benchmark_row.instrument_id,
        )
        return bound["plan"]
    except (AttributeError, KeyError, TypeError, ValueError):
        raise AccountConflict("BENCHMARK_PAIR_INVALID") from None


def verify_pair(pair, strategy_row, benchmark_row, benchmark_facts):
    """Read-only immutable anchors; callers reconstruct each financial chain separately."""
    from laicai.execution.accounts import AccountConflict

    if pair is not None and pair.policy.get("contract") == "benchmark-pair/v2":
        return _verify_pending_pair(pair, strategy_row, benchmark_row, benchmark_facts)
    try:
        if (
            pair is None
            or strategy_row is None
            or benchmark_row is None
            or pair.strategy_account_id != strategy_row.id
            or pair.benchmark_account_id != benchmark_row.id
            or strategy_row.id == benchmark_row.id
            or strategy_row.role != "strategy"
            or benchmark_row.role != "benchmark"
            or any(
                getattr(strategy_row, name) != getattr(benchmark_row, name)
                for name in (
                    "release_id",
                    "instrument_id",
                    "currency",
                    "data_mode",
                    "initial_cash",
                    "created_at",
                )
            )
            or pair.created_at != strategy_row.created_at
            or strategy_row.binding["rules"] != benchmark_row.binding["rules"]
            or any(
                row.binding.get("role") != row.role
                or row.binding.get("pair_id") != pair.id
                or replay.digest(row.binding) != row.binding_hash
                or row.binding["benchmark"].get("status") != "configured"
                or row.binding["benchmark"].get("pair_id") != pair.id
                for row in (strategy_row, benchmark_row)
            )
            or benchmark_row.binding["benchmark"].get("strategy_decision") is not False
            or replay.digest(pair.policy) != pair.policy_hash
            or pair.policy
            != {
                "contract": "benchmark-pair/v1",
                "strategy_binding_hash": strategy_row.binding_hash,
                "benchmark_binding_hash": benchmark_row.binding_hash,
                "plan": benchmark_row.binding["benchmark"]["plan"],
            }
        ):
            raise ValueError("pair anchors differ")
        frozen = pair.policy["plan"]
        _plan_subject(benchmark_row, frozen)
        if (
            frozen["instrument_id"] != benchmark_row.instrument_id
            or frozen["rules"] != benchmark_row.binding["rules"]
        ):
            raise ValueError("plan identity differs")
        submissions = [fact for fact in benchmark_facts if fact.operation == "submit"]
        if len(submissions) != 1 or not benchmark_facts or submissions[0].sequence != 1:
            raise ValueError("one original submit required")
        if any(fact.operation not in ("submit", "confirm", "action") for fact in benchmark_facts):
            raise ValueError("benchmark lifecycle is independent")
        initial = kernel.Account(
            benchmark_row.id,
            benchmark_row.currency,
            benchmark_row.initial_cash,
            benchmark_row.created_at,
        )
        first = submissions[0]
        expected = benchmark.submission(
            initial,
            frozen,
            pair_id=pair.id,
            policy_hash=pair.policy_hash,
            submitted_at=first.processed_at,
            expected_mode=benchmark_row.data_mode,
            expected_instrument_id=benchmark_row.instrument_id,
        )
        if first.payload != expected:
            raise ValueError("benchmark first submit differs")
        benchmark.apply_initial(
            initial,
            expected,
            first.processed_at,
            expected_mode=benchmark_row.data_mode,
            expected_instrument_id=benchmark_row.instrument_id,
        )
        return frozen
    except (ValueError, KeyError, TypeError, AttributeError):
        raise AccountConflict("BENCHMARK_PAIR_INVALID") from None


def validate_account_pair(session, row, facts):
    from laicai.execution.accounts import AccountConflict

    pair_id = row.binding.get("pair_id")
    if pair_id is None:
        if row.role != "strategy" or row.binding.get("benchmark") != {
            "kind": "buy_and_hold",
            "status": "not_configured",
        }:
            raise AccountConflict("BENCHMARK_PAIR_INVALID")
    else:
        pair = session.get(SimulationBenchmarkPair, pair_id)
        if pair is None or row.id not in (pair.strategy_account_id, pair.benchmark_account_id):
            raise AccountConflict("BENCHMARK_PAIR_INVALID")
        strategy_row = session.get(SimulationAccount, pair.strategy_account_id)
        benchmark_row = session.get(SimulationAccount, pair.benchmark_account_id)
        benchmark_facts = (
            facts
            if row.role == "benchmark"
            else list(
                session.scalars(
                    select(SimulationFact)
                    .where(SimulationFact.account_id == pair.benchmark_account_id)
                    .order_by(SimulationFact.sequence)
                )
            )
        )
        verify_pair(pair, strategy_row, benchmark_row, benchmark_facts)
        if pair.policy.get("contract") == "benchmark-pair/v2":
            resumed = (
                session.scalar(
                    select(SimulationFact.id)
                    .where(
                        SimulationFact.account_id == pair.strategy_account_id,
                        SimulationFact.operation == "resume",
                    )
                    .limit(1)
                )
                is not None
            )
            if resumed != bool(benchmark_facts):
                raise AccountConflict("BENCHMARK_ACTIVATION_MISMATCH")
    if row.role == "strategy" and any(
        "benchmark" in fact.payload.get("provenance", {})
        for fact in facts
        if fact.operation == "submit"
    ):
        raise AccountConflict("BENCHMARK_ROLE_MISMATCH")


def validate_operation(session, row, account, operation, payload):
    from laicai.execution.accounts import AccountConflict

    if row.role == "strategy":
        if operation == "submit" and "benchmark" in payload.get("provenance", {}):
            raise AccountConflict("BENCHMARK_ROLE_MISMATCH")
        return
    if row.role != "benchmark" or operation not in ("submit", "confirm", "action"):
        raise AccountConflict("BENCHMARK_CONTROL_FORBIDDEN", 403)
    if operation != "submit":
        return
    try:
        pair = session.get(SimulationBenchmarkPair, row.binding["pair_id"])
        if pair is None or pair.benchmark_account_id != row.id or row.revision != 0:
            raise ValueError("not an initial benchmark order")
        if (
            pair.policy_hash != replay.digest(pair.policy)
            or pair.policy["benchmark_binding_hash"] != row.binding_hash
        ):
            raise ValueError("policy changed")
        bound = payload["provenance"]["benchmark"]
        _plan_subject(row, bound["plan"])
        if (
            bound["pair_id"] != pair.id
            or bound["policy_hash"] != pair.policy_hash
            or (
                pair.policy["contract"] == "benchmark-pair/v1"
                and bound["plan"] != pair.policy["plan"]
            )
            or (
                pair.policy["contract"] == "benchmark-pair/v2"
                and (
                    pair.policy["definition"] != PENDING_DEFINITION
                    or account.desired_state != "created"
                )
            )
        ):
            raise ValueError("initial plan changed")
        benchmark.apply_initial(
            account,
            payload,
            replay._timestamp(payload["request"]["submitted_at"]),
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        raise AccountConflict("BENCHMARK_INITIAL_SUBMIT_INVALID") from None


def create_pending_experiment(
    session, *, release, identity, name, initial_cash, rules, key, created_at, mode, creation_proof
):
    """Create the paired ledgers atomically; neither account has a first order yet."""
    from laicai.execution import accounts

    strategy_id, benchmark_id = str(uuid4()), str(uuid4())
    pair_id = replay.digest(
        {
            "strategy_account_id": strategy_id,
            "benchmark_account_id": benchmark_id,
            "key": key,
        }
    )
    strategy_row, strategy = accounts._create_account(
        session,
        release=release,
        initial_cash=initial_cash,
        rules=rules,
        created_at=created_at,
        account_id=strategy_id,
        pair_id=pair_id,
        benchmark_definition=PENDING_DEFINITION,
        name=name,
        data_mode=mode,
        initial_state="created",
        creation_proof=creation_proof,
    )
    benchmark_row, initial = accounts._create_account(
        session,
        release=release,
        initial_cash=initial_cash,
        rules=rules,
        created_at=created_at,
        account_id=benchmark_id,
        role="benchmark",
        pair_id=pair_id,
        benchmark_definition=PENDING_DEFINITION,
        name=name,
        data_mode=mode,
        initial_state="created",
        creation_proof=creation_proof,
    )
    if identity.id != strategy_row.instrument_id or identity.currency != strategy_row.currency:
        raise accounts.AccountConflict("ACCOUNT_SCOPE_MISMATCH", 403)
    opening_key = "benchmark-open:" + replay.digest({"key": key, "pair_id": pair_id})
    accounts._command(
        session,
        opening_key,
        "open",
        {
            "account_id": benchmark_id,
            "pair_id": pair_id,
            "role": "benchmark",
            "test_scope": mode == "fixture",
        },
        lambda: accounts._summary(benchmark_row, initial, created_at),
    )
    policy = {
        "contract": "benchmark-pair/v2",
        "strategy_binding_hash": strategy_row.binding_hash,
        "benchmark_binding_hash": benchmark_row.binding_hash,
        "definition": deepcopy(PENDING_DEFINITION),
    }
    session.add(
        SimulationBenchmarkPair(
            id=pair_id,
            strategy_account_id=strategy_id,
            benchmark_account_id=benchmark_id,
            created_at=created_at,
            policy=policy,
            policy_hash=replay.digest(policy),
        )
    )
    session.flush()
    return {
        **accounts._summary(strategy_row, strategy, created_at),
        "name": name,
        "benchmark_account_id": benchmark_id,
        "pair_id": pair_id,
    }


def lock_experiment_accounts(session, account_id):
    """Command lock precedes both account locks, always acquired by canonical ID."""
    from laicai.execution import accounts

    original = session.get(SimulationAccount, account_id)
    if original is None:
        raise accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)
    if original.role != "strategy":
        raise accounts.AccountConflict("BENCHMARK_CONTROL_FORBIDDEN", 403)
    pair_id = original.binding.get("pair_id")
    if pair_id is None:
        return accounts._row(session, account_id), None
    pair = session.get(SimulationBenchmarkPair, pair_id)
    if pair is None or pair.strategy_account_id != account_id:
        raise accounts.AccountConflict("BENCHMARK_PAIR_INVALID")
    locked = {
        identifier: accounts._row(session, identifier)
        for identifier in sorted((pair.strategy_account_id, pair.benchmark_account_id))
    }
    return locked[account_id], locked[pair.benchmark_account_id]


def prepare_pending_activation(session, strategy_row, benchmark_row, *, now):
    """Validate/plan under both held account locks, before either activation fact."""
    from laicai.execution import accounts

    pair_id = strategy_row.binding.get("pair_id")
    if pair_id is None:
        return
    pair = session.get(SimulationBenchmarkPair, pair_id)
    if pair is None or pair.strategy_account_id != strategy_row.id:
        raise accounts.AccountConflict("BENCHMARK_PAIR_INVALID")
    if pair.policy.get("contract") != "benchmark-pair/v2":
        return
    row = benchmark_row
    if row is None or row.id != pair.benchmark_account_id:
        raise accounts.AccountConflict("BENCHMARK_PAIR_INVALID")
    accounts.account_gate(session, row, test_scope=strategy_row.data_mode == "fixture")
    account, facts, _ = accounts._reconstruct(session, row)
    if any(fact.operation == "submit" for fact in facts):
        return
    if account.desired_state != "created" or facts:
        raise accounts.AccountConflict("BENCHMARK_PAIR_INVALID")
    planned_at = accounts._clock(now)
    rules = replay.decode_rules(row.binding["rules"])
    try:
        prepared = benchmark_sources.load(session, row, now=planned_at, rules=rules)
        frozen = benchmark.plan(
            account,
            rules,
            prepared,
            planned_at=planned_at,
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
    except (benchmark.BenchmarkRejected, benchmark_sources.SourceRejected) as error:
        raise accounts.AccountConflict(error.code) from None
    return {"pair": pair, "row": row, "account": account, "plan": frozen, "planned_at": planned_at}


def activate_pending_experiment(session, strategy_row, prepared, *, now):
    """Consume the still-held preparation after the strategy resume/window write."""
    from laicai.execution import accounts

    if prepared is None:
        return
    pair, row, account, frozen = (
        prepared["pair"],
        prepared["row"],
        prepared["account"],
        prepared["plan"],
    )
    if (
        pair.strategy_account_id != strategy_row.id
        or pair.benchmark_account_id != row.id
        or row.revision != 0
        or row.state_hash != replay.account_hash(account)
        or account.desired_state != "created"
    ):
        raise accounts.AccountConflict("BENCHMARK_ACTIVATION_MISMATCH")
    accepted_at = accounts._clock(max(now, prepared["planned_at"]))
    try:
        payload = benchmark.submission(
            account,
            frozen,
            pair_id=pair.id,
            policy_hash=pair.policy_hash,
            submitted_at=accepted_at,
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
    except benchmark.BenchmarkRejected as error:
        raise accounts.AccountConflict(error.code) from None
    submit_key = "benchmark-submit:" + replay.digest({"pair_id": pair.id})
    accounts._command(
        session,
        submit_key,
        "submit",
        {"account_id": row.id, "pair_id": pair.id, "test_scope": row.data_mode == "fixture"},
        lambda: accounts._append(
            session,
            row,
            account,
            operation="submit",
            payload=payload,
            now=accepted_at,
            key=submit_key,
        ),
    )
    try:
        benchmark.request_for(
            account,
            frozen,
            submitted_at=accounts._clock(accepted_at),
            pair_id=pair.id,
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
    except benchmark.BenchmarkRejected as error:
        raise accounts.AccountConflict(error.code) from None


def open_experiment(session, *, release_id, initial_cash, rules, key, test_scope=False):
    """No client clock/price/quantity; caller owns the enclosing commit or rollback."""
    from laicai.execution import accounts

    request = {
        "release_id": release_id,
        "initial_cash": initial_cash,
        "rules": rules,
        "test_scope": test_scope,
        "experiment": "independent-buy-and-hold/v1",
    }

    created = False

    def action():
        nonlocal created
        release = session.get(StrategyRelease, release_id)
        if release is None:
            raise accounts.AccountConflict("RELEASE_NOT_FOUND", 404)
        config = StrategyConfig.model_validate(release.config)
        identity = session.get(Instrument, config.instrument_ids[0])
        accounts.fixture_gate(session, config.instrument_ids[0], test_scope=test_scope)
        if identity is None or identity.verification_status != "fixture":
            raise accounts.AccountConflict("FIXTURE_IDENTITY_REQUIRED", 403)
        created_at = accounts._clock(release.published_at)
        strategy_id, benchmark_id = str(uuid4()), str(uuid4())
        pair_id = replay.digest(
            {"strategy_account_id": strategy_id, "benchmark_account_id": benchmark_id, "key": key}
        )
        initial = kernel.Account(benchmark_id, identity.currency, initial_cash, created_at)
        context = SimpleNamespace(
            id=benchmark_id,
            release_id=release.id,
            instrument_id=identity.id,
            currency=identity.currency,
            data_mode="fixture",
            initial_cash=initial_cash,
            created_at=created_at,
            binding={
                "role": "benchmark",
                "pair_id": pair_id,
                "rules": replay.encode(rules),
                "data_mode": "fixture",
                "instrument_id": identity.id,
                "currency": identity.currency,
                "subject": {
                    "id": identity.id,
                    "venue": identity.venue,
                    "currency": identity.currency,
                    "timezone": identity.timezone,
                    "data_mode": "fixture",
                },
            },
            binding_hash="",
            revision=0,
            state_hash=replay.account_hash(initial),
            projection={},
            archived=False,
        )
        try:
            prepared = benchmark_sources.load(session, context, now=created_at, rules=rules)
            frozen = benchmark.plan(
                initial,
                rules,
                prepared,
                expected_mode=context.data_mode,
                expected_instrument_id=context.instrument_id,
            )
        except (benchmark.BenchmarkRejected, benchmark_sources.SourceRejected) as error:
            raise accounts.AccountConflict(error.code) from None
        strategy_row, strategy = accounts._create_account(
            session,
            release=release,
            initial_cash=initial_cash,
            rules=rules,
            created_at=created_at,
            account_id=strategy_id,
            pair_id=pair_id,
        )
        benchmark_row, initial = accounts._create_account(
            session,
            release=release,
            initial_cash=initial_cash,
            rules=rules,
            created_at=created_at,
            account_id=benchmark_id,
            role="benchmark",
            pair_id=pair_id,
            benchmark_plan=frozen,
        )
        opening_key = "benchmark-open:" + replay.digest({"key": key, "pair_id": pair_id})
        accounts._command(
            session,
            opening_key,
            "open",
            {
                "account_id": benchmark_id,
                "pair_id": pair_id,
                "role": "benchmark",
                "test_scope": test_scope,
            },
            lambda: accounts._summary(benchmark_row, initial, created_at),
        )
        policy = {
            "contract": "benchmark-pair/v1",
            "strategy_binding_hash": strategy_row.binding_hash,
            "benchmark_binding_hash": benchmark_row.binding_hash,
            "plan": frozen,
        }
        pair = SimulationBenchmarkPair(
            id=pair_id,
            strategy_account_id=strategy_id,
            benchmark_account_id=benchmark_id,
            created_at=created_at,
            policy=policy,
            policy_hash=replay.digest(policy),
        )
        session.add(pair)
        session.flush()
        accepted_at = accounts._clock(created_at)
        try:
            payload = benchmark.submission(
                initial,
                frozen,
                pair_id=pair.id,
                policy_hash=pair.policy_hash,
                submitted_at=accepted_at,
                expected_mode=benchmark_row.data_mode,
                expected_instrument_id=benchmark_row.instrument_id,
            )
        except benchmark.BenchmarkRejected as error:
            raise accounts.AccountConflict(error.code) from None
        submit_key = "benchmark-submit:" + replay.digest({"pair_id": pair_id})
        result = accounts._command(
            session,
            submit_key,
            "submit",
            {
                "account_id": benchmark_id,
                "pair_id": pair_id,
                "test_scope": test_scope,
            },
            lambda: accounts._append(
                session,
                benchmark_row,
                initial,
                operation="submit",
                payload=payload,
                now=accepted_at,
                key=submit_key,
            ),
        )
        finished_at = accounts._clock(accepted_at)
        try:
            benchmark.request_for(
                initial,
                frozen,
                submitted_at=finished_at,
                pair_id=pair_id,
                expected_mode=benchmark_row.data_mode,
                expected_instrument_id=benchmark_row.instrument_id,
            )
        except benchmark.BenchmarkRejected as error:
            raise accounts.AccountConflict(error.code) from None
        parent = accounts._summary(strategy_row, strategy, created_at)
        created = True
        return {
            **parent,
            "strategy_account": parent,
            "benchmark_account": result,
            "pair_id": pair_id,
        }

    # SAVEPOINT ensures a caught preparation/cutoff error cannot leave half a pair
    # in the caller's transaction. The caller still controls the actual commit.
    with session.begin_nested():
        result = accounts._command(session, key, "open", request, action)
        if created:
            pair = session.get(SimulationBenchmarkPair, result["pair_id"])
            summary = result["benchmark_account"]
            initial = kernel.Account(
                summary["id"],
                summary["currency"],
                initial_cash,
                replay._timestamp(summary["created_at"]),
            )
            finished_at = accounts._clock(replay._timestamp(summary["processed_at"]))
            try:
                benchmark.request_for(
                    initial,
                    pair.policy["plan"],
                    submitted_at=finished_at,
                    pair_id=pair.id,
                    expected_mode=summary["data_mode"],
                    expected_instrument_id=summary["instrument_id"],
                )
            except benchmark.BenchmarkRejected as error:
                raise accounts.AccountConflict(error.code) from None
        return {name: result[name] for name in ("strategy_account", "benchmark_account", "pair_id")}
