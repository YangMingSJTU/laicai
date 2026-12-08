"""Owned, empty databases for process smoke tests; never reuse business queues."""

import os
import re
import subprocess
import sys
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings

BACKEND_ROOT = Path(__file__).resolve().parents[1]
NAME_PATTERN = re.compile(r"laicai_test_process_[0-9a-f]{32}\Z", re.ASCII)
FORBIDDEN_QUERY = {"dbname", "database", "service", "servicefile"}


class RedactedEnvironment(dict[str, str]):
    """Subprocess-compatible mapping whose automatic diagnostics reveal no values."""

    def __repr__(self) -> str:
        return "<subprocess environment redacted>"

    __str__ = __repr__

    def copy(self):
        return type(self)(self)


class ProcessDatabaseError(RuntimeError):
    def __init__(self, code: str, sqlstate: str | None = None):
        self.code = code
        self.sqlstate = sqlstate if re.fullmatch(r"[0-9A-Z]{5}", sqlstate or "") else None
        super().__init__(f"{code} (SQLSTATE {self.sqlstate})" if self.sqlstate else code)


@dataclass(frozen=True)
class ProcessDatabaseLease:
    name: str
    settings: Settings
    environment: RedactedEnvironment


def _failure(code: str, error: BaseException) -> ProcessDatabaseError:
    return ProcessDatabaseError(code, getattr(error, "sqlstate", None))


def _connect(settings: Settings):
    try:
        return psycopg.connect(
            settings.psycopg_conninfo(),
            autocommit=True,
            connect_timeout=settings.db_connect_timeout,
        )
    except Exception as error:
        failure = _failure("PROCESS_DATABASE_CONNECT_FAILED", error)
    # The original exception and its private arguments are not retained in locals.
    raise failure from None


def _execute(connection, statement, parameters=None, *, code: str):
    try:
        return connection.execute(statement, parameters)
    except Exception as error:
        failure = _failure(code, error)
    raise failure from None


def _fetchone(connection, statement, parameters=None, *, code: str):
    try:
        return connection.execute(statement, parameters).fetchone()
    except Exception as error:
        failure = _failure(code, error)
    raise failure from None


def _metadata(connection, name: str):
    return _fetchone(
        connection,
        "SELECT d.oid, d.datdba, shobj_description(d.oid, 'pg_database') "
        "FROM pg_database d WHERE d.datname = %s",
        (name,),
        code="PROCESS_DATABASE_OWNERSHIP_READ_FAILED",
    )


def _assert_owned(connection, name: str, oid: int | None, owner: int, marker: str) -> None:
    if not NAME_PATTERN.fullmatch(name) or type(oid) is not int or oid <= 0:
        raise ProcessDatabaseError("PROCESS_DATABASE_OWNERSHIP_MISMATCH")
    row = _metadata(connection, name)
    if (
        row is None
        or len(row) != 3
        or type(row[0]) is not int
        or type(row[1]) is not int
        or row != (oid, owner, marker)
    ):
        raise ProcessDatabaseError("PROCESS_DATABASE_OWNERSHIP_MISMATCH")


def _migrate(lease: ProcessDatabaseLease) -> None:
    try:
        return_code = subprocess.run(
            [sys.executable, "-m", "laicai.platform.migrate"],
            cwd=BACKEND_ROOT,
            env=lease.environment,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        ).returncode
    except Exception as error:
        failure = _failure("PROCESS_DATABASE_MIGRATION_FAILED", error)
    else:
        if return_code == 0:
            return
        failure = ProcessDatabaseError("PROCESS_DATABASE_MIGRATION_FAILED")
    raise failure from None


def _close(connection) -> None:
    try:
        connection.close()
        return
    except Exception as error:
        failure = _failure("PROCESS_DATABASE_CLOSE_FAILED", error)
    raise failure from None


def _assert_target(lease: ProcessDatabaseLease, oid: int, owner: int, marker: str) -> None:
    """An actual target connection must resolve to the owned DB, not merely name it."""
    target = _connect(lease.settings)
    try:
        row = _fetchone(
            target,
            "SELECT current_database(), d.oid, d.datdba, shobj_description(d.oid, 'pg_database') "
            "FROM pg_database d WHERE d.datname = current_database()",
            code="PROCESS_DATABASE_TARGET_IDENTITY_FAILED",
        )
        if row != (lease.name, oid, owner, marker):
            raise ProcessDatabaseError("PROCESS_DATABASE_TARGET_IDENTITY_MISMATCH")
    finally:
        _close(target)


def _settings(source: Settings, database: str) -> Settings:
    # Never retain a rendered credential-bearing URL in a local variable.
    return Settings(
        database_url=SecretStr(
            make_url(source.require_database_url())
            .set(database=database)
            .render_as_string(hide_password=False)
        ),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
        db_connect_timeout=source.db_connect_timeout,
    )


