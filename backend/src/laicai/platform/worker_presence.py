"""A live PostgreSQL session, not an expiring timestamp, owns the Worker."""

import logging
from uuid import uuid4

from laicai.platform.worker_guard import WorkerRejected

LOCK_KEY = (91816, 20261016)
_IDENTITY = "SELECT pg_backend_pid(), current_database()"
_OWNED = (
    "SELECT pg_backend_pid(), current_database(), EXISTS ("
    "SELECT 1 FROM pg_locks WHERE locktype = 'advisory' "
    "AND pid = pg_backend_pid() AND classid = %s AND objid = %s "
    "AND objsubid = 2 AND mode = 'ExclusiveLock' AND granted)"
)


class WorkerPresence:
    """Hold one raw autocommit connection until all Worker activity has stopped.

    Never ask the pool for a replacement after acquisition. A dead or replaced
    session is a fatal fence, even if another connection could reach PostgreSQL.
    """

    def __init__(self, engine):
        self.engine = engine
        self.database = None
        self.backend_pid = None
        self._raw = None
        self._driver = None
        self._locked = False
        self._autocommit = None
        self.instance_id = str(uuid4())
        self.release_confirmed = False

    def __enter__(self):
        if self._raw is not None:
            raise WorkerRejected("WORKER_PRESENCE_UNAVAILABLE")
        try:
            self._raw = self.engine.raw_connection()
            self._driver = self._raw.driver_connection
            self._autocommit = self._driver.autocommit
            self._driver.autocommit = True
            with self._driver.cursor() as cursor:
                cursor.execute(_IDENTITY)
                row = cursor.fetchone()
                if (
                    not isinstance(row, tuple)
                    or len(row) != 2
                    or type(row[0]) is not int
                    or row[0] <= 0
                    or type(row[1]) is not str
                    or row[1] != self.engine.url.database
                ):
                    raise WorkerRejected("WORKER_DATABASE_IDENTITY_MISMATCH")
                self.backend_pid, self.database = row
                cursor.execute("SELECT pg_try_advisory_lock(%s, %s)", LOCK_KEY)
                acquired = cursor.fetchone()
                if not (
                    isinstance(acquired, tuple)
                    and acquired == (True,)
                    and type(acquired[0]) is bool
                ):
                    if (
                        isinstance(acquired, tuple)
                        and acquired == (False,)
                        and type(acquired[0]) is bool
                    ):
                        raise WorkerRejected("WORKER_INSTANCE_CONFLICT")
                    self.close(discard=True)
                    raise WorkerRejected("WORKER_PRESENCE_UNAVAILABLE")
                self._locked = True
            self.assert_owned()
            return self
        except WorkerRejected:
            self.close()
            raise
        except Exception:
            # A failed acquisition may have reached the server. Discard rather
            # than return a potentially locked session to the connection pool.
            self.close(discard=True)
            raise WorkerRejected("WORKER_PRESENCE_UNAVAILABLE") from None

    def assert_owned(self):
        try:
            if (
                not self._locked
                or self._raw is None
                or self._raw.driver_connection is not self._driver
                or self._driver.closed
                or self._driver.broken
                or not self._driver.autocommit
            ):
                raise WorkerRejected("WORKER_PRESENCE_LOST")
            with self._driver.cursor() as cursor:
                cursor.execute(_OWNED, LOCK_KEY)
                row = cursor.fetchone()
            if (
                not isinstance(row, tuple)
                or len(row) != 3
                or type(row[0]) is not int
                or type(row[2]) is not bool
                or row != (self.backend_pid, self.database, True)
            ):
                raise WorkerRejected("WORKER_PRESENCE_LOST")
        except WorkerRejected:
            raise
        except Exception:
            raise WorkerRejected("WORKER_PRESENCE_LOST") from None

    def close(self, *, discard=False):
        raw, driver, locked = self._raw, self._driver, self._locked
        autocommit = self._autocommit
        self._raw = self._driver = None
        self._autocommit = None
        self._locked = False
        if raw is None:
            return
        if locked and not discard:
            try:
                with driver.cursor() as cursor:
                    cursor.execute("SELECT pg_advisory_unlock(%s, %s)", LOCK_KEY)
                    if cursor.fetchone() != (True,):
                        discard = True
            except Exception:
                discard = True
        if not discard:
            try:
                driver.autocommit = autocommit
            except Exception:
                discard = True
        if discard:
            try:
                raw.invalidate()
            except Exception:
                pass
            # Close the originally held driver as well: a substituted pool
            # wrapper must never leave its old session/lock behind.
            try:
                driver.close()
            except Exception:
                pass
            logging.getLogger(__name__).warning("Worker presence session discarded")
        try:
            raw.close()
        except Exception:
            logging.getLogger(__name__).warning("Worker presence cleanup unavailable")

    def close_confirmed(self):
        """Release this original lock and physically close its session, or refuse.

        The warning-only recovery close remains available to failed acquisition
        paths; it cannot serve as a successful lifecycle checkpoint.
        """
        raw, driver = self._raw, self._driver
        try:
            self.assert_owned()
            with driver.cursor() as cursor:
                cursor.execute("SELECT pg_advisory_unlock(%s, %s)", LOCK_KEY)
                result = cursor.fetchone()
                if result != (True,) or type(result[0]) is not bool:
                    raise ValueError
            driver.autocommit = self._autocommit
            raw.invalidate()
            driver.close()
            if driver.closed is not True:
                raise ValueError
            raw.close()
        except BaseException:
            # Still attempt all original-resource cleanup without replacing an
            # uncertain result with a warning or a later successful operation.
            for resource, method in ((raw, "invalidate"), (driver, "close"), (raw, "close")):
                try:
                    if resource is not None:
                        getattr(resource, method)()
                except BaseException:
                    pass
            raise WorkerRejected("WORKER_PRESENCE_CLEANUP_UNCONFIRMED") from None
        finally:
            self._raw = self._driver = self._autocommit = None
            self._locked = False
        self.release_confirmed = True

    def __exit__(self, *_):
        self.close()
