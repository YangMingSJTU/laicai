"""Normal, prospective experiment creation; source policy remains server-owned."""

import re
from copy import deepcopy
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Context, Decimal, localcontext
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    creation_contract as contract,
)
from laicai.execution import (
    decision_jobs,
    kernel,
    readiness,
    readiness_service,
    replay,
    resume_gate,
    subjects,
)
from laicai.execution.models import SimulationAccount, SimulationCommand
from laicai.market.schemas import InstrumentSummary
from laicai.research.pipeline import digest
from laicai.research.strategies import registry
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig


@dataclass(frozen=True)
class PreparedCreation:
    preview: dict
    release: StrategyRelease
    identity: object
    rules: kernel.Rules | None
    proof: dict | None


def _error(code, status=409):
    from laicai.execution.accounts import AccountConflict

    return AccountConflict(code, status)


def _release(session, release_id, now, *, lock=False):
    query = select(StrategyRelease).where(StrategyRelease.id == release_id)
    if lock:
        query = query.with_for_update(read=True)
    release = session.scalar(query)
    if release is None:
        raise _error("RELEASE_NOT_FOUND", 404)
    try:
        config = StrategyConfig.model_validate(release.config)
        if (
            release.code_hash != registry.CODE_HASH
            or digest(release.config) != release.config_hash
            or release.published_at.utcoffset() is None
            or not release.published_at <= now
            or type(release.version) is not int
            or release.version < 1
        ):
            raise ValueError
    except (AttributeError, KeyError, TypeError, ValueError):
        raise _error("FROZEN_RELEASE_MISMATCH") from None
    return release, config


def _load(session, identity, provider, now):
    """The existing provider has no access to the outer write transaction."""
    summary = InstrumentSummary(
        **{name: deepcopy(getattr(identity, name)) for name in InstrumentSummary.model_fields}
    )
    engine = session.get_bind().engine
    try:
        with engine.connect() as connection, connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(bind=connection, join_transaction_mode="rollback_only") as loader:
                return deepcopy(provider(loader, summary, now))
    except Exception:
        raise _error("CREATION_PROVIDER_UNAVAILABLE", 503) from None


def _inputs(supplied, identity, mode, now):
    if not isinstance(supplied, tuple) or len(supplied) != 2:
        raise _error("CREATION_PROVIDER_INPUT_INVALID", 503)
    request, bundle = supplied
    if not isinstance(request, readiness.ReadinessRequest) or not isinstance(
        bundle, readiness.EvidenceBundle
    ):
        raise _error("CREATION_PROVIDER_INPUT_INVALID", 503)
    if (
        request.instrument_id,
        request.venue,
        request.currency,
        request.timezone,
        request.data_mode,
        request.test_scope,
    ) != (
        identity.id,
        identity.venue,
        identity.currency,
        identity.timezone,
        mode,
        mode == "fixture",
    ):
        raise _error("CREATION_PROVIDER_IDENTITY_MISMATCH", 503)
    return replace(request, checked_at=now), bundle


def _capital_reason(initial_cash, rules, sample):
    """Conservative historical-reference check; never an opening execution claim."""
    with localcontext(Context(prec=40, rounding=ROUND_HALF_UP)):
        budget = (initial_cash - rules.cash_buffer).quantize(
            rules.money_quantum, rounding=ROUND_FLOOR
        )
        if budget <= 0:
            return "CREATION_CAPITAL_BELOW_LOT"
        price = (
            sample.close * (1 + rules.slippage_bps / 10000) / rules.tick_size
        ).to_integral_value(rounding=ROUND_CEILING) * rules.tick_size
        maximum = (budget / price / rules.lot_size).to_integral_value(
            rounding=ROUND_FLOOR
        ) * rules.lot_size
        if kernel._affordable(maximum, price, budget, rules) < rules.lot_size:
            return "CREATION_CAPITAL_BELOW_LOT"
        cap = (sample.volume * rules.participation / rules.lot_size).to_integral_value(
            rounding=ROUND_FLOOR
        ) * rules.lot_size
        if cap < rules.lot_size:
            return "CREATION_HISTORICAL_VOLUME_BELOW_LOT"
    return None


