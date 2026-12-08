"""Real QueuePool reset counterexamples with closed DBAPI doubles and no server."""

import logging
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, Response
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.engine.default import DefaultDialect
from sqlalchemy.pool import QueuePool

from laicai.execution import account_routes as routes
from laicai.execution import accounts


def closed_engine(*, failing_phase=None):
    observations = []
    phase = {"value": "health"}

    class Cursor:
        description = None
        rowcount = -1

        def __init__(self, connection):
            self.connection = connection

        def execute(self, statement, _parameters):
            self.connection.idle = False
            observations.append(("statement", phase["value"], statement))

        def close(self):
            pass

    class DBAPI:
        def __init__(self):
            self.idle = True

        def cursor(self):
            return Cursor(self)

        def commit(self):
            self.idle = True
            observations.append(("commit", phase["value"]))

        def rollback(self):
            observations.append(("rollback", phase["value"], self.idle))
            if phase["value"] == failing_phase and self.idle:
                observations.append(("swallowed-reset-error", phase["value"]))
                raise RuntimeError("CONTROLLED_IDLE_AFTER_COMMIT_RESET_UNKNOWN")
            self.idle = True

        def close(self):
            observations.append(("close", phase["value"]))

    class Dialect(DefaultDialect):
        supports_statement_cache = True
        default_isolation_level = "READ COMMITTED"

        def get_isolation_level(self, _connection):
            return "READ COMMITTED"

        def set_isolation_level(self, _connection, level):
            observations.append(("isolation", level))

    pool = QueuePool(DBAPI, pool_size=2, max_overflow=0)
    engine = Engine(
        pool,
        Dialect(dbapi=SimpleNamespace(Error=Exception, paramstyle="named")),
        make_url("postgresql+psycopg://unconnected/test_closed_pool"),
    )
    return SimpleNamespace(engine=engine, phase=phase, observations=observations)


def probe(monkeypatch, *, failing_phase=None, muted=None, primary=None):
    case = closed_engine(failing_phase=failing_phase)
    pool_logger = getattr(case.engine.pool.logger, "logger", case.engine.pool.logger)
    if muted == "pool_logger":
        monkeypatch.setattr(pool_logger, "disabled", True)
    previous_disable = logging.root.manager.disable
    if muted == "logging_manager":
        logging.disable(logging.CRITICAL)

    def health(engine):
        assert engine is case.engine
        case.phase["value"] = "health"
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
            # The failure must be idle pool-reset after successful commit, not
            # Connection.close's ordinary active-transaction rollback exception.
            connection.commit()
        case.phase["value"] = "main"
        return SimpleNamespace(status="ready")

    def read(_session):
        case.observations.append(("body", "main"))
        if primary is not None:
            raise primary
        return {"status": "found", "controlled_original_receipt": True}

    monkeypatch.setattr(routes, "database_health", health)
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(engine=case.engine)))
    response = Response()
    try:
        try:
            result = routes._resume_command_call(request, response, read)
        except BaseException as error:
            result = error
        assert case.engine.pool.checkedout() == 0
        return result, case.observations, response
    finally:
        logging.disable(previous_disable)
        # This test owns this entirely closed in-memory pool. Production must
        # never dispose its shared engine to manufacture a cleanup result.
        case.engine.dispose()


@pytest.mark.parametrize("muted", [None, "pool_logger", "logging_manager"])
def test_clean_idle_after_commit_pool_returns_allow_a_result(monkeypatch, muted):
    result, observed, response = probe(monkeypatch, muted=muted)
    assert result == {"status": "found", "controlled_original_receipt": True}
    assert ("commit", "health") in observed and ("commit", "main") in observed
    assert ("rollback", "health", True) in observed and ("rollback", "main", True) in observed
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


@pytest.mark.parametrize("failing_phase", ["health", "main"])
@pytest.mark.parametrize("muted", [None, "pool_logger", "logging_manager"])
def test_swallowed_idle_pool_reset_never_releases_found(monkeypatch, failing_phase, muted):
    result, observed, _response = probe(monkeypatch, failing_phase=failing_phase, muted=muted)
    assert ("commit", failing_phase) in observed
    assert ("swallowed-reset-error", failing_phase) in observed
    assert isinstance(result, HTTPException)
    assert result.status_code == 503 and result.detail["code"] == "RESUME_COMMAND_UNAVAILABLE"
    assert "CONTROLLED" not in str(result.detail)
    assert result.headers == routes._RESUME_COMMAND_HEADERS


@pytest.mark.parametrize(
    "primary", [accounts.AccountConflict("ACCOUNT_SCOPE_MISMATCH", 403), KeyboardInterrupt()]
)
def test_primary_withdrawal_or_interruption_survives_swallowed_pool_cleanup(monkeypatch, primary):
    result, observed, _response = probe(monkeypatch, failing_phase="main", primary=primary)
    assert ("swallowed-reset-error", "main") in observed
    if isinstance(primary, KeyboardInterrupt):
        assert result is primary
    else:
        assert isinstance(result, HTTPException) and result.status_code == 403
        assert result.detail["code"] == "ACCOUNT_SCOPE_MISMATCH"
