"""Transactional, mode-bound forward accounts, separate from any live broker.

The caller owns commit/rollback. Immutable commands and complete operation facts
are the source of truth; the account projection is only a verified read cache.
"""

import hashlib
import platform
import re
import sys
from collections.abc import Callable
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from importlib.metadata import version
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.execution import (
    benchmark,
    benchmark_service,
    benchmark_sources,
    confirmation_jobs,
    corporate_actions,
    corporate_jobs,
    corporate_service,
    corporate_sources,
    creation_contract,
    creation_service,
    decision_jobs,
    decision_receipt_contract,
    decision_receipts,
    evidence,
    job_subjects,
    kernel,
    readiness,
    registered_signal_contract,
    replay,
    resume_contract,
    resume_gate,
    signals,
    subjects,
)
from laicai.execution.models import SimulationAccount, SimulationCommand, SimulationFact
from laicai.market.models import Instrument
from laicai.research.pipeline import digest as config_digest
from laicai.research.strategies import observation_contract, registry
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.schemas import StrategyConfig


class AccountConflict(ValueError):
    def __init__(self, code: str, status: int = 409):
        self.code, self.status = code, status
        super().__init__(code)


def utc_now() -> datetime:
    return datetime.now(UTC)


def _source_hash(module) -> str:
    return hashlib.sha256(Path(module.__file__).read_text(encoding="utf-8").encode()).hexdigest()


_FROZEN_MODULES = (
    benchmark,
    benchmark_service,
    benchmark_sources,
    kernel,
    replay,
    signals,
    registered_signal_contract,
    decision_receipt_contract,
    decision_receipts,
    observation_contract,
    evidence,
    confirmation_jobs,
    corporate_actions,
    corporate_jobs,
    corporate_service,
    corporate_sources,
    decision_jobs,
    readiness,
    resume_contract,
    resume_gate,
    subjects,
    job_subjects,
    registry,
    creation_contract,
    creation_service,
    sys.modules[__name__],
)
_LOADED_HASHES = {module.__name__: _source_hash(module) for module in _FROZEN_MODULES}


def environment_manifest() -> dict:
    hashes = {module.__name__: _source_hash(module) for module in _FROZEN_MODULES}
    if hashes != _LOADED_HASHES or hashes[registry.__name__] != registry.CODE_HASH:
        raise AccountConflict("LOADED_ARTIFACT_MISMATCH")
    lock = Path(__file__).resolve().parents[3] / "uv.lock"
    return {
        "contract": "forward-account/v8",
        "python": platform.python_version(),
        "implementation": platform.python_implementation(),
        "packages": {name: version(name) for name in ("pydantic", "sqlalchemy", "psycopg")},
        "dependency_lock_hash": hashlib.sha256(lock.read_bytes()).hexdigest(),
        "source_hashes": hashes,
    }


def fixture_gate(session: Session, instrument_id: str, *, test_scope: bool) -> None:
    """No environment variable or public request can approve real account creation."""
    configured = session.get_bind().engine.url.database
    connected = session.scalar(text("SELECT current_database()"))
    if (
        test_scope is not True
        or not isinstance(instrument_id, str)
        or not instrument_id.startswith("TEST:")
        or not isinstance(configured, str)
        or configured != connected
        or "test" not in connected.lower().split("_")
    ):
        raise AccountConflict("FIXTURE_TEST_DATABASE_REQUIRED", 403)


def _clock(after: datetime) -> datetime:
    now = utc_now()
    if now.tzinfo is None or now.utcoffset() is None or now < after:
        raise AccountConflict("SERVER_CLOCK_REGRESSED")
    return now


def account_gate(session, row, *, test_scope=False):
    """Identity is necessary for all operations; fresh source approval is separate."""
    if type(test_scope) is not bool or (row.data_mode == "fixture") != test_scope:
        raise AccountConflict("ACCOUNT_SCOPE_MISMATCH", 403)
    try:
        return subjects.require_account_subject(session, row)
    except subjects.SubjectRejected as error:
        raise AccountConflict(error.code, 403) from None


def _command_subject(session, request):
    """Authorize the original subject even when returning a persisted command."""
    account_id = request.get("account_id")
    if account_id is not None:
        row = session.get(SimulationAccount, account_id)
        if row is None:
            raise AccountConflict("ACCOUNT_NOT_FOUND", 404)
        return account_gate(session, row, test_scope=request.get("test_scope", False))
    release = session.get(StrategyRelease, request.get("release_id"))
    if release is None:
        raise AccountConflict("RELEASE_NOT_FOUND", 404)
    try:
        instrument_id = StrategyConfig.model_validate(release.config).instrument_ids[0]
        mode = request.get("scope", "fixture" if request.get("test_scope") is True else "real")
        if mode == "fixture" and request.get("scope") is None:
            fixture_gate(session, instrument_id, test_scope=request.get("test_scope"))
        return subjects.require_subject(session, instrument_id, mode)
    except subjects.SubjectRejected as error:
        raise AccountConflict(error.code, 403) from None


def _command(
    session: Session,
    key: str,
    operation: str,
    request: dict,
    action: Callable[[], dict],
) -> dict:
    # Isolation is authorization, not part of business idempotency: enforce it
    # even when a restored database already contains the requested command.
    _command_subject(session, request)
    if not isinstance(key, str) or re.fullmatch(r"[A-Za-z0-9_.:-]{8,128}", key) is None:
        raise AccountConflict("INVALID_COMMAND_KEY", 422)
    request_hash = replay.digest({"operation": operation, "request": request})
    # Same lock order everywhere: command key, then account. PostgreSQL retains
    # transaction advisory locks until the caller's actual commit or rollback.
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 91816))"), {"key": key}
    )
    old = session.get(SimulationCommand, key)
    if old is not None:
        if old.request_hash != request_hash or old.operation != operation:
            raise AccountConflict("IDEMPOTENCY_CONFLICT")
        return old.response
    response = action()
    session.add(
        SimulationCommand(
            key=key,
            request_hash=request_hash,
            operation=operation,
            account_id=response["id"],
            response=response,
            created_at=datetime.fromisoformat(response["processed_at"]),
        )
    )
    session.flush()
    return response


