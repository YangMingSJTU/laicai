"""Engine-local restore preview guard; importing performs no IO.

This controls SQL issued through the installed SQLAlchemy engine, not arbitrary
Python, DBAPI handles or an untrusted restored function/operator implementation.
The coordinator must first admit the restored schema/catalog and owned identity.
"""

import re
from collections.abc import Mapping

from sqlalchemy import event
from sqlalchemy.sql import operators, visitors
from sqlalchemy.sql.elements import ColumnClause, TextClause
from sqlalchemy.sql.functions import FunctionElement
from sqlalchemy.sql.selectable import SelectBase
from sqlalchemy.types import TypeEngine

_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}\Z", re.ASCII)
_SYSTEM = re.compile(r"[1-9][0-9]{0,19}\Z", re.ASCII)
_MARKER = re.compile(r"laicai-local-backup-restore:[0-9a-f]{32}\Z", re.ASCII)
_IDENTITY_KEYS = frozenset(("database", "oid", "owner", "owner_oid", "marker", "system_identifier"))
_INSTALLED = "_laicai_restore_preview_readonly"
_ATTESTED = "_laicai_restore_preview_attested"
_PENDING = "_laicai_restore_preview_identity_pending"
_INTERNAL = "_laicai_restore_preview_internal"
TRANSACTION_SQL = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
TRANSACTION_COMPATIBILITY = (TRANSACTION_SQL, "SET TRANSACTION READ ONLY")
IDENTITY_SQL = """SELECT current_database()::text AS database,
    d.oid::bigint AS oid, pg_catalog.pg_get_userbyid(d.datdba)::text AS owner,
    d.datdba::bigint AS owner_oid,
    pg_catalog.shobj_description(d.oid, 'pg_database') AS marker,
    (pg_catalog.pg_control_system()).system_identifier::text AS system_identifier,
    current_user::text AS connected_user,
    pg_catalog.current_setting('transaction_read_only') AS read_only,
    pg_catalog.current_setting('transaction_isolation') AS isolation
    FROM pg_catalog.pg_database d WHERE d.datname = current_database()"""

# Exact literals used by the existing health reader. This is a fixed inventory,
# not a parser which admits arbitrary SELECT/function text.
HEALTH_TABLES = (
    "alembic_version",
    "instruments",
    "worker_checks",
    "platform_metadata",
    "watchlist_items",
    "procrastinate_jobs",
    "observations",
    "data_snapshots",
    "research_runs",
    "research_attempts",
    "strategy_drafts",
    "strategy_releases",
    "strategy_instances",
    "strategy_commands",
    "strategy_release_visibility",
    "backtest_datasets",
    "backtest_runs",
    "backtest_attempts",
    "backtest_reports",
    "predictions",
    "prediction_evaluations",
    "simulation_accounts",
    "simulation_facts",
    "simulation_commands",
    "simulation_open_evidence",
    "confirmation_runs",
    "confirmation_attempts",
    "decision_windows",
    "account_valuations",
    "valuation_jobs",
    "simulation_action_evidence",
    "action_jobs",
    "simulation_benchmark_pairs",
    "account_comparisons",
    "comparison_jobs",
    "strategy_observations",
    "fund_distribution_snapshots",
    "decision_receipts",
    "platform_incidents",
    "platform_incident_events",
    "platform_task_source_capture",
    "platform_task_source_events",
    "platform_task_source_deliveries",
    "fund_profile_snapshots",
    "stock_profile_snapshots",
    "stock_profile_receipts",
    "stock_distribution_query_snapshots",
    "stock_distribution_query_receipts",
    "platform_confirmation_source_capture",
    "platform_valuation_source_capture",
    "platform_corporate_source_capture",
    "platform_comparison_source_capture",
    "platform_decision_source_capture",
    "stock_daily_snapshots",
    "stock_daily_receipts",
    "fund_cash_source_snapshots",
    "fund_cash_source_receipts",
    "fund_cash_recovery_events",
    "platform_security_audit_events",
    "market_exchange_schedule_receipts",
    "stock_cash_evidence_snapshots",
    "stock_cash_evidence_receipts",
    "market_calendar_collection_receipts",
    "stock_share_evidence_snapshots",
    "stock_share_evidence_receipts",
    "platform_operation_audit_events",
    "platform_sensitive_access_events",
    "intraday_quotes",
    "intraday_rules",
    "intraday_events",
    "intraday_commands",
    "intraday_runtime",
)
HEALTH_TABLES_SQL = "SELECT " + ", ".join(f"to_regclass('public.{name}')" for name in HEALTH_TABLES)
RAW_READ_SQL = (
    "SET LOCAL TIME ZONE 'UTC'",
    "SELECT 1",
    "SELECT current_database()",
    "SELECT current_database(), oid FROM pg_database WHERE datname=current_database()",
    "SELECT oid FROM pg_database WHERE datname = current_database()",
    "SELECT version_num FROM alembic_version",
    "SELECT version_num FROM public.alembic_version",
    "SELECT version_num FROM public.alembic_version ORDER BY version_num",
    "SELECT value FROM platform_metadata WHERE key = 'queue_schema_version'",
    HEALTH_TABLES_SQL,
)
SAFE_FUNCTIONS = frozenset(
    (
        "count",
        "min",
        "max",
        "sum",
        "avg",
        "coalesce",
        "nullif",
        "octet_length",
        "length",
        "lower",
        "upper",
        "row_number",
        "rank",
        "dense_rank",
    )
)
_SAFE_CUSTOM_OPERATORS = frozenset(("->", "->>", "#>", "#>>", "@>", "<@", "?", "?|", "?&"))
_RAW_READ = frozenset(" ".join(item.split()) for item in RAW_READ_SQL)
_IDENTITY_QUERY = " ".join(IDENTITY_SQL.split())


