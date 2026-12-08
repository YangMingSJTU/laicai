"""Session-lock lifecycle with a fake DBAPI connection; no PostgreSQL access."""

from types import SimpleNamespace

import pytest

from laicai.platform import worker_presence as module
from laicai.platform.worker_guard import WorkerRejected


class Driver:
    def __init__(self):
        self.autocommit = False
        self.closed = False
        self.broken = False
        self.pid = 321
        self.database = "laicai_test_presence"
        self.acquired = (True,)
        self.owned = True
        self.unlocked = (True,)
        self.queries = []
        self.fail = None

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, sql, args=None):
        if self.fail and self.fail in sql:
            raise RuntimeError("postgresql://SECRET@private-host/raw")
        self.queries.append((sql, args))
        if "pg_try_advisory_lock" in sql:
            self.result = self.acquired
        elif "pg_advisory_unlock" in sql:
            self.result = self.unlocked
        elif "pg_locks" in sql:
            self.result = (self.pid, self.database, self.owned)
        else:
            self.result = (self.pid, self.database)

    def fetchone(self):
        return self.result

    def close(self):
        self.closed = True


class Raw:
    def __init__(self, driver):
        self.driver_connection = driver
        self.closed = False
        self.invalidated = False

    def close(self):
        self.closed = True

    def invalidate(self):
        self.invalidated = True
        self.driver_connection.close()


@pytest.fixture
def setup():
    driver = Driver()
    raw = Raw(driver)
    calls = []

    def connect():
        calls.append("connect")
        return raw

    engine = SimpleNamespace(raw_connection=connect, url=SimpleNamespace(database=driver.database))
    return SimpleNamespace(driver=driver, raw=raw, engine=engine, calls=calls)


def test_exclusive_session_is_held_and_original_pool_autocommit_restored(setup):
    with module.WorkerPresence(setup.engine) as presence:
        assert setup.driver.autocommit is True
        assert presence.backend_pid == 321 and presence.database == setup.driver.database
        for _ in range(3):
            presence.assert_owned()
        assert not setup.raw.closed
        assert setup.calls == ["connect"]
    assert setup.raw.closed and not setup.raw.invalidated
    assert setup.driver.autocommit is False
    assert setup.driver.queries[-1] == ("SELECT pg_advisory_unlock(%s, %s)", module.LOCK_KEY)
    assert all("pg_advisory_xact_lock" not in sql for sql, _ in setup.driver.queries)
    assert all(sql.startswith("SELECT ") for sql, _ in setup.driver.queries)


def test_second_owner_rejected_immediately_without_unlocking_first(setup):
    setup.driver.acquired = (False,)
    with pytest.raises(WorkerRejected, match="^WORKER_INSTANCE_CONFLICT$"):
        with module.WorkerPresence(setup.engine):
            pytest.fail("must not enter")
    assert setup.raw.closed and not setup.raw.invalidated
    assert not any("pg_advisory_unlock" in sql for sql, _ in setup.driver.queries)


@pytest.mark.parametrize("acquired", [None, (), (None,), (1,), ("true",), (True, False)])
def test_ambiguous_lock_result_is_not_ownership(setup, acquired):
    setup.driver.acquired = acquired
    with pytest.raises(WorkerRejected, match="^WORKER_PRESENCE_UNAVAILABLE$"):
        module.WorkerPresence(setup.engine).__enter__()
    assert setup.raw.closed and setup.raw.invalidated


@pytest.mark.parametrize("field,value", [("pid", 0), ("pid", True), ("database", "other")])
def test_database_and_backend_identity_are_verified_before_acquisition(setup, field, value):
    setattr(setup.driver, field, value)
    with pytest.raises(WorkerRejected, match="^WORKER_DATABASE_IDENTITY_MISMATCH$"):
        module.WorkerPresence(setup.engine).__enter__()
    assert not any("pg_try_advisory_lock" in sql for sql, _ in setup.driver.queries)
    assert setup.raw.closed


@pytest.mark.parametrize(
    "field,value",
    [
        ("pid", 322),
        ("database", "other"),
        ("owned", False),
        ("closed", True),
        ("broken", True),
        ("autocommit", False),
    ],
)
def test_lost_or_replaced_session_is_fatal_and_never_reconnected(setup, field, value):
    presence = module.WorkerPresence(setup.engine).__enter__()
    setattr(setup.driver, field, value)
    with pytest.raises(WorkerRejected, match="^WORKER_PRESENCE_LOST$"):
        presence.assert_owned()
    assert setup.calls == ["connect"]
    presence.close()


def test_pool_driver_replacement_cannot_resurrect_the_owner(setup):
    presence = module.WorkerPresence(setup.engine).__enter__()
    setup.raw.driver_connection = Driver()
    with pytest.raises(WorkerRejected, match="^WORKER_PRESENCE_LOST$"):
        presence.assert_owned()
    assert setup.calls == ["connect"]
    presence.close(discard=True)
    assert setup.driver.closed


@pytest.mark.parametrize("point", ["current_database", "pg_try_advisory_lock", "pg_locks"])
def test_acquisition_failure_is_static_and_discards_uncertain_session(setup, point, caplog):
    setup.driver.fail = point
    with pytest.raises(WorkerRejected) as error:
        module.WorkerPresence(setup.engine).__enter__()
    assert str(error.value) in {"WORKER_PRESENCE_UNAVAILABLE", "WORKER_PRESENCE_LOST"}
    assert setup.raw.closed
    assert "SECRET" not in str(error.value) + caplog.text
    assert "private-host" not in str(error.value) + caplog.text


def test_live_probe_failure_is_static_without_new_connection(setup):
    presence = module.WorkerPresence(setup.engine).__enter__()
    setup.driver.fail = "pg_locks"
    with pytest.raises(WorkerRejected, match="^WORKER_PRESENCE_LOST$") as error:
        presence.assert_owned()
    assert "SECRET" not in str(error.value) and error.value.__suppress_context__
    assert setup.calls == ["connect"]
    presence.close()


@pytest.mark.parametrize("failure", ["false", "exception"])
def test_unlock_failure_discards_session_instead_of_pooling_a_lock(setup, failure, caplog):
    presence = module.WorkerPresence(setup.engine).__enter__()
    if failure == "false":
        setup.driver.unlocked = (False,)
    else:
        setup.driver.fail = "pg_advisory_unlock"
    presence.close()
    presence.close()
    assert setup.raw.invalidated and setup.raw.closed and setup.driver.closed
    assert "SECRET" not in caplog.text and "private-host" not in caplog.text


def test_context_exception_still_releases_session(setup):
    with pytest.raises(RuntimeError, match="application"):
        with module.WorkerPresence(setup.engine):
            raise RuntimeError("application")
    assert setup.raw.closed and not setup.raw.invalidated
