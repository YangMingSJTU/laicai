"""Explicitly owned template0 restore targets; no migrations, Workers or source IO.

The caller must close its tools/connections before context exit. Unconfirmed
tool/commit outcomes named by the caller preserve the exact owned database.
"""

import os
import re
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import uuid4

import psycopg
from process_database_support import NAME_PATTERN as SOURCE_PATTERN
from process_database_support import ProcessDatabaseError, RedactedEnvironment
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings

NAME_PATTERN = re.compile(r"laicai_test_restore_[0-9a-f]{32}\Z", re.ASCII)
MARKER_PREFIX = "laicai-current-worker-restore-owner:"
MARKER_PATTERN = re.compile(re.escape(MARKER_PREFIX) + r"[0-9a-f]{32}\Z", re.ASCII)
CODE_PATTERN = re.compile(r"[A-Z][A-Z0-9_]{1,80}\Z", re.ASCII)
FLAGS = ("LAICAI_CURRENT_WORKER_RESTORE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
GATES = (
    "LAICAI_MARKET_COLLECTION_ENABLED",
    "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
    "LAICAI_FUND_PROFILES_ENABLED",
    "LAICAI_FUND_CASH_SOURCES_ENABLED",
    "LAICAI_STOCK_PROFILES_ENABLED",
    "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
    "LAICAI_INCIDENT_MONITOR_ENABLED",
    "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
)


@dataclass(frozen=True)
class RestoreDatabaseLease:
    name: str
    settings: Settings
    environment: RedactedEnvironment
    oid: int
    owner: int
    marker: str
    owner_name: str = "laicai"


def reject(code):
    raise ProcessDatabaseError("CURRENT_RESTORE_DATABASE_" + code)


def require_opt_in():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        reject("EXPLICIT_ISOLATION_REQUIRED")


def _failure(code, error):
    return ProcessDatabaseError(
        "CURRENT_RESTORE_DATABASE_" + code, getattr(error, "sqlstate", None)
    )


def _endpoint(settings, pattern):
    try:
        url = make_url(settings.require_database_url())
        valid = (
            type(settings) is Settings
            and url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username) == ("127.0.0.1", 15432, "laicai")
            and type(url.database) is str
            and pattern.fullmatch(url.database) is not None
            and not url.query
            and bool(url.password)
            and type(settings.db_connect_timeout) is int
            and 1 <= settings.db_connect_timeout <= 10
        )
    except Exception:
        valid = False
    if not valid:
        reject("ENDPOINT_INVALID")
    return url.database


def _settings(source, database):
    return Settings(
        database_url=SecretStr(
            make_url(source.require_database_url())
            .set(database=database)
            .render_as_string(hide_password=False)
        ),
        static_dir=None,
        db_connect_timeout=source.db_connect_timeout,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
    )


def _environment(settings):
    allowed = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATH", "PATHEXT"}
    result = RedactedEnvironment({k: v for k, v in os.environ.items() if k.upper() in allowed})
    result.update({gate: "0" for gate in GATES})
    result["LAICAI_DATABASE_URL"] = settings.require_database_url()
    result["LAICAI_TEST_DATABASE_URL"] = settings.require_database_url()
    result["LAICAI_DB_CONNECT_TIMEOUT"] = str(settings.db_connect_timeout)
    result["PYTHONUNBUFFERED"] = "1"
    return result


def _connect(settings):
    try:
        # Explicit hostaddr/options prevent inherited libpq address/options from
        # redirecting this fixed local endpoint or removing finite SQL limits.
        return psycopg.connect(
            settings.psycopg_conninfo(),
            autocommit=True,
            connect_timeout=settings.db_connect_timeout,
            hostaddr="127.0.0.1",
            sslmode="disable",
            options="-c statement_timeout=5000 -c lock_timeout=3000",
            application_name="laicai-current-worker-restore",
        )
    except Exception as error:
        failure = _failure("CONNECT_FAILED", error)
    raise failure from None


def _execute(connection, statement, parameters=None, *, code):
    try:
        return connection.execute(statement, parameters)
    except Exception as error:
        failure = _failure(code, error)
    raise failure from None