def _cache(account: kernel.Account, archived: bool) -> dict:
    return {
        "account": replay.account_payload(account),
        "balances": replay.encode(kernel.project(account)),
        "archived": archived,
    }


def _summary(row: SimulationAccount, account: kernel.Account, processed_at: datetime) -> dict:
    balances = kernel.project(account)
    return {
        "id": row.id,
        "role": row.role,
        "release_id": row.release_id,
        "instrument_id": row.instrument_id,
        "currency": row.currency,
        "data_mode": row.data_mode,
        "revision": row.revision,
        "desired_state": account.desired_state,
        "archived": row.archived,
        "created_at": replay.encode(row.created_at),
        "processed_at": replay.encode(processed_at),
        "initial_cash": replay.encode(account.initial_cash),
        "cash": replay.encode(balances.cash),
        "frozen_cash": replay.encode(balances.frozen),
        "available_cash": replay.encode(balances.available_cash),
        "fees": replay.encode(balances.fees),
        "positions": replay.encode(balances.positions),
        "state_hash": row.state_hash,
        "binding_hash": row.binding_hash,
        "orders": [
            {
                "id": order.request.order_id,
                "intent_id": order.request.intent_id,
                "instrument_id": order.request.instrument_id,
                "side": order.request.side,
                "quantity": replay.encode(order.request.quantity),
                "cash_budget": replay.encode(order.request.cash_budget),
                "status": order.status,
                "decision_at": replay.encode(order.request.decision_at),
                "submitted_at": replay.encode(order.request.submitted_at),
                "cutoff_at": replay.encode(order.cutoff_at),
                "opens_at": replay.encode(order.session.opens_at),
                "confirmation_due_at": replay.encode(order.session.closes_at),
                "filled_quantity": replay.encode(order.filled_quantity),
                "cancelled_quantity": replay.encode(order.cancelled_quantity),
                "reason": order.reason,
                "liquidity_cap": replay.encode(order.liquidity_cap),
                "execution_price": replay.encode(order.execution_price),
                "confirmed_at": replay.encode(order.confirmed_at),
                "commission": replay.encode(
                    sum(
                        (
                            event.commission
                            for event in account.events
                            if event.event_id == f"order:{order.request.order_id}:settle"
                        ),
                        Decimal(0),
                    )
                ),
                "tax": replay.encode(
                    sum(
                        (
                            event.tax
                            for event in account.events
                            if event.event_id == f"order:{order.request.order_id}:settle"
                        ),
                        Decimal(0),
                    )
                ),
            }
            for order in account.orders
        ],
        "event_count": len(account.events),
        "simulation_enabled": False,
        "confirmation_enabled": True,
        "valuation": None,
        "limitations": [
            "合成账户机制验收，不代表真实市场成交或实际投资收益。",
            "公司行动与固定时点资产估值已支持；净值、收益区间与基准比较报告尚未开放。",
        ],
    }


def open_account(
    session: Session,
    *,
    release_id: str,
    initial_cash: Decimal,
    rules: kernel.Rules,
    key: str,
    test_scope: bool = False,
) -> dict:
    """Internal running mechanism helper; normal creation uses a pending paired factory."""
    request = {
        "release_id": release_id,
        "initial_cash": initial_cash,
        "rules": rules,
        "test_scope": test_scope,
    }

    def action():
        release = session.get(StrategyRelease, release_id)
        if release is None:
            raise AccountConflict("RELEASE_NOT_FOUND", 404)
        config = StrategyConfig.model_validate(release.config)
        instrument_id = config.instrument_ids[0]
        fixture_gate(session, instrument_id, test_scope=test_scope)
        identity = session.get(Instrument, instrument_id)
        if identity is None or identity.verification_status != "fixture":
            raise AccountConflict("FIXTURE_IDENTITY_REQUIRED", 403)
        if release.code_hash != registry.CODE_HASH:
            raise AccountConflict("FROZEN_STRATEGY_UNAVAILABLE")
        if config_digest(release.config) != release.config_hash:
            raise AccountConflict("FROZEN_CONFIG_MISMATCH")
        rules_copy = replay.decode_rules(replay.encode(rules))
        if identity.currency != rules_copy.currency:
            raise AccountConflict("CURRENCY_MISMATCH", 422)
        created_at = _clock(release.published_at)
        row, account = _create_account(
            session,
            release=release,
            initial_cash=initial_cash,
            rules=rules_copy,
            created_at=created_at,
        )
        return _summary(row, account, created_at)

    return _command(session, key, "open", request, action)


