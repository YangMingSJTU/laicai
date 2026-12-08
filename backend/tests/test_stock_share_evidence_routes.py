"""Actual ASGI calls with no-IO SQL collaborators; no listener/database/source."""

import logging
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.pool import QueuePool

from laicai.market import stock_share_evidence_routes as routes

PATH = "/instruments/XSHG:600519/stock-share-evidence"
PRIVATE = "PRIVATE_DRIVER_PASSWORD_CANARY"


@pytest.fixture
def api(monkeypatch):
    calls = []
    failed = {"phase": None}

    def step(name):
        calls.append(name)
        if failed["phase"] == name:
            raise RuntimeError(PRIVATE)

    class Transaction:
        def __enter__(self):
            step("begin")

        def __exit__(self, kind, value, traceback):
            calls.append(("transaction_outcome", kind))
            step("transaction_exit")

    class Connection:
        def __enter__(self):
            step("connection_enter")
            return self

        def __exit__(self, *_):
            step("connection_exit")

        def execution_options(self, **options):
            assert options == {"isolation_level": "REPEATABLE READ"}
            step("execution_options")
            return self

        def begin(self):
            return Transaction()

        def execute(self, sql):
            calls.append(str(sql))

    class Session:
        def __init__(self, connection, *, autoflush):
            assert isinstance(connection, Connection) and autoflush is False

        def __enter__(self):
            step("session_enter")
            return self

        def __exit__(self, *_):
            step("session_exit")

    def connect():
        step("connect")
        return Connection()

    def health(_):
        step("health")
        return SimpleNamespace(status="ready")

    def read(session, instrument_id):
        assert isinstance(session, Session) and instrument_id == "XSHG:600519"
        step("read")
        return {"closed_test_dto": True}

    app = FastAPI()
    app.state.engine = SimpleNamespace(connect=connect, pool=QueuePool(lambda: None))
    app.state.settings = SimpleNamespace(stock_share_evidence_enabled=False)
    app.include_router(routes.router)
    monkeypatch.setattr(routes, "database_health", health)
    monkeypatch.setattr(routes, "Session", Session)
    monkeypatch.setattr(routes.reader, "load_evidence", read)
    return TestClient(app), app, calls, failed


def test_get_is_one_rr_ro_session_and_returns_only_after_all_exits_even_gate_off(api):
    client, _, calls, _ = api
    response = client.get(PATH)
    assert response.status_code == 200 and response.json() == {"closed_test_dto": True}
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert calls == [
        "health",
        "connect",
        "connection_enter",
        "execution_options",
        "begin",
        "SET TRANSACTION READ ONLY",
        "SET LOCAL TIME ZONE 'UTC'",
        "session_enter",
        "read",
        "session_exit",
        ("transaction_outcome", None),
        "transaction_exit",
        "connection_exit",
    ]


@pytest.mark.parametrize("suffix", ["?collect=1", "?scope=real", "?cursor=x", "?x=1&x=2"])
def test_unknown_query_rejects_before_any_health_or_sql(api, suffix):
    client, _, calls, _ = api
    result = client.get(PATH + suffix)
    assert result.status_code == 422 and calls == []
    assert result.headers["cache-control"] == "no-store"


def test_other_instrument_and_post_never_collect_or_use_engine(api):
    client, _, calls, _ = api
    assert client.get(PATH.replace("600519", "510300")).status_code == 404
    assert client.post(PATH).status_code == 405
    assert calls == []


@pytest.mark.parametrize("health", ["schema_pending", "unreachable", "not_configured"])
def test_bad_health_blocks_all_reads(api, monkeypatch, health):
    client, _, calls, _ = api
    monkeypatch.setattr(routes, "database_health", lambda _: SimpleNamespace(status=health))
    assert client.get(PATH).status_code == 503 and calls == []


def test_absent_engine_is_closed_unavailable(api):
    client, app, calls, _ = api
    app.state.engine = None
    assert client.get(PATH).status_code == 503 and calls == []


