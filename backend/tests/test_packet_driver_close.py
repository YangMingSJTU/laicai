"""Actual owned Engine/dialect after-call boundaries with closed DBAPI doubles."""

import socket
import subprocess
from types import SimpleNamespace

import pytest
from sqlalchemy import event
from sqlalchemy.dialects.postgresql.psycopg import PGDialect_psycopg
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.pool import QueuePool

from laicai.platform import packet_driver_close as close


@pytest.fixture(autouse=True)
def no_external_resources(monkeypatch):
    import psycopg

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Driver-close tests forbid external resources")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(psycopg, "connect", forbidden)


def case(*, state="closed", dialect_type=DefaultDialect):
    calls, connections = [], []
    original_error = RuntimeError("CONTROLLED_ORIGINAL_DRIVER_CLOSE")

    class DBAPI:
        def __init__(self):
            self._closed = False
            connections.append(self)

        @property
        def closed(self):
            if state == "property_error" and self._closed is True:
                raise RuntimeError("CONTROLLED_CLOSED_STATE_UNKNOWN")
            return self._closed

        def rollback(self):
            calls.append("rollback")

        def close(self):
            calls.append("driver_enter")
            if state == "raise":
                raise original_error
            self._closed = {
                "closed": True,
                "false": False,
                "truthy": 1,
                "missing": None,
                "property_error": True,
            }[state]
            calls.append("driver_return")

    if dialect_type is PGDialect_psycopg:
        import psycopg

        dbapi = psycopg
    else:
        dbapi = SimpleNamespace(Error=Exception, paramstyle="named")
    dialect = dialect_type(dbapi=dbapi)
    pool = QueuePool(DBAPI, pool_size=1, max_overflow=0, dialect=dialect)
    engine = Engine(pool, dialect, make_url("postgresql+psycopg://unconnected/test_closed_pool"))
    return SimpleNamespace(
        engine=engine,
        pool=pool,
        dialect=dialect,
        connections=connections,
        calls=calls,
        error=original_error,
    )


def borrow_and_return(value):
    with value.engine.connect():
        pass


def restored(witness):
    assert all(
        not event.contains(target, name, callback) for target, name, callback in witness.listeners
    )
    for name, row in witness.slots.items():
        assert (name in witness.dialect.__dict__) == row["owned"]
        if row["owned"]:
            assert witness.dialect.__dict__[name] is row["previous"]
        assert close._same_callable(getattr(witness.dialect, name), row["original"])


@pytest.mark.parametrize("own_slot", [False, True])
def test_actual_close_return_and_true_driver_state_restore_exact_instance_slots(own_slot):
    value = case()
    if own_slot:
        value.dialect.do_close = lambda connection: connection.close()
        value.dialect.do_terminate = lambda connection: value.dialect.do_close(connection)
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    borrow_and_return(value)
    value.engine.dispose()
    assert witness.finish() is True
    assert value.calls.count("driver_enter") == value.calls.count("driver_return") == 1
    assert len(witness.known) == len(witness.closed) == 1 and witness.inflight == 0
    restored(witness)


def test_sync_psycopg_terminate_reenters_close_without_double_counting_connection():
    value = case(dialect_type=PGDialect_psycopg)
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    with value.engine.connect() as connection:
        connection.invalidate()
    value.engine.dispose()
    assert witness.finish() is True
    assert value.calls.count("driver_enter") == value.calls.count("driver_return") == 1
    assert len(witness.known) == len(witness.closed) == 1 and witness.inflight == 0
    restored(witness)


@pytest.mark.parametrize("state", ["false", "truthy", "missing", "property_error", "raise"])
def test_before_close_and_disposed_events_do_not_replace_actual_aftercall_proof(state):
    value = case(state=state)
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    borrow_and_return(value)
    value.engine.dispose()
    assert witness.finish() is False
    assert value.calls.count("driver_enter") == 1
    assert value.calls.count("driver_return") == (0 if state == "raise" else 1)
    restored(witness)


def test_wrapper_preserves_original_driver_exception_object_and_traceback():
    value = case(state="raise")
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    with value.engine.connect():
        with pytest.raises(RuntimeError) as caught:
            value.dialect.do_close(value.connections[0])
        assert caught.value is value.error and value.error.__traceback__ is not None
    value.engine.dispose()
    assert witness.finish() is False
    restored(witness)


@pytest.mark.parametrize("after_set", [False, True])
def test_partial_instance_wrapper_install_restores_every_owned_slot(after_set):
    class Dialect(DefaultDialect):
        fail_install = False

        def __setattr__(self, name, value):
            fail = self.fail_install and name == "do_terminate" and callable(value)
            if fail and not after_set:
                raise RuntimeError("CONTROLLED_PARTIAL_INSTALL")
            super().__setattr__(name, value)
            if fail:
                raise RuntimeError("CONTROLLED_PARTIAL_INSTALL")

    value = case(dialect_type=Dialect)
    value.dialect.fail_install = True
    witness = close.PacketDriverCloseWitness(value.engine)
    with pytest.raises(RuntimeError):
        witness.attach()
    value.dialect.fail_install = False
    value.engine.dispose()
    assert witness.finish() is False
    restored(witness)