def _lease(source: Settings) -> ProcessDatabaseLease:
    try:
        source_name = make_url(source.require_database_url()).database
        query_names = {key.lower() for key in make_url(source.require_database_url()).query}
        valid = (
            make_url(source.require_database_url()).drivername == "postgresql+psycopg"
            and bool(source_name)
            and "test" in source_name.lower().split("_")
            and not (FORBIDDEN_QUERY & query_names)
        )
    except Exception:
        valid = False
    if not valid:
        raise ProcessDatabaseError("PROCESS_DATABASE_SOURCE_INVALID")
    name = f"laicai_test_process_{uuid4().hex}"
    if not NAME_PATTERN.fullmatch(name) or name == source_name:
        raise ProcessDatabaseError("PROCESS_DATABASE_NAME_INVALID")
    settings = _settings(source, name)
    environment = RedactedEnvironment(os.environ)
    environment["LAICAI_DATABASE_URL"] = settings.require_database_url()
    environment["LAICAI_TEST_DATABASE_URL"] = settings.require_database_url()
    environment["LAICAI_MARKET_COLLECTION_ENABLED"] = "0"
    environment["LAICAI_FUND_DISTRIBUTIONS_ENABLED"] = "0"
    environment["LAICAI_FUND_PROFILES_ENABLED"] = "0"
    environment["LAICAI_INCIDENT_MONITOR_ENABLED"] = "0"
    environment["LAICAI_FUND_CASH_SOURCES_ENABLED"] = "0"
    environment["LAICAI_STOCK_PROFILES_ENABLED"] = "0"
    environment["LAICAI_STOCK_DAILY_DISPLAY_ENABLED"] = "0"
    environment["LAICAI_DB_CONNECT_TIMEOUT"] = str(source.db_connect_timeout)
    environment["PYTHONUNBUFFERED"] = "1"
    environment.pop("LAICAI_STATIC_DIR", None)
    return ProcessDatabaseLease(name, settings, environment)


@contextmanager
def isolated_process_database(
    source: Settings, *, preserve_on_error_codes: frozenset[str] = frozenset()
) -> Iterator[ProcessDatabaseLease]:
    """Create/migrate one owned test DB and drop only its exact verified identity.

    Call from a function-scoped fixture. Stop/wait all child processes before
    leaving this context. Creation/permission errors fail, never skip or fall back.
    A mismatched marker or active connection prevents cleanup rather than forcing
    termination. Only the dedicated database receives migration/business writes.
    A caller with an unconfirmed child exit may explicitly preserve the still
    ownership-checked database for closed error codes, even before it connects.
    """
    if type(preserve_on_error_codes) is not frozenset or any(
        type(code) is not str or re.fullmatch(r"[A-Z][A-Z0-9_]{1,80}", code) is None
        for code in preserve_on_error_codes
    ):
        raise ProcessDatabaseError("PROCESS_DATABASE_RETENTION_INVALID")
    lease = _lease(source)
    marker = f"laicai-process-smoke-owner:{uuid4().hex}"
    connection = _connect(_settings(source, "postgres"))
    created = False
    oid = None
    primary_failure = None
    try:
        identity = _fetchone(
            connection,
            "SELECT current_database(), (SELECT oid FROM pg_roles WHERE rolname = current_user)",
            code="PROCESS_DATABASE_ADMIN_IDENTITY_FAILED",
        )
        if (
            identity is None
            or len(identity) != 2
            or identity[0] != "postgres"
            or type(identity[1]) is not int
            or identity[1] <= 0
        ):
            raise ProcessDatabaseError("PROCESS_DATABASE_ADMIN_IDENTITY_MISMATCH")
        owner = identity[1]
        _execute(
            connection,
            sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(lease.name)),
            code="PROCESS_DATABASE_CREATE_FAILED",
        )
        created = True
        row = _metadata(connection, lease.name)
        if (
            row is None
            or len(row) != 3
            or type(row[0]) is not int
            or row[0] <= 0
            or type(row[1]) is not int
            or row[1] != owner
            or row[2] is not None
        ):
            raise ProcessDatabaseError("PROCESS_DATABASE_OWNERSHIP_MISMATCH")
        oid = row[0]
        _execute(
            connection,
            sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(lease.name), sql.Literal(marker)
            ),
            code="PROCESS_DATABASE_MARKER_FAILED",
        )
        _assert_owned(connection, lease.name, oid, owner, marker)
        _assert_target(lease, oid, owner, marker)
        _migrate(lease)
        _assert_owned(connection, lease.name, oid, owner, marker)
        _assert_target(lease, oid, owner, marker)
        yield lease
    except BaseException as error:
        primary_failure = error
        raise
    finally:
        cleanup_failures = []
        try:
            if created:
                # Setup failures use exactly the same ownership check as success.
                _assert_owned(connection, lease.name, oid, owner, marker)
                failure_code = vars(primary_failure).get("code") if primary_failure else None
                preserved = type(failure_code) is str and failure_code in preserve_on_error_codes
                if not preserved:
                    _execute(
                        connection,
                        sql.SQL("DROP DATABASE {}").format(sql.Identifier(lease.name)),
                        code="PROCESS_DATABASE_DROP_FAILED",
                    )
        except ProcessDatabaseError as error:
            cleanup_failures.append(error)
        try:
            _close(connection)
        except ProcessDatabaseError as error:
            cleanup_failures.append(error)
        if cleanup_failures:
            if primary_failure is not None:
                raise BaseExceptionGroup(
                    "Process database operation and cleanup failed",
                    [primary_failure, *cleanup_failures],
                ) from None
            if len(cleanup_failures) == 1:
                raise cleanup_failures[0] from None
            raise ExceptionGroup("Process database cleanup failed", cleanup_failures) from None
