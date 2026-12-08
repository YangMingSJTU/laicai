"""Prove captured action checks from frozen inputs and immutable phase prefixes.

A check may reuse its original receipt and may leave due work. Recorded phases
describe the captured prefix, not transactions newly posted by this check. No
current job/head, account lock, provider, registry, write or flush is consulted.
"""

from copy import deepcopy
from dataclasses import fields
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from pydantic import ValidationError
from sqlalchemy import select

from laicai.execution import (
    accounts,
    corporate_actions,
    corporate_service,
    corporate_sources,
    evidence,
    kernel,
    readiness,
    replay,
    subjects,
)
from laicai.execution.corporate_models import SimulationActionEvidence
from laicai.execution.models import SimulationCommand
from laicai.execution.resume_gate import registry_payload
from laicai.platform import account_prefix_proof as prefix
from laicai.platform.corporate_source_contract import CorporateSourceEvent, stable_context
from laicai.platform.corporate_transition_contract import (
    CorporateFaultReference,
    CorporatePhaseCounts,
    CorporatePublicPhaseReference,
    CorporatePublicReceiptReference,
    CorporateResultProof,
    head_fingerprint,
    reference_change,
)

MAX_EVENTS = 10_000
MAX_POLICY_ROWS = 10_000
MAX_ACTIONS = 1000
MAX_KNOWN_CASES = 100
_RECEIPT_FIELDS = tuple(column.name for column in SimulationActionEvidence.__table__.columns)
_PHASES = ("record", "accrue", "pay", "split")


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        prefix._reject("IDENTITY_MISMATCH")
    return value.astimezone(UTC)


def _proof(reason, source=None, **anchors):
    result = dict.fromkeys(
        (
            "outcome",
            "source_checked_at",
            "checked_revision",
            "reference_change",
            "receipt",
            "phase_counts",
            "latest_phase",
            "remaining_phase_count",
            "phases_fingerprint",
            "head_fingerprint",
            "prefix_fingerprint",
        )
    )
    result.update(
        status="verified" if reason == "VERIFIED" else "unverified",
        reason=reason,
        source_event_id=source.id if source is not None else None,
        verification="captured_check_frozen_inputs_and_replayed_phases",
    )
    result.update(anchors)
    return CorporateResultProof(**result)


def _source(events, checked):
    if not isinstance(events, (list, tuple)) or not 1 <= len(events) <= MAX_EVENTS:
        prefix._reject("SOURCE_UNRECOGNIZED")
    values = [
        CorporateSourceEvent.model_validate(
            value.model_dump(mode="python") if isinstance(value, CorporateSourceEvent) else value
        )
        for value in events
    ]
    first = values[0]
    if any(
        value.run_id != first.run_id
        or stable_context(value.context) != stable_context(first.context)
        or _time(value.captured_at) > checked
        for value in values
    ):
        prefix._reject("IDENTITY_MISMATCH")
    if any(
        old.id >= new.id
        or old.captured_at > new.captured_at
        or old.after != new.before
        or old.context.head_revision > new.context.head_revision
        for old, new in zip(values, values[1:], strict=False)
    ):
        prefix._reject("IDENTITY_MISMATCH")
    witnessed = {}
    for value in values:
        context = value.context
        anchor = context.head_state_hash, context.head_fact_id
        if context.head_revision in witnessed and witnessed[context.head_revision] != anchor:
            prefix._reject("IDENTITY_MISMATCH")
        witnessed[context.head_revision] = anchor
    return values[-1]


def _object(value, cls):
    return replay._object(value, {field.name for field in fields(cls)}, cls.__name__)


def _list(value, limit):
    if type(value) is not list or len(value) > limit:
        raise replay.ReplayError("bounded collection required")
    return value


def _strings(value):
    return tuple(replay._text(item, "policy string") for item in _list(value, MAX_POLICY_ROWS))