class PreviewDatabaseError(ValueError):
    """Closed diagnostics only; never attach driver messages or credentials."""

    def __init__(self, code="RESTORE_PREVIEW_DATABASE_REJECTED"):
        allowed = {
            "RESTORE_PREVIEW_DATABASE_REJECTED",
            "RESTORE_PREVIEW_DATABASE_IDENTITY_INVALID",
            "RESTORE_PREVIEW_DATABASE_IDENTITY_MISMATCH",
            "RESTORE_PREVIEW_DATABASE_UNCONFIRMED",
            "RESTORE_PREVIEW_DATABASE_READONLY_REQUIRED",
            "RESTORE_PREVIEW_SQL_REJECTED",
        }
        self.code = (
            code if type(code) is str and code in allowed else ("RESTORE_PREVIEW_DATABASE_REJECTED")
        )
        super().__init__(self.code)


def _identity(value):
    if (
        type(value) is not dict
        or set(value) != _IDENTITY_KEYS
        or any(
            type(value[key]) is not str or not _NAME.fullmatch(value[key])
            for key in ("database", "owner")
        )
        or any(
            type(value[key]) is not int or not 0 < value[key] <= 4_294_967_295
            for key in ("oid", "owner_oid")
        )
        or type(value["marker"]) is not str
        or not _MARKER.fullmatch(value["marker"])
        or type(value["system_identifier"]) is not str
        or not _SYSTEM.fullmatch(value["system_identifier"])
        or int(value["system_identifier"]) > 18_446_744_073_709_551_615
    ):
        raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_IDENTITY_INVALID")
    return dict(value)


def _raw(value):
    if type(value) is not str or len(value) > 32_768:
        raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
    return " ".join(value.split())


def _admit(statement):
    if isinstance(statement, TextClause):
        sql = _raw(statement.text)
        if sql not in _RAW_READ and sql not in TRANSACTION_COMPATIBILITY:
            raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
        if statement._bindparams:
            raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
        return
    if not isinstance(statement, SelectBase):
        raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
    for node in visitors.iterate(statement):
        if (
            not type(node).__module__.startswith("sqlalchemy.")
            or isinstance(node, TextClause)
            or getattr(node, "is_dml", False)
            or getattr(node, "_for_update_arg", None) is not None
            or any(
                getattr(node, attr, ())
                for attr in ("_prefixes", "_suffixes", "_hints", "_statement_hints")
            )
        ):
            raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
        if isinstance(node, FunctionElement):
            if getattr(node, "name", "").lower() not in SAFE_FUNCTIONS or tuple(
                getattr(node, "packagenames", ())
            ) not in ((), ("pg_catalog",)):
                raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
        if isinstance(node, ColumnClause) and node.is_literal and node.name != "*":
            raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
        for attr in ("operator", "modifier"):
            operator = getattr(node, attr, None)
            if isinstance(operator, operators.custom_op) and (
                operator.opstring not in _SAFE_CUSTOM_OPERATORS
            ):
                raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
        for attr in ("name", "schema"):
            name = getattr(node, attr, None)
            if getattr(name, "quote", None) is False and not _NAME.fullmatch(str(name)):
                raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
        data_type = getattr(node, "type", None)
        if isinstance(data_type, TypeEngine) and not type(data_type).__module__.startswith(
            "sqlalchemy."
        ):
            raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")


