"""Read-only confirmation proofs from captured identities and immutable prefixes.

No current confirmation row, financial writer, account lock, source adapter or
mutable account projection participates. The caller owns its transaction.
"""

from datetime import UTC, datetime
from types import SimpleNamespace

from pydantic import ValidationError
from sqlalchemy import select

from laicai.execution import (
    accounts,
    evidence,
    kernel,
    replay,
    subjects,
)
from laicai.execution.models import (
    SimulationCommand,
    SimulationFact,
)
from laicai.platform.account_prefix_proof import (
    _ACCOUNT_FIELDS as _ACCOUNT_FIELDS,
)
from laicai.platform.account_prefix_proof import (
    MAX_FACTS as MAX_FACTS,
)
from laicai.platform.account_prefix_proof import (
    _account,
    _binding,
    _facts,
    _prefix,
    _reject,
    _Rejected,
)
from laicai.platform.account_prefix_proof import (
    _opening as _opening,
)
from laicai.platform.confirmation_source_contract import ConfirmationSourceEvent
from laicai.platform.confirmation_transition_contract import (
    ConfirmationFaultReference,
    ConfirmationResultProof,
)

MAX_EVENTS = 10_000
TERMINAL = frozenset({"filled", "partial_cancelled", "cancelled"})


def _time(value):
    if not isinstance(value, datetime) or value.utcoffset() is None:
        _reject("IDENTITY_MISMATCH")
    return value.astimezone(UTC)


def _proof(reason, run=None, attempt=None, **anchors):
    value = dict(
        status="verified" if reason == "VERIFIED" else "unverified",
        reason=reason,
        run_source_event_id=run.id if run is not None else None,
        attempt_source_event_id=attempt.id if attempt is not None else None,
        outcome=None,
        command_key=None,
        response_revision=None,
        response_state_hash=None,
        prefix_fingerprint=None,
        confirmation_reference=None,
        verification="immutable_command_and_replayed_prefix",
    )
    value.update(anchors)
    return ConfirmationResultProof(**value)


def _pair(events, fault, checked):
    if not isinstance(events, (list, tuple)) or not 1 <= len(events) <= MAX_EVENTS:
        _reject("SOURCE_UNRECOGNIZED")
    values = [
        ConfirmationSourceEvent.model_validate(
            value.model_dump(mode="python") if isinstance(value, ConfirmationSourceEvent) else value
        )
        for value in events
    ]
    first = values[0]
    if any(
        value.run_id != first.run_id
        or value.context != first.context
        or _time(value.captured_at) > checked
        or _time(
            value.after.updated_at
            if value.source_relation == "confirmation_runs"
            else (value.after.finished_at or value.after.started_at or value.after.queued_at)
        )
        > _time(value.captured_at)
        for value in values
    ) or any(a.id >= b.id for a, b in zip(values, values[1:], strict=False)):
        _reject("IDENTITY_MISMATCH")
    run = next((v for v in reversed(values) if v.source_relation == "confirmation_runs"), None)
    attempt = next(
        (
            v
            for v in reversed(values)
            if v.source_relation == "confirmation_attempts"
            and run is not None
            and v.after.number == run.after.attempt
        ),
        None,
    )
    # A newer delivered generation cannot be skipped to reuse an older success.
    # Late updates of older attempts need not replace the exact matching pair.
    newer = next(
        (
            value
            for value in reversed(values)
            if value.source_relation == "confirmation_attempts"
            and run is not None
            and value.after.number > run.after.attempt
        ),
        None,
    )
    if newer is not None:
        attempt = newer
    if run is None or attempt is None:
        return run, attempt, False
    r, a = run.after, attempt.after
    confirmed = (
        r.status == a.status == "succeeded"
        and r.attempt == a.number
        and r.reason_code is None
        and a.reason_code is None
        and a.started_at is not None
        and a.finished_at is not None
        and r.updated_at == a.finished_at
        and r.last_evidence_id == a.evidence_id
        and run.context.due_at <= a.queued_at <= a.started_at <= a.finished_at <= checked
    )
    if fault is not None:
        occurred = _time(fault.occurred_at)
        number = fault.attempt
        if number is not None and (type(number) is not int or number < 0):
            _reject("IDENTITY_MISMATCH")
        confirmed = confirmed and (
            (number is None or a.number > number)
            and a.queued_at >= occurred
            and a.finished_at > occurred
        )
    return run, attempt, confirmed