def _untagged_action(value):
    if type(value) is not dict:
        raise replay.ReplayError("action required")
    kind = next(
        (
            tag
            for cls, tag in ((kernel.Dividend, "cash_dividend"), (readiness.SplitEvent, "split"))
            if set(value) == {field.name for field in fields(cls)}
        ),
        None,
    )
    if kind is None:
        raise replay.ReplayError("supported action required")
    return corporate_actions.decode_action({"kind": kind, **value})


def _evidence(value):
    value = _object(value, readiness.Evidence)
    times = {"covered_from", "covered_through", "as_of", "available_at", "recorded_at"}
    if type(value["complete"]) is not bool:
        raise replay.ReplayError("coverage boolean required")
    return readiness.Evidence(
        **{
            key: replay._timestamp(item)
            if key in times
            else item
            if key == "complete"
            else replay._text(item, key)
            for key, item in value.items()
        }
    )


def _known_case(value):
    value = _object(value, readiness.KnownCase)
    return readiness.KnownCase(
        **{
            key: _untagged_action(item)
            if key == "normalized_event"
            else replay._timestamp(item)
            if key in {"available_at", "recorded_at"}
            else replay._text(item, key)
            for key, item in value.items()
        }
    )


def _approval(value):
    value = _object(value, readiness.Approval)
    duration = replay._object(value["max_age"], {"microseconds"}, "max age")["microseconds"]
    if type(duration) is not int or not 0 < duration <= 366 * 86400 * 1000000:
        raise replay.ReplayError("bounded policy duration required")
    return readiness.Approval(
        **{
            key: timedelta(microseconds=duration)
            if key == "max_age"
            else _strings(item)
            if key in {"required_action_kinds", "required_rule_features"}
            else replay._timestamp(item)
            if key in {"approved_at", "valid_from", "valid_through"}
            else replay._text(item, key)
            for key, item in value.items()
        }
    )


def _known_approval(value):
    value = _object(value, readiness.KnownCaseApproval)
    return readiness.KnownCaseApproval(
        **{
            key: replay._timestamp(item) if key == "approved_at" else replay._text(item, key)
            for key, item in value.items()
        }
    )


def _finalization(value):
    value = _object(value, corporate_sources.Finalization)
    return corporate_sources.Finalization(
        action_id=replay._text(value["action_id"], "action"),
        terms_hash=replay._text(value["terms_hash"], "terms"),
        finalized_at=replay._timestamp(value["finalized_at"]),
        payment_confirmed_at=None
        if value["payment_confirmed_at"] is None
        else replay._timestamp(value["payment_confirmed_at"]),
    )


def _final_approval(value):
    value = _object(value, corporate_sources.FinalizationApproval)
    return corporate_sources.FinalizationApproval(
        **{
            key: replay._timestamp(item)
            if key in {"approved_at", "valid_from", "valid_through"}
            else replay._text(item, key)
            for key, item in value.items()
        }
    )


def _decode(payload):
    replay._object(
        payload,
        {"contract", "supplied", "registry", "finalization_approvals", "actions", "valid_until"},
        "corporate receipt",
    )
    if payload["contract"] != "corporate-evidence/v1":
        raise replay.ReplayError("corporate input contract required")
    supplied = _object(payload["supplied"], corporate_sources.CorporateInput)
    action_input = _object(supplied["evidence"], readiness.ActionEvidence)
    original = corporate_sources.CorporateInput(
        readiness.ActionEvidence(
            _evidence(action_input["proof"]),
            tuple(_untagged_action(item) for item in _list(action_input["events"], MAX_ACTIONS)),
            tuple(
                _known_case(item) for item in _list(action_input["known_cases"], MAX_KNOWN_CASES)
            ),
        ),
        tuple(_finalization(item) for item in _list(supplied["finalizations"], MAX_ACTIONS)),
    )
    registry = _object(payload["registry"], readiness.TrustedRegistry)
    policies = readiness.TrustedRegistry(
        tuple(_approval(item) for item in _list(registry["approvals"], MAX_POLICY_ROWS)),
        tuple(_known_approval(item) for item in _list(registry["known_cases"], MAX_POLICY_ROWS)),
    )
    finals = tuple(
        _final_approval(item) for item in _list(payload["finalization_approvals"], MAX_POLICY_ROWS)
    )
    _list(payload["actions"], MAX_ACTIONS)
    replay._timestamp(payload["valid_until"])
    if (
        registry_payload(original) != payload["supplied"]
        or registry_payload(policies) != payload["registry"]
        or registry_payload(finals) != payload["finalization_approvals"]
    ):
        raise replay.ReplayError("canonical frozen input required")
    return original, policies, finals


