"""Atomic action phases on the existing immutable account fact chain.

Discovery is unlocked. Financial publication locks command -> account -> job;
it never calls confirmation publication while holding an account lock.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from laicai.execution import corporate_actions, corporate_jobs, corporate_sources, kernel, replay
from laicai.execution.corporate_models import SimulationActionEvidence
from laicai.execution.models import SimulationAccount
from laicai.execution.readiness import SplitEvent


def utc_now():
    return datetime.now(UTC)


def _clock(after):
    now = utc_now()
    if not isinstance(now, datetime) or now.utcoffset() is None or now < after:
        raise corporate_actions.ActionRejected("CORPORATE_CLOCK_REGRESSED")
    return now


class _BlockedPhase(Exception):
    def __init__(self, code, receipt, at):
        self.code, self.receipt, self.at = code, receipt, at


def _phases(action):
    if isinstance(action, kernel.Dividend):
        return (("record", action.record_at), ("accrue", action.ex_at), ("pay", action.pay_at))
    return (("split", action.effective_at),)


def _events(receipt):
    return tuple(corporate_actions.decode_action(value) for value in receipt.payload["actions"])


def _validate_receipt(row, receipt):
    if (
        receipt.account_id != row.id
        or receipt.instrument_id != row.instrument_id
        or receipt.currency != row.currency
        or receipt.data_mode != row.data_mode
        or replay.digest(receipt.payload) != receipt.input_hash
        or replay.digest({"account_id": row.id, "input_hash": receipt.input_hash}) != receipt.id
    ):
        raise corporate_actions.ActionRejected("ACTION_RECEIPT_MISMATCH")
    proof = receipt.payload["supplied"]["evidence"]["proof"]
    for name in (
        "source_id",
        "instrument_id",
        "currency",
        "data_mode",
        "covered_from",
        "covered_through",
        "available_at",
        "recorded_at",
    ):
        if replay.encode(getattr(receipt, name)) != proof[name]:
            raise corporate_actions.ActionRejected("ACTION_RECEIPT_MISMATCH")


def _store(session, row, supplied, payload):
    input_hash = replay.digest(payload)
    identifier = replay.digest({"account_id": row.id, "input_hash": input_hash})
    receipt = session.get(SimulationActionEvidence, identifier)
    if receipt is None:
        proof = supplied.evidence.proof
        receipt = SimulationActionEvidence(
            id=identifier,
            account_id=row.id,
            input_hash=input_hash,
            payload=payload,
            **{
                name: getattr(proof, name)
                for name in (
                    "instrument_id",
                    "currency",
                    "source_id",
                    "data_mode",
                    "covered_from",
                    "covered_through",
                    "available_at",
                    "recorded_at",
                )
            },
        )
        session.add(receipt)
        session.flush()
    _validate_receipt(row, receipt)
    return receipt


def validate_fact_receipt(session, row, fact):
    receipt = session.get(SimulationActionEvidence, fact.payload["receipt"]["id"])
    if receipt is None:
        raise corporate_actions.ActionRejected("ACTION_RECEIPT_MISSING")
    _validate_receipt(row, receipt)
    action = corporate_actions.decode_action(fact.payload["action"])
    expected = phase_payload(receipt, action, fact.payload["phase"])
    if fact.payload != expected:
        raise corporate_actions.ActionRejected("ACTION_RECEIPT_MISMATCH")


def phase_payload(receipt, action, phase):
    encoded = corporate_actions.action_payload(action)
    if encoded not in receipt.payload["actions"]:
        raise corporate_actions.ActionRejected("ACTION_RECEIPT_MISMATCH")
    final = next(
        (
            value
            for value in receipt.payload["supplied"]["finalizations"]
            if value["action_id"] == action.action_id
        ),
        None,
    )
    if final is None or final["terms_hash"] != corporate_actions.terms_hash(action):
        raise corporate_actions.ActionRejected("ACTION_RECEIPT_MISMATCH")
    return {
        "action_key": action.action_id,
        "phase": phase,
        "terms_hash": corporate_actions.terms_hash(action),
        "action": encoded,
        "receipt": {
            "id": receipt.id,
            "source_id": receipt.source_id,
            "input_hash": receipt.input_hash,
            "available_at": replay.encode(receipt.available_at),
            "recorded_at": replay.encode(receipt.recorded_at),
            "finalized_at": final["finalized_at"],
            "payment_confirmed_at": final["payment_confirmed_at"],
        },
    }


def _choose(account, actions, facts, now):
    current = {event.action_id: event for event in actions}
    bound = {}
    done = set()
    for fact in facts:
        if fact.operation != "action":
            continue
        payload = fact.payload
        bound[payload["action_key"]] = payload["terms_hash"]
        done.add((payload["action_key"], payload["phase"]))
    for action_id, terms in bound.items():
        if action_id not in current:
            raise corporate_actions.ActionRejected("ACTION_HISTORY_OMITTED")
        if corporate_actions.terms_hash(current[action_id]) != terms:
            raise corporate_actions.ActionRejected("ACTION_TERMS_CONFLICT")
    due = []
    by_time = {}
    priority = {"split": 0, "record": 1, "accrue": 2, "pay": 3}
    for action in actions:
        first = _phases(action)[0][1]
        if first < account.created_at:
            continue  # Account did not exist at the entitlement/unit boundary.
        for phase, effective in _phases(action):
            by_time.setdefault(effective, []).append((action.action_id, phase))
            if effective <= now and (action.action_id, phase) not in done:
                due.append((effective, priority[phase], action.action_id, phase, action))
    for at, entries in by_time.items():
        if at <= now and any(phase == "split" for _, phase in entries) and len(entries) > 1:
            raise corporate_actions.ActionRejected("ACTION_ORDER_AMBIGUOUS")
    due.sort(key=lambda value: value[:4])
    return (due[0][4], due[0][3]) if due else None


def _job(session, row, now, *, status, reason=None, receipt=None, more_due=False):
    job = corporate_jobs.locked_job(session, row.id, now=now)
    corporate_jobs.update_job(
        session,
        job,
        now=now,
        head_revision=row.revision,
        status=status,
        reason_code=reason,
        input_hash=receipt.input_hash if receipt else None,
        next_check_at=now + timedelta(minutes=1 if more_due else 15),
    )


def _refresh(session, account_id, *, test_scope=False):
    from laicai.execution import accounts

    row = session.get(SimulationAccount, account_id)
    if row is None:
        raise accounts.AccountConflict("ACCOUNT_NOT_FOUND", 404)
    accounts.account_gate(session, row, test_scope=test_scope)
    # Unlocked reads choose only a candidate/lock key, never authorize a write.
    account, facts, _ = accounts._reconstruct(session, row)
    if account.desired_state == "created":
        return {
            "status": "not_started",
            "reason_code": "SIMULATION_NOT_ACTIVATED",
            "more_due": False,
        }
    now = _clock(facts[-1].processed_at if facts else row.created_at)
    supplied, source_payload = corporate_sources.load(session, row, now=now)
    try:
        candidate = _choose(account, supplied.evidence.events, facts, now)
    except corporate_actions.ActionRejected as error:
        row = accounts._row(session, account_id)
        accounts._reconstruct(session, row)
        receipt = _store(session, row, supplied, source_payload)
        raise _BlockedPhase(error.code, receipt, _clock(now)) from None
    if candidate is None:
        row = accounts._row(session, account_id)
        account, facts, _ = accounts._reconstruct(session, row)
        accepted_at = _clock(now)
        supplied, source_payload = corporate_sources.load(session, row, now=accepted_at)
        receipt = _store(session, row, supplied, source_payload)
        accepted_at = _clock(accepted_at)
        if accepted_at >= replay._timestamp(receipt.payload["valid_until"]):
            raise _BlockedPhase("CORPORATE_APPROVAL_EXPIRED", receipt, accepted_at)
        try:
            candidate = _choose(account, supplied.evidence.events, facts, accepted_at)
        except corporate_actions.ActionRejected as error:
            raise _BlockedPhase(error.code, receipt, accepted_at) from None
        # A new phase can become due while acquiring the lock; defer, never
        # acquire a command lock after this account lock.
        _job(
            session,
            row,
            accepted_at,
            status="waiting" if candidate else "ready",
            receipt=receipt,
            more_due=bool(candidate),
        )
        return {"more_due": bool(candidate), "status": "waiting" if candidate else "ready"}
    action, phase = candidate
    terms = corporate_actions.terms_hash(action)
    key = "action:" + replay.digest(
        {"account": account_id, "action": action.action_id, "phase": phase, "terms": terms}
    )

    def publish():
        current = accounts._row(session, account_id)
        rebuilt, history, _ = accounts._reconstruct(session, current)
        accepted_at = _clock(max(now, history[-1].processed_at if history else current.created_at))
        fresh, payload = corporate_sources.load(session, current, now=accepted_at)
        receipt = _store(session, current, fresh, payload)
        accepted_at = _clock(accepted_at)
        try:
            if accepted_at >= replay._timestamp(receipt.payload["valid_until"]):
                raise corporate_actions.ActionRejected("CORPORATE_APPROVAL_EXPIRED")
            selected = _choose(rebuilt, fresh.evidence.events, history, accepted_at)
            if selected is None or (corporate_actions.terms_hash(selected[0]), selected[1]) != (
                terms,
                phase,
            ):
                raise corporate_actions.ActionRejected("ACTION_CANDIDATE_CHANGED")
            command = phase_payload(receipt, selected[0], phase)
            # Validate once with descriptive failures, then replay again in _append.
            corporate_actions.apply(rebuilt, command, accepted_at)
            accepted_at = _clock(accepted_at)
            if accepted_at >= replay._timestamp(receipt.payload["valid_until"]):
                raise corporate_actions.ActionRejected("CORPORATE_APPROVAL_EXPIRED")
        except corporate_actions.ActionRejected as error:
            raise _BlockedPhase(error.code, receipt, accepted_at) from None
        response = accounts._append(
            session, current, rebuilt, operation="action", payload=command, now=accepted_at, key=key
        )
        # Facts can be replayed only after the command row exists. More-due is
        # based on the just-published phase plus already validated input.
        now_done = {
            (fact.payload["action_key"], fact.payload["phase"])
            for fact in history
            if fact.operation == "action"
        }
        now_done.add((action.action_id, phase))
        more = any(
            at <= accepted_at and (event.action_id, stage) not in now_done
            for event in fresh.evidence.events
            if _phases(event)[0][1] >= current.created_at
            for stage, at in _phases(event)
        )
        _job(
            session,
            current,
            accepted_at,
            status="waiting" if more else "ready",
            receipt=receipt,
            more_due=more,
        )
        # Lock waits or expensive replay must not turn an expired policy into
        # authorization. Raising here rolls back receipt, fact, head and job.
        finished_at = _clock(accepted_at)
        if finished_at >= replay._timestamp(receipt.payload["valid_until"]):
            raise corporate_actions.ActionRejected("CORPORATE_APPROVAL_EXPIRED")
        return {**response, "more_due": more}

    return accounts._command(
        session,
        key,
        "action",
        {
            "account_id": account_id,
            "action_key": action.action_id,
            "phase": phase,
            "terms_hash": terms,
            "test_scope": test_scope,
        },
        publish,
    )


def refresh(session, account_id, *, test_scope=False):
    from laicai.execution import accounts

    try:
        return _refresh(session, account_id, test_scope=test_scope)
    except _BlockedPhase as error:
        # Source receipt is useful even when a financial phase is blocked.
        # No command/fact was added; a later valid receipt may retry the phase.
        row = accounts._row(session, account_id)
        _job(session, row, error.at, status="blocked", reason=error.code, receipt=error.receipt)
        return {"more_due": False, "status": "blocked", "reason_code": error.code}
    except corporate_sources.SourceRejected as error:
        row = accounts._row(session, account_id)
        accounts.account_gate(session, row, test_scope=test_scope)
        _, facts, _ = accounts._reconstruct(session, row)
        now = _clock(facts[-1].processed_at if facts else row.created_at)
        _job(session, row, now, status="blocked", reason=error.code)
        return {"more_due": False, "status": "blocked", "reason_code": error.code}


def guard_order(session, row, account, *, opens_at, now, history_start=None):
    """Fence known unresolved actions; no price-unit conversion or hidden cancel.

    Internal synthetic component tests may have no installed action provider.
    Once opted in, absent/expired coverage is fail-closed. Formal activation
    remains separately disabled and always requires the complete readiness gate.
    """
    receipt = session.scalar(
        select(SimulationActionEvidence)
        .where(
            SimulationActionEvidence.account_id == row.id,
        )
        .order_by(SimulationActionEvidence.recorded_at.desc(), SimulationActionEvidence.id.desc())
        .limit(1)
    )
    fresh_input = None
    if row.instrument_id in corporate_sources.PROVIDERS:
        supplied, payload = corporate_sources.load(session, row, now=now)
        actions = supplied.evidence.events
        through = supplied.evidence.proof.covered_through
        fresh_input = (supplied, payload)
    elif receipt is not None:
        _validate_receipt(row, receipt)
        if not receipt.available_at <= receipt.recorded_at <= now:
            raise corporate_actions.ActionRejected("ACTION_RECEIPT_FROM_FUTURE")
        actions = _events(receipt)
        through = receipt.covered_through
        if now >= replay._timestamp(receipt.payload["valid_until"]):
            raise corporate_actions.ActionRejected("CORPORATE_APPROVAL_EXPIRED")
    else:
        return None
    if opens_at > through:
        raise corporate_actions.ActionRejected("COVERAGE_INCOMPLETE")
    reasons = corporate_actions.coverage_status(account, actions)
    if reasons:
        raise corporate_actions.ActionRejected(reasons[0])
    for action in actions:
        if _phases(action)[0][1] < row.created_at:
            continue
        if isinstance(action, kernel.Dividend):
            # Earlier original orders must remain confirmable to establish the
            # record-date position; actions themselves wait for that evidence.
            if opens_at <= action.record_at:
                continue
            point = opens_at
        else:
            if opens_at < action.effective_at:
                continue
            point = opens_at
        status = corporate_actions.phase_status(account, action, point)
        if not status["complete"]:
            raise corporate_actions.ActionRejected("ACTION_ORDER_UNSETTLED")
        if (
            isinstance(action, SplitEvent)
            and history_start is not None
            and history_start < action.effective_at
        ):
            raise corporate_actions.ActionRejected("ACTION_PRICE_UNIT_MISMATCH")
    if fresh_input is not None:
        receipt = _store(session, row, *fresh_input)
    return {
        "receipt_id": receipt.id,
        "input_hash": receipt.input_hash,
        "checked_at": replay.encode(now),
        "valid_until": receipt.payload["valid_until"],
        "opens_at": replay.encode(opens_at),
    }


def validate_guard_receipt(session, row, fact):
    guard = (
        fact.payload.get("provenance", {}).get("corporate_guard")
        if fact.operation == "submit"
        else fact.payload.get("corporate_guard")
    )
    if guard is None:
        return
    receipt = session.get(SimulationActionEvidence, guard["receipt_id"])
    if receipt is None:
        raise corporate_actions.ActionRejected("ACTION_RECEIPT_MISSING")
    _validate_receipt(row, receipt)
    if (
        receipt.input_hash != guard["input_hash"]
        or receipt.payload["valid_until"] != guard["valid_until"]
        or receipt.recorded_at > replay._timestamp(guard["checked_at"])
    ):
        raise corporate_actions.ActionRejected("ACTION_RECEIPT_MISMATCH")
