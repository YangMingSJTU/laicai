"""Local recovery protocol. CLI owns configuration gates; callers own no history edits.

Only a fresh exclusive open of the original lifetime guard permits a future
attempt. Preview/apply never collect, alter the three refresh keys or clear a
parent quarantine. Result is a read of committed intent, not current readiness.
"""

import os
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.market import fund_cash_recovery_contract as contract
from laicai.market import fund_cash_recovery_store as store
from laicai.market import fund_cash_sources as sources
from laicai.market.fund_cash_recovery_contract import RecoveryRejected
from laicai.market.fund_cash_refresh_contract import utc_time
from laicai.market.providers import _fund_cash_process_guard as guards
from laicai.platform.health import database_health

_RETAINED = []


class RecoveryUnconfirmed(ConnectionError):
    code = "FUND_CASH_RECOVERY_UNCONFIRMED"

    def __init__(self):
        self.code = type(self).code
        super().__init__(self.code)


def _close_owned(cleanups):
    """Close every own reference; never downgrade a primary unknown outcome."""
    original, failure = sys.exception(), None
    for close in cleanups:
        if close is not None:
            try:
                if close() is False:
                    raise RecoveryUnconfirmed()
            except BaseException as error:
                _RETAINED.append((close, error))
                if failure is None:
                    failure = error
    if failure is not None:
        if original is not None and (
            not isinstance(original, (RecoveryRejected, guards.GuardRejected))
            or (
                isinstance(original, guards.GuardRejected)
                and original.code is guards.GuardCode.CLEANUP_UNCONFIRMED
            )
        ):
            raise original from None
        # Even a previously known rejection cannot establish cleanup/COMMIT.
        raise RecoveryUnconfirmed() from None


def utc_now():
    return datetime.now(UTC)


def guard_directory(*, create=False):
    """Stable local state, independent of cwd. Missing old tokens are never rebuilt."""
    configured = os.environ.get("LAICAI_FUND_CASH_GUARD_DIR")
    root = (
        Path(configured)
        if configured is not None
        else Path(__file__).absolute().parents[4] / ".local" / "fund-cash-guards"
    )
    if not root.is_absolute() or (configured is not None and not configured.strip()):
        raise RecoveryRejected()
    if create:
        root.mkdir(parents=True, exist_ok=True)
    return root


def _database(session):
    name, oid = session.execute(
        text("SELECT current_database(), oid FROM pg_database WHERE datname=current_database()")
    ).one()
    if name != session.get_bind().engine.url.database or type(oid) is not int:
        raise RecoveryRejected()
    return name, oid


def _head(session, now):
    current = sources.load_source(session, sources.INSTRUMENT_ID, now=now)
    if current is None:
        return None
    return contract.SourceHead(
        snapshot_id=current.snapshot.id,
        receipt_id=current.receipt.id,
        ordinal=current.receipt.ordinal,
    )


def _state(session, *, now):
    state = store.load_state(session, instrument_id=sources.INSTRUMENT_ID, now=now)
    name, oid = _database(session)
    if state.started is not None and (
        state.started.database_name != name or state.started.database_oid != oid
    ):
        raise RecoveryRejected()
    return state, name, oid


def _context(session, record, state, *, now, proof):
    if state.started is None:
        raise RecoveryRejected()
    name, oid = _database(session)
    return dict(
        database_name=name,
        database_oid=oid,
        source_head=_head(session, now),
        guard=proof.anchor(),
        guard_confirmed_exclusive=True,
        now=now,
        has_rearm=state.rearm is not None,
        has_consumed=state.consumed is not None,
    )


def _parent_ready():
    # This is deliberately before consume/new-pending writes. The original
    # exception/handle is never reset by granting or consuming a permit.
    from laicai.market.providers import sse_fund_cash_collection as source

    if source._QUARANTINE is not None:
        raise source._QUARANTINE[2]


@dataclass
class PreparedAttempt:
    status: str | None = None
    guard: object = None
    proof: object = None

    def close(self):
        _close_owned(held.close for held in (self.proof, self.guard) if held is not None)


