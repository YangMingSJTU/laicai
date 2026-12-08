"""Append-only recovery journal; caller owns the cash lease, catalog lock and COMMIT.

Every read admits the complete instrument chain and its source associations.
IDs commit to complete predecessors, not allocation or MAX delivery watermarks.
No OS object, source process, schedule write or transaction boundary lives here.
"""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from laicai.market import fund_cash_recovery_contract as contract
from laicai.market import fund_cash_sources as sources
from laicai.market.fund_cash_recovery_contract import Consumed, Rearm, RecoveryRejected, Started
from laicai.market.fund_cash_recovery_models import FundCashRecoveryEvent as Event
from laicai.market.fund_cash_source_models import FundCashSourceReceipt as Receipt
from laicai.market.models import Instrument

INSTRUMENT_ID = sources.INSTRUMENT_ID
MAX_ORDINAL = 2**63 - 1
_KINDS = {Started: "started", Rearm: "rearmed", Consumed: "consumed"}


@dataclass(frozen=True)
class RecoveryState:
    head_id: str | None = None
    head_digest: str | None = None
    ordinal: int = 0
    started: Started | None = None
    rearm: Rearm | None = None
    # A valid chain never ends between a consumed event and its new started.
    consumed: Consumed | None = None


@dataclass(frozen=True)
class RecoveryRequestState:
    rearm: Rearm
    consumed: Consumed | None = None
    new_started: Started | None = None
    original_started: Started | None = None


@dataclass(frozen=True)
class ReadProjection:
    current: RecoveryState
    last_request: RecoveryRequestState | None


def _identity(instrument_id):
    if type(instrument_id) is not str or instrument_id != INSTRUMENT_ID:
        raise RecoveryRejected()


def _database(session):
    name, oid = session.execute(
        text("SELECT current_database(), oid FROM pg_database WHERE datname=current_database()")
    ).one()
    if (
        name != session.get_bind().engine.url.database
        or type(name) is not str
        or type(oid) is not int
        or not 1 <= oid <= 2**32 - 1
    ):
        raise RecoveryRejected()
    sources._identity(session.get(Instrument, INSTRUMENT_ID))
    return name, oid


def _chain_digest(*, instrument_id, ordinal, previous_id, event_digest, recorded_at):
    return contract._hash(
        {
            "contract": "fund-cash-recovery-chain/v1",
            "instrument_id": instrument_id,
            "ordinal": ordinal,
            "previous_id": previous_id,
            "event_digest": event_digest,
            "recorded_at": recorded_at.isoformat(),
        }
    )


def _event_time(value):
    return contract._moment(
        value.attempt_at
        if isinstance(value, Started)
        else value.approved_at
        if isinstance(value, Rearm)
        else value.consumed_at
    )


def _recorded(value):
    # PostgreSQL timestamptz is an instant projected through the session timezone.
    # Only DB timestamps normalize here; payload clocks still require UTC syntax.
    if type(value) is not datetime or value.utcoffset() is None:
        raise RecoveryRejected()
    return contract._clock(value.astimezone(UTC))


def _source_at_start(session, started, *, now):
    """Bind the actual historical latest source, including standalone publishers."""
    at = contract._moment(started.attempt_at)
    latest = session.scalar(
        select(Receipt)
        .where(Receipt.instrument_id == INSTRUMENT_ID, Receipt.recorded_at <= at)
        .order_by(Receipt.ordinal.desc())
        .limit(1)
    )
    head = started.source_head
    if head is None:
        if latest is not None:
            raise RecoveryRejected()
        return
    if latest is None or (latest.id, latest.snapshot_id, latest.ordinal) != (
        head.receipt_id,
        head.snapshot_id,
        head.ordinal,
    ):
        raise RecoveryRejected()
    loaded = sources.load_source(
        session,
        INSTRUMENT_ID,
        snapshot_id=head.snapshot_id,
        receipt_id=head.receipt_id,
        now=now,
    )
    if loaded is None or loaded.receipt.ordinal != head.ordinal:
        raise RecoveryRejected()