def _receipt(session, row, identifier, cache):
    if identifier not in cache:
        value = (
            session.execute(
                select(
                    *(getattr(SimulationActionEvidence, name) for name in _RECEIPT_FIELDS)
                ).where(SimulationActionEvidence.id == identifier)
            )
            .mappings()
            .one_or_none()
        )
        if value is None:
            prefix._reject("MISSING_REFERENCE")
        receipt = SimpleNamespace(**deepcopy(dict(value)))
        for name in ("covered_from", "covered_through", "available_at", "recorded_at"):
            setattr(receipt, name, _time(getattr(receipt, name)))
        corporate_service._validate_receipt(row, receipt)
        try:
            decoded = _decode(receipt.payload)
        except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
            prefix._reject("INPUT_UNVERIFIED")
        cache[identifier] = receipt, decoded
    return cache[identifier]


def _gate(receipt, decoded, row, context, at):
    try:
        original, registry, finals = decoded
        _, reproduced = corporate_sources.validate(
            original,
            row=row,
            identity=SimpleNamespace(
                id=context.instrument_id,
                venue=context.venue,
                currency=context.currency,
                timezone=context.timezone,
            ),
            now=at,
            registry=registry,
            finalization_approvals=finals,
        )
        if reproduced != receipt.payload:
            raise replay.ReplayError("frozen source gate mismatch")
        return original.evidence.events
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError):
        prefix._reject("INPUT_UNVERIFIED")


def _remaining(account, actions, facts, at):
    selected = corporate_service._choose(account, actions, facts, at)
    if corporate_actions.coverage_status(account, actions):
        prefix._reject("INCOMPLETE_RESULT")
    done = {
        (fact.payload["action_key"], fact.payload["phase"])
        for fact in facts
        if fact.operation == "action"
    }
    remaining = [
        (action.action_id, phase)
        for action in actions
        if corporate_service._phases(action)[0][1] >= account.created_at
        for phase, effective in corporate_service._phases(action)
        if effective <= at and (action.action_id, phase) not in done
    ]
    if (selected is None) != (not remaining):
        prefix._reject("INCOMPLETE_RESULT")
    return remaining


def _phase_reference(row, fact, receipt, action):
    base = {"account_id": row.id, "binding_hash": row.binding_hash}
    return CorporatePublicPhaseReference(
        fact_reference=replay.digest(
            {"contract": "corporate-phase-fact/v1", **base, "id": fact.id}
        ),
        revision=fact.sequence,
        action_reference=replay.digest(
            {"contract": "corporate-action-reference/v1", **base, "action_id": action.action_id}
        ),
        phase=fact.payload["phase"],
        terms_fingerprint=corporate_actions.terms_hash(action),
        receipt_reference=replay.digest(
            {"contract": "corporate-phase-receipt/v1", **base, "receipt_id": receipt.id}
        ),
        effective_at=dict(corporate_service._phases(action))[fact.payload["phase"]],
        processed_at=_time(fact.processed_at),
    )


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
    # Paired strategy opening adds the original three experiment fields. They
    # are not used as evidence here; every original account field must exist and
    # preserve its exact JSON type, including false/zero and nullable values.
    if (
        type(response) is not dict
        or set(response)
        not in (set(expected), set(expected) | {"strategy_account", "benchmark_account", "pair_id"})
        or replay.digest({key: response[key] for key in expected}) != replay.digest(expected)
    ):
        prefix._reject("HASH_MISMATCH")


