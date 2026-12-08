"""Production reader idle-close regressions; actual closed Engine/QueuePool only.

Original artifact RED originals remain untouched. Synthetic Session/DTOs are
not database/source evidence; no private admission function is replaced.
"""

import logging
import socket
import subprocess
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import patch

import pytest


def require(value):
    assert value, "CLOSED_IDLE_CLOSE_TEST_INPUT_INVALID"


@pytest.fixture(autouse=True)
def forbid_external_resources(monkeypatch):
    import psycopg

    def forbidden(*_args, **_kwargs):
        raise AssertionError("Idle-close regression forbids external IO")

    monkeypatch.setattr(socket, "socket", forbidden)
    monkeypatch.setattr(subprocess, "Popen", forbidden)
    monkeypatch.setattr(psycopg, "connect", forbidden)


def probe(mode, *, failing=True, primary=None):
    """One actual read_candidate call against a real Engine/QueuePool, no DB IO."""
    require(mode in {"normal", "logger_disabled", "global_disabled"})
    from sqlalchemy import __version__ as sqlalchemy_version
    from sqlalchemy import event
    from sqlalchemy.engine import Engine, make_url
    from sqlalchemy.engine.default import DefaultDialect
    from sqlalchemy.pool import QueuePool
    from test_real_finance_packet_contract import inputs as inputs_fixture
    from test_real_finance_packet_read import SyntheticSession

    from laicai.execution import real_finance_packet_contract as contract
    from laicai.execution import real_finance_packet_read as reader
    from laicai.platform.config import Settings

    inputs = inputs_fixture.__wrapped__()
    identity = inputs["database_identity"]
    observed = []
    close_error = RuntimeError("CONTROLLED_CLOSED_DBAPI_IDLE_CLOSE_FAILURE")
    original_close_errors = []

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
            observed.append("actual_dbapi_rollback")

        def close(self):
            observed.append("actual_dbapi_close_enter")
            if failing:
                observed.append("actual_dbapi_close_raised")
                original_close_errors.append(close_error)
                raise close_error
            self.closed = True
            observed.append("actual_dbapi_close_returned")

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
    previous_handlers = tuple(pool_logger.handlers)

    def close_event(_connection, _record):
        observed.append("actual_pool_close_event")

    def disposed_event(_engine):
        observed.append("actual_engine_disposed_event")

    event.listen(pool, "close", close_event)
    event.listen(engine, "engine_disposed", disposed_event)
    pool_logger.disabled = False
    logging.disable(logging.NOTSET)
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
            if primary is not None:
                raise primary
            return self

        def __exit__(self, *_args):
            observed.append("synthetic_session_exit")

    result, rejection, rejection_code, primary_preserved = None, None, None, None
    try:
        # Two public construction seams only. No private admission function,
        # cleanup return, SQLAlchemy behavior or logging method is mocked.
        with (
            patch.object(reader, "create_database_engine", lambda _settings: engine),
            patch.object(reader, "Session", Session),
        ):
            guard = nullcontext()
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
            except (reader.ReadRejected, KeyboardInterrupt, SystemExit) as error:
                rejection = type(error).__name__
                rejection_code = error.code if isinstance(error, reader.ReadRejected) else None
                primary_preserved = error is primary if primary is not None else None
        require(pool.checkedout() == 0)
        if result is not None:
            require(type(result.packet) is contract.Candidate)
            contract.admit_candidate(result.packet)
        return {
            "mode": mode,
            "failing_idle_close": failing,
            "candidate_returned_by_reader": result is not None,
            "candidate_released_after_outer_guard": result is not None and rejection is None,
            "outer_rejected": rejection is not None,
            "rejection_type": rejection,
            "rejection_code": rejection_code,
            "primary_preserved": primary_preserved,
            "actual_idle_reset_errors": observed.count("actual_idle_reset_raised"),
            "actual_dbapi_commits": observed.count("actual_dbapi_commit"),
            "actual_dbapi_close_calls": observed.count("actual_dbapi_close_enter"),
            "actual_dbapi_close_errors": observed.count("actual_dbapi_close_raised"),
            "actual_dbapi_close_returns": observed.count("actual_dbapi_close_returned"),
            "actual_dbapi_rollbacks": observed.count("actual_dbapi_rollback"),
            "pool_close_events": observed.count("actual_pool_close_event"),
            "engine_disposed_events": observed.count("actual_engine_disposed_event"),
            "original_close_error_preserved": (not failing)
            or (
                len(original_close_errors) == 1
                and original_close_errors[0] is close_error
                and close_error.__traceback__ is not None
            ),
            "original_close_error_type": type(close_error).__name__
            if original_close_errors
            else None,
            "events": observed.copy(),
            "mode_while_reader_ran": {
                "logger_disabled": pool_logger.disabled,
                "global_disable": logging.root.manager.disable,
            },
            "original_pool_checked_out": pool.checkedout(),
            "sqlalchemy_version": sqlalchemy_version,
            "evidence_kind": "closed_synthetic_session_real_engine_queuepool_no_external_io",
        }
    finally:
        pool_logger.disabled = previous_disabled
        logging.disable(previous_global)
        event.remove(pool, "close", close_event)
        event.remove(engine, "engine_disposed", disposed_event)
        engine.dispose()
        require(pool_logger.disabled is previous_disabled)
        require(logging.root.manager.disable == previous_global)
        require(tuple(pool_logger.handlers) == previous_handlers)