@pytest.mark.parametrize(
    "phase", ["execution_options", "read", "session_exit", "transaction_exit", "connection_exit"]
)
def test_no_success_body_if_connection_setup_or_any_exit_is_unknown(api, phase):
    client, _, calls, failed = api
    failed["phase"] = phase
    response = client.get(PATH)
    assert response.status_code == 503 and "closed_test_dto" not in response.text
    assert PRIVATE not in response.text and response.headers["cache-control"] == "no-store"
    assert "connection_exit" in calls


def test_shared_profile_withdrawal_preserves_closed403_even_when_session_exit_fails(
    api, monkeypatch
):
    client, _, calls, failed = api

    def withdrawn(*_):
        raise routes.storage.StockShareEvidenceStorageRejected("DISABLED")

    monkeypatch.setattr(routes.reader, "load_evidence", withdrawn)
    failed["phase"] = "session_exit"
    response = client.get(PATH)
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "STOCK_SHARE_EVIDENCE_DISABLED"
    assert "connection_exit" in calls and "transaction_exit" in calls
    assert PRIVATE not in response.text


@pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt, SystemExit])
def test_retained_context_passes_original_exception_to_rollback_and_keeps_first(error):
    primary = error("controlled original")
    seen = []

    class Context:
        def __enter__(self):
            return self

        def __exit__(self, kind, value, traceback):
            seen.append((kind, value, traceback))
            raise RuntimeError("secondary cleanup")

    with pytest.raises(error) as observed, routes.retained_context(Context()):
        raise primary
    assert observed.value is primary and seen[0][0] is error and seen[0][1] is primary


@pytest.mark.parametrize("fault", [None, "main", "health", "withdrawn"])
@pytest.mark.parametrize("muted", [None, "logger", "manager"])
def test_real_queue_pool_swallowed_reset_errors_are_unknown_with_original403_priority(
    monkeypatch, fault, muted
):
    """Real SQLAlchemy pool/Connection lifecycle, closed no-network DBAPI double."""
    observed = []
    phase = {"value": "health"}

    class Cursor:
        description = None
        rowcount = -1

        def execute(self, statement, _parameters):
            observed.append(statement)

        def close(self):
            pass

    class DBAPI:
        def cursor(self):
            return Cursor()

        def commit(self):
            observed.append("commit")

        def rollback(self):
            if phase["value"] == fault or (phase["value"] == "main" and fault == "withdrawn"):
                observed.append("reset-failed")
                raise RuntimeError(PRIVATE)

        def close(self):
            pass

    class Dialect(DefaultDialect):
        supports_statement_cache = True
        default_isolation_level = "READ COMMITTED"

        def get_isolation_level(self, _dbapi):
            return "READ COMMITTED"

        def set_isolation_level(self, _dbapi, _level):
            pass

    engine = Engine(
        QueuePool(lambda: DBAPI(), pool_size=1, max_overflow=0),
        Dialect(dbapi=SimpleNamespace(Error=Exception, paramstyle="named")),
        make_url("postgresql+psycopg://unconnected/test_no_network"),
    )

    def health(_):
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            # Commit first: the injected rollback belongs to the pool-return
            # reset (which SQLAlchemy logs/swallow), not an active transaction.
            connection.commit()
        phase["value"] = "main"
        return SimpleNamespace(status="ready")

    def read(*_):
        observed.append("read")
        if fault == "withdrawn":
            raise routes.storage.StockShareEvidenceStorageRejected("DISABLED")
        return {"closed_test_dto": True}

    app = FastAPI()
    app.state.engine = engine
    app.include_router(routes.router)
    monkeypatch.setattr(routes, "database_health", health)
    monkeypatch.setattr(routes.reader, "load_evidence", read)
    logger = engine.pool.logger
    before_handlers = list(logger.handlers)
    previous_disable = logging.root.manager.disable
    if muted == "logger":
        monkeypatch.setattr(logger, "disabled", True)
    elif muted == "manager":
        logging.disable(logging.CRITICAL)
    try:
        response = TestClient(app).get(PATH)
        assert response.status_code == (
            200 if fault is None else 403 if fault == "withdrawn" else 503
        )
        assert "read" in observed
        assert engine.pool.checkedout() == 0
        assert PRIVATE not in response.text
        if fault:
            assert "reset-failed" in observed and "closed_test_dto" not in response.text
        else:
            assert response.json() == {"closed_test_dto": True}
        assert list(logger.handlers) == before_handlers
    finally:
        engine.dispose()
        logging.disable(previous_disable)


