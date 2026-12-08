"""Actual QueuePool reset paths with synthetic DTOs; no PG, provider or subprocess.

The original artifact RED matrix is retained independently. This regression
executes the real packet/original admission and cleanup; only public Engine and
Session construction use closed in-memory test inputs.
"""

import logging
import socket
import subprocess
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from test_real_finance_packet_contract import inputs as inputs_fixture
from test_real_finance_packet_read import SyntheticSession


def require(value):
    assert value, "CLOSED_PACKET_POOL_TEST_INPUT_INVALID"


@pytest.fixture(autouse=True)
def forbid_external_resources(monkeypatch):
    import psycopg

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Closed pool regression forbids external IO")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(psycopg, "connect", forbidden)


def probe(mode, *, failing=True, event_guard=False):
    """One actual read_candidate call against a real Engine/QueuePool, no DB IO."""
    require(mode in {"normal", "logger_disabled", "global_disabled"})
    from sqlalchemy import __version__ as sqlalchemy_version
    from sqlalchemy.engine import Engine, make_url
    from sqlalchemy.engine.default import DefaultDialect
    from sqlalchemy.pool import QueuePool

    from laicai.execution import real_finance_packet_contract as contract
    from laicai.execution import real_finance_packet_read as reader
    from laicai.platform.config import Settings
    from laicai.platform.pool_read_guard import PoolReadUnconfirmed, pool_read_guard

    inputs = inputs_fixture.__wrapped__()
    identity = inputs["database_identity"]
    observed = []

    class Cursor:
        rowcount = -1

        def __init__(self):
            self.description = None
            self.rows = []

        def execute(self, statement, _parameters):
            command = statement.lower()
            observed.append("sql")
            if "pg_control_system" in command:
                self.rows = [
                    tuple(identity[k] for k in contract.DatabaseIdentity.model_fields)
                    + (identity["owner"], identity["owner_oid"])
                ]
            elif "transaction_read_only" in command:
                self.rows = [("on", "repeatable read")]
            elif "alembic_version" in command:
                self.rows = [(reader.SCHEMA_REVISION,)]
            else:
                require(
                    command
                    in {
                        "set transaction isolation level repeatable read read only",
                        "set local time zone 'utc'",
                    }
                )
                self.rows = []
            if self.rows:
                self.description = [
                    ("column" + str(i), None, None, None, None, None, None)
                    for i in range(len(self.rows[0]))
                ]

        def fetchone(self):
            return self.rows.pop(0) if self.rows else None

        def fetchall(self):
            rows, self.rows = self.rows, []
            return rows

        def close(self):
            observed.append("cursor_close")

    class DBAPI:
        def __init__(self):
            self.after_commit = False
            self.closed = False

        def cursor(self):
            return Cursor()

        def commit(self):
            self.after_commit = True
            observed.append("actual_dbapi_commit")

        def rollback(self):
            if self.after_commit and failing:
                observed.append("actual_idle_reset_raised")
                raise RuntimeError("CONTROLLED_CLOSED_DBAPI_RESET_FAILURE")
            observed.append("actual_dbapi_rollback")

        def close(self):
            observed.append("actual_dbapi_close")
            self.closed = True

    class Dialect(DefaultDialect):
        supports_statement_cache = True

    dialect = Dialect(dbapi=SimpleNamespace(Error=Exception, paramstyle="named"))
    pool = QueuePool(DBAPI, pool_size=1, max_overflow=0, dialect=dialect)
    engine = Engine(
        pool,
        dialect,
        make_url("postgresql+psycopg://unconnected/laicai_test_closed_pool"),
    )
    pool_logger = getattr(pool.logger, "logger", pool.logger)
    require(isinstance(pool_logger, logging.Logger))
    previous_disabled, previous_global = pool_logger.disabled, logging.root.manager.disable
    if mode == "logger_disabled":
        pool_logger.disabled = True
    elif mode == "global_disabled":
        logging.disable(logging.CRITICAL)

    class Session(SyntheticSession):
        def __init__(self, *, bind, autoflush):
            require(bind.engine is engine and autoflush is False)
            super().__init__(inputs)
            self.no_autoflush = nullcontext()

        def __enter__(self):
            observed.append("synthetic_session_enter")
            return self

        def __exit__(self, *_args):
            observed.append("synthetic_session_exit")

    result, rejection, rejection_code = None, None, None
    try:
        # Two public construction seams only. No private admission function,
        # cleanup return, SQLAlchemy behavior or logging method is mocked.
        with (
            patch.object(reader, "create_database_engine", lambda _settings: engine),
            patch.object(reader, "Session", Session),
        ):
            guard = pool_read_guard(engine) if event_guard else nullcontext()
            try:
                with guard:
                    result = reader.read_candidate(
                        Settings(
                            database_url="postgresql+psycopg://laicai_test_operator:CLOSED-UNIT@127.0.0.1:25432/laicai_test_packet_unit"
                        ),
                        instrument_id="XSHG:510300",
                        snapshot_id=inputs["projection"].snapshot.id,
                        view_context=inputs["view_context"],
                        calendar_receipt_id=inputs["calendar_receipt"]["id"],
                    )
            except (reader.ReadRejected, PoolReadUnconfirmed) as error:
                rejection = type(error).__name__
                rejection_code = error.code if isinstance(error, reader.ReadRejected) else None
        require(pool.checkedout() == 0)
        if result is not None:
            require(type(result.packet) is contract.Candidate)
            contract.admit_candidate(result.packet)
        return {
            "mode": mode,
            "failing_reset": failing,
            "event_guard_control": event_guard,
            "candidate_returned_by_reader": result is not None,
            "candidate_released_after_outer_guard": result is not None and rejection is None,
            "outer_rejected": rejection is not None,
            "rejection_type": rejection,
            "rejection_code": rejection_code,
            "actual_idle_reset_errors": observed.count("actual_idle_reset_raised"),
            "actual_dbapi_commits": observed.count("actual_dbapi_commit"),
            "actual_dbapi_closes": observed.count("actual_dbapi_close"),
            "original_pool_checked_out": pool.checkedout(),
            "sqlalchemy_version": sqlalchemy_version,
            "evidence_kind": "closed_synthetic_session_real_engine_queuepool_no_external_io",
        }
    finally:
        pool_logger.disabled = previous_disabled
        logging.disable(previous_global)
        engine.dispose()


