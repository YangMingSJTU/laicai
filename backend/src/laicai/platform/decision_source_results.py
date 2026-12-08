"""No-lock proof of captured decision outcomes and their original consumption.

Submitted/no-trade results use immutable commands and a fixed registered fact
prefix. Missed/superseded only prove the captured terminal and window binding,
not the cause of an old diagnosis or the absence of unobserved consumption.
Readiness hashes are original references, not a replay of source approvals.
"""

from copy import deepcopy
from datetime import UTC, date, datetime
from types import SimpleNamespace

from psycopg import Error as DatabaseError
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from laicai.execution import (
    accounts,
    decision_jobs,
    decision_receipt_contract,
    decision_receipts,
    kernel,
    readiness,
    replay,
    signals,
    subjects,
)
from laicai.execution.decision_receipt_models import SimulationDecisionReceipt
from laicai.execution.models import SimulationCommand
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Observation,
    SnapshotBar,
)
from laicai.platform import account_prefix_proof as prefix
from laicai.platform.decision_source_contract import (
    TERMINAL,
    DecisionSourceEvent,
    stable_context,
)
from laicai.platform.decision_transition_contract import (
    DecisionFinancialReference,
    DecisionResultProof,
    DecisionVerifiedPrefix,
    no_trade_fingerprint,
    order_fingerprint,
    state_fingerprint,
    submit_fingerprint,
)
from laicai.platform.task_source_contract import MAX_SAFE
from laicai.research.strategies import observation_contract
from laicai.research.strategies.models import StrategyRelease
from laicai.research.strategies.observation_models import StrategyObservation
from laicai.research.strategies.schemas import StrategyConfig

MAX_EVENTS = 10_000
MAX_NODES = 200_000
MAX_DEPTH = 32
_RECEIPT_FIELDS = tuple(column.name for column in SimulationDecisionReceipt.__table__.columns)


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        prefix._reject("IDENTITY_MISMATCH")
    return value.astimezone(UTC)


def _bounded(value):
    pending, count = [(value, 0)], 0
    while pending:
        item, depth = pending.pop()
        count += 1
        if count > MAX_NODES or depth > MAX_DEPTH:
            prefix._reject("INPUT_UNVERIFIED")
        if type(item) in (dict, list):
            if len(item) > 10_000 or type(item) is dict and any(type(k) is not str for k in item):
                prefix._reject("INPUT_UNVERIFIED")
            pending.extend(
                (child, depth + 1) for child in (item.values() if type(item) is dict else item)
            )
        elif item is not None and type(item) not in (str, bool, int):
            prefix._reject("HASH_MISMATCH")


def _proof(reason, source=None, **anchors):
    result = dict.fromkeys(("outcome", "source_checked_at", "verification", "prefix", "reference"))
    result.update(
        status="verified" if reason == "VERIFIED" else "unverified",
        reason=reason,
        source_event_id=source.id if source is not None else None,
    )
    result.update(anchors)
    return DecisionResultProof(**result)


def _source(events, checked):
    if not isinstance(events, (list, tuple)) or not 1 <= len(events) <= MAX_EVENTS:
        prefix._reject("SOURCE_UNRECOGNIZED")
    values = [
        DecisionSourceEvent.model_validate(
            item.model_dump(mode="python") if isinstance(item, DecisionSourceEvent) else item
        )
        for item in events
    ]
    first = values[0]
    if any(
        item.run_id != first.run_id
        or stable_context(item.context) != stable_context(first.context)
        or _time(item.captured_at) > checked
        for item in values
    ) or any(
        old.id >= new.id
        or old.captured_at > new.captured_at
        or old.after != new.before
        or old.context.prefix_revision > new.context.prefix_revision
        for old, new in zip(values, values[1:], strict=False)
    ):
        prefix._reject("IDENTITY_MISMATCH")
    heads, receipts = {}, {}
    for item in values:
        context = item.context
        anchor = context.prefix_state_hash, context.prefix_fact_id
        if context.prefix_revision in heads and heads[context.prefix_revision] != anchor:
            prefix._reject("HASH_MISMATCH")
        heads[context.prefix_revision] = anchor
        receipt = context.no_trade
        if receipt is not None:
            original = receipt.model_dump(mode="python")
            if receipt.receipt_id in receipts and receipts[receipt.receipt_id] != original:
                prefix._reject("HASH_MISMATCH")
            receipts[receipt.receipt_id] = original
    return values[-1]


