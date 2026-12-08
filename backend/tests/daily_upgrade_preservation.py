"""Read-only 0017 -> 0028 preservation acceptance; not a migration or CLI.

Call capture(engine) before the explicit upgrade and verify(engine, baseline)
after it, while every API/Worker writer is stopped. No business rows, passwords
or connection exceptions are returned. The two permitted targets are deliberate.
"""

import hashlib
import json
import os
from importlib.metadata import version

from psycopg import sql
from sqlalchemy import text

CONTRACT = "daily-upgrade-preservation/v1"
FROM_REVISION = "0017_comparison_reports"
TO_REVISION = "0028_decision_receipts"
DATABASES = {"laicai_preview", "laicai_test_daily_upgrade_preflight20261011"}
NEW_TABLES = {"strategy_observations", "fund_distribution_snapshots", "decision_receipts"}
NEW_SEQUENCES = {"strategy_observations_sequence_seq", "decision_receipts_sequence_seq"}
DIAGNOSTIC = "successor_reason_code"
DIAGNOSTIC_CHECK = "decision_windows_successor_reason_code_check"
CHANGED_FUNCTION = "preserve_decision_window_binding()"
NEW_FUNCTION = "validate_registered_observation()"

# Fixed PostgreSQL 17.11 catalog fixture for the reviewed 0026/0027/0028 DDL.
# Independently read from the retained, verified current-chain 0028 database on
# 2026-10-11, never learned from the database being checked. New sequence runtime
# state is checked separately: the reference database already used one sequence.
APPROVED_DELTA_SHA256 = "23706f4120978b2fba333423a4da3184f29ebd19eda8a5843507ecaf64841bc8"

CATALOG_SQL = {
    "columns": """
        SELECT c.relname,a.attname,format_type(a.atttypid,a.atttypmod),
               a.attnotnull,a.attidentity,a.attgenerated,
               pg_get_expr(d.adbin,d.adrelid),
               CASE WHEN a.attcollation=0 THEN NULL ELSE nc.nspname||'.'||co.collname END
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid
        LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
        LEFT JOIN pg_collation co ON co.oid=a.attcollation
        LEFT JOIN pg_namespace nc ON nc.oid=co.collnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p')
          AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY c.relname,a.attnum
    """,
    "constraints": """
        SELECT r.relname,c.conname,c.contype,pg_get_constraintdef(c.oid),c.convalidated
        FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid
        JOIN pg_namespace n ON n.oid=r.relnamespace
        WHERE n.nspname='public' ORDER BY r.relname,c.conname
    """,
    "indexes": """
        SELECT r.relname,c.relname,pg_get_indexdef(i.indexrelid),
               i.indisvalid,i.indisready,i.indislive
        FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
        JOIN pg_class r ON r.oid=i.indrelid JOIN pg_namespace n ON n.oid=r.relnamespace
        WHERE n.nspname='public' ORDER BY r.relname,c.relname
    """,
    "triggers": """
        SELECT c.relname,t.tgname,pg_get_triggerdef(t.oid),t.tgenabled
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY c.relname,t.tgname
    """,
    "constraint_triggers": """
        SELECT owner.relname,c.conname,c.contype,refns.nspname||'.'||ref.relname,
               attachedns.nspname||'.'||attached.relname,t.tgtype,
               pn.nspname||'.'||p.proname||'('||pg_get_function_identity_arguments(p.oid)||')',
               t.tgdeferrable,t.tginitdeferred,t.tgattr::text,
               pg_get_expr(t.tgqual,t.tgrelid),t.tgnargs,encode(t.tgargs,'hex'),t.tgenabled
        FROM pg_trigger t JOIN pg_constraint c ON c.oid=t.tgconstraint
        JOIN pg_class owner ON owner.oid=c.conrelid
        JOIN pg_namespace ownns ON ownns.oid=owner.relnamespace
        JOIN pg_class attached ON attached.oid=t.tgrelid
        JOIN pg_namespace attachedns ON attachedns.oid=attached.relnamespace
        LEFT JOIN pg_class ref ON ref.oid=c.confrelid
        LEFT JOIN pg_namespace refns ON refns.oid=ref.relnamespace
        JOIN pg_proc p ON p.oid=t.tgfoid JOIN pg_namespace pn ON pn.oid=p.pronamespace
        WHERE ownns.nspname='public' AND t.tgisinternal
        ORDER BY owner.relname,c.conname,attachedns.nspname,attached.relname,t.tgtype,p.proname
    """,
    "enums": """
        SELECT t.typname,e.enumlabel FROM pg_type t
        JOIN pg_namespace n ON n.oid=t.typnamespace
        LEFT JOIN pg_enum e ON e.enumtypid=t.oid
        WHERE n.nspname='public' AND t.typtype='e'
        ORDER BY t.typname,e.enumsortorder
    """,
    "composites": """
        SELECT t.typname,a.attnum,a.attname,format_type(a.atttypid,a.atttypmod),
               a.attndims,a.attnotnull,
               CASE WHEN a.attcollation=0 THEN NULL ELSE nc.nspname||'.'||co.collname END
        FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
        JOIN pg_class c ON c.oid=t.typrelid
        LEFT JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
        LEFT JOIN pg_collation co ON co.oid=a.attcollation
        LEFT JOIN pg_namespace nc ON nc.oid=co.collnamespace
        WHERE n.nspname='public' AND t.typtype='c' AND c.relkind='c'
        ORDER BY t.typname,a.attnum
    """,
    "functions": """
        SELECT p.proname||'('||pg_get_function_identity_arguments(p.oid)||')',
               pg_get_functiondef(p.oid)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.prokind IN ('f','p')
        ORDER BY p.proname,pg_get_function_identity_arguments(p.oid)
    """,
    "sequences": """
        SELECT sequencename,data_type::text,start_value,min_value,max_value,
               increment_by,cycle,cache_size
        FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename
    """,
}


