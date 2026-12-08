"""Pool/thread/original-record isolation with actual closed QueuePool lifecycles."""

from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from sqlalchemy import event, text
from test_resume_command_pool_read import closed_engine

from laicai.platform import pool_read_guard as guard


def transaction(engine):
    with engine.connect() as connection:
        connection.execute(text("SELECT 1"))
        connection.commit()


def detached(witness):
    assert all(
        not event.contains(witness.pool, name, callback) for name, callback in witness.listeners
    )


def test_original_clean_checkouts_return_and_observers_detach_without_logger_changes():
    case = closed_engine()
    logger = getattr(case.engine.pool.logger, "logger", case.engine.pool.logger)
    handlers = tuple(logger.handlers)
    try:
        with guard.pool_read_guard(case.engine) as witness:
            transaction(case.engine)
            transaction(case.engine)
        assert witness.checkouts == witness.checkins == 2
        assert not witness.failed and not witness.active
        detached(witness)
        assert tuple(logger.handlers) == handlers
    finally:
        case.engine.dispose()


def test_unrelated_pool_failure_in_the_same_thread_does_not_poison_the_owned_pool():
    owned, other = closed_engine(), closed_engine(failing_phase="other")
    other.phase["value"] = "other"
    try:
        with guard.pool_read_guard(owned.engine) as witness:
            transaction(owned.engine)
            transaction(other.engine)
        assert ("swallowed-reset-error", "other") in other.observations
        assert witness.checkouts == witness.checkins == 1 and not witness.failed
        detached(witness)
    finally:
        owned.engine.dispose()
        other.engine.dispose()


@pytest.mark.parametrize("same_record", [False, True])
def test_other_thread_failures_on_same_pool_are_not_the_owned_checkout(same_record):
    case = closed_engine(failing_phase="other")
    connection = None
    try:
        with guard.pool_read_guard(case.engine) as witness:
            if same_record:
                transaction(case.engine)
            else:
                connection = case.engine.connect()
                connection.execute(text("SELECT 1"))
                connection.commit()
            case.phase["value"] = "other"
            with ThreadPoolExecutor(max_workers=1) as workers:
                workers.submit(transaction, case.engine).result()
            case.phase["value"] = "owner"
            if connection is not None:
                connection.close()
                connection = None
        assert ("swallowed-reset-error", "other") in case.observations
        assert witness.checkouts == witness.checkins == 1 and not witness.failed
        detached(witness)
    finally:
        if connection is not None:
            connection.close()
        case.engine.dispose()


def test_preexisting_unowned_record_in_same_thread_does_not_poison_owned_record():
    case = closed_engine(failing_phase="outside")
    outside = case.engine.connect()
    outside.execute(text("SELECT 1"))
    outside.commit()
    try:
        with guard.pool_read_guard(case.engine) as witness:
            with case.engine.connect() as owned:
                owned.execute(text("SELECT 1"))
                owned.commit()
                case.phase["value"] = "outside"
                outside.close()
                case.phase["value"] = "owner"
        assert ("swallowed-reset-error", "outside") in case.observations
        assert witness.checkouts == witness.checkins == 1 and not witness.failed
        detached(witness)
    finally:
        outside.close()
        case.engine.dispose()


@pytest.mark.parametrize("kind", ["empty", "different_connection", "missing_reset", "invalidate"])
def test_original_record_cannot_accept_an_empty_or_replaced_or_unreset_return(kind):
    witness = guard.PoolReadWitness(object())
    connection, record = object(), object()
    witness._checkout(connection, record, None)
    if kind != "missing_reset":
        witness._reset(connection, record, SimpleNamespace(terminate_only=False))
    if kind == "invalidate":
        witness._invalidate(connection, record, RuntimeError("closed synthetic failure"))
    witness._checkin(
        None if kind == "empty" else object() if kind == "different_connection" else connection,
        record,
    )
    assert witness.failed and witness.checkouts == witness.checkins == 1


def test_record_outside_original_checkout_is_ignored_even_with_empty_checkin():
    witness = guard.PoolReadWitness(object())
    connection, record, other = object(), object(), object()
    witness._checkout(connection, record, None)
    witness._reset(connection, record, SimpleNamespace(terminate_only=False))
    witness._invalidate(None, other, RuntimeError("unowned"))
    witness._checkin(None, other)
    assert not witness.failed and witness.checkins == 0
    witness._checkin(connection, record)
    assert not witness.failed and witness.checkins == 1


def test_unreturned_original_checkout_rejects_without_closing_or_disposing_it():
    case = closed_engine()
    connection = None
    try:
        with pytest.raises(guard.PoolReadUnconfirmed):
            with guard.pool_read_guard(case.engine) as witness:
                connection = case.engine.connect()
                connection.execute(text("SELECT 1"))
                connection.commit()
        assert connection.closed is False and case.engine.pool.checkedout() == 1
        detached(witness)
    finally:
        if connection is not None:
            connection.close()
        case.engine.dispose()


@pytest.mark.parametrize(
    "primary", [RuntimeError("controlled primary unknown"), KeyboardInterrupt()]
)
def test_primary_failure_survives_observer_cleanup_unknown(monkeypatch, primary):
    case = closed_engine()
    original_finish = guard.PoolReadWitness.finish

    def unconfirmed(self):
        original_finish(self)
        return False

    monkeypatch.setattr(guard.PoolReadWitness, "finish", unconfirmed)
    try:
        with pytest.raises(type(primary)) as observed:
            with guard.pool_read_guard(case.engine) as witness:
                transaction(case.engine)
                raise primary
        assert observed.value is primary
        detached(witness)
    finally:
        case.engine.dispose()


def test_partial_observer_attach_failure_removes_already_installed_callbacks(monkeypatch):
    case = closed_engine()
    original_listen = event.listen
    primary = RuntimeError("controlled attach unknown")
    captured = []

    def listen(pool, name, callback):
        captured.append((pool, name, callback))
        if name == "reset":
            raise primary
        return original_listen(pool, name, callback)

    monkeypatch.setattr(event, "listen", listen)
    try:
        with pytest.raises(RuntimeError) as observed:
            with guard.pool_read_guard(case.engine):
                pytest.fail("body cannot start after partial observer attachment")
        assert observed.value is primary
        assert all(not event.contains(pool, name, callback) for pool, name, callback in captured)
    finally:
        case.engine.dispose()