def _opening_types(session, row, initial):
    values = list(
        session.scalars(
            select(SimulationCommand)
            .where(SimulationCommand.account_id == row.id, SimulationCommand.operation == "open")
            .limit(2)
        )
    )
    if len(values) != 1:
        prefix._reject("MISSING_REFERENCE")
    expected = accounts._summary(
        SimpleNamespace(
            **vars(row), revision=0, state_hash=replay.account_hash(initial), archived=False
        ),
        initial,
        row.created_at,
    )
    response = values[0].response
    if (
        type(response) is not dict
        or set(response)
        not in (set(expected), set(expected) | {"strategy_account", "benchmark_account", "pair_id"})
        or replay.digest({name: response[name] for name in expected}) != replay.digest(expected)
    ):
        prefix._reject("HASH_MISMATCH")


def _fixed_prefix(session, source, checked):
    context = source.context
    subjects.require_subject(session, context.instrument_id, context.data_mode)
    row = prefix._account(session, context.account_id)
    if row.release_id != context.release_id or row.role != "strategy":
        prefix._reject("IDENTITY_MISMATCH")
    prefix._binding(
        session,
        row,
        SimpleNamespace(
            account_id=context.account_id,
            visible_account_id=context.account_id,
            account_role="strategy",
            binding_hash=context.binding_hash,
            pair_id=None,
            instrument_id=context.instrument_id,
            currency=context.currency,
            data_mode=context.data_mode,
        ),
    )
    facts = prefix._facts(session, row.id, context.prefix_revision)
    initial, account = prefix._prefix(
        session, row, facts, recorded_through=min(source.captured_at, checked)
    )
    _opening_types(session, row, initial)
    if (
        replay.account_hash(account) != context.prefix_state_hash
        or facts[-1].id != context.prefix_fact_id
        or any(_time(fact.processed_at) > source.captured_at for fact in facts)
    ):
        prefix._reject("HASH_MISMATCH")
    for fact in facts:
        command = session.get(SimulationCommand, fact.command_key)
        if (
            command is None
            or type(command.response) is not dict
            or type(command.response.get("revision")) is not int
            or type(command.response.get("state_hash")) is not str
        ):
            prefix._reject("HASH_MISMATCH")
    verified = DecisionVerifiedPrefix(
        revision=context.prefix_revision,
        state_fingerprint=state_fingerprint(source),
        prefix_fingerprint=replay.digest(
            {
                "contract": "decision-financial-prefix/v1",
                "account_id": row.id,
                "binding_hash": row.binding_hash,
                "revision": context.prefix_revision,
                "facts": [
                    {"id": fact.id, "command_key": fact.command_key, **accounts.fact_dict(fact)}
                    for fact in facts
                ],
            }
        ),
    )
    return row, facts, initial, verified


def _window(row, facts, source):
    context = source.context
    resume = facts[context.resume_revision - 1]
    if (
        resume.id != context.resume_fact_id
        or resume.operation != "resume"
        or _time(resume.processed_at) != context.resume_processed_at
        or replay.digest(resume.payload["proof"]["calendar"]) != context.calendar_hash
    ):
        prefix._reject("IDENTITY_MISMATCH")
    calendar = replay.decode_calendar(resume.payload["proof"]["calendar"])
    decision = decision_jobs.window_values(
        calendar,
        StrategyConfig.model_validate(row.binding["config"]),
        replay.decode_rules(row.binding["rules"]),
        context.decision_close,
    )
    if (
        context.window_id
        != replay.digest(
            {"account_id": row.id, "epoch": resume.id, "decision_close": context.decision_close}
        )
        or any(
            value != getattr(context, "decision_close" if name == "closes_at" else name)
            for name, value in decision.items()
        )
        or next(
            (day.closes_at for day in calendar.sessions if day.closes_at > context.created_at),
            None,
        )
        != context.decision_close
    ):
        prefix._reject("IDENTITY_MISMATCH")
    return resume, calendar