def _current_head(session, *, now):
    loaded = sources.load_source(session, INSTRUMENT_ID, now=now)
    return (
        None
        if loaded is None
        else contract.SourceHead(
            snapshot_id=loaded.snapshot.id,
            receipt_id=loaded.receipt.id,
            ordinal=loaded.receipt.ordinal,
        )
    )


def _load(session, *, instrument_id, now):
    _identity(instrument_id)
    now = contract._clock(now)
    name, oid = _database(session)
    # Reject a bad current source even when the recovery events refer to older
    # valid anchors. A historical event is never a fallback source selection.
    _current_head(session, now=now)
    rows = session.scalars(
        select(Event)
        .where(Event.instrument_id == instrument_id)
        .order_by(Event.ordinal)
        .execution_options(populate_existing=True)
    ).all()
    previous = None
    started = rearm = consumed = None
    requests = {}
    seen_attempts = set()
    for ordinal, row in enumerate(rows, start=1):
        value = contract.admit_event(row.payload)
        recorded = _recorded(row.recorded_at)
        digest = contract.event_digest(value)
        if (
            type(row.ordinal) is not int
            or row.ordinal != ordinal
            or ordinal > MAX_ORDINAL
            or row.instrument_id != instrument_id
            or row.previous_id != (None if previous is None else previous.id)
            or row.kind != _KINDS[type(value)]
            or row.attempt_id != value.attempt_id
            or row.request_id != (None if isinstance(value, Started) else value.request_id)
            or row.event_digest != digest
            or row.payload != value.model_dump(mode="json")
            or not _event_time(value) <= recorded <= now
            or (previous is not None and recorded < previous.recorded_at)
            or row.id
            != _chain_digest(
                instrument_id=instrument_id,
                ordinal=ordinal,
                previous_id=row.previous_id,
                event_digest=digest,
                recorded_at=recorded,
            )
        ):
            raise RecoveryRejected()
        if isinstance(value, Started):
            if (
                value.database_name != name
                or value.database_oid != oid
                or value.attempt_id in seen_attempts
                or (started is not None and _event_time(value) <= _event_time(started))
                or (rearm is not None and consumed is None)
            ):
                raise RecoveryRejected()
            _source_at_start(session, value, now=recorded)
            if consumed is not None:
                contract.validate_consumed(started, rearm, consumed, value)
                requests[rearm.request_id] = RecoveryRequestState(rearm, consumed, value, started)
            seen_attempts.add(value.attempt_id)
            started, rearm, consumed = value, None, None
        elif isinstance(value, Rearm):
            if started is None or rearm is not None or consumed is not None:
                raise RecoveryRejected()
            if value.request_id in requests:
                raise RecoveryRejected()
            rearm = contract.validate_rearm(started, value)
            requests[rearm.request_id] = RecoveryRequestState(rearm, original_started=started)
        else:
            if started is None or rearm is None or consumed is not None:
                raise RecoveryRejected()
            if (
                value.request_id != rearm.request_id
                or value.attempt_id != started.attempt_id
                or value.rearm_digest != contract.event_digest(rearm)
                or _event_time(value) < contract._moment(rearm.next_attempt_at)
            ):
                raise RecoveryRejected()
            consumed = value
        previous = row
    if consumed is not None:
        raise RecoveryRejected()
    return (
        RecoveryState(
            head_id=None if previous is None else previous.id,
            head_digest=None if previous is None else previous.id,
            ordinal=len(rows),
            started=started,
            rearm=rearm,
        ),
        requests,
    )


@contract._closed
def load_state(session, *, instrument_id=INSTRUMENT_ID, now):
    """SELECT-only complete chain admission; never locks, flushes, repairs or commits."""
    with session.no_autoflush:
        return _load(session, instrument_id=instrument_id, now=now)[0]


@contract._closed
def load_read_projection(session, *, instrument_id=INSTRUMENT_ID, now):
    """Current attempt and last registered intent from one admitted ordered chain."""
    with session.no_autoflush:
        current, requests = _load(session, instrument_id=instrument_id, now=now)
        # Insertion order is admitted per-instrument ordinal order, never an ID,
        # timestamp MAX, unverified row or a separate lookup with another view.
        latest = next(reversed(requests.values()), None)
        return ReadProjection(current, latest)