def _create_account(
    session,
    *,
    release,
    initial_cash,
    rules,
    created_at,
    account_id=None,
    role="strategy",
    pair_id=None,
    benchmark_plan=None,
    benchmark_definition=None,
    creation_proof=None,
    name=None,
    initial_state="running",
    data_mode=None,
):
    """Internal atomic experiment primitive; public callers cannot supply a clock."""
    config = StrategyConfig.model_validate(release.config)
    instrument_id = config.instrument_ids[0]
    mode = data_mode if data_mode is not None else subjects.mode_for(instrument_id)
    try:
        identity = subjects.require_subject(session, instrument_id, mode)
    except subjects.SubjectRejected as error:
        raise AccountConflict(error.code, 403) from None
    if release.code_hash != registry.CODE_HASH:
        raise AccountConflict("FROZEN_STRATEGY_UNAVAILABLE")
    if config_digest(release.config) != release.config_hash:
        raise AccountConflict("FROZEN_CONFIG_MISMATCH")
    rules_copy = replay.decode_rules(replay.encode(rules))
    if identity.currency != rules_copy.currency:
        raise AccountConflict("CURRENCY_MISMATCH", 422)
    if initial_state not in ("running", "created"):
        raise AccountConflict("INVALID_INITIAL_STATE", 422)
    account_name = config.name if name is None else name
    if (
        type(account_name) is not str
        or not 1 <= len(account_name) <= 80
        or account_name != account_name.strip()
        or any(ord(char) < 32 or ord(char) == 127 for char in account_name)
    ):
        raise AccountConflict("INVALID_ACCOUNT_NAME", 422)
    account = kernel.Account(
        account_id or str(uuid4()),
        identity.currency,
        initial_cash,
        created_at,
        desired_state=initial_state,
    )
    if rules_copy.cash_buffer >= initial_cash:
        raise AccountConflict("CASH_BUFFER_EXCEEDS_CAPITAL", 422)
    if role not in ("strategy", "benchmark") or (role == "benchmark" and not pair_id):
        raise AccountConflict("ACCOUNT_ROLE_INVALID")
    benchmark_binding = {"kind": "buy_and_hold", "status": "not_configured"}
    if pair_id:
        benchmark_binding = {"kind": "buy_and_hold", "status": "configured", "pair_id": pair_id}
        if role == "benchmark":
            benchmark_binding.update(strategy_decision=False, plan=benchmark_plan)
        if benchmark_definition is not None:
            benchmark_binding["definition"] = deepcopy(benchmark_definition)
    binding = {
        "role": role,
        "name": account_name,
        "data_mode": mode,
        "initial_state": initial_state,
        "subject": {
            "id": identity.id,
            "venue": identity.venue,
            "currency": identity.currency,
            "timezone": identity.timezone,
            "data_mode": mode,
        },
        "pair_id": pair_id,
        "release_id": release.id,
        "config": deepcopy(release.config),
        "config_hash": release.config_hash,
        "strategy_code_hash": release.code_hash,
        "instrument_id": instrument_id,
        "currency": identity.currency,
        "initial_cash": replay.encode(initial_cash),
        "created_at": replay.encode(created_at),
        "rules": replay.encode(rules_copy),
        "environment": environment_manifest(),
        "corporate_action_policy": {
            "contract": "company-actions/v1",
            "tax": "source_fixed_withholding_not_trading_fees",
            "payment": "final_payment_evidence_required",
            "late_registration": "complete_history_actual_booking_time",
            "splits": "integer_shares_only_no_retroactive_trade_rewrite",
            "ambiguous_order": "blocked",
            "price_units": "wait_for_homogeneous_unadjusted_history",
        },
        "benchmark": benchmark_binding,
    }
    if creation_proof is not None:
        if creation_proof.get("instrument") != binding["subject"]:
            raise AccountConflict("CREATION_SUBJECT_MISMATCH")
        binding["creation"] = deepcopy(creation_proof)
    row = SimulationAccount(
        id=account.account_id,
        role=role,
        release_id=release.id,
        instrument_id=instrument_id,
        currency=identity.currency,
        data_mode=mode,
        initial_cash=initial_cash,
        created_at=created_at,
        binding=binding,
        binding_hash=replay.digest(binding),
        revision=0,
        state_hash=replay.account_hash(account),
        projection=_cache(account, False),
        archived=False,
    )
    session.add(row)
    session.flush()
    return row, account