def _command(session, row, facts, initial, source, key, revision):
    command = session.get(SimulationCommand, key)
    if command is None:
        prefix._reject("MISSING_REFERENCE")
    _bounded(command.response)
    processed = _time(command.created_at)
    if (
        command.key != key
        or command.account_id != row.id
        or command.operation != "submit"
        or command.request_hash
        != replay.digest(
            {
                "operation": "submit",
                "request": {
                    "account_id": row.id,
                    "window_id": source.run_id,
                    "test_scope": row.data_mode == "fixture",
                },
            }
        )
        or processed > source.after.last_checked_at
        or not 1 <= revision <= len(facts)
    ):
        prefix._reject("IDENTITY_MISMATCH")
    original = facts[:revision]
    account = replay.replay(
        initial,
        [accounts.fact_dict(fact) for fact in original],
        expected_mode=row.data_mode,
        expected_instrument_id=row.instrument_id,
    )
    archived = next(
        (fact.payload["archived"] for fact in reversed(original) if fact.operation == "archive"),
        False,
    )
    expected = accounts._summary(
        SimpleNamespace(
            **vars(row),
            revision=revision,
            state_hash=replay.account_hash(account),
            archived=archived,
        ),
        account,
        processed,
    )
    if replay.digest(command.response) != replay.digest(expected):
        prefix._reject("HASH_MISMATCH")
    return command, account


def _submission_proof(row, before, source, fact, previous_processed_at):
    """Verify the original readiness reference, not its omitted source bundle."""
    provenance = fact.payload["provenance"]
    proof = replay._object(
        provenance["readiness_proof"], decision_receipt_contract.PROOF_FIELDS, "readiness reference"
    )
    context = source.context
    if (
        any(
            proof[name] != value
            for name, value in {
                "contract": "account-resume/v1",
                "account_id": row.id,
                "release_id": row.release_id,
                "instrument_id": row.instrument_id,
                "currency": row.currency,
                "data_mode": row.data_mode,
                "state_hash": replay.account_hash(before),
                "binding_hash": row.binding_hash,
                "execution_code_hash": readiness.EXECUTION_CODE_HASH,
            }.items()
        )
        or type(proof["revision"]) is not int
        or proof["revision"] != fact.sequence - 1
        or replay.digest(proof["calendar"]) != context.calendar_hash
        or not context.window_start
        <= replay._timestamp(proof["checked_at"])
        <= fact.processed_at
        < replay._timestamp(proof["valid_until"])
        or replay._timestamp(proof["checked_at"]) < _time(previous_processed_at)
        or replay._timestamp(provenance["registered_observation"]["recorded_at"])
        > replay._timestamp(proof["checked_at"])
    ):
        prefix._reject("IDENTITY_MISMATCH")
    decision = replay._object(proof["decision"], set(decision_jobs.DECISION_FIELDS), "decision")
    if any(
        replay._timestamp(value)
        != getattr(context, "decision_close" if name == "closes_at" else name)
        for name, value in decision.items()
    ):
        prefix._reject("IDENTITY_MISMATCH")
    hashes = replay._object(proof["evidence_hashes"], set(readiness.CATEGORIES), "evidence hashes")
    if any(
        type(value) is not str or not replay._HASH.fullmatch(value)
        for value in (*hashes.values(), proof["registry_hash"])
    ):
        prefix._reject("HASH_MISMATCH")