class PreservationRejected(ValueError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code):
    raise PreservationRejected("DAILY_UPGRADE_" + code)


def _digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def _guard(engine):
    if os.environ.get("LAICAI_DAILY_UPGRADE_AUDIT") != "1":
        _reject("EXPLICIT_AUDIT_REQUIRED")
    try:
        url = engine.url
        accepted = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username) == ("127.0.0.1", 15432, "laicai")
            and url.database in DATABASES
            and not url.query
        )
    except Exception:
        accepted = False
    if not accepted:
        _reject("EXACT_TARGET_REQUIRED")


def _catalog(connection):
    result = {}
    for category, query in CATALOG_SQL.items():
        rows = connection.execute(text(query)).all()
        if category in ("columns", "constraint_triggers", "enums", "composites"):
            values = {}
            for table, *column in rows:
                values.setdefault(table, []).append(column)
        elif category in ("functions", "sequences"):
            values = {row[0]: list(row[1:]) for row in rows}
        else:
            values = {}
            for table, name, *definition in rows:
                values.setdefault(table, {})[name] = definition
        result[category] = values
    for name, sequence in result["sequences"].items():
        state = connection.execute(
            text(
                sql.SQL("SELECT last_value,is_called FROM public.{}")
                .format(sql.Identifier(name))
                .as_string()
            )
        ).one()
        sequence.extend(state)
    return result


def _delta(catalog):
    """Exact new/changed definitions; sequence usage is not an approved definition."""
    result = {
        name: {table: catalog[name].get(table, {}) for table in sorted(NEW_TABLES)}
        for name in ("columns", "constraints", "indexes", "triggers", "constraint_triggers")
    }
    result["columns"]["decision_windows"] = [
        column for column in catalog["columns"]["decision_windows"] if column[0] == DIAGNOSTIC
    ]
    result["constraints"]["decision_windows"] = {
        DIAGNOSTIC_CHECK: catalog["constraints"]["decision_windows"].get(DIAGNOSTIC_CHECK)
    }
    result["functions"] = {
        name: catalog["functions"].get(name) for name in (CHANGED_FUNCTION, NEW_FUNCTION)
    }
    result["sequences"] = {name: catalog["sequences"][name][:-2] for name in sorted(NEW_SEQUENCES)}
    return result