def install_readonly_engine(engine, identity: dict) -> None:
    """Attach once, before opening preview connections; no connection is opened here."""
    expected = _identity(identity)
    if getattr(getattr(engine, "dialect", None), "name", None) != "postgresql":
        raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_REJECTED")
    previous = getattr(engine, _INSTALLED, None)
    if previous is not None:
        if previous != expected:
            raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_IDENTITY_MISMATCH")
        return
    token = object()

    def attest(connection):
        connection.info[_INTERNAL] = token
        result = None
        primary = None
        try:
            result = connection.exec_driver_sql(IDENTITY_SQL)
            actual = result.mappings().one()
            if not isinstance(actual, Mapping) or set(actual) != _IDENTITY_KEYS | {
                "connected_user",
                "read_only",
                "isolation",
            }:
                raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_IDENTITY_MISMATCH")
            if _identity({key: actual[key] for key in _IDENTITY_KEYS}) != expected or (
                actual["connected_user"] != expected["owner"]
            ):
                raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_IDENTITY_MISMATCH")
            if actual["read_only"] != "on" or actual["isolation"] != "repeatable read":
                raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_READONLY_REQUIRED")
        except BaseException as error:
            primary = (
                error
                if not isinstance(error, Exception) or isinstance(error, PreviewDatabaseError)
                else PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_UNCONFIRMED")
            )
        finally:
            connection.info.pop(_INTERNAL, None)
            if result is not None:
                try:
                    result.close()
                except BaseException as error:
                    cleanup = (
                        error
                        if not isinstance(error, Exception)
                        else PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_UNCONFIRMED")
                    )
                    if primary is not None:
                        raise BaseExceptionGroup(
                            "RESTORE_PREVIEW_DATABASE_UNCONFIRMED", [primary, cleanup]
                        ) from None
                    raise cleanup from None
        if primary is not None:
            raise primary from None
        connection.info.pop(_PENDING, None)
        connection.info[_ATTESTED] = token

    def begin(connection):
        connection.info.pop(_ATTESTED, None)
        connection.info.pop(_PENDING, None)
        connection.info[_INTERNAL] = token
        try:
            connection.exec_driver_sql(TRANSACTION_SQL)
        except Exception:
            raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_UNCONFIRMED") from None
        finally:
            connection.info.pop(_INTERNAL, None)
        connection.info[_PENDING] = token

    def clear(connection):
        connection.info.pop(_ATTESTED, None)
        connection.info.pop(_PENDING, None)

    def before_execute(connection, statement, multiparams, params, options):
        _admit(statement)

    def before_cursor(connection, cursor, sql, parameters, context, many):
        literal = _raw(sql)
        if connection.info.get(_INTERNAL) is token:
            if literal not in (_IDENTITY_QUERY, TRANSACTION_SQL) or parameters or many:
                raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
            return sql, parameters
        compiled = getattr(context, "compiled", None)
        if compiled is None:
            if literal not in _RAW_READ and literal not in TRANSACTION_COMPATIBILITY:
                raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
            if parameters or many:
                raise PreviewDatabaseError("RESTORE_PREVIEW_SQL_REJECTED")
        else:
            _admit(compiled.statement)
        if literal in TRANSACTION_COMPATIBILITY:
            # Readers may repeat the original SET before their first query.
            # Never rewrite it or permit a late isolation-level change.
            if connection.info.get(_PENDING) is not token:
                raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_READONLY_REQUIRED")
            return sql, parameters
        if connection.info.get(_PENDING) is token:
            attest(connection)
        if connection.info.get(_ATTESTED) is not token:
            raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_READONLY_REQUIRED")
        return sql, parameters

    def options(connection, values):
        if (
            "isolation_level" in values
            and values["isolation_level"] != "REPEATABLE READ"
            or "postgresql_readonly" in values
            and values["postgresql_readonly"] is not True
            or values.get("autocommit") is True
        ):
            raise PreviewDatabaseError("RESTORE_PREVIEW_DATABASE_READONLY_REQUIRED")

    event.listen(engine, "before_execute", before_execute)
    event.listen(engine, "before_cursor_execute", before_cursor, retval=True)
    event.listen(engine, "set_connection_execution_options", options)
    event.listen(engine, "set_engine_execution_options", options)
    event.listen(engine, "begin", begin)
    event.listen(engine, "commit", clear)
    event.listen(engine, "rollback", clear)
    setattr(engine, _INSTALLED, expected)