def _verify(session, run, attempt, checked):
    context, a = run.context, attempt.after
    subjects.require_subject(session, context.instrument_id, context.data_mode)
    row = _account(session, context.account_id)
    _binding(session, row, context)
    key = f"confirm:{run.run_id}:{a.number}"
    command = session.get(SimulationCommand, key)
    submit = session.get(SimulationFact, context.submit_fact_id)
    if command is None or submit is None:
        _reject("MISSING_REFERENCE")
    if (
        command.key != key
        or command.account_id != row.id
        or command.operation != "confirm"
        or submit.account_id != row.id
        or submit.operation != "submit"
    ):
        _reject("IDENTITY_MISMATCH")
    request = replay.decode_request(submit.payload["request"])
    opening = kernel.next_legal_session(
        request.decision_at, replay.decode_calendar(submit.payload["calendar"])
    )
    if (
        request.order_id != context.order_id
        or request.instrument_id != row.instrument_id
        or opening.closes_at != context.due_at
    ):
        _reject("IDENTITY_MISMATCH")
    expected_request = {
        "operation": "confirm",
        "request": {
            "account_id": row.id,
            "expected_revision": None,
            "test_scope": row.data_mode == "fixture",
            "order_id": context.order_id,
            "evidence_id": a.evidence_id,
        },
    }
    if command.request_hash != replay.digest(expected_request):
        _reject("HASH_MISMATCH")
    response = command.response
    if type(response) is not dict or type(response.get("revision")) is not int:
        _reject("INCOMPLETE_RESULT")
    revision = response["revision"]
    facts = _facts(session, row.id, revision)
    if submit.id not in {fact.id for fact in facts} or submit.sequence > revision:
        _reject("IDENTITY_MISMATCH")
    initial, account = _prefix(
        session,
        row,
        facts,
        recorded_through=min(checked, run.captured_at, attempt.captured_at),
    )
    created = _time(command.created_at)
    if not a.started_at <= created <= a.finished_at <= checked or facts[-1].processed_at > created:
        _reject("IDENTITY_MISMATCH")
    archived = False
    for fact in facts:
        if fact.operation == "archive":
            archived = fact.payload["archived"]
    expected_response = accounts._summary(
        SimpleNamespace(
            **vars(row),
            revision=revision,
            state_hash=replay.account_hash(account),
            archived=archived,
        ),
        account,
        created,
    )
    if response != expected_response:
        _reject("HASH_MISMATCH")
    orders = [order for order in account.orders if order.request.order_id == context.order_id]
    if len(orders) != 1 or orders[0].status not in TERMINAL:
        _reject("INCOMPLETE_RESULT")
    matches = list(
        session.scalars(select(SimulationFact).where(SimulationFact.command_key == key).limit(2))
    )
    reference = None
    if matches:
        if len(matches) != 1:
            _reject("IDENTITY_MISMATCH")
        fact = matches[0]
        if (
            fact.id != facts[-1].id
            or fact.operation != "confirm"
            or fact.sequence != revision
            or fact.payload.get("order_id") != context.order_id
            or fact.account_id != row.id
            or fact.processed_at != created
            or (fact.payload.get("receipt") or {}).get("id") != a.evidence_id
        ):
            _reject("IDENTITY_MISMATCH")
        before = replay.replay(
            initial,
            [accounts.fact_dict(value) for value in facts[:-1]],
            expected_mode=row.data_mode,
            expected_instrument_id=row.instrument_id,
        )
        old = [order for order in before.orders if order.request.order_id == context.order_id]
        if len(old) != 1 or old[0].status not in {"accepted", "pending"}:
            _reject("INCOMPLETE_RESULT")
        outcome = "new_confirmation"
        reference = replay.digest(
            {
                "contract": "confirmation-result-reference/v1",
                "account_id": row.id,
                "command_key": key,
                "fact_id": fact.id,
            }
        )
    else:
        outcome = "existing_terminal"
    fingerprint = replay.digest(
        {
            "contract": "confirmation-financial-prefix/v1",
            "account_id": row.id,
            "binding_hash": row.binding_hash,
            "facts": [
                {"id": fact.id, "command_key": fact.command_key, **accounts.fact_dict(fact)}
                for fact in facts
            ],
        }
    )
    return {
        "outcome": outcome,
        "command_key": key,
        "response_revision": revision,
        "response_state_hash": response["state_hash"],
        "prefix_fingerprint": fingerprint,
        "confirmation_reference": reference,
    }


def prove_confirmation_result(session, delivered_events, *, fault=None, checked_at):
    """Return only controlled public anchors; never raw evidence or exception text."""
    run = attempt = None
    try:
        checked = _time(checked_at)
        if fault is not None:
            fault = ConfirmationFaultReference.model_validate(
                fault.model_dump(mode="python")
                if isinstance(fault, ConfirmationFaultReference)
                else fault
            )
        run, attempt, confirmed = _pair(delivered_events, fault, checked)
        if not confirmed:
            return _proof("ATTEMPT_UNCONFIRMED", run, attempt)
        with session.no_autoflush:
            anchors = _verify(session, run, attempt, checked)
        return _proof("VERIFIED", run, attempt, **anchors)
    except _Rejected as error:
        return _proof(error.reason, run, attempt)
    except replay.ReplayError:
        return _proof("HASH_MISMATCH", run, attempt)
    except ValidationError:
        return _proof("SOURCE_UNRECOGNIZED", run, attempt)
    except (evidence.EvidenceRejected, accounts.AccountConflict):
        return _proof("IDENTITY_MISMATCH", run, attempt)
    except Exception:
        return _proof("PREFIX_UNAVAILABLE", run, attempt)