def _liquidity(session, row, provenance, request):
    members = list(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .join(BarRevision, BarRevision.id == SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == provenance["snapshot_id"])
            .order_by(SnapshotBar.position)
            .limit(5001)
        )
    )
    if not 1 <= len(members) <= 5000:
        prefix._reject("INPUT_UNVERIFIED")
    bars = [bar for _, bar in members]
    if (
        any(type(position) is not int for position, _ in members)
        or [position for position, _ in members] != list(range(len(bars)))
        or [bar.id for bar in bars] != provenance["bar_ids"]
        or any(
            bar.instrument_id != row.instrument_id or bar.currency != row.currency for bar in bars
        )
        or request.historical_volume != bars[-1].volume
        or request.historical_volume_at != bars[-1].completed_at
        or request.historical_volume_available_at != bars[-1].received_at
        or request.data_available_at != max(bar.received_at for bar in bars)
    ):
        prefix._reject("INPUT_UNVERIFIED")


def _source_values(values):
    """Canonical typed values, with SQL DATE distinct from a datetime clock."""
    return {
        name: value.isoformat() if type(value) is date else replay.encode(value)
        for name, value in values.items()
    }


def _registered_source(session, row, provenance):
    """Reproduce immutable registered inputs without Python numeric aliases."""
    frozen = provenance["registered_observation"]
    fact = session.get(StrategyObservation, frozen["id"])
    release = session.get(StrategyRelease, row.release_id)
    snapshot = session.get(DataSnapshot, provenance["snapshot_id"])
    source = session.get(Observation, provenance["observation_id"])
    calendar = session.get(CalendarSnapshot, provenance["calendar_id"])
    if any(value is None for value in (fact, release, snapshot, source, calendar)):
        prefix._reject("MISSING_REFERENCE")
    members = list(
        session.execute(
            select(SnapshotBar.position, BarRevision)
            .join(BarRevision, BarRevision.id == SnapshotBar.bar_id)
            .where(SnapshotBar.snapshot_id == snapshot.id)
            .order_by(SnapshotBar.position)
            .limit(5001)
        )
    )
    bars = [bar for _, bar in members]
    if (
        not 1 <= len(bars) <= 5000
        or any(type(position) is not int for position, _ in members)
        or [position for position, _ in members] != list(range(len(bars)))
        or type(snapshot.quality) is not dict
        or type(snapshot.quality.get("sample_count")) is not int
        or snapshot.quality["sample_count"] != len(bars)
        or any(
            type(getattr(fact, name)) is not int or not 1 <= getattr(fact, name) <= MAX_SAFE
            for name in ("attempt", "instance_revision")
        )
        or provenance["bar_ids"] != [bar.id for bar in bars]
        or provenance["bar_ids"] != frozen["input_refs"]["bar_ids"]
        or snapshot.input_hash != provenance["snapshot_input_hash"]
        or snapshot.calendar_id != calendar.id
        or source.snapshot_id != snapshot.id
        or source.input_hash != frozen["source_input_hash"]
        or _time(source.observed_at) != replay._timestamp(provenance["source_observed_at"])
        or _time(snapshot.cutoff) != replay._timestamp(provenance["input_cutoff"])
        or snapshot.instrument_id != row.instrument_id
        or replay.digest(release.config) != replay.digest(row.binding["config"])
        or release.config_hash != row.binding["config_hash"]
        or release.code_hash != row.binding["strategy_code_hash"]
        or replay._decimal(provenance["planning"]["reference_close"]) != bars[-1].close
    ):
        prefix._reject("INPUT_UNVERIFIED")
    prepared = observation_contract.prepare_observation(
        release, snapshot, source, calendar, bars, kind="formal", generated_at=fact.generated_at
    ).values()
    if replay.digest(_source_values(prepared)) != replay.digest(
        _source_values({name: getattr(fact, name) for name in prepared})
    ):
        prefix._reject("HASH_MISMATCH")
    fields = (
        "id",
        "run_id",
        "attempt",
        "instance_revision",
        "release_id",
        "strategy_version_id",
        "snapshot_id",
        "source_observation_id",
        "kind",
        "data_mode",
        "status",
        "direction",
        "reason_code",
        "explanation",
        "metrics",
        "limitations",
        "input_refs",
        "input_hash",
        "config_hash",
        "code_hash",
        "contract_hash",
        "decision_date",
        "target_weight",
        "cash_weight",
        "generated_at",
        "recorded_at",
        "valid_until",
    )
    if replay.digest(
        _source_values({name: getattr(fact, name) for name in fields})
    ) != replay.digest({name: frozen[name] for name in fields}):
        prefix._reject("HASH_MISMATCH")
    return fact, bars