@pytest.mark.parametrize("mode", ["normal", "logger_disabled", "global_disabled"])
def test_clean_original_checkout_reset_allows_typed_candidate(mode):
    row = probe(mode, failing=False)
    assert row["actual_dbapi_commits"] == 1
    assert row["actual_idle_reset_errors"] == 0
    assert row["candidate_returned_by_reader"] is True and row["outer_rejected"] is False
    assert row["original_pool_checked_out"] == 0


@pytest.mark.parametrize("mode", ["normal", "logger_disabled", "global_disabled"])
def test_actual_swallowed_idle_reset_never_returns_candidate(mode):
    row = probe(mode)
    assert row["actual_dbapi_commits"] == row["actual_idle_reset_errors"] == 1
    assert row["actual_dbapi_closes"] == 1
    assert row["candidate_returned_by_reader"] is False and row["outer_rejected"] is True
    assert row["rejection_type"] == "ReadRejected" and row["original_pool_checked_out"] == 0
    assert row["rejection_code"] == "REAL_FINANCE_PACKET_CLEANUP_UNCONFIRMED"


@pytest.mark.parametrize("mode", ["normal", "logger_disabled", "global_disabled"])
def test_existing_outer_event_guard_is_consistent_with_the_reader_gate(mode):
    row = probe(mode, event_guard=True)
    assert row["actual_dbapi_commits"] == row["actual_idle_reset_errors"] == 1
    assert row["candidate_returned_by_reader"] is False and row["outer_rejected"] is True