def _fetchone(connection, statement, parameters=None, *, code):
    try:
        return connection.execute(statement, parameters).fetchone()
    except Exception as error:
        failure = _failure(code, error)
    raise failure from None


def _close(connection):
    try:
        connection.close()
    except Exception as error:
        failure = _failure("CLOSE_FAILED", error)
    else:
        return
    raise failure from None


def _metadata(connection, name):
    return _fetchone(
        connection,
        "SELECT d.oid, d.datdba, shobj_description(d.oid, 'pg_database') "
        "FROM pg_database d WHERE d.datname = %s",
        (name,),
        code="OWNERSHIP_READ_FAILED",
    )


def _lease_valid(lease):
    if (
        type(lease) is not RestoreDatabaseLease
        or type(lease.name) is not str
        or NAME_PATTERN.fullmatch(lease.name) is None
        or type(lease.oid) is not int
        or lease.oid <= 0
        or type(lease.owner) is not int
        or lease.owner <= 0
        or lease.owner_name != "laicai"
        or type(lease.marker) is not str
        or MARKER_PATTERN.fullmatch(lease.marker) is None
    ):
        reject("LEASE_INVALID")
    if _endpoint(lease.settings, NAME_PATTERN) != lease.name:
        reject("LEASE_INVALID")
    if (
        type(lease.environment) is not RedactedEnvironment
        or any(lease.environment.get(gate) != "0" for gate in GATES)
        or any(
            lease.environment.get(name) != lease.settings.require_database_url()
            for name in ("LAICAI_DATABASE_URL", "LAICAI_TEST_DATABASE_URL")
        )
        or any(name.upper().startswith("PG") for name in lease.environment)
    ):
        reject("LEASE_INVALID")


def _assert_owned(connection, lease):
    _lease_valid(lease)
    row = _metadata(connection, lease.name)
    if (
        type(row) is not tuple
        or len(row) != 3
        or type(row[0]) is not int
        or type(row[1]) is not int
        or row != (lease.oid, lease.owner, lease.marker)
    ):
        reject("OWNERSHIP_MISMATCH")


def _check_target(lease, *, empty):
    require_opt_in()
    _lease_valid(lease)
    connection = _connect(lease.settings)
    try:
        _execute(
            connection,
            "BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
            code="READ_BEGIN_FAILED",
        )
        row = _fetchone(
            connection,
            "SELECT current_database(), d.oid, d.datdba, pg_get_userbyid(d.datdba), current_user, "
            "shobj_description(d.oid, 'pg_database') FROM pg_database d "
            "WHERE d.datname = current_database()",
            code="TARGET_IDENTITY_FAILED",
        )
        if (
            type(row) is not tuple
            or len(row) != 6
            or type(row[1]) is not int
            or type(row[2]) is not int
            or row
            != (
                lease.name,
                lease.oid,
                lease.owner,
                lease.owner_name,
                lease.owner_name,
                lease.marker,
            )
        ):
            reject("TARGET_IDENTITY_MISMATCH")
        if empty:
            count = _fetchone(
                connection,
                "SELECT count(*) FROM pg_tables WHERE schemaname='public'",
                code="EMPTY_READ_FAILED",
            )
            if (
                type(count) is not tuple
                or len(count) != 1
                or type(count[0]) is not int
                or count[0] != 0
            ):
                reject("EMPTY_TARGET_REQUIRED")
        _execute(connection, "ROLLBACK", code="READ_END_FAILED")
        return {
            "database": lease.name,
            "oid": lease.oid,
            "owner": lease.owner_name,
            "owner_oid": lease.owner,
            "marker": lease.marker,
        }
    finally:
        _close(connection)


def check_identity(lease):
    """Recheck the actual target identity, including after restore; no writes."""
    return _check_target(lease, empty=False)


def check_empty(lease):
    """Recheck identity and zero public tables immediately before pg_restore."""
    return _check_target(lease, empty=True)