def _submitted(session, row, facts, initial, source, resume, calendar):
    context = source.context
    selected = [
        fact
        for fact in facts
        if fact.operation == "submit"
        and fact.payload.get("provenance", {}).get("decision_close_at") is not None
        and replay._timestamp(fact.payload["provenance"]["decision_close_at"])
        == context.decision_close
    ]
    if len(selected) != 1:
        prefix._reject("MISSING_REFERENCE")
    fact = selected[0]
    payload, provenance = fact.payload, fact.payload["provenance"]
    _bounded(payload)
    request = replay.decode_request(payload["request"])
    if (
        provenance.get("decision_window_id") != source.run_id
        or provenance.get("resume_fact_id") != resume.id
        or replay._timestamp(provenance["decision_close_at"]) != context.decision_close
        or request.instrument_id != row.instrument_id
        or request.order_id != source.after.order_id
        or not context.window_start <= _time(fact.processed_at) < context.window_end
        or fact.processed_at > source.after.last_checked_at
        or replay.digest(payload["calendar"]) != context.calendar_hash
        or replay.digest(payload["rules"]) != replay.digest(row.binding["rules"])
    ):
        prefix._reject("IDENTITY_MISMATCH")
    command, _ = _command(session, row, facts, initial, source, fact.command_key, fact.sequence)
    if command.created_at != fact.processed_at:
        prefix._reject("HASH_MISMATCH")
    registered, bars = _registered_source(session, row, provenance)
    before = replay.replay(
        initial,
        [accounts.fact_dict(value) for value in facts[: fact.sequence - 1]],
        expected_mode=row.data_mode,
        expected_instrument_id=row.instrument_id,
    )
    _submission_proof(row, before, source, fact, facts[fact.sequence - 2].processed_at)
    _liquidity(session, row, provenance, request)
    plan = signals.plan_quantity(
        before,
        replay.decode_rules(row.binding["rules"]),
        row.instrument_id,
        # NUMERIC storage preserves SQL scale. Reuse the original immutable
        # typed inputs, not normalized frozen weight text: plan_quantity's
        # explanatory decimal strings preserve that original scale as well.
        bars[-1].close,
        registered.target_weight,
        StrategyConfig.model_validate(row.binding["config"]).risk.min_cash_weight,
    )
    if (
        plan["outcome"] != "trade"
        or replay.digest(plan["planning"]) != replay.digest(provenance["planning"])
        or any(getattr(request, key) != plan[key] for key in ("side", "quantity", "cash_budget"))
        or kernel.next_legal_session(fact.processed_at, calendar).opens_at != context.opens_at
    ):
        prefix._reject("INPUT_UNVERIFIED")
    return DecisionFinancialReference(
        kind="submit_fact",
        reference_fingerprint=submit_fingerprint(source, fact.id),
        original_revision=fact.sequence,
        original_processed_at=_time(fact.processed_at),
        receipt_sequence=None,
        order_fingerprint=order_fingerprint(source, request.order_id),
    )