def _phase_chain(session, row, context, initial, facts, cache):
    action_facts = [fact for fact in facts if fact.operation == "action"]
    keys = {fact.command_key for fact in action_facts}
    commands = (
        list(session.scalars(select(SimulationCommand).where(SimulationCommand.key.in_(keys))))
        if keys
        else []
    )
    indexed = {command.key: command for command in commands}
    if len(indexed) != len(commands) or set(indexed) != keys:
        prefix._reject("MISSING_REFERENCE")
    current, archived, history = initial, False, []
    counts, phases, seen = dict.fromkeys(_PHASES, 0), [], set()
    for fact in facts:
        if fact.operation == "action":
            payload = fact.payload
            action, phase = corporate_actions.decode_action(payload["action"]), payload["phase"]
            terms = corporate_actions.terms_hash(action)
            key = "action:" + replay.digest(
                {"account": row.id, "action": action.action_id, "phase": phase, "terms": terms}
            )
            request = {
                "operation": "action",
                "request": {
                    "account_id": row.id,
                    "action_key": action.action_id,
                    "phase": phase,
                    "terms_hash": terms,
                    "test_scope": row.data_mode == "fixture",
                },
            }
            command = indexed[fact.command_key]
            if (
                fact.command_key != key
                or command.request_hash != replay.digest(request)
                or (action.action_id, phase) in seen
            ):
                prefix._reject("HASH_MISMATCH")
            receipt, decoded = _receipt(session, row, payload["receipt"]["id"], cache)
            actions = _gate(receipt, decoded, row, context, fact.processed_at)
            selected = corporate_service._choose(current, actions, history, fact.processed_at)
            if (
                selected is None
                or corporate_actions.action_payload(selected[0]) != payload["action"]
                or selected[1] != phase
                or corporate_service.phase_payload(receipt, action, phase) != payload
            ):
                prefix._reject("INCOMPLETE_RESULT")
        current = replay.apply_operation(
            current,
            fact.operation,
            fact.payload,
            processed_at=fact.processed_at,
            event_id=fact.event_id,
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
        if fact.operation == "archive":
            archived = fact.payload["archived"]
        history.append(fact)
        if fact.operation != "action":
            continue
        remaining = _remaining(current, actions, history, fact.processed_at)
        expected = accounts._summary(
            SimpleNamespace(
                **vars(row),
                revision=fact.sequence,
                state_hash=replay.account_hash(current),
                archived=archived,
            ),
            current,
            fact.processed_at,
        )
        # JSON bool/int equality is not evidence equality (True == 1). The
        # account encoder also rejects floats instead of accepting 3.0 as 3.
        if replay.digest(command.response) != replay.digest(
            {**expected, "more_due": bool(remaining)}
        ):
            prefix._reject("HASH_MISMATCH")
        counts[phase] += 1
        seen.add((action.action_id, phase))
        phases.append(_phase_reference(row, fact, receipt, action))
    return counts, phases


def _verify(session, source, checked):
    context, job = source.context, source.after
    subjects.require_subject(session, context.instrument_id, context.data_mode)
    row = prefix._account(session, context.account_id)
    prefix._binding(session, row, context)
    head = context.head_revision
    if type(head) is not int or not 0 <= head <= prefix.MAX_FACTS:
        prefix._reject("PREFIX_UNAVAILABLE")
    if job.last_seen_revision != head:
        prefix._reject("IDENTITY_MISMATCH")
    source_checked = _time(job.last_checked_at)
    if not _time(row.created_at) < source_checked <= source.captured_at <= checked:
        prefix._reject("IDENTITY_MISMATCH")
    facts = prefix._facts(session, row.id, head) if head else []
    initial, current = prefix._prefix(
        session, row, facts, recorded_through=min(source.captured_at, checked)
    )
    _opening_types(session, row, initial)
    if (
        replay.account_hash(current) != context.head_state_hash
        or (facts[-1].id if facts else None) != context.head_fact_id
        or any(_time(fact.processed_at) > source_checked for fact in facts)
    ):
        prefix._reject("HASH_MISMATCH")
    cache = {}
    identifier = replay.digest({"account_id": row.id, "input_hash": job.last_input_hash})
    receipt, decoded = _receipt(session, row, identifier, cache)
    if receipt.input_hash != job.last_input_hash:
        prefix._reject("IDENTITY_MISMATCH")
    actions = _gate(receipt, decoded, row, context, source_checked)
    counts, phases = _phase_chain(session, row, context, initial, facts, cache)
    remaining = _remaining(current, actions, facts, source_checked)
    if (job.status == "ready") != (not remaining):
        prefix._reject("INCOMPLETE_RESULT")
    return dict(
        outcome="check_ready" if job.status == "ready" else "check_progress",
        source_checked_at=source_checked,
        checked_revision=head,
        reference_change=reference_change(source),
        receipt=CorporatePublicReceiptReference(
            **{
                name: getattr(receipt, name)
                for name in CorporatePublicReceiptReference.model_fields
                if name not in {"receipt_id", "valid_until", "verification"}
            },
            receipt_id=receipt.id,
            valid_until=replay._timestamp(receipt.payload["valid_until"]),
            verification="frozen_source_gate",
        ),
        phase_counts=CorporatePhaseCounts(**counts),
        latest_phase=phases[-1] if phases else None,
        remaining_phase_count=len(remaining),
        phases_fingerprint=replay.digest(
            {
                "contract": "corporate-recorded-phases/v1",
                "phases": [phase.model_dump(mode="json") for phase in phases],
            }
        ),
        head_fingerprint=head_fingerprint(source),
        prefix_fingerprint=replay.digest(
            {
                "contract": "corporate-financial-prefix/v1",
                "account_id": row.id,
                "binding_hash": row.binding_hash,
                "head_revision": head,
                "facts": [
                    {"id": fact.id, "command_key": fact.command_key, **accounts.fact_dict(fact)}
                    for fact in facts
                ],
            }
        ),
    )


def prove_corporate_result(session, delivered_events, *, fault=None, checked_at):
    """Return closed public anchors, never private source data or error text."""
    source = None
    try:
        checked = _time(checked_at)
        if fault is not None:
            fault = CorporateFaultReference.model_validate(
                fault.model_dump(mode="python")
                if isinstance(fault, CorporateFaultReference)
                else fault
            )
        source = _source(delivered_events, checked)
        job = source.after
        if (
            job.status not in {"ready", "waiting"}
            or job.reason_code is not None
            or job.last_checked_at is None
        ):
            return _proof("INCOMPLETE_RESULT", source)
        if job.last_input_hash is None:
            return _proof("MISSING_REFERENCE", source)
        if fault is not None and (
            job.last_checked_at < _time(fault.occurred_at)
            or job.status == "ready"
            and job.last_checked_at == fault.occurred_at
            or fault.source_event_id is not None
            and fault.source_event_id >= source.id
            or any(
                value is not None and source.context.head_revision < value
                for value in (fault.checked_revision, fault.head_revision)
            )
        ):
            return _proof("CHECK_NOT_AFTER_REFERENCE", source)
        with session.no_autoflush:
            anchors = _verify(session, source, checked)
        return _proof("VERIFIED", source, **anchors)
    except prefix._Rejected as error:
        return _proof(error.reason, source)
    except ValidationError:
        return _proof("SOURCE_UNRECOGNIZED", source)
    except replay.ReplayError:
        return _proof("HASH_MISMATCH", source)
    except corporate_sources.SourceRejected:
        return _proof("INPUT_UNVERIFIED", source)
    except corporate_actions.ActionRejected:
        return _proof("INCOMPLETE_RESULT", source)
    except (accounts.AccountConflict, evidence.EvidenceRejected):
        return _proof("IDENTITY_MISMATCH", source)
    except Exception:
        return _proof("PREFIX_UNAVAILABLE", source)
