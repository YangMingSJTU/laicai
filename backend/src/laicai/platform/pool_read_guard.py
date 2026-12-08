"""Witness original synchronous pool returns without consulting global logging."""

from contextlib import contextmanager
from threading import get_ident

from sqlalchemy import event


class PoolReadUnconfirmed(RuntimeError):
    def __init__(self):
        super().__init__("POOL_READ_CLEANUP_UNCONFIRMED")


class PoolReadWitness:
    """Own only this scope's pool/thread/checkouts and their exact connection records.

    SQLAlchemy can swallow a reset exception after a successful transaction. An
    invalidation or empty checkin still exposes that outcome with logging muted.
    References are local lifecycle witnesses, never cached application facts.
    """

    def __init__(self, pool):
        self.pool = pool
        self.thread = get_ident()
        self.failed = self.installed = False
        self.checkouts = self.checkins = 0
        self.active = {}
        self.listeners = (
            ("checkout", self._checkout),
            ("reset", self._reset),
            ("invalidate", self._invalidate),
            ("soft_invalidate", self._invalidate),
            ("checkin", self._checkin),
        )

    def _owned(self, record):
        if get_ident() != self.thread:
            return None
        owned = self.active.get(id(record))
        return owned if owned is not None and owned["record"] is record else None

    def _checkout(self, connection, record, _proxy):
        if get_ident() != self.thread:
            return
        if self._owned(record) is not None:
            self.failed = True
        self.active[id(record)] = {"record": record, "connection": connection, "reset": False}
        self.checkouts += 1

    def _reset(self, connection, record, state):
        owned = self._owned(record)
        if owned is None:
            return
        if owned["connection"] is not connection or state.terminate_only:
            self.failed = True
        owned["reset"] = True

    def _invalidate(self, _connection, record, _error):
        if self._owned(record) is not None:
            self.failed = True

    def _checkin(self, connection, record):
        owned = self._owned(record)
        if owned is None:
            return
        if connection is None or owned["connection"] is not connection or not owned["reset"]:
            self.failed = True
        del self.active[id(record)]
        self.checkins += 1

    def attach(self):
        for name, callback in self.listeners:
            event.listen(self.pool, name, callback)
            if not event.contains(self.pool, name, callback):
                raise PoolReadUnconfirmed()
        self.installed = True

    def finish(self):
        confirmed = (
            self.installed
            and not self.failed
            and not self.active
            and self.checkouts > 0
            and self.checkins == self.checkouts
        )
        for name, callback in reversed(self.listeners):
            try:
                if event.contains(self.pool, name, callback):
                    event.remove(self.pool, name, callback)
                if event.contains(self.pool, name, callback):
                    confirmed = False
            except BaseException:
                confirmed = False
        return confirmed and not self.failed


@contextmanager
def pool_read_guard(engine):
    """Release success only after every original checkout returns and observers detach."""
    witness = PoolReadWitness(engine.pool)
    primary = None
    try:
        witness.attach()
        yield witness
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            confirmed = witness.finish()
        except BaseException:
            confirmed = False
        if primary is None and not confirmed:
            raise PoolReadUnconfirmed() from None
