"""Read-only logical backup comparison; print hashes/counts, never rows or credentials."""

import hashlib
import json
import os
import re
import sys


def normalize_constraint(definition: str) -> str:
    """pg_dump reparsing distributes varchar[] -> text[] casts over literal elements.

    Normalize only this exact, equivalent constant-array form. Do not remove casts
    generally, reorder expressions or ignore CHECK constraints when comparing schemas.
    """
    literal = r"'(?:[^']|'')*'::character varying"
    pattern = rf"\(ARRAY\[((?:{literal})(?:, {literal})*)\]\)::text\[\]"

    def distribute(match):
        values = re.findall(literal, match.group(1))
        return "ARRAY[" + ", ".join(f"({value})::text" for value in values) + "]"

    return re.sub(pattern, distribute, definition)


def fingerprint(connection) -> dict:
    from psycopg import sql

    connection.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
    connection.execute("SET LOCAL TIME ZONE 'UTC'")
    tables = connection.execute(
        "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
    ).fetchall()
    result = {}
    for (name,) in tables:
        digest = hashlib.sha256()
        count = 0
        with connection.cursor(name="restore_verification") as cursor:
            cursor.execute(
                sql.SQL(
                    "SELECT to_jsonb(t)::text FROM public.{} t ORDER BY to_jsonb(t)::text"
                ).format(sql.Identifier(name))
            )
            for (row,) in cursor:
                encoded = row.encode("utf-8")
                digest.update(len(encoded).to_bytes(8, "big"))
                digest.update(encoded)
                count += 1
        result[name] = {"count": count, "sha256": digest.hexdigest()}
    triggers = connection.execute(
        "SELECT pg_get_triggerdef(oid) FROM pg_trigger "
        "WHERE NOT tgisinternal ORDER BY pg_get_triggerdef(oid)"
    ).fetchall()
    columns = connection.execute(
        "SELECT table_name,column_name,data_type,udt_name,numeric_precision,numeric_scale,"
        "is_nullable,column_default,is_identity,identity_generation "
        "FROM information_schema.columns WHERE table_schema='public' "
        "ORDER BY table_name,ordinal_position"
    ).fetchall()
    sequences = []
    for (name,) in connection.execute(
        "SELECT sequencename FROM pg_sequences WHERE schemaname='public' ORDER BY sequencename"
    ).fetchall():
        state = connection.execute(
            sql.SQL("SELECT last_value,is_called FROM public.{}").format(sql.Identifier(name))
        ).fetchone()
        sequences.append((name, state))
    constraints = connection.execute(
        "SELECT conrelid::regclass::text,conname,pg_get_constraintdef(oid) "
        "FROM pg_constraint WHERE connamespace='public'::regnamespace "
        "ORDER BY conrelid::regclass::text,conname"
    ).fetchall()
    constraints = [(table, name, normalize_constraint(value)) for table, name, value in constraints]
    indexes = connection.execute(
        "SELECT tablename,indexname,indexdef FROM pg_indexes WHERE schemaname='public' "
        "ORDER BY tablename,indexname"
    ).fetchall()
    # Partial-index predicates undergo the same narrowly equivalent constant-array
    # cast rewrite as CHECK constraints during pg_dump/pg_restore.
    indexes = [(table, name, normalize_constraint(value)) for table, name, value in indexes]
    functions = connection.execute(
        "SELECT p.proname,pg_get_function_identity_arguments(p.oid),pg_get_functiondef(p.oid) "
        "FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace "
        "WHERE n.nspname='public' AND p.prokind IN ('f','p') "
        "ORDER BY p.proname,pg_get_function_identity_arguments(p.oid)"
    ).fetchall()
    result["schema"] = {
        "sha256": hashlib.sha256(
            json.dumps(
                [columns, triggers, sequences, constraints, indexes, functions], default=str
            ).encode()
        ).hexdigest(),
        "trigger_count": len(triggers),
        "components": {
            name: hashlib.sha256(json.dumps(value, default=str).encode()).hexdigest()
            for name, value in (
                ("columns", columns),
                ("triggers", triggers),
                ("sequences", sequences),
                ("constraints", constraints),
                ("indexes", indexes),
                ("functions", functions),
            )
        },
    }
    return result


def main() -> int:
    import psycopg

    # libpq URLs only. Environment values are not printed on any error path.
    source = os.environ.get("LAICAI_BACKUP_SOURCE_URL")
    restored = os.environ.get("LAICAI_RESTORE_VERIFY_URL")
    if not source or not restored or source == restored:
        print(json.dumps({"verified": False, "code": "DISTINCT_DATABASE_URLS_REQUIRED"}))
        return 2
    try:
        with psycopg.connect(source, connect_timeout=3) as original:
            with psycopg.connect(restored, connect_timeout=3) as restored_connection:
                before, after = fingerprint(original), fingerprint(restored_connection)
                identity_sql = "SELECT current_database(),inet_server_addr(),inet_server_port()"
                if (
                    original.execute(identity_sql).fetchone()
                    == restored_connection.execute(identity_sql).fetchone()
                ):
                    print(json.dumps({"verified": False, "code": "DISTINCT_DATABASES_REQUIRED"}))
                    return 2
        same = before == after
        print(
            json.dumps(
                {
                    "verified": same,
                    "tables": before if same else None,
                    "differences": None
                    if same
                    else {
                        name: {"source": before.get(name), "restored": after.get(name)}
                        for name in sorted(before.keys() | after.keys())
                        if before.get(name) != after.get(name)
                    },
                    "code": None if same else "RESTORE_CONTENT_MISMATCH",
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if same else 1
    except Exception:
        print(json.dumps({"verified": False, "code": "RESTORE_VERIFICATION_FAILED"}))
        return 1


if __name__ == "__main__":
    sys.exit(main())
