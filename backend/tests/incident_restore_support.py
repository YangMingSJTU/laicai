"""Narrow owned 0028 restore lifecycle and additive 0029 preservation checks.

No default of process_database_support or the old exact-name audits is changed.
The caller performs preservation checks before explicitly calling upgrade().
"""

import os
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from runpy import run_path
from uuid import uuid4

import daily_upgrade_preservation as catalog_support
import process_database_support as owned
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings

SOURCE = "laicai_test_current_chain_accepted20261011"
FLAGS = ("LAICAI_INCIDENT_UPGRADE_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
FROM = "0028_decision_receipts"
TO = "0029_alert_ledger"
NEW_TABLES = {"platform_incidents", "platform_incident_events"}
NEW_SEQUENCE = "platform_incident_events_sequence_seq"
MARKER_PREFIX = "laicai-incident-upgrade-owner:"
NEW_FUNCTIONS = {
    "require_platform_incident_lock()",
    "validate_platform_incident_binding()",
    "validate_platform_incident_event()",
    "require_platform_incident_first_event()",
}
BIN = Path(__file__).resolve().parents[2] / ".tools" / "postgresql-17.11" / "pgsql" / "bin"
normalize_constraint = run_path(
    str(Path(__file__).resolve().parents[2] / "scripts" / "verify_restore.py"),
    run_name="incident_restore_verification",
)["normalize_constraint"]


@dataclass(frozen=True)
class RestoreLease:
    name: str
    settings: Settings
    environment: owned.RedactedEnvironment
    oid: int
    owner: int
    marker: str


def reject(code):
    raise owned.ProcessDatabaseError("INCIDENT_UPGRADE_" + code)


def check_source(settings):
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        reject("EXPLICIT_ISOLATION_REQUIRED")
    try:
        url = make_url(settings.require_database_url())
        valid = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", SOURCE)
            and not url.query
            and bool(url.password)
        )
    except Exception:
        valid = False
    if not valid:
        reject("EXACT_SOURCE_REQUIRED")


def source_settings():
    try:
        value = Settings(
            database_url=SecretStr(os.environ.get("LAICAI_TEST_DATABASE_URL", "")),
            static_dir=None,
            market_collection_enabled=False,
            fund_distributions_enabled=False,
            fund_profiles_enabled=False,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=False,
            stock_daily_display_enabled=False,
            incident_monitor_enabled=False,
        )
        check_source(value)
        return value
    except owned.ProcessDatabaseError:
        raise
    except Exception:
        reject("EXACT_SOURCE_REQUIRED")


def tool_environment(settings):
    check_source(settings)
    # Explicit endpoints are argv; inherited libpq service/host settings may not
    # redirect them. The password exists only in a repr-redacted child environment.
    result = owned.RedactedEnvironment(
        {key: value for key, value in os.environ.items() if not key.upper().startswith("PG")}
    )
    result["PGPASSWORD"] = make_url(settings.require_database_url()).password
    result["PGCONNECT_TIMEOUT"] = "3"
    return result