def _preserve(error, codes):
    if error is None:
        return False
    # Cleanup wrappers must not hide an explicitly unconfirmed inner outcome.
    pending = [error]
    visited = 0
    while pending:
        current = pending.pop()
        visited += 1
        if visited > 64:
            return True
        code = vars(current).get("code")
        if type(code) is str and code in codes:
            return True
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
    return False


@contextmanager
def empty_restore_database(
    source_settings: Settings, *, preserve_on_error_codes: frozenset[str] = frozenset()
) -> Iterator[RestoreDatabaseLease]:
    """Create exactly one new owned template0 target; never migrate or adopt it."""
    require_opt_in()
    if type(preserve_on_error_codes) is not frozenset or any(
        type(code) is not str or CODE_PATTERN.fullmatch(code) is None
        for code in preserve_on_error_codes
    ):
        reject("RETENTION_INVALID")
    source_name = _endpoint(source_settings, SOURCE_PATTERN)
    name = "laicai_test_restore_" + uuid4().hex
    marker = MARKER_PREFIX + uuid4().hex
    if (
        NAME_PATTERN.fullmatch(name) is None
        or name == source_name
        or MARKER_PATTERN.fullmatch(marker) is None
    ):
        reject("NAME_INVALID")
    settings = _settings(source_settings, name)
    admin = _connect(_settings(source_settings, "postgres"))
    lease, created, primary_failure = None, False, None
    try:
        owner = _fetchone(
            admin,
            "SELECT current_database(), current_user, "
            "(SELECT oid FROM pg_roles WHERE rolname = current_user)",
            code="ADMIN_IDENTITY_FAILED",
        )
        if (
            type(owner) is not tuple
            or len(owner) != 3
            or owner[:2] != ("postgres", "laicai")
            or type(owner[2]) is not int
            or owner[2] <= 0
        ):
            reject("ADMIN_IDENTITY_MISMATCH")
        _execute(
            admin,
            sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(name)),
            code="CREATE_FAILED",
        )
        created = True
        original = _metadata(admin, name)
        if (
            type(original) is not tuple
            or len(original) != 3
            or type(original[0]) is not int
            or original[0] <= 0
            or type(original[1]) is not int
            or original[1] != owner[2]
            or original[2] is not None
        ):
            reject("OWNERSHIP_MISMATCH")
        lease = RestoreDatabaseLease(
            name, settings, _environment(settings), original[0], owner[2], marker
        )
        _execute(
            admin,
            sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(name), sql.Literal(marker)
            ),
            code="MARKER_FAILED",
        )
        _assert_owned(admin, lease)
        check_empty(lease)
        yield lease
    except BaseException as error:
        primary_failure = error
        raise
    finally:
        failures = []
        try:
            if created:
                if lease is None:
                    reject("CLEANUP_OWNERSHIP_UNCONFIRMED")
                _assert_owned(admin, lease)
                if not _preserve(primary_failure, preserve_on_error_codes):
                    sessions = _fetchone(
                        admin,
                        "SELECT count(*) FROM pg_stat_activity WHERE datname = %s",
                        (lease.name,),
                        code="SESSION_READ_FAILED",
                    )
                    if (
                        type(sessions) is not tuple
                        or len(sessions) != 1
                        or type(sessions[0]) is not int
                        or sessions[0] != 0
                    ):
                        reject("ACTIVE_SESSIONS")
                    _execute(
                        admin,
                        sql.SQL("DROP DATABASE {}").format(sql.Identifier(lease.name)),
                        code="DROP_FAILED",
                    )
                    if _metadata(admin, lease.name) is not None:
                        reject("REMOVAL_UNCONFIRMED")
        except BaseException as error:
            failures.append(error)
        try:
            _close(admin)
        except BaseException as error:
            failures.append(error)
        if failures:
            if primary_failure is not None:
                raise BaseExceptionGroup(
                    "Owned restore operation and cleanup failed", [primary_failure, *failures]
                ) from None
            if len(failures) == 1:
                raise failures[0] from None
            raise BaseExceptionGroup("Owned restore cleanup failed", failures) from None
