"""Real closed QueuePool driver-close witnesses, without a database or logger assumptions."""

import logging
from types import SimpleNamespace

import pytest
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.pool import QueuePool

from laicai.platform import bounded_audit_database as database

URL = make_url("postgresql+psycopg://laicai:closed-synthetic@127.0.0.1:15432/laicai_test_closed")


def closed_engine(*, close_error=False):
    connections = []

    class DBAPI:
        closed = False

        def __init__(self):
            connections.append(self)

        def commit(self):
            pass

        def rollback(self):
            pass

        def close(self):
            self.closed = True
            if close_error:
                raise RuntimeError("PRIVATE_SYNTHETIC_CLOSE_DETAIL")

    dialect = DefaultDialect(dbapi=SimpleNamespace(Error=Exception, paramstyle="named"))
    engine = Engine(QueuePool(DBAPI, pool_size=1, max_overflow=0, dialect=dialect), dialect, URL)
    return engine, connections


@pytest.mark.parametrize("muted", ["none", "logger", "global"])
@pytest.mark.parametrize("close_error", [False, True])
def test_private_original_close_must_return_cleanly_even_when_logging_is_disabled(
    monkeypatch, muted, close_error
):
    engine, connections = closed_engine(close_error=close_error)
    monkeypatch.setattr(database, "create_audit_engine", lambda url: engine)
    logger = getattr(engine.pool.logger, "logger", engine.pool.logger)
    original_disable = logging.root.manager.disable
    if muted == "logger":
        monkeypatch.setattr(logger, "disabled", True)
    if muted == "global":
        logging.disable(logging.CRITICAL)
    outcomes = []
    original_close = engine.dialect.do_close

    def run():
        with database.owned_audit_engine(URL, on_cleanup=outcomes.append) as owned:
            assert owned is engine
            with owned.connect() as connection:
                connection.begin().commit()

    try:
        if close_error:
            with pytest.raises(database.AuditDatabaseUnconfirmed) as error:
                run()
            assert "PRIVATE" not in str(error.value)
        else:
            run()
        assert outcomes == [not close_error]
        assert len(connections) == 1 and connections[0].closed is True
        assert engine.pool.checkedout() == 0
        assert engine.dialect.do_close == original_close
    finally:
        logging.disable(original_disable)
        engine.dispose()


def test_primary_body_failure_survives_secondary_swallowed_close_failure(monkeypatch):
    engine, _ = closed_engine(close_error=True)
    monkeypatch.setattr(database, "create_audit_engine", lambda url: engine)
    primary = ValueError("original closed failure")
    outcomes = []
    with pytest.raises(ValueError) as error:
        with database.owned_audit_engine(URL, on_cleanup=outcomes.append) as owned:
            with owned.connect() as connection:
                connection.begin().commit()
            raise primary
    assert error.value is primary and outcomes == [False]


def test_unopened_private_engine_is_clean_but_is_not_a_persisted_record(monkeypatch):
    engine, connections = closed_engine()
    monkeypatch.setattr(database, "create_audit_engine", lambda url: engine)
    outcomes = []
    with database.owned_audit_engine(URL, on_cleanup=outcomes.append):
        pass
    assert connections == [] and outcomes == [True]


def test_factory_uses_its_own_short_limits_and_no_shared_pool(monkeypatch):
    calls = []
    sentinel = object()

    def factory(url, **options):
        calls.append((url, options))
        return sentinel

    monkeypatch.setattr(database, "create_engine", factory)
    assert database.create_audit_engine(URL) is sentinel
    assert calls == [
        (
            URL,
            {
                "pool_size": 1,
                "max_overflow": 0,
                "pool_timeout": 0.1,
                "pool_pre_ping": False,
                "hide_parameters": True,
                "connect_args": {
                    "connect_timeout": 1,
                    "options": "-c statement_timeout=500 -c lock_timeout=100 "
                    "-c idle_in_transaction_session_timeout=1000",
                },
            },
        )
    ]


@pytest.mark.parametrize(
    "url",
    [
        "not a URL object",
        URL.set(query={"options": "private"}),
        URL._replace(database=None),
        URL._replace(password=None),
        URL._replace(port=None),
        URL.set(drivername="sqlite"),
    ],
)
def test_incomplete_or_override_targets_are_rejected_before_engine_creation(monkeypatch, url):
    monkeypatch.setattr(database, "create_engine", lambda *a, **k: pytest.fail("engine created"))
    with pytest.raises(database.AuditDatabaseUnconfirmed):
        database.create_audit_engine(url)