def run_tool(operation, lease, archive, settings):
    check_source(settings)
    if not owned.NAME_PATTERN.fullmatch(lease.name) or lease.name == SOURCE:
        reject("OWNED_TARGET_REQUIRED")
    if operation not in {"dump", "restore"}:
        reject("TOOL_OPERATION_INVALID")
    name = "pg_dump" if operation == "dump" else "pg_restore"
    executable = BIN / (name + ".exe")
    if not executable.is_file():
        reject("POSTGRES_TOOLS_REQUIRED")
    target = SOURCE if operation == "dump" else lease.name
    arguments = [
        str(executable),
        "--host=127.0.0.1",
        "--port=15432",
        "--username=laicai",
        "--dbname=" + target,
        "--no-password",
    ]
    arguments.extend(
        ["--format=custom", "--file=" + str(archive)]
        if operation == "dump"
        else ["--no-owner", "--exit-on-error", "--single-transaction", str(archive)]
    )
    try:
        result = subprocess.run(
            arguments,
            env=tool_environment(settings),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=120,
            check=False,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
    except Exception:
        reject("TOOL_FAILED")
    if result.returncode:
        reject("TOOL_FAILED")


def check_tools(settings):
    environment = tool_environment(settings)
    for name in ("pg_dump", "pg_restore"):
        executable = BIN / (name + ".exe")
        if not executable.is_file():
            reject("POSTGRES_TOOLS_REQUIRED")
        try:
            result = subprocess.run(
                [str(executable), "--version"],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                timeout=10,
                check=False,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except Exception:
            reject("POSTGRES_VERSION_UNAVAILABLE")
        if result.returncode or b"17.11" not in result.stdout:
            reject("POSTGRES_VERSION_MISMATCH")


@contextmanager
def restored_database(settings, archive):
    """Dump source read-only; restore into an empty marked DB, never pre-migrate.

    The archive is newly/exclusively created and retained for the caller. Cleanup
    refuses an identity/ownership mismatch or live connection, never FORCE.
    """
    check_source(settings)
    check_tools(settings)
    archive = Path(archive)
    if (
        not archive.is_absolute()
        or not archive.parent.is_dir()
        or archive.parent.is_symlink()
        or archive.is_symlink()
    ):
        reject("ARCHIVE_PATH_INVALID")
    try:
        with archive.open("xb"):
            pass
    except Exception:
        reject("ARCHIVE_EXISTS_OR_UNAVAILABLE")
    lease = owned._lease(settings)
    for key in list(lease.environment):
        if key.upper().startswith("PG"):
            lease.environment.pop(key)
    lease.settings.incident_monitor_enabled = False
    lease.settings.fund_distributions_enabled = False
    lease.settings.fund_profiles_enabled = False
    lease.settings.fund_cash_sources_enabled = False
    lease.settings.stock_profiles_enabled = False
    lease.environment["LAICAI_INCIDENT_MONITOR_ENABLED"] = "0"
    lease.environment["LAICAI_FUND_DISTRIBUTIONS_ENABLED"] = "0"
    lease.environment["LAICAI_FUND_PROFILES_ENABLED"] = "0"
    lease.environment["LAICAI_FUND_CASH_SOURCES_ENABLED"] = "0"
    lease.environment["LAICAI_STOCK_PROFILES_ENABLED"] = "0"
    run_tool("dump", lease, archive, settings)
    if archive.stat().st_size == 0:
        reject("ARCHIVE_EMPTY")
    connection = owned._connect(owned._settings(settings, "postgres"))
    marker = MARKER_PREFIX + uuid4().hex
    created, oid, owner, primary = False, None, None, None
    try:
        identity = owned._fetchone(
            connection,
            "SELECT current_database(), (SELECT oid FROM pg_roles WHERE rolname=current_user)",
            code="INCIDENT_UPGRADE_ADMIN_IDENTITY_FAILED",
        )
        if (
            identity is None
            or len(identity) != 2
            or identity[0] != "postgres"
            or type(identity[1]) is not int
            or identity[1] <= 0
        ):
            reject("ADMIN_IDENTITY_MISMATCH")
        owner = identity[1]
        if owned._metadata(connection, lease.name) is not None:
            reject("OWNED_NAME_ALREADY_EXISTS")
        owned._execute(
            connection,
            sql.SQL("CREATE DATABASE {} TEMPLATE template0").format(sql.Identifier(lease.name)),
            code="INCIDENT_UPGRADE_CREATE_FAILED",
        )
        created = True
        row = owned._metadata(connection, lease.name)
        if (
            row is None
            or len(row) != 3
            or type(row[0]) is not int
            or row[0] <= 0
            or row[1] != owner
            or row[2] is not None
        ):
            reject("OWNERSHIP_MISMATCH")
        oid = row[0]
        owned._execute(
            connection,
            sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(lease.name), sql.Literal(marker)
            ),
            code="INCIDENT_UPGRADE_MARKER_FAILED",
        )
        owned._assert_owned(connection, lease.name, oid, owner, marker)
        owned._assert_target(lease, oid, owner, marker)
        run_tool("restore", lease, archive, settings)
        owned._assert_owned(connection, lease.name, oid, owner, marker)
        owned._assert_target(lease, oid, owner, marker)
        yield RestoreLease(lease.name, lease.settings, lease.environment, oid, owner, marker)
    except BaseException as error:
        primary = error
        raise
    finally:
        failures = []
        try:
            if created:
                owned._assert_owned(connection, lease.name, oid, owner, marker)
                owned._execute(
                    connection,
                    sql.SQL("DROP DATABASE {}").format(sql.Identifier(lease.name)),
                    code="INCIDENT_UPGRADE_DROP_FAILED",
                )
        except owned.ProcessDatabaseError as error:
            failures.append(error)
        try:
            owned._close(connection)
        except owned.ProcessDatabaseError as error:
            failures.append(error)
        if failures:
            if primary is not None:
                raise BaseExceptionGroup(
                    "Incident restore and ownership cleanup failed", [primary, *failures]
                ) from None
            if len(failures) == 1:
                raise failures[0] from None
            raise ExceptionGroup("Incident ownership cleanup failed", failures) from None


def upgrade(lease):
    """Only after the caller proves restored 0028 is byte/logically identical."""
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        reject("EXPLICIT_ISOLATION_REQUIRED")
    if (
        type(lease) is not RestoreLease
        or not owned.NAME_PATTERN.fullmatch(lease.name)
        or type(lease.oid) is not int
        or lease.oid <= 0
        or type(lease.owner) is not int
        or lease.owner <= 0
        or type(lease.marker) is not str
        or not lease.marker.startswith(MARKER_PREFIX)
    ):
        reject("OWNED_TARGET_REQUIRED")
    url = make_url(lease.settings.require_database_url())
    if (
        url.drivername != "postgresql+psycopg"
        or (url.host, url.port, url.username, url.database)
        != ("127.0.0.1", 15432, "laicai", lease.name)
        or url.query
        or any(
            getattr(lease.settings, key) is not False
            for key in (
                "market_collection_enabled",
                "fund_distributions_enabled",
                "fund_profiles_enabled",
                "fund_cash_sources_enabled",
                "stock_profiles_enabled",
                "stock_daily_display_enabled",
                "incident_monitor_enabled",
            )
        )
        or any(
            lease.environment.get(key) != "0"
            for key in (
                "LAICAI_MARKET_COLLECTION_ENABLED",
                "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
                "LAICAI_FUND_PROFILES_ENABLED",
                "LAICAI_FUND_CASH_SOURCES_ENABLED",
                "LAICAI_STOCK_PROFILES_ENABLED",
                "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
                "LAICAI_INCIDENT_MONITOR_ENABLED",
            )
        )
        or any(
            lease.environment.get(key) != lease.settings.require_database_url()
            for key in ("LAICAI_DATABASE_URL", "LAICAI_TEST_DATABASE_URL")
        )
        or any(key.upper().startswith("PG") for key in lease.environment)
    ):
        reject("OWNED_TARGET_REQUIRED")
    connection = owned._connect(owned._settings(lease.settings, "postgres"))
    try:
        owned._assert_owned(connection, lease.name, lease.oid, lease.owner, lease.marker)
        owned._assert_target(lease, lease.oid, lease.owner, lease.marker)
        owned._migrate(lease)
        owned._assert_owned(connection, lease.name, lease.oid, lease.owner, lease.marker)
        owned._assert_target(lease, lease.oid, lease.owner, lease.marker)
    finally:
        owned._close(connection)


def catalog_snapshot(engine):
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            connection.execute(text("SET LOCAL search_path TO pg_catalog,public"))
            identity = tuple(
                connection.execute(
                    text(
                        "SELECT current_database(),current_user,"
                        "host(inet_server_addr()),inet_server_port()"
                    )
                ).one()
            )
            if identity != (engine.url.database, "laicai", "127.0.0.1", 15432) or not (
                engine.url.database == SOURCE
                or owned.NAME_PATTERN.fullmatch(engine.url.database or "")
            ):
                reject("CONNECTED_IDENTITY_MISMATCH")
            revision = list(
                connection.scalars(text("SELECT version_num FROM public.alembic_version"))
            )
            result = catalog_support._catalog(connection)
            catalog_support._enabled(result)
    # Only pg_dump's already-reviewed equivalent array cast distribution is
    # normalised, never arbitrary types, clauses, function text or trigger state.
    for group in result["constraints"].values():
        for definition in group.values():
            definition[1] = normalize_constraint(definition[1])
    for group in result["indexes"].values():
        for definition in group.values():
            definition[0] = normalize_constraint(definition[0])
    return revision, result


def verify_delta(before, after):
    catalog_support._enabled(after)
    for category in ("columns", "constraints", "indexes", "triggers", "constraint_triggers"):
        if {
            key: value for key, value in after[category].items() if key not in NEW_TABLES
        } != before[category]:
            reject("ORIGINAL_CATALOG_CHANGED")
        if set(after[category]) - set(before[category]) - NEW_TABLES:
            reject("UNEXPECTED_CATALOG_OBJECT")
    if set(after["columns"]) != set(before["columns"]) | NEW_TABLES:
        reject("TABLE_SET_CHANGED")
    if any(after[key] != before[key] for key in ("enums", "composites")):
        reject("QUEUE_TYPE_CHANGED")
    if set(after["functions"]) != set(before["functions"]) | NEW_FUNCTIONS or any(
        after["functions"][name] != value for name, value in before["functions"].items()
    ):
        reject("ORIGINAL_FUNCTION_CHANGED")
    if set(after["sequences"]) != set(before["sequences"]) | {NEW_SEQUENCE} or any(
        after["sequences"][name] != value for name, value in before["sequences"].items()
    ):
        reject("ORIGINAL_SEQUENCE_CHANGED")
    if after["sequences"][NEW_SEQUENCE] != [
        "bigint",
        1,
        1,
        9223372036854775807,
        1,
        False,
        1,
        1,
        False,
    ]:
        reject("NEW_SEQUENCE_NOT_INITIAL")
    wanted = {
        "platform_incidents": {
            "incident_binding_insert",
            "incident_binding_requires_first_event",
            "immutable_history",
        },
        "platform_incident_events": {"incident_event_insert", "immutable_history"},
    }
    if any(set(after["triggers"].get(table, {})) != names for table, names in wanted.items()):
        reject("NEW_TRIGGER_SET_INVALID")


def verify_rows(before, after):
    if set(after) != set(before) | NEW_TABLES:
        reject("TABLE_FINGERPRINT_SET_CHANGED")
    if any(
        after[key] != value
        for key, value in before.items()
        if key not in {"schema", "alembic_version"}
    ):
        reject("ORIGINAL_ROWS_CHANGED")
    if any(after[name]["count"] != 0 for name in NEW_TABLES):
        reject("NEW_TABLE_NOT_EMPTY")
    if before["alembic_version"]["count"] != 1 or after["alembic_version"]["count"] != 1:
        reject("MIGRATION_RECEIPT_INVALID")