@contract._closed
def find_request_state(session, *, request_id, instrument_id=INSTRUMENT_ID, now):
    if type(request_id) is not str or re.fullmatch(r"[0-9a-f]{32}", request_id) is None:
        raise RecoveryRejected()
    with session.no_autoflush:
        return _load(session, instrument_id=instrument_id, now=now)[1].get(request_id)


def find_request(session, *, request_id, instrument_id=INSTRUMENT_ID, now):
    """The original committed permit, including after consumption or later attempts."""
    result = find_request_state(
        session, request_id=request_id, instrument_id=instrument_id, now=now
    )
    return None if result is None else result.rearm


def _expected(state, expected_head_id):
    if expected_head_id != state.head_id or (
        expected_head_id is not None
        and (type(expected_head_id) is not str or sources._HASH.fullmatch(expected_head_id) is None)
    ):
        raise RecoveryRejected()


def _append(session, value, *, state, instrument_id, now):
    if state.ordinal >= MAX_ORDINAL or _event_time(value) != now:
        raise RecoveryRejected()
    digest = contract.event_digest(value)
    fields = dict(
        instrument_id=instrument_id,
        ordinal=state.ordinal + 1,
        previous_id=state.head_id,
        event_digest=digest,
        recorded_at=now,
    )
    identifier = _chain_digest(**fields)
    session.execute(
        insert(Event).values(
            id=identifier,
            kind=_KINDS[type(value)],
            attempt_id=value.attempt_id,
            request_id=None if isinstance(value, Started) else value.request_id,
            payload=value.model_dump(mode="json"),
            **fields,
        )
    )
    return RecoveryState(head_id=identifier, head_digest=identifier, ordinal=state.ordinal + 1)


def _readback(session, expected, *, instrument_id, now):
    current = _load(session, instrument_id=instrument_id, now=now)[0]
    if current.head_id != expected.head_id or current.ordinal != expected.ordinal:
        raise RecoveryRejected()
    return current


@contract._closed
def append_started(session, *, started, expected_head_id, now, instrument_id=INSTRUMENT_ID):
    started = Started.model_validate(started)
    with session.no_autoflush:
        state, _ = _load(session, instrument_id=instrument_id, now=now)
        _expected(state, expected_head_id)
        if state.rearm is not None or _current_head(session, now=now) != started.source_head:
            raise RecoveryRejected()
        expected = _append(session, started, state=state, instrument_id=instrument_id, now=now)
        return _readback(session, expected, instrument_id=instrument_id, now=now)


@contract._closed
def append_rearm(session, *, rearm, expected_head_id, now, instrument_id=INSTRUMENT_ID):
    rearm = Rearm.model_validate(rearm)
    with session.no_autoflush:
        state, _ = _load(session, instrument_id=instrument_id, now=now)
        _expected(state, expected_head_id)
        if (
            state.started is None
            or state.rearm is not None
            or _current_head(session, now=now) != state.started.source_head
        ):
            raise RecoveryRejected()
        contract.validate_rearm(state.started, rearm)
        expected = _append(session, rearm, state=state, instrument_id=instrument_id, now=now)
        return _readback(session, expected, instrument_id=instrument_id, now=now)


@contract._closed
def append_consumed(session, *, new_started, expected_head_id, now, instrument_id=INSTRUMENT_ID):
    new_started = Started.model_validate(new_started)
    with session.no_autoflush:
        state, _ = _load(session, instrument_id=instrument_id, now=now)
        _expected(state, expected_head_id)
        if (
            state.started is None
            or state.rearm is None
            or state.ordinal > MAX_ORDINAL - 2
            or _current_head(session, now=now) != state.started.source_head
        ):
            raise RecoveryRejected()
        consumed = contract.build_consumed(state.started, state.rearm, new_started, now=now)
        intermediate = _append(session, consumed, state=state, instrument_id=instrument_id, now=now)
        expected = _append(
            session, new_started, state=intermediate, instrument_id=instrument_id, now=now
        )
        return _readback(session, expected, instrument_id=instrument_id, now=now)