def prepare(session, value, *, now=None, lock=False) -> PreparedCreation:
    """Return a new check; it is not an account, order, task or stored permission."""
    inputs = contract.admit_input(value)
    at = datetime.now(UTC) if now is None else now
    if not isinstance(at, datetime) or at.utcoffset() is None:
        raise _error("SERVER_CLOCK_REGRESSED", 503)
    release, config = _release(session, inputs.release_id, at, lock=lock)
    try:
        identity = subjects.require_subject(
            session, config.instrument_ids[0], inputs.scope, lock=lock
        )
    except subjects.SubjectRejected as error:
        raise _error(error.code, 403) from None
    released = {
        "id": release.id,
        "version": release.version,
        "algorithm_id": config.algorithm_id,
        "published_at": replay.encode(release.published_at),
        "config_hash": release.config_hash,
        "code_hash": release.code_hash,
    }
    selected = {
        "id": identity.id,
        "venue": identity.venue,
        "currency": identity.currency,
        "timezone": identity.timezone,
        "data_mode": inputs.scope,
    }
    preview = {
        "contract": "simulation-creation-check/v1",
        "request": inputs.model_dump(),
        "release": released,
        "instrument": selected,
        "checked_at": replay.encode(at),
        "status": "blocked",
        "creation_allowed": False,
        "check_id": None,
        "valid_until": None,
        "execution": None,
        "reasons": [],
        "limitations": list(contract.LIMITATIONS),
    }
    # A catalog capability cannot approve a source, nor can data readiness grant usage.
    capability = identity.capabilities.get("simulation", {})
    if inputs.scope == "real" and (
        type(capability) is not dict or capability.get("status") != "available"
    ):
        preview["reasons"].append({"category": "scope", "code": "REAL_SIMULATION_DISABLED"})
    provider = readiness_service.READINESS_PROVIDERS.get(identity.id)
    if provider is None:
        preview["reasons"].extend(
            {"category": category, "code": "EVIDENCE_MISSING"} for category in readiness.CATEGORIES
        )
        return PreparedCreation(preview, release, identity, None, None)
    trusted = deepcopy(readiness_service.TRUSTED_REGISTRY)
    request, bundle = _inputs(_load(session, identity, provider, at), identity, inputs.scope, at)
    report = readiness.check_readiness(request, bundle, trusted)
    if not subjects.ready_report(report, inputs.scope):
        preview["reasons"].extend(
            {"category": reason.category, "code": reason.code} for reason in report.reasons
        )
        if not report.reasons:
            preview["reasons"].append({"category": "scope", "code": "CREATION_READINESS_BLOCKED"})
    if preview["reasons"]:
        return PreparedCreation(preview, release, identity, None, None)
    try:
        rules = replay.decode_rules(replay.encode(bundle.rules.rules))
        calendar = replay.decode_calendar(replay.encode(bundle.calendar.calendar))
        if rules.currency != identity.currency:
            raise ValueError
        if len(bundle.market.samples) < config.minimum_history:
            raise ValueError
        capital_reason = _capital_reason(
            Decimal(inputs.initial_cash), rules, bundle.market.samples[-1]
        )
        if capital_reason is not None:
            preview["reasons"].append({"category": "creation", "code": capital_reason})
            return PreparedCreation(preview, release, identity, None, None)
        close = next(item.closes_at for item in calendar.sessions if item.closes_at > at)
        decision = decision_jobs.window_values(calendar, config, rules, close)
        expires = min(report.valid_until, decision["closes_at"])
        if not at < expires or request.execution_end < decision["execution_closes_at"]:
            raise ValueError
    except (AttributeError, StopIteration, TypeError, ValueError, decision_jobs.DecisionRejected):
        preview["reasons"].append(
            {"category": "creation", "code": "CREATION_EXECUTION_UNAVAILABLE"}
        )
        return PreparedCreation(preview, release, identity, None, None)
    execution = {
        "id": contract.PROFILE_ID,
        "matching": "next_open_eod",
        "rules": replay.encode(rules),
        "benchmark": "independent_buy_and_hold",
        "first_decision": replay.encode(decision),
    }
    proof = {
        "request": inputs.model_dump(),
        "release": released,
        "instrument": selected,
        "execution": execution,
        "evidence_hashes": {
            category: readiness.evidence_digest(getattr(bundle, category))
            for category in readiness.CATEGORIES
        },
        "registry_hash": replay.digest(resume_gate.registry_payload(trusted)),
        "execution_code_hash": readiness.EXECUTION_CODE_HASH,
    }
    preview.update(
        status="ready",
        creation_allowed=True,
        check_id=replay.digest(proof),
        valid_until=replay.encode(expires),
        execution=execution,
    )
    return PreparedCreation(preview, release, identity, rules, proof)


RESULT_FIELDS = (
    "contract",
    "id",
    "benchmark_account_id",
    "pair_id",
    "release_id",
    "instrument_id",
    "data_mode",
    "name",
    "currency",
    "initial_cash",
    "created_at",
    "state",
    "revision",
    "binding_hash",
)