def _no_trade(session, row, facts, initial, source):
    anchor = source.context.no_trade
    value = (
        session.execute(
            select(*(getattr(SimulationDecisionReceipt, name) for name in _RECEIPT_FIELDS)).where(
                SimulationDecisionReceipt.id == anchor.receipt_id
            )
        )
        .mappings()
        .one_or_none()
    )
    if value is None:
        prefix._reject("MISSING_REFERENCE")
    receipt = SimpleNamespace(**deepcopy(dict(value)))
    receipt.consumed_at, receipt.decision_close = (
        _time(receipt.consumed_at),
        _time(receipt.decision_close),
    )
    if (
        type(receipt.sequence) is not int
        or not 1 <= receipt.sequence <= MAX_SAFE
        or type(receipt.account_revision) is not int
        or not source.context.resume_revision <= receipt.account_revision <= len(facts)
        or receipt.id != anchor.receipt_id
        or receipt.sequence != anchor.sequence
        or receipt.account_revision != anchor.account_revision
        or receipt.head_fact_id != anchor.head_fact_id
        or receipt.state_hash != anchor.state_hash
        or receipt.consumed_at != anchor.consumed_at
        or receipt.window_id != source.run_id
        or receipt.resume_fact_id != source.context.resume_fact_id
        or receipt.account_id != row.id
        or receipt.release_id != row.release_id
        or receipt.decision_close != source.context.decision_close
        or receipt.payload["plan"]["reason_code"] != source.after.reason_code
    ):
        prefix._reject("IDENTITY_MISMATCH")
    _bounded(receipt.payload)
    _registered_source(session, row, receipt.payload["plan"]["provenance"])
    decision_receipts.validate_stored(session, receipt, row=row, facts=facts, verify_command=True)
    _command(
        session,
        row,
        facts,
        initial,
        source,
        receipt.payload["command_key"],
        receipt.account_revision,
    )
    return DecisionFinancialReference(
        kind="no_trade_receipt",
        reference_fingerprint=no_trade_fingerprint(source),
        original_revision=receipt.account_revision,
        original_processed_at=receipt.consumed_at,
        receipt_sequence=receipt.sequence,
        order_fingerprint=None,
    )


def prove_decision_result(session, delivered_events, *, checked_at):
    """Read only immutable evidence for the latest captured terminal, or withdraw."""
    source = None
    try:
        checked = _time(checked_at)
        source = _source(delivered_events, checked)
        if source.after.status not in TERMINAL:
            return _proof("INPUT_UNVERIFIED", source)
        with session.no_autoflush:
            row, facts, initial, verified = _fixed_prefix(session, source, checked)
            resume, calendar = _window(row, facts, source)
            reference = None
            verification = "captured_terminal_and_binding"
            if source.after.status == "submitted":
                reference = _submitted(session, row, facts, initial, source, resume, calendar)
                verification = "submit_fact_and_command"
            elif source.after.status == "no_trade":
                reference = _no_trade(session, row, facts, initial, source)
                verification = "no_trade_receipt_and_command"
        return _proof(
            "VERIFIED",
            source,
            outcome=source.after.status,
            source_checked_at=source.after.last_checked_at,
            verification=verification,
            prefix=verified,
            reference=reference,
        )
    except prefix._Rejected as error:
        return _proof(error.reason, source)
    except ValidationError:
        return _proof("SOURCE_UNRECOGNIZED", source)
    except (replay.ReplayError, decision_receipts.DecisionReceiptStorageRejected):
        return _proof("HASH_MISMATCH", source)
    except (signals.SignalRejected, decision_jobs.DecisionRejected):
        return _proof("INPUT_UNVERIFIED", source)
    except accounts.AccountConflict:
        return _proof("IDENTITY_MISMATCH", source)
    except (SQLAlchemyError, DatabaseError):
        # Infrastructure failure must roll back/retry delivery, not become an
        # immutable unverified result receipt for a transient database outage.
        raise
    except Exception:
        return _proof("PREFIX_UNAVAILABLE", source)
