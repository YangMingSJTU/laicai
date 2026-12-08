"""After-call close proof for one newly owned synchronous packet-reader engine.

No shared/global dialect, driver, logging or SQLAlchemy implementation changes.
The caller still owns transaction/connection exit and its original disposal.
Driver ``closed`` is driver-state evidence, not an independent TCP/transport proof.
"""

from threading import get_ident

from sqlalchemy import event
from sqlalchemy.engine import Engine


class PacketDriverCloseUnconfirmed(RuntimeError):
    def __init__(self):
        super().__init__("PACKET_DRIVER_CLOSE_UNCONFIRMED")


def _require(value):
    if not value:
        raise PacketDriverCloseUnconfirmed()


def _same_callable(actual, expected):
    owner = getattr(expected, "__self__", None)
    function = getattr(expected, "__func__", None)
    if owner is not None and function is not None:
        return (
            getattr(actual, "__self__", None) is owner
            and getattr(actual, "__func__", None) is function
        )
    return actual is expected


class PacketDriverCloseWitness:
    """Never infer a driver return from before-call close or disposed events."""

    def __init__(self, engine):
        _require(isinstance(engine, Engine))
        self.engine, self.pool, self.dialect = engine, engine.pool, engine.dialect
        _require(self.pool._dialect is self.dialect and self.dialect.is_async is False)
        self.thread = get_ident()
        self.known, self.closed, self.slots, self.replacements = {}, {}, {}, []
        self.failed = self.started = self.installed = self.finished = False
        self.inflight = 0
        self.listeners = (
            (self.pool, "connect", self._connected),
            (engine, "engine_disposed", self._disposed),
        )

    def _connected(self, connection, _record):
        if get_ident() != self.thread or connection is None:
            self.failed = True
        original = self.known.get(id(connection))
        if original is not None and original is not connection:
            self.failed = True
        self.known[id(connection)] = connection

    def _disposed(self, engine):
        if engine is not self.engine or get_ident() != self.thread:
            self.failed = True
        self.replacements.append(engine.pool)

    def _identity(self):
        return (
            self.engine.dialect is self.dialect
            and self.pool._dialect is self.dialect
            and get_ident() == self.thread
            and all(
                self.dialect.__dict__.get(name) is row["wrapper"]
                for name, row in self.slots.items()
            )
        )

    def _close(self, original, connection):
        self.inflight += 1
        try:
            if (
                not self.installed
                or not self._identity()
                or self.engine.pool is not self.pool
                or self.known.get(id(connection)) is not connection
            ):
                self.failed = True
            result = original(connection)
            if (
                not self._identity()
                or self.known.get(id(connection)) is not connection
                or getattr(connection, "closed", None) is not True
            ):
                self.failed = True
            else:
                # do_terminate may call the wrapped do_close for the same object.
                self.closed[id(connection)] = connection
            return result
        except BaseException:
            self.failed = True
            raise
        finally:
            self.inflight -= 1

    def attach(self):
        _require(not self.started)
        self.started = True
        _require(self.engine.pool is self.pool and self.pool.checkedout() == 0)
        for name in ("do_close", "do_terminate"):
            original = getattr(self.dialect, name)
            _require(callable(original))

            def close(connection, _original=original):
                return self._close(_original, connection)

            row = {
                "owned": name in self.dialect.__dict__,
                "previous": self.dialect.__dict__.get(name),
                "original": original,
                "wrapper": close,
            }
            # Record before setattr/listen so a partial installation can unwind.
            self.slots[name] = row
            setattr(self.dialect, name, close)
            _require(self.dialect.__dict__.get(name) is close)
        for target, name, callback in self.listeners:
            event.listen(target, name, callback)
            _require(event.contains(target, name, callback))
        self.installed = True

    def finish(self):
        interrupt = None
        try:
            clean = (
                self.installed
                and not self.finished
                and not self.failed
                and self.inflight == 0
                and self._identity()
                and bool(self.known)
                and self.known.keys() == self.closed.keys()
                and all(self.closed[key] is value for key, value in self.known.items())
                and len(self.replacements) == 1
                and self.engine.pool is self.replacements[0]
                and self.engine.pool is not self.pool
                and self.engine.pool._dialect is self.dialect
                and self.pool.checkedout() == 0
                and self.engine.pool.checkedout() == 0
            )
        except BaseException as error:
            clean = False
            if not isinstance(error, Exception):
                interrupt = error
        self.finished = True
        try:
            clean = clean and all(
                getattr(value, "closed", None) is True for value in self.known.values()
            )
        except BaseException as error:
            clean = False
            if not isinstance(error, Exception):
                interrupt = error
        for target, name, callback in reversed(self.listeners):
            try:
                if event.contains(target, name, callback):
                    event.remove(target, name, callback)
                if event.contains(target, name, callback):
                    clean = False
            except BaseException as error:
                clean = False
                if interrupt is None and not isinstance(error, Exception):
                    interrupt = error
        for name, row in reversed(tuple(self.slots.items())):
            try:
                if self.dialect.__dict__.get(name) is not row["wrapper"]:
                    clean = False
                    continue
                if row["owned"]:
                    setattr(self.dialect, name, row["previous"])
                else:
                    delattr(self.dialect, name)
                if (name in self.dialect.__dict__) != row["owned"]:
                    clean = False
                if row["owned"] and self.dialect.__dict__.get(name) is not row["previous"]:
                    clean = False
                if not _same_callable(getattr(self.dialect, name), row["original"]):
                    clean = False
            except BaseException as error:
                clean = False
                if interrupt is None and not isinstance(error, Exception):
                    interrupt = error
        if interrupt is not None:
            raise interrupt
        return clean and not self.failed