def prepare_attempt(session, previous, record, *, now):
    """Append attempt under caller's lease/catalog lock, held through its COMMIT.

    Caller writes the new three-key record in the same transaction and closes
    the returned references only after collection/exit or the rejected commit.
    """
    _parent_ready()
    state, name, oid = _state(session, now=now)
    if state.started is not None and (
        previous is None or state.started.attempt_at != previous.attempt.isoformat()
    ):
        raise RecoveryRejected()
    prepared = PreparedAttempt()
    try:
        if previous is not None and previous.outcome == "in_progress":
            if state.started is None or state.rearm is None or state.consumed is not None:
                return PreparedAttempt(status="unconfirmed")
            prepared.proof = guards.probe_guard(
                guard_directory(), state.started.guard.model_dump(mode="json")
            )
            if not contract.consume_gate(
                previous,
                state.started,
                state.rearm,
                parent_quarantined=False,
                **_context(session, previous, state, now=now, proof=prepared.proof),
            ):
                prepared.close()
                return PreparedAttempt(status="not_due")
        attempt_id = uuid4().hex
        prepared.guard = guards.create_guard(guard_directory(create=True), attempt_id)
        started = contract.build_started(
            record,
            attempt_id=attempt_id,
            database_name=name,
            database_oid=oid,
            source_head=_head(session, now),
            guard=prepared.guard.anchor(),
        )
        arguments = dict(
            instrument_id=sources.INSTRUMENT_ID,
            expected_head_id=state.head_id,
            now=now,
        )
        if prepared.proof is not None:
            store.append_consumed(session, new_started=started, **arguments)
        else:
            store.append_started(session, started=started, **arguments)
        return prepared
    except BaseException:
        prepared.close()
        raise


def _operate(engine, *, action, now, token=None, request_id=None):
    # Import here to keep the refresh/recovery dependency acyclic at import.
    from laicai.market import fund_cash_refresh as refresh

    utc_time(now)
    if database_health(engine).status != "ready":
        raise RecoveryRejected()
    connection, lease, proof = engine.connect(), None, None
    try:
        lease = refresh._Lease(connection, engine.url.database)
        if not lease.acquire():
            return {"status": "busy"}
        with connection.begin():
            lease.assert_owned()
            connection.execute(text("SET LOCAL lock_timeout='3s'"))
            connection.execute(text("SET LOCAL statement_timeout='8s'"))
            with Session(connection, autoflush=False) as session, session.begin():
                refresh._catalog(session, locked=True)
                checked = utc_time(utc_now())
                if checked < now:
                    raise RecoveryRejected()
                record = refresh._validated_state(session, checked_at=checked)
                state, _, _ = _state(session, now=checked)
                if record is None or state.started is None:
                    raise RecoveryRejected()
                proof = guards.probe_guard(
                    guard_directory(), state.started.guard.model_dump(mode="json")
                )
                checked = utc_time(utc_now())  # Never spend the token's TTL waiting for locks/IO.
                if checked < now:
                    raise RecoveryRejected()
                context = _context(session, record, state, now=checked, proof=proof)
                admitted_at = utc_time(utc_now())
                if admitted_at < checked:
                    raise RecoveryRejected()
                context["now"] = admitted_at
                if action == "preview":
                    value = contract.preview(record, state.started, **context)
                    output = {"status": "preview", "preview": value.model_dump(mode="json")}
                else:
                    value = contract.apply(
                        token, record, state.started, request_id=request_id, **context
                    )
                    store.append_rearm(
                        session,
                        instrument_id=sources.INSTRUMENT_ID,
                        rearm=value,
                        expected_head_id=state.head_id,
                        now=admitted_at,
                    )
                    output = {"status": "rearmed", "rearm": value.model_dump(mode="json")}
            lease.assert_owned()
        # The result is only returned after the transaction context confirmed COMMIT.
        return output
    finally:
        _close_owned(
            (
                proof.close if proof is not None else None,
                lease.close if lease is not None else None,
                connection.close,
            )
        )


def preview(engine, *, now):
    return _operate(engine, action="preview", now=now)


def apply(engine, *, token, request_id, now):
    return _operate(engine, action="apply", token=token, request_id=request_id, now=now)


def result(engine, *, request_id, now):
    """Read one original request in RR/READ ONLY, without OS proof or source IO."""
    utc_time(now)
    if database_health(engine).status != "ready":
        raise RecoveryRejected()
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(connection, autoflush=False) as session:
                _state(session, now=now)
                value = store.find_request(
                    session,
                    instrument_id=sources.INSTRUMENT_ID,
                    request_id=request_id,
                    now=now,
                )
                return (
                    {"status": "not_found"}
                    if value is None
                    else {"status": "rearmed", "rearm": value.model_dump(mode="json")}
                )