def _enabled(catalog):
    if any(value[1] != "O" for group in catalog["triggers"].values() for value in group.values()):
        _reject("TRIGGER_NOT_ENABLED")
    if any(
        value[-1] != "O" for group in catalog["constraint_triggers"].values() for value in group
    ):
        _reject("CONSTRAINT_TRIGGER_NOT_ENABLED")
    expected = {
        (table, name)
        for table, constraints in catalog["constraints"].items()
        for name, definition in constraints.items()
        if definition[0] == "f"
    }
    actual = {}
    for table, triggers in catalog["constraint_triggers"].items():
        for trigger in triggers:
            if trigger[1] == "f":
                actual.setdefault((table, trigger[0]), []).append(trigger)
    if set(actual) != expected:
        _reject("FOREIGN_KEY_TRIGGER_SET_INCOMPLETE")
    for (table, _name), triggers in actual.items():
        # Four AFTER ROW events: child INSERT/UPDATE and parent DELETE/UPDATE.
        child, parent = "public." + table, triggers[0][2]
        roles = []
        for trigger in triggers:
            attached, event, function = trigger[3:6]
            if attached == child and function == "pg_catalog.RI_FKey_check_ins()":
                roles.append(("child_insert", event))
            elif attached == child and function == "pg_catalog.RI_FKey_check_upd()":
                roles.append(("child_update", event))
            elif attached == parent and function.startswith("pg_catalog.RI_FKey_"):
                if function.endswith("_del()"):
                    roles.append(("parent_delete", event))
                elif function.endswith("_upd()"):
                    roles.append(("parent_update", event))
        if len(triggers) != 4 or sorted(roles) != [
            ("child_insert", 5),
            ("child_update", 17),
            ("parent_delete", 9),
            ("parent_update", 17),
        ]:
            _reject("FOREIGN_KEY_TRIGGER_SET_INCOMPLETE")


def _schema(after, before):
    _enabled(after)
    if set(after["columns"]) != set(before["columns"]) | NEW_TABLES:
        _reject("TABLE_SET_CHANGED")
    for table, columns in before["columns"].items():
        actual = after["columns"][table]
        if table == "decision_windows":
            actual = [column for column in actual if column[0] != DIAGNOSTIC]
        if actual != columns:
            _reject("ORIGINAL_COLUMNS_CHANGED")
    for category in ("constraints", "indexes", "triggers"):
        original = {
            table: dict(values)
            for table, values in after[category].items()
            if table not in NEW_TABLES
        }
        if category == "constraints":
            original.get("decision_windows", {}).pop(DIAGNOSTIC_CHECK, None)
        if original != before[category]:
            _reject("ORIGINAL_SCHEMA_CHANGED")
    if {
        table: values
        for table, values in after["constraint_triggers"].items()
        if table not in NEW_TABLES
    } != before["constraint_triggers"]:
        _reject("ORIGINAL_CONSTRAINT_TRIGGER_CHANGED")
    if any(after[category] != before[category] for category in ("enums", "composites")):
        _reject("QUEUE_TYPE_CHANGED")
    if (
        CHANGED_FUNCTION not in before["functions"]
        or set(after["functions"]) != set(before["functions"]) | {NEW_FUNCTION}
        or any(
            after["functions"][name] != definition
            for name, definition in before["functions"].items()
            if name != CHANGED_FUNCTION
        )
    ):
        _reject("ORIGINAL_FUNCTION_CHANGED")
    if set(after["sequences"]) != set(before["sequences"]) | NEW_SEQUENCES or any(
        after["sequences"][name] != state for name, state in before["sequences"].items()
    ):
        _reject("ORIGINAL_SEQUENCE_CHANGED")
    if any(after["sequences"][name][-2:] != [1, False] for name in NEW_SEQUENCES):
        _reject("NEW_SEQUENCE_ALREADY_USED")
    if _digest(_delta(after)) != APPROVED_DELTA_SHA256:
        _reject("DDL_DELTA_NOT_APPROVED")


def _rows(connection, columns):
    result = {}
    for table, definitions in sorted(columns.items()):
        if table == "alembic_version":
            continue
        query = (
            sql.SQL("""
            SELECT to_jsonb(old_row)::text FROM (SELECT {} FROM public.{}) AS old_row
            ORDER BY to_jsonb(old_row)::text COLLATE "C"
        """)
            .format(
                sql.SQL(", ").join(sql.Identifier(column[0]) for column in definitions),
                sql.Identifier(table),
            )
            .as_string()
        )
        digest, count = hashlib.sha256(), 0
        rows = connection.execute(text(query), execution_options={"stream_results": True})
        try:
            for (row,) in rows:
                encoded = row.encode("utf-8")
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
                count += 1
        finally:
            rows.close()
        result[table] = {"count": count, "sha256": digest.hexdigest()}
    return result