def test_pool_witness_ignores_other_pools_threads_and_nonreset_logs():
    pool, foreign = QueuePool(lambda: None), QueuePool(lambda: None)
    logger = pool.logger
    before = list(logger.handlers)
    with routes.pool_return_scope(SimpleNamespace(pool=pool)):
        logger.error(PRIVATE)
        foreign.dispatch.reset(None, None, None)
        logger.error(PRIVATE)
        foreign.dispatch.checkin(None, None)

        def other_thread():
            pool.dispatch.reset(None, None, None)
            logger.error(PRIVATE)
            pool.dispatch.checkin(None, None)

        with ThreadPoolExecutor(max_workers=1) as executor:
            executor.submit(other_thread).result()
    assert list(logger.handlers) == before


@pytest.mark.parametrize("kind", [RuntimeError, KeyboardInterrupt, SystemExit])
def test_pool_witness_cleanup_unknown_preserves_original_primary(monkeypatch, kind):
    pool = QueuePool(lambda: None)
    primary = kind("controlled original")
    monkeypatch.setattr(routes._PoolReturnWitness, "finish", lambda _: False)
    seen = []
    original_attach = routes._PoolReturnWitness.attach

    def attach(self):
        original_attach(self)
        seen.append(self)

    monkeypatch.setattr(routes._PoolReturnWitness, "attach", attach)
    try:
        with pytest.raises(kind) as caught, routes.pool_return_scope(SimpleNamespace(pool=pool)):
            raise primary
        assert caught.value is primary
    finally:
        for witness in seen:
            for name, callback in witness.listeners:
                if routes.event.contains(pool, name, callback):
                    routes.event.remove(pool, name, callback)
            witness.logger.removeHandler(witness)
            logging.Handler.close(witness)


@pytest.mark.parametrize("fault", ["add_noop", "remove_noop", "close", "listen_noop", "unlisten"])
def test_witness_install_or_detach_unknown_cannot_promote_success(api, monkeypatch, fault):
    client, app, _, _ = api
    logger = app.state.engine.pool.logger
    before = list(logger.handlers)
    original_remove = logger.removeHandler
    original_event_remove = routes.event.remove
    callbacks = []

    def listen(pool, name, callback):
        callbacks.append((pool, name, callback))

    try:
        with monkeypatch.context() as patch:
            if fault == "add_noop":
                patch.setattr(logger, "addHandler", lambda _: None)
            elif fault == "remove_noop":
                patch.setattr(logger, "removeHandler", lambda _: None)
            elif fault == "close":

                def bad_close(_):
                    raise RuntimeError(PRIVATE)

                patch.setattr(routes._PoolReturnWitness, "close", bad_close)
            elif fault == "listen_noop":
                patch.setattr(routes.event, "listen", listen)
            else:
                original_listen = routes.event.listen

                def remember_listen(*args):
                    callbacks.append(args)
                    original_listen(*args)

                patch.setattr(routes.event, "listen", remember_listen)
                patch.setattr(routes.event, "remove", lambda *_: None)
            response = client.get(PATH)
        assert response.status_code == 503 and PRIVATE not in response.text
    finally:
        for handler in list(logger.handlers):
            if handler not in before:
                original_remove(handler)
                logging.Handler.close(handler)
        for pool, name, callback in callbacks:
            if routes.event.contains(pool, name, callback):
                original_event_remove(pool, name, callback)
