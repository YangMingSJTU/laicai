"""Short, independently owned audit connections; never borrow the application's pool."""

from contextlib import contextmanager

from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL, Engine


class AuditDatabaseUnconfirmed(RuntimeError):
    def __init__(self):
        super().__init__("ACCESS_AUDIT_DATABASE_UNCONFIRMED")


def create_audit_engine(url):
    if (
        not isinstance(url, URL)
        or url.drivername != "postgresql+psycopg"
        or url.query
        or not all(type(value) is str and value for value in (url.host, url.username, url.database))
        or type(url.port) is not int
        or not 1 <= url.port <= 65535
        or not url.password
    ):
        raise AuditDatabaseUnconfirmed()
    return create_engine(
        url,
        pool_size=1,
        max_overflow=0,
        pool_timeout=0.1,
        pool_pre_ping=False,
        hide_parameters=True,
        connect_args={
            "connect_timeout": 1,
            "options": "-c statement_timeout=500 -c lock_timeout=100 "
            "-c idle_in_transaction_session_timeout=1000",
        },
    )


@contextmanager
def owned_audit_engine(url, *, on_cleanup=None):
    """Observe actual driver close, including errors swallowed by a muted pool logger.

    The dialect belongs only to this newly constructed engine. No application's
    pool, global logging hook or concurrently used dialect is patched. SQL/lock
    budgets are not an assertion about arbitrary transport failure latency.
    """
    engine = create_audit_engine(url)
    if not isinstance(engine, Engine):
        raise AuditDatabaseUnconfirmed()
    pool, dialect = engine.pool, engine.dialect
    original = dialect.do_close
    previous = dialect.__dict__.get("do_close")
    was_owned = "do_close" in dialect.__dict__
    known, closed, disposed = {}, {}, []
    failed = False
    primary = None

    def close(connection):
        nonlocal failed
        known[id(connection)] = connection
        try:
            result = original(connection)
            if getattr(connection, "closed", None) is not True:
                failed = True
            closed[id(connection)] = connection
            return result
        except BaseException:
            failed = True
            raise

    def observed(_engine):
        disposed.append(True)

    def connected(connection, _record):
        known[id(connection)] = connection

    dialect.do_close = close
    attached = connected_attached = False
    try:
        event.listen(pool, "connect", connected)
        connected_attached = True
        event.listen(engine, "engine_disposed", observed)
        attached = True
        yield engine
    except BaseException as error:
        primary = error
        raise
    finally:
        clean = False
        try:
            returned = pool.checkedout() == 0
            engine.dispose()
            clean = (
                returned
                and pool.checkedout() == 0
                and engine.pool.checkedout() == 0
                and disposed == [True]
                and known.keys() == closed.keys()
                and not failed
            )
        except BaseException:
            clean = False
        finally:
            try:
                if attached:
                    event.remove(engine, "engine_disposed", observed)
                if connected_attached:
                    event.remove(pool, "connect", connected)
                if event.contains(engine, "engine_disposed", observed):
                    clean = False
                if event.contains(pool, "connect", connected):
                    clean = False
            except BaseException:
                clean = False
            try:
                if was_owned:
                    dialect.do_close = previous
                else:
                    del dialect.do_close
            except BaseException:
                clean = False
        if on_cleanup is not None:
            try:
                on_cleanup(clean)
            except BaseException:
                clean = False
        if primary is None and not clean:
            raise AuditDatabaseUnconfirmed() from None