MODES = ("normal", "logger_disabled", "global_disabled")


@pytest.mark.parametrize("mode", MODES)
def test_clean_commit_reset_and_idle_close_allow_typed_synthetic_candidate(mode):
    row = probe(mode, failing=False)
    assert row["actual_dbapi_commits"] == 1
    assert row["actual_idle_reset_errors"] == 0
    assert row["actual_dbapi_rollbacks"] == 1
    assert row["actual_dbapi_close_calls"] == row["actual_dbapi_close_returns"] == 1
    assert row["actual_dbapi_close_errors"] == 0
    assert row["candidate_returned_by_reader"] is True and row["outer_rejected"] is False
    assert row["original_pool_checked_out"] == 0


@pytest.mark.parametrize("mode", MODES)
def test_actual_close_error_after_clean_reset_must_not_release_candidate(mode):
    row = probe(mode)
    assert row["actual_dbapi_commits"] == row["actual_dbapi_close_errors"] == 1
    assert row["actual_dbapi_rollbacks"] == 1 and row["actual_idle_reset_errors"] == 0
    assert row["actual_dbapi_close_returns"] == 0
    assert row["original_close_error_preserved"] is True
    assert row["candidate_returned_by_reader"] is False, (
        "Actual DBAPI.close failure after a clean commit/reset must reject the candidate"
    )
    assert row["outer_rejected"] is True
    assert row["rejection_code"] == "REAL_FINANCE_PACKET_CLEANUP_UNCONFIRMED"


@pytest.mark.parametrize("mode", MODES)
def test_close_event_precedes_the_actual_throw_and_disposed_event_still_fires(mode):
    row = probe(mode)
    events = row["events"]
    assert row["pool_close_events"] == row["engine_disposed_events"] == 1
    assert events.index("actual_dbapi_commit") < events.index("actual_dbapi_rollback")
    assert events.index("actual_dbapi_rollback") < events.index("actual_pool_close_event")
    assert events.index("actual_pool_close_event") < events.index("actual_dbapi_close_enter")
    assert events.index("actual_dbapi_close_enter") < events.index("actual_dbapi_close_raised")
    assert events.index("actual_dbapi_close_raised") < events.index("actual_engine_disposed_event")
    assert row["actual_dbapi_close_returns"] == 0 and row["original_pool_checked_out"] == 0
    assert row["original_close_error_type"] == "RuntimeError"


@pytest.mark.parametrize("kind", ["rejected", "interrupt", "exit"])
def test_original_session_primary_survives_real_muted_idle_close_failure(kind):
    from laicai.execution.real_finance_packet_read import ReadRejected

    original = {
        "rejected": ReadRejected("REAL_FINANCE_PACKET_ORIGINALS_REJECTED"),
        "interrupt": KeyboardInterrupt(),
        "exit": SystemExit(7),
    }[kind]
    row = probe("global_disabled", primary=original)
    assert row["actual_dbapi_commits"] == 0
    assert row["actual_dbapi_close_errors"] == 1 and row["actual_dbapi_close_returns"] == 0
    assert row["primary_preserved"] is True
    assert row["candidate_returned_by_reader"] is False and row["outer_rejected"] is True