def _read(engine, baseline=None):
    _guard(engine)
    try:
        with engine.connect() as connection:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            connection.execute(text("SET LOCAL TIME ZONE 'UTC'"))
            connection.execute(text("SET LOCAL search_path TO pg_catalog,public"))
            identity = connection.execute(
                text(
                    "SELECT current_database(),current_user,"
                    "host(inet_server_addr()),inet_server_port()"
                )
            ).one()
            # host(inet) is canonical; inet::text can add a '/32' mask.
            if tuple(identity) != (engine.url.database, "laicai", "127.0.0.1", 15432):
                _reject("CONNECTED_IDENTITY_MISMATCH")
            revision = connection.execute(text("SELECT version_num FROM public.alembic_version"))
            wanted = FROM_REVISION if baseline is None else TO_REVISION
            if [row[0] for row in revision] != [wanted]:
                _reject("SCHEMA_REVISION_MISMATCH")
            queue = connection.execute(
                text("SELECT value FROM public.platform_metadata WHERE key='queue_schema_version'")
            ).all()
            if [row[0] for row in queue] != [version("procrastinate")] or connection.scalar(
                text("SELECT to_regclass('public.procrastinate_jobs')")
            ) is None:
                _reject("QUEUE_SCHEMA_NOT_READY")
            catalog = _catalog(connection)
            _enabled(catalog)
            if "runtime_database_identity" in catalog["columns"]:
                _reject("RETIRED_DATABASE_REFUSED")
            if baseline is None:
                if set(catalog["columns"]) & NEW_TABLES:
                    _reject("NOT_ORIGINAL_SCHEMA")
                columns = catalog["columns"]
            else:
                _schema(catalog, baseline["catalog"])
                columns = baseline["catalog"]["columns"]
                if any(
                    connection.scalar(
                        text(
                            sql.SQL("SELECT count(*) FROM public.{}")
                            .format(sql.Identifier(table))
                            .as_string()
                        )
                    )
                    != 0
                    for table in sorted(NEW_TABLES)
                ):
                    _reject("NEW_TABLE_NOT_EMPTY")
                if (
                    connection.scalar(
                        text(
                            "SELECT count(*) FROM public.decision_windows "
                            "WHERE successor_reason_code IS NOT NULL"
                        )
                    )
                    != 0
                ):
                    _reject("DIAGNOSTIC_NOT_NULL")
            return {
                "contract": CONTRACT,
                "database": engine.url.database,
                "schema_revision": wanted,
                "catalog": catalog,
                "rows": _rows(connection, columns),
            }
    except PreservationRejected:
        raise
    except Exception:
        raise PreservationRejected("DAILY_UPGRADE_READ_UNAVAILABLE") from None


def capture(engine):
    """Return a JSON-serializable 0017 baseline; caller owns secure persistence."""
    return _read(engine)


def verify(engine, baseline):
    """Require the same target's original rows/DDL plus exactly the reviewed upgrade."""
    _guard(engine)
    if (
        type(baseline) is not dict
        or baseline.get("contract") != CONTRACT
        or baseline.get("database") != engine.url.database
        or baseline.get("schema_revision") != FROM_REVISION
        or type(baseline.get("catalog")) is not dict
        or set(baseline["catalog"]) != set(CATALOG_SQL)
        or type(baseline.get("rows")) is not dict
    ):
        _reject("BASELINE_INVALID")
    actual = _read(engine, baseline)
    if actual["rows"] != baseline["rows"]:
        _reject("ORIGINAL_ROWS_CHANGED")
    return {
        "verified": True,
        "database": actual["database"],
        "from_revision": FROM_REVISION,
        "to_revision": TO_REVISION,
        "preserved_tables": len(actual["rows"]),
        "added_tables": sorted(NEW_TABLES),
        "trigger_count": sum(map(len, actual["catalog"]["triggers"].values())),
        "catalog_sha256": _digest(actual["catalog"]),
    }