def test_partial_listener_install_is_removed_without_connecting(monkeypatch):
    value = case()
    witness = close.PacketDriverCloseWitness(value.engine)
    original = event.listen

    def fail_after_install(target, name, callback):
        original(target, name, callback)
        if name == "engine_disposed":
            raise RuntimeError("CONTROLLED_PARTIAL_LISTENER")

    monkeypatch.setattr(event, "listen", fail_after_install)
    with pytest.raises(RuntimeError):
        witness.attach()
    value.engine.dispose()
    assert witness.finish() is False and value.connections == []
    restored(witness)


@pytest.mark.parametrize("failure", ["noop", "raise_after_remove"])
def test_listener_detach_unknown_refuses_success_and_restores_slots(monkeypatch, failure):
    value = case()
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    borrow_and_return(value)
    value.engine.dispose()
    original = event.remove

    def unknown(target, name, callback):
        if name != "connect" or failure != "noop":
            original(target, name, callback)
        if name == "connect" and failure == "raise_after_remove":
            raise RuntimeError("CONTROLLED_DETACH_UNKNOWN")

    monkeypatch.setattr(event, "remove", unknown)
    assert witness.finish() is False
    for target, name, callback in witness.listeners:
        if event.contains(target, name, callback):
            original(target, name, callback)
    restored(witness)


@pytest.mark.parametrize("kind", ["slot", "dialect", "pool"])
def test_identity_change_is_unknown_without_overwriting_foreign_slot(kind):
    value = case()
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    borrow_and_return(value)
    value.engine.dispose()

    def foreign(connection):
        return connection.close()

    if kind == "slot":
        value.dialect.do_close = foreign
    if kind == "dialect":
        value.engine.dialect = DefaultDialect()
    if kind == "pool":
        value.engine.pool = None
    assert witness.finish() is False
    assert all(
        not event.contains(target, name, callback) for target, name, callback in witness.listeners
    )
    if kind == "slot":
        assert value.dialect.do_close is foreign


def test_new_pool_borrowed_during_disposed_callback_cannot_pass():
    value = case()
    borrowed = []

    def borrow_new_pool(engine):
        borrowed.append(engine.pool.connect())

    event.listen(value.engine, "engine_disposed", borrow_new_pool)
    witness = close.PacketDriverCloseWitness(value.engine)
    try:
        witness.attach()
        borrow_and_return(value)
        value.engine.dispose()
        assert value.engine.pool.checkedout() == 1
        assert witness.finish() is False
        restored(witness)
    finally:
        event.remove(value.engine, "engine_disposed", borrow_new_pool)
        for connection in borrowed:
            connection.close()
        value.engine.dispose()


@pytest.mark.parametrize("original", [KeyboardInterrupt(), SystemExit(7)])
def test_first_finish_interrupt_survives_after_remaining_detach_and_slot_restore(
    monkeypatch, original
):
    value = case()
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    borrow_and_return(value)
    value.engine.dispose()
    remove = event.remove

    def interrupted(target, name, callback):
        remove(target, name, callback)
        if name == "engine_disposed":
            raise original

    monkeypatch.setattr(event, "remove", interrupted)
    with pytest.raises(type(original)) as caught:
        witness.finish()
    assert caught.value is original
    restored(witness)


def test_recreated_pool_has_no_old_callbacks_after_finish_and_original_methods_run():
    value = case()
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    borrow_and_return(value)
    value.engine.dispose()
    assert witness.finish() is True
    known, closed, replacements = (
        dict(witness.known),
        dict(witness.closed),
        list(witness.replacements),
    )
    restored(witness)
    borrow_and_return(value)
    value.engine.dispose()
    assert witness.known == known and witness.closed == closed
    assert witness.replacements == replacements
    assert value.calls.count("driver_enter") == value.calls.count("driver_return") == 2
    restored(witness)


@pytest.mark.parametrize("owned_slot", [False, True])
def test_actual_slot_restore_failure_refuses_success_after_other_cleanup(owned_slot):
    class Dialect(DefaultDialect):
        fail_restore = False
        original_slot = None

        def __setattr__(self, name, value):
            if self.fail_restore and name == "do_close" and value is self.original_slot:
                raise RuntimeError("CONTROLLED_INSTANCE_RESTORE_UNKNOWN")
            super().__setattr__(name, value)

        def __delattr__(self, name):
            if self.fail_restore and name == "do_close":
                raise RuntimeError("CONTROLLED_INSTANCE_DELETE_UNKNOWN")
            super().__delattr__(name)

    value = case(dialect_type=Dialect)
    if owned_slot:

        def original(connection):
            return connection.close()

        value.dialect.do_close = original
        value.dialect.original_slot = original
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    borrow_and_return(value)
    value.engine.dispose()
    value.dialect.fail_restore = True
    try:
        assert witness.finish() is False
        assert "do_terminate" not in value.dialect.__dict__
        assert value.dialect.__dict__["do_close"] is witness.slots["do_close"]["wrapper"]
        assert all(
            not event.contains(target, name, callback)
            for target, name, callback in witness.listeners
        )
    finally:
        value.dialect.fail_restore = False
        if owned_slot:
            value.dialect.do_close = value.dialect.original_slot
        else:
            del value.dialect.do_close


def test_a_different_driver_connection_cannot_adopt_an_original_connection_identity():
    value = case()
    other = case()
    witness = close.PacketDriverCloseWitness(value.engine)
    witness.attach()
    borrow_and_return(value)
    with other.engine.connect():
        foreign = other.connections[0]
        value.dialect.do_close(foreign)
    value.engine.dispose()
    other.engine.dispose()
    assert foreign.closed is True and witness.finish() is False
    assert len(witness.known) == len(witness.closed) == 1
    restored(witness)