def _row(session: Session, account_id: str) -> SimulationAccount:
    # Refresh ORM state after waiting: identity-map values may precede another commit.
    row = session.scalar(
        select(SimulationAccount)
        .where(SimulationAccount.id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        raise AccountConflict("ACCOUNT_NOT_FOUND", 404)
    return row


def fact_dict(fact: SimulationFact) -> dict:
    return {
        "sequence": fact.sequence,
        "operation": fact.operation,
        "payload": fact.payload,
        "payload_hash": fact.payload_hash,
        "processed_at": replay.encode(fact.processed_at),
        "event_id": fact.event_id,
        "previous_hash": fact.previous_hash,
        "result_hash": fact.result_hash,
        "events": fact.events,
    }


def _reconstruct(
    session: Session, row: SimulationAccount, *, verify_cache: bool = True
) -> tuple[kernel.Account, list[SimulationFact], bool]:
    try:
        binding = row.binding
        try:
            subjects.frozen_subject(row)
        except subjects.SubjectRejected as error:
            raise AccountConflict(error.code) from None
        if (
            replay.digest(binding) != row.binding_hash
            or row.role not in ("strategy", "benchmark")
            or binding.get("role") != row.role
            or binding["data_mode"] != row.data_mode
            or binding["initial_state"] not in ("created", "running")
            or type(binding["name"]) is not str
            or not 1 <= len(binding["name"]) <= 80
            or binding["name"] != binding["name"].strip()
            or any(ord(char) < 32 or ord(char) == 127 for char in binding["name"])
            or binding["environment"] != environment_manifest()
            or binding["release_id"] != row.release_id
            or binding["instrument_id"] != row.instrument_id
            or binding["currency"] != row.currency
            or binding["initial_cash"] != replay.encode(row.initial_cash)
            or binding["created_at"] != replay.encode(row.created_at)
            or config_digest(binding["config"]) != binding["config_hash"]
        ):
            raise AccountConflict("FROZEN_BINDING_MISMATCH")
        release = session.get(StrategyRelease, row.release_id)
        if (
            release is None
            or release.config_hash != binding["config_hash"]
            or release.code_hash != binding["strategy_code_hash"]
            or release.config != binding["config"]
        ):
            raise AccountConflict("FROZEN_RELEASE_MISMATCH")
        initial = kernel.Account(
            row.id,
            row.currency,
            row.initial_cash,
            row.created_at,
            desired_state=binding["initial_state"],
        )
        openings = list(
            session.scalars(
                select(SimulationCommand).where(
                    SimulationCommand.account_id == row.id, SimulationCommand.operation == "open"
                )
            )
        )
        if len(openings) != 1 or any(
            openings[0].response.get(field) != expected
            for field, expected in {
                "id": row.id,
                "revision": 0,
                "state_hash": replay.account_hash(initial),
                "binding_hash": row.binding_hash,
                "processed_at": replay.encode(row.created_at),
                "initial_cash": replay.encode(row.initial_cash),
            }.items()
        ):
            raise AccountConflict("OPENING_COMMAND_MISMATCH")
        facts = list(
            session.scalars(
                select(SimulationFact)
                .where(SimulationFact.account_id == row.id)
                .order_by(SimulationFact.sequence)
            )
        )
        benchmark_service.validate_account_pair(session, row, facts)
        account = replay.replay(
            initial,
            (fact_dict(fact) for fact in facts),
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
        archived = False
        command_rows: list[SimulationCommand] = []
        for index, fact in enumerate(facts):
            if index % 32 == 0:
                # Keep only this batch alive in SQLAlchemy's weak identity map.
                # The original get below must still observe dirty/resident ORM
                # identities; prefetch never refreshes or flushes those objects.
                command_rows.clear()
                keys = [
                    key
                    for item in facts[index : index + 32]
                    if type(key := getattr(item, "command_key", None)) is str
                ]
                if keys:
                    with session.no_autoflush:
                        command_rows.extend(
                            session.scalars(
                                select(SimulationCommand).where(SimulationCommand.key.in_(keys))
                            )
                        )
            provenance = fact.payload.get("provenance", {})
            if fact.operation == "submit" and (
                "decision_window_id" in provenance
                or "registered_observation" in provenance
                or provenance.get("kind") == "registered_formal_fixture_submission"
            ):
                if any(
                    provenance.get(name) != value
                    for name, value in {
                        "release_id": row.release_id,
                        "release_config": row.binding["config"],
                        "config_hash": row.binding["config_hash"],
                        "strategy_code_hash": row.binding["strategy_code_hash"],
                    }.items()
                ):
                    raise AccountConflict("REGISTERED_ACCOUNT_BINDING_MISMATCH")
            if fact.operation == "action":
                corporate_service.validate_fact_receipt(session, row, fact)
            if fact.operation in ("submit", "confirm"):
                corporate_service.validate_guard_receipt(session, row, fact)
            if fact.operation == "resume" and (
                fact.payload["proof"]["binding_hash"] != row.binding_hash
                or fact.payload["proof"]["release_id"] != row.release_id
                or fact.payload["proof"]["revision"] != fact.sequence - 1
            ):
                raise AccountConflict("RESUME_BINDING_MISMATCH")
            if fact.operation == "archive":
                archived = fact.payload["archived"]
            command = session.get(SimulationCommand, fact.command_key)
            if (
                command is None
                or command.account_id != row.id
                or command.operation != fact.operation
                or command.response["revision"] != fact.sequence
                or command.response["state_hash"] != fact.result_hash
                or fact.id != replay.digest({"account_id": row.id, **fact_dict(fact)})
            ):
                raise AccountConflict("FACT_COMMAND_MISMATCH")
        command_rows.clear()
        if verify_cache and (
            row.revision != len(facts)
            or row.state_hash != replay.account_hash(account)
            or row.projection != _cache(account, archived)
            or row.archived != archived
        ):
            raise AccountConflict("PROJECTION_MISMATCH")
        return account, facts, archived
    except (KeyError, TypeError, ValueError) as error:
        if isinstance(error, AccountConflict):
            raise
        raise AccountConflict("ACCOUNT_HISTORY_INVALID") from error


def read_account(session: Session, account_id: str, *, test_scope: bool = False) -> dict:
    row = _row(session, account_id)
    account_gate(session, row, test_scope=test_scope)
    account, facts, _ = _reconstruct(session, row)
    return _summary(row, account, facts[-1].processed_at if facts else row.created_at)


def rebuild_projection(session: Session, account_id: str, *, test_scope: bool = False) -> dict:
    """Explicit internal recovery: original facts only, no latest prices or new trades."""
    row = _row(session, account_id)
    account_gate(session, row, test_scope=test_scope)
    account, facts, archived = _reconstruct(session, row, verify_cache=False)
    row.revision = len(facts)
    row.state_hash = replay.account_hash(account)
    row.projection = _cache(account, archived)
    row.archived = archived
    session.flush()
    return _summary(row, account, facts[-1].processed_at if facts else row.created_at)


def _append(
    session: Session,
    row: SimulationAccount,
    account: kernel.Account,
    *,
    operation: str,
    payload: dict,
    now: datetime,
    key: str,
) -> dict:
    event_id = "command:" + replay.digest({"key": key, "account_id": row.id})
    benchmark_service.validate_operation(session, row, account, operation, payload)
    try:
        result = replay.apply_operation(
            account,
            operation,
            payload,
            processed_at=now,
            event_id=event_id,
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
    except ValueError as error:
        raise AccountConflict("ORDER_OR_STATE_REJECTED") from error
    if operation == "confirm" and result == account:
        # Rechecking the same unresolved evidence must not grow financial history.
        return _summary(row, account, now)
    fact = {
        "sequence": row.revision + 1,
        "operation": operation,
        "payload": payload,
        "payload_hash": replay.digest(payload),
        "processed_at": replay.encode(now),
        "event_id": event_id,
        "previous_hash": replay.account_hash(account),
        "result_hash": replay.account_hash(result),
        "events": replay.encode(result.events[len(account.events) :]),
    }
    fact_id = replay.digest({"account_id": row.id, **fact})
    session.add(
        SimulationFact(
            id=fact_id,
            account_id=row.id,
            command_key=key,
            **{**fact, "processed_at": now},
        )
    )
    # Insert the fact while the current head still anchors its previous state.
    session.flush()
    if operation == "resume":
        decision_jobs.register_resume(
            session, row=row, fact_id=fact_id, proof=payload["proof"], now=now
        )
    if operation == "submit":
        from laicai.execution.confirmation_jobs import register_intent

        created_order = result.orders[-1]
        register_intent(
            session,
            account_id=row.id,
            order_id=created_order.request.order_id,
            submit_fact_id=fact_id,
            due_at=created_order.session.closes_at,
            now=now,
        )
    if operation == "archive":
        row.archived = payload["archived"]
    row.revision = fact["sequence"]
    row.state_hash = fact["result_hash"]
    row.projection = _cache(result, row.archived)
    session.flush()
    return _summary(row, result, now)


def _prepare_corporate_guard(session, row, account, payload, operation, now):
    if operation not in ("submit", "confirm"):
        return payload
    try:
        if operation == "submit":
            request = replay.decode_request(payload["request"])
            opens_at = kernel.next_legal_session(
                request.decision_at, replay.decode_calendar(payload["calendar"])
            ).opens_at
        else:
            opens_at = next(
                order.session.opens_at
                for order in account.orders
                if order.request.order_id == payload["order_id"]
            )
        proof = corporate_service.guard_order(session, row, account, opens_at=opens_at, now=now)
    except (corporate_actions.ActionRejected, corporate_sources.SourceRejected) as error:
        raise AccountConflict(error.code) from error
    if proof is None:
        if row.role == "benchmark":
            raise AccountConflict("CORPORATE_EVIDENCE_MISSING")
        return payload
    return (
        {**payload, "provenance": {**payload["provenance"], "corporate_guard": proof}}
        if operation == "submit"
        else {**payload, "corporate_guard": proof}
    )


def _mutate(
    session: Session,
    account_id: str,
    *,
    operation: str,
    parameters: dict,
    expected_revision: int | None,
    key: str,
    test_scope: bool,
    prepare: Callable[[SimulationAccount, kernel.Account, datetime], dict],
    guard: Callable[[datetime], None] | None = None,
) -> dict:
    if not (operation == "confirm" and expected_revision is None) and (
        type(expected_revision) is not int or expected_revision < 0
    ):
        raise AccountConflict("INVALID_REVISION", 422)

    def action():
        row = _row(session, account_id)
        account_gate(session, row, test_scope=test_scope)
        if row.role == "benchmark" and operation != "confirm":
            raise AccountConflict("BENCHMARK_CONTROL_FORBIDDEN", 403)
        account, facts, _ = _reconstruct(session, row)
        if expected_revision is not None and row.revision != expected_revision:
            raise AccountConflict("REVISION_CONFLICT")
        now = _clock(facts[-1].processed_at if facts else row.created_at)
        if guard is not None:
            guard(now)
        if operation == "confirm":
            order = next(
                (
                    item
                    for item in account.orders
                    if item.request.order_id == parameters["order_id"]
                ),
                None,
            )
            if order is None:
                raise AccountConflict("ORDER_NOT_FOUND", 404)
            if order.status not in ("accepted", "pending"):
                # An old scheduled job cannot undo a cancellation or revise a fill.
                return _summary(row, account, now)
        payload = prepare(row, account, now)
        payload = _prepare_corporate_guard(session, row, account, payload, operation, now)
        # Market reads/evaluation may have waited too. Acceptance is timed after
        # preparation, never at the earlier lock acquisition or client timestamp.
        accepted_at = _clock(now)
        if guard is not None:
            guard(accepted_at)
        _check_corporate_deadline(payload, operation, accepted_at)
        if operation == "submit":
            order_request = replay.decode_request(payload["request"])
            rules = replay.decode_rules(payload["rules"])
            opportunity = kernel.next_legal_session(
                order_request.decision_at, replay.decode_calendar(payload["calendar"])
            )
            if accepted_at >= opportunity.opens_at - timedelta(minutes=rules.cutoff_minutes):
                raise AccountConflict("SIGNAL_SUBMISSION_CUTOFF_PASSED")
            if accepted_at > datetime.fromisoformat(
                payload["provenance"]["submission_deadline_at"]
            ):
                raise AccountConflict("SIGNAL_OUTSIDE_FORMAL_WINDOW")
            payload = {
                **payload,
                # This is account planning/acceptance time. Registered strategy
                # generation/publication times remain separately frozen in its receipt.
                "request": replay.encode(
                    replace(order_request, decision_at=accepted_at, submitted_at=accepted_at)
                ),
                "provenance": {
                    **payload["provenance"],
                    "decision_generated_at": replay.encode(accepted_at),
                },
            }
        return _append(
            session, row, account, operation=operation, payload=payload, now=accepted_at, key=key
        )

    return _command(
        session,
        key,
        operation,
        {
            "account_id": account_id,
            "expected_revision": expected_revision,
            "test_scope": test_scope,
            **parameters,
        },
        action,
    )


def _check_corporate_deadline(payload, operation, at):
    proof = (
        payload.get("provenance", {}).get("corporate_guard")
        if operation == "submit"
        else payload.get("corporate_guard")
    )
    if proof is not None and at >= replay._timestamp(proof["valid_until"]):
        raise AccountConflict("CORPORATE_APPROVAL_EXPIRED")


def submit_snapshot(
    session: Session,
    account_id: str,
    *,
    snapshot_id: str,
    calendar: kernel.Calendar,
    expected_revision: int,
    key: str,
    test_scope: bool = False,
) -> dict:
    from laicai.execution.signals import SignalRejected, build_submission

    def prepare(row, account, now):
        if row.archived:
            raise AccountConflict("ACCOUNT_ARCHIVED")
        if any(
            event.kind == "desired_state" and event.reason == "running" for event in account.events
        ):
            raise AccountConflict("SCHEDULED_DISPATCH_REQUIRED")
        try:
            return build_submission(
                session,
                account=account,
                release=session.get(StrategyRelease, row.release_id),
                snapshot_id=snapshot_id,
                rules=replay.decode_rules(row.binding["rules"]),
                calendar=calendar,
                submitted_at=now,
                expected_mode=row.data_mode,
                expected_instrument_id=row.instrument_id,
            )
        except SignalRejected as error:
            raise AccountConflict(error.code) from error

    return _mutate(
        session,
        account_id,
        operation="submit",
        parameters={"snapshot_id": snapshot_id, "calendar": calendar},
        expected_revision=expected_revision,
        key=key,
        test_scope=test_scope,
        prepare=prepare,
    )


def cancel_order(
    session: Session,
    account_id: str,
    *,
    order_id: str,
    expected_revision: int,
    key: str,
    test_scope: bool = False,
) -> dict:
    return _mutate(
        session,
        account_id,
        operation="cancel",
        parameters={"order_id": order_id},
        expected_revision=expected_revision,
        key=key,
        test_scope=test_scope,
        prepare=lambda row, account, now: {"order_id": order_id},
    )


def set_state(
    session: Session,
    account_id: str,
    *,
    state: str,
    expected_revision: int,
    key: str,
    test_scope: bool = False,
) -> dict:
    def prepare(row, account, now):
        if state not in ("running", "paused", "stopped"):
            raise AccountConflict("INVALID_STATE", 422)
        if state == "running" and account.desired_state != "running":
            # Resume needs the later scheduler/readiness recovery check, not merely
            # a desired-state toggle; old or missed signals must never be resubmitted.
            raise AccountConflict("RESUME_REQUIRES_READINESS")
        if row.archived and state == "running":
            raise AccountConflict("ACCOUNT_ARCHIVED")
        return {"state": state}

    return _mutate(
        session,
        account_id,
        operation="state",
        parameters={"state": state},
        expected_revision=expected_revision,
        key=key,
        test_scope=test_scope,
        prepare=prepare,
    )


def set_archived(
    session: Session,
    account_id: str,
    *,
    archived: bool,
    expected_revision: int,
    key: str,
    test_scope: bool = False,
) -> dict:
    def prepare(row, account, now):
        if type(archived) is not bool:
            raise AccountConflict("INVALID_ARCHIVE_STATE", 422)
        if archived and account.desired_state == "running":
            raise AccountConflict("PAUSE_OR_STOP_BEFORE_ARCHIVE")
        return {"archived": archived}

    return _mutate(
        session,
        account_id,
        operation="archive",
        parameters={"archived": archived},
        expected_revision=expected_revision,
        key=key,
        test_scope=test_scope,
        prepare=prepare,
    )


def resume_account(
    session: Session,
    account_id: str,
    *,
    expected_revision: int,
    check_id: str,
    key: str,
    test_scope: bool = False,
) -> dict:
    """Recheck under the account lock; intent and a real future window commit together."""
    if type(expected_revision) is not int or expected_revision < 0:
        raise AccountConflict("INVALID_REVISION", 422)
    if not isinstance(check_id, str) or re.fullmatch(r"[0-9a-f]{64}", check_id) is None:
        raise AccountConflict("INVALID_RESUME_CHECK", 422)

    def action():
        row, benchmark_row = benchmark_service.lock_experiment_accounts(session, account_id)
        account_gate(session, row, test_scope=test_scope)
        if row.role != "strategy":
            raise AccountConflict("BENCHMARK_CONTROL_FORBIDDEN", 403)
        account, facts, _ = _reconstruct(session, row)
        if row.revision != expected_revision:
            raise AccountConflict("REVISION_CONFLICT")
        now = _clock(facts[-1].processed_at if facts else row.created_at)
        try:
            proof = resume_gate.evaluate(session, row, account, now)
        except resume_gate.ResumeRejected as error:
            raise AccountConflict(error.code) from None
        if resume_contract.check_id(proof) != check_id:
            raise AccountConflict("RESUME_CHECK_CHANGED")
        accepted_at = _clock(now)
        payload = {"proof": proof, "check_id": check_id, "resume_after": replay.encode(accepted_at)}
        try:
            resume_contract.validate(
                account,
                payload,
                accepted_at,
                expected_mode=row.data_mode,
                expected_instrument_id=row.instrument_id,
            )
        except replay.ReplayError:
            raise AccountConflict("RESUME_CHECK_EXPIRED") from None
        with session.begin_nested():
            prepared = benchmark_service.prepare_pending_activation(
                session, row, benchmark_row, now=accepted_at
            )
            result = _append(
                session, row, account, operation="resume", payload=payload, now=accepted_at, key=key
            )
            benchmark_service.activate_pending_experiment(session, row, prepared, now=accepted_at)
            # Both original opportunities and every scheduling write must survive
            # the final check, including a caller that catches this rejection.
            finished_at = _clock(accepted_at)
            if finished_at >= min(
                datetime.fromisoformat(proof["valid_until"]),
                datetime.fromisoformat(proof["decision"]["closes_at"]),
            ):
                raise AccountConflict("RESUME_CHECK_EXPIRED")
            return result

    return _command(
        session,
        key,
        "resume",
        {
            "account_id": account_id,
            "expected_revision": expected_revision,
            "check_id": check_id,
            "test_scope": test_scope,
        },
        action,
    )


def submit_scheduled(
    session: Session, account_id: str, *, window_id: str, key: str, test_scope: bool = False
) -> dict:
    """One bounded local dispatch; no raw inputs or order quantities are supplied by HTTP."""
    from laicai.market.models import DataSnapshot
    from laicai.research.strategies.observation_models import StrategyObservation

    def action():
        row = _row(session, account_id)
        account_gate(session, row, test_scope=test_scope)
        if row.role != "strategy":
            raise AccountConflict("BENCHMARK_CONTROL_FORBIDDEN", 403)
        account, facts, _ = _reconstruct(session, row)
        now = _clock(facts[-1].processed_at if facts else row.created_at)
        window = decision_jobs.locked_window(session, account_id, window_id, now)
        now = _clock(now)
        latest_resume = next((fact for fact in reversed(facts) if fact.operation == "resume"), None)

        def no_order(status, reason, *, advance=False):
            decision_jobs.finish(session, window, now=now, status=status, reason_code=reason)
            if advance:
                decision_jobs.advance(session, window, row=row, now=now)
            return _summary(row, account, now)

        if window.status not in ("waiting", "waiting_input", "blocked"):
            return _summary(row, account, now)
        # Immutable consumption, not a replaceable window status, is the final
        # deduplication fence. Restore an interrupted projection without loading
        # current research tasks, recomputing a signal, or extending its validity.
        consumed = decision_receipts.find_no_trade(session, account_id, window.decision_close)
        if consumed is not None:
            if consumed.window_id != window.id:
                raise AccountConflict("DECISION_CONSUMPTION_WINDOW_MISMATCH")
            now = _clock(max(now, consumed.consumed_at))
            return no_order("no_trade", consumed.reason_code, advance=True)
        previous_submission = next(
            (
                fact
                for fact in facts
                if fact.operation == "submit"
                and fact.payload.get("provenance", {}).get("decision_close_at") is not None
                and datetime.fromisoformat(fact.payload["provenance"]["decision_close_at"])
                == window.decision_close
            ),
            None,
        )
        if previous_submission is not None:
            if previous_submission.payload["provenance"].get("decision_window_id") != window.id:
                raise AccountConflict("DECISION_CONSUMPTION_WINDOW_MISMATCH")
            decision_jobs.finish(
                session,
                window,
                now=now,
                status="submitted",
                order_id=previous_submission.payload["request"]["order_id"],
            )
            decision_jobs.advance(session, window, row=row, now=now)
            return _summary(row, account, now)
        if (
            latest_resume is None
            or latest_resume.id != window.resume_fact_id
            or account.desired_state != "running"
            or row.archived
        ):
            return no_order("superseded", "RESUME_EPOCH_INACTIVE")
        if now >= window.window_end:
            return no_order("missed", "DECISION_WINDOW_EXPIRED", advance=True)
        if now < window.window_start:
            return _summary(row, account, now)
        registered = None
        if window.next_check_at is not None and now < window.next_check_at:
            if not decision_jobs.waiting_for_formal(window):
                return _summary(row, account, now)
            # Recheck visibility under the original command/account/window locks.
            # Observation timestamps are not transaction visibility watermarks.
            registered = decision_jobs.formal_for_window(session, row, window)
            if registered is None:
                return _summary(row, account, now)
        if any(order.status in ("accepted", "pending") for order in account.orders):
            decision_jobs.defer(
                session,
                window,
                now=now,
                reason_code="ACTIVE_ORDER_REQUIRES_CONFIRMATION",
                status="blocked",
            )
            return _summary(row, account, now)
        if registered is None:
            identity = session.get(Instrument, row.instrument_id)
            decision_date = window.decision_close.astimezone(ZoneInfo(identity.timezone)).date()
            registered = session.scalar(
                select(StrategyObservation)
                .where(
                    StrategyObservation.release_id == row.release_id,
                    StrategyObservation.data_mode == row.data_mode,
                    StrategyObservation.decision_date == decision_date,
                    StrategyObservation.kind == "formal",
                    StrategyObservation.status == "valid",
                )
                .limit(1)
            )
        if registered is None:
            decision_jobs.defer(
                session, window, now=now, reason_code="REGISTERED_FORMAL_OBSERVATION_REQUIRED"
            )
            return _summary(row, account, now)
        snapshot = session.get(DataSnapshot, registered.snapshot_id)
        if snapshot is None:
            decision_jobs.defer(
                session,
                window,
                now=now,
                reason_code="REGISTERED_SNAPSHOT_NOT_FOUND",
                status="blocked",
            )
            return _summary(row, account, now)
        if snapshot.cutoff <= latest_resume.processed_at:
            return no_order("superseded", "SIGNAL_BEFORE_RESUME_BOUNDARY")
        try:
            proof = resume_gate.evaluate_submission(
                session,
                row,
                account,
                now,
                replay.encode(decision_jobs.decision_context(window)),
                snapshot_id=snapshot.id,
            )
        except resume_gate.ResumeRejected as error:
            decision_jobs.defer(session, window, now=now, reason_code=error.code, status="blocked")
            return _summary(row, account, now)
        try:
            plan = signals.build_registered_decision(
                session,
                account=account,
                release=session.get(StrategyRelease, row.release_id),
                registered_observation_id=registered.id,
                expected_mode=row.data_mode,
                expected_instrument_id=row.instrument_id,
                rules=replay.decode_rules(row.binding["rules"]),
                calendar=replay.decode_calendar(window.calendar),
                submitted_at=now,
            )
        except signals.SignalRejected as error:
            decision_jobs.defer(session, window, now=now, reason_code=error.code, status="blocked")
            return _summary(row, account, now)
        if plan["outcome"] == "no_trade":
            now = _clock(now)
            if now >= window.window_end:
                return no_order("missed", "DECISION_WINDOW_EXPIRED", advance=True)
            if now >= registered.valid_until:
                return no_order("missed", "REGISTERED_VALIDITY_EXPIRED", advance=True)
            if now >= datetime.fromisoformat(proof["valid_until"]):
                raise AccountConflict("DECISION_WINDOW_OR_READINESS_EXPIRED")
            plan = {
                **plan,
                "provenance": {
                    **plan["provenance"],
                    "decision_generated_at": replay.encode(now),
                    "resume_fact_id": latest_resume.id,
                    "decision_window_id": window.id,
                    "readiness_proof": proof,
                },
            }
            decision_receipts.record_no_trade(
                session,
                row=row,
                account=account,
                facts=facts,
                window=window,
                plan=plan,
                readiness_proof=proof,
                consumed_at=now,
                key=key,
            )
            now = _clock(now)
            if (
                now >= window.window_end
                or now >= registered.valid_until
                or now >= datetime.fromisoformat(proof["valid_until"])
            ):
                raise AccountConflict("DECISION_WINDOW_OR_READINESS_EXPIRED")
            result = no_order("no_trade", plan["reason_code"], advance=True)
            finished_at = _clock(now)
            if (
                finished_at >= window.window_end
                or finished_at >= registered.valid_until
                or finished_at >= datetime.fromisoformat(proof["valid_until"])
            ):
                raise AccountConflict("DECISION_WINDOW_OR_READINESS_EXPIRED")
            return result
        if plan["outcome"] != "trade":
            raise AccountConflict("DECISION_OUTPUT_INVALID")
        payload = plan["submission"]
        payload = _prepare_corporate_guard(session, row, account, payload, "submit", now)
        accepted_at = _clock(now)
        _check_corporate_deadline(payload, "submit", accepted_at)
        if accepted_at >= window.window_end or accepted_at >= datetime.fromisoformat(
            proof["valid_until"]
        ):
            raise AccountConflict("DECISION_WINDOW_OR_READINESS_EXPIRED")
        request = replay.decode_request(payload["request"])
        opportunity = kernel.next_legal_session(
            request.decision_at, replay.decode_calendar(payload["calendar"])
        )
        if opportunity.opens_at != window.opens_at:
            raise AccountConflict("DECISION_ORIGINAL_OPPORTUNITY_MISMATCH")
        payload = {
            **payload,
            "request": replay.encode(
                replace(request, decision_at=accepted_at, submitted_at=accepted_at)
            ),
            "provenance": {
                **payload["provenance"],
                "decision_generated_at": replay.encode(accepted_at),
                "resume_fact_id": latest_resume.id,
                "decision_window_id": window.id,
                "readiness_proof": proof,
            },
        }
        result = _append(
            session, row, account, operation="submit", payload=payload, now=accepted_at, key=key
        )
        finished_at = _clock(accepted_at)
        if finished_at >= window.window_end or finished_at >= datetime.fromisoformat(
            proof["valid_until"]
        ):
            raise AccountConflict("DECISION_WINDOW_OR_READINESS_EXPIRED")
        decision_jobs.finish(
            session, window, now=finished_at, status="submitted", order_id=request.order_id
        )
        decision_jobs.advance(session, window, row=row, now=finished_at)
        return result

    return _command(
        session,
        key,
        "submit",
        {"account_id": account_id, "window_id": window_id, "test_scope": test_scope},
        action,
    )


def confirm_order(
    session: Session,
    account_id: str,
    *,
    order_id: str,
    evidence_id: str | None,
    key: str,
    test_scope: bool = False,
    guard: Callable[[datetime], None] | None = None,
) -> dict:
    """Internal, fenced worker publication; no price/receipt upload HTTP endpoint.

    The worker owns its run lock and supplies a guard checked after the account
    lock and again at final publication time. Missing evidence is a pending fact,
    not a zero fill or authorization to release cash.
    """
    from laicai.execution.models import SimulationOpenEvidence

    def prepare(row, account, now):
        order = next(item for item in account.orders if item.request.order_id == order_id)
        if now < order.session.closes_at:
            raise AccountConflict("CONFIRMATION_NOT_DUE")
        if evidence_id is None:
            return {"order_id": order_id, "evidence": None, "receipt": None}
        record = session.get(SimulationOpenEvidence, evidence_id)
        if record is None:
            raise AccountConflict("OPEN_EVIDENCE_NOT_FOUND", 404)
        try:
            result = evidence.payload_for(record)
        except evidence.EvidenceRejected as error:
            raise AccountConflict(error.code) from error
        if (
            record.instrument_id != order.request.instrument_id
            or record.opens_at != order.session.opens_at
            or record.available_at > now
            or record.recorded_at > now
            or record.data_mode != row.data_mode
        ):
            raise AccountConflict("OPEN_EVIDENCE_CONTEXT_MISMATCH")
        return {"order_id": order_id, **result}

    return _mutate(
        session,
        account_id,
        operation="confirm",
        parameters={"order_id": order_id, "evidence_id": evidence_id},
        expected_revision=None,
        key=key,
        test_scope=test_scope,
        prepare=prepare,
        guard=guard,
    )