def public_result(session, response, inputs):
    """A saved command is not accepted solely because its response resembles success."""
    try:
        if (
            type(response) is not dict
            or type(response.get("creation_request")) is not dict
            or response["creation_request"] != inputs.model_dump()
            or type(response.get("revision")) is not int
            or any(type(response.get(key)) is not str for key in RESULT_FIELDS if key != "revision")
            or any(
                str(UUID(response[key])) != response[key]
                for key in ("id", "benchmark_account_id", "release_id")
            )
        ):
            raise ValueError
        row = session.get(SimulationAccount, response["id"])
        benchmark = session.get(SimulationAccount, response["benchmark_account_id"])
        if row is None or benchmark is None:
            raise ValueError
        subjects.require_account_subject(session, row)
        subjects.require_account_subject(session, benchmark)
        if any(
            response[name] != expected
            for name, expected in {
                "contract": "simulation-created/v1",
                "release_id": inputs.release_id,
                "instrument_id": row.instrument_id,
                "data_mode": inputs.scope,
                "name": inputs.name,
                "currency": row.currency,
                "initial_cash": replay.encode(row.initial_cash),
                "created_at": replay.encode(row.created_at),
                "state": "created",
                "revision": 0,
                "binding_hash": row.binding_hash,
                "pair_id": row.binding["pair_id"],
            }.items()
        ):
            raise ValueError
        if (
            row.role != "strategy"
            or benchmark.role != "benchmark"
            or row.release_id != inputs.release_id
            or row.data_mode != inputs.scope
            or benchmark.binding["pair_id"] != response["pair_id"]
            or row.binding["name"] != inputs.name
            or row.binding["initial_state"] != "created"
            or benchmark.binding["initial_state"] != "created"
            or row.initial_cash != Decimal(inputs.initial_cash)
            or row.data_mode != benchmark.data_mode
            or row.release_id != benchmark.release_id
            or row.created_at != benchmark.created_at
            or row.initial_cash != benchmark.initial_cash
            or row.binding["creation"] != benchmark.binding["creation"]
            or row.binding["creation"]["request"] != inputs.model_dump()
            or replay.digest(row.binding["creation"]) != response["creation_check_id"]
        ):
            raise ValueError
        from laicai.execution import accounts

        accounts._reconstruct(session, row)
        accounts._reconstruct(session, benchmark)
        return {name: response[name] for name in RESULT_FIELDS}
    except (AttributeError, KeyError, TypeError, ValueError, subjects.SubjectRejected):
        raise _error("CREATION_COMMAND_INTEGRITY_INVALID") from None


def create(session, value):
    from laicai.execution import accounts, benchmark_service

    command = contract.admit_command(value)
    inputs = command.inputs()
    request = {**inputs.model_dump(), "check_id": command.check_id, "confirmed": True}

    def action():
        prepared = prepare(session, inputs, now=datetime.now(UTC), lock=True)
        if prepared.preview["creation_allowed"] is not True:
            raise _error("CREATION_READINESS_BLOCKED", 403)
        if prepared.preview["check_id"] != command.check_id:
            raise _error("CREATION_CHECK_CHANGED")
        created_at = accounts._clock(prepared.release.published_at)
        expires = replay._timestamp(prepared.preview["valid_until"])
        if created_at >= expires:
            raise _error("CREATION_CHECK_EXPIRED")
        result = benchmark_service.create_pending_experiment(
            session,
            release=prepared.release,
            identity=prepared.identity,
            name=inputs.name,
            initial_cash=Decimal(inputs.initial_cash),
            rules=prepared.rules,
            key=command.idempotency_key,
            created_at=created_at,
            mode=inputs.scope,
            creation_proof=prepared.proof,
        )
        result.update(
            contract="simulation-created/v1",
            state="created",
            creation_request=inputs.model_dump(),
            creation_check_id=command.check_id,
        )
        if accounts._clock(created_at) >= expires:
            raise _error("CREATION_CHECK_EXPIRED")
        return result

    with session.begin_nested():
        response = accounts._command(session, command.idempotency_key, "open", request, action)
        return public_result(session, response, inputs)


def lookup(session, *, key, scope, release_id):
    from laicai.execution.accounts import AccountConflict

    if type(key) is not str or re.fullmatch(r"[A-Za-z0-9_.:-]{8,128}", key) is None:
        raise _error("INVALID_COMMAND_KEY", 422)
    # Reuse input admission without inventing or persisting a caller's original configuration.
    base = contract.admit_input(
        {
            "scope": scope,
            "release_id": release_id,
            "name": "command lookup",
            "initial_cash": "1",
            "execution_profile_id": contract.PROFILE_ID,
        }
    )
    release, config = _release(session, release_id, datetime.now(UTC))
    try:
        subjects.require_subject(session, config.instrument_ids[0], scope)
    except subjects.SubjectRejected as error:
        raise _error(error.code, 403) from None
    result = {
        "contract": "simulation-creation-command/v1",
        "idempotency_key": key,
        "scope": base.scope,
        "release_id": release.id,
        "status": "not_found",
        "request": None,
        "result": None,
    }
    row = session.get(SimulationCommand, key)
    if row is None:
        return result
    try:
        original = contract.admit_input(row.response["creation_request"])
        if row.operation != "open" or original.scope != scope or original.release_id != release_id:
            raise ValueError
        if row.account_id != row.response["id"] or row.request_hash != replay.digest(
            {
                "operation": "open",
                "request": {
                    **original.model_dump(),
                    "check_id": row.response["creation_check_id"],
                    "confirmed": True,
                },
            }
        ):
            raise ValueError
        result.update(
            status="created",
            request=original.model_dump(),
            result=public_result(session, row.response, original),
        )
        return result
    except AccountConflict:
        raise
    except (AttributeError, KeyError, TypeError, ValueError):
        raise _error("CREATION_COMMAND_SCOPE_MISMATCH") from None
