"""Read-only current-schema restore fingerprints; no resources run on import.

The caller owns both isolated database identities and must stop every writer.
Sequence values are not MVCC snapshots, even in REPEATABLE READ. This helper
never establishes ownership, stops a process, changes data or authorizes cleanup.
"""

import hashlib
import json

from restore_test_support import fingerprint

CONTRACT = "current-worker-restore-catalog/v1"
SCHEMA_REVISION = "0048_stock_share_evidence"
TABLE_COUNT = 72

TRANSACTION_SQL = (
    "SELECT current_setting('transaction_read_only'),current_setting('transaction_isolation')"
)
REVISION_SQL = "SELECT version_num FROM public.alembic_version ORDER BY version_num"
TRIGGERS_SQL = """
    SELECT n.nspname,c.relname,t.tgname,t.tgenabled::text,pg_get_triggerdef(t.oid)
    FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
    JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND NOT t.tgisinternal
    ORDER BY n.nspname,c.relname,t.tgname
"""
SEQUENCES_SQL = """
    SELECT n.nspname,c.relname,format_type(s.seqtypid,NULL),
           s.seqstart,s.seqmin,s.seqmax,s.seqincrement,s.seqcache,s.seqcycle,
           pg_get_userbyid(c.relowner),c.relpersistence::text,c.relacl::text,
           COALESCE((
               SELECT jsonb_agg(jsonb_build_object(
                   'schema',rn.nspname,'table',r.relname,'column',a.attname,
                   'dependency',d.deptype::text
               ) ORDER BY rn.nspname,r.relname,a.attname,d.deptype)
               FROM pg_depend d JOIN pg_class r ON r.oid=d.refobjid
               JOIN pg_namespace rn ON rn.oid=r.relnamespace
               JOIN pg_attribute a ON a.attrelid=r.oid AND a.attnum=d.refobjsubid
               WHERE d.classid='pg_class'::regclass AND d.objid=c.oid AND d.objsubid=0
                 AND d.refclassid='pg_class'::regclass AND d.refobjsubid>0
                 AND d.deptype IN ('a','i')
           ),'[]'::jsonb)
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    JOIN pg_sequence s ON s.seqrelid=c.oid
    WHERE n.nspname='public' AND c.relkind='S'
    ORDER BY n.nspname,c.relname
"""


class RestoreChecksRejected(ValueError):
    """Only locally selected static codes leave this helper."""

    def __init__(self, code):
        self.code = code
        super().__init__(code)


def _reject(code):
    raise RestoreChecksRejected("CURRENT_RESTORE_" + code)


def _digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False
        ).encode("utf-8")
    ).hexdigest()


def _text(value):
    return type(value) is str and bool(value)


def _triggers(rows):
    items, names = [], set()
    for row in rows:
        if len(row) != 5 or any(not _text(value) for value in row):
            _reject("TRIGGER_CATALOG_INVALID")
        schema, table, name, enabled, definition = row
        key = schema, table, name
        if schema != "public" or key in names:
            _reject("TRIGGER_CATALOG_INVALID")
        if enabled != "O":
            _reject("TRIGGER_NOT_NORMALLY_ENABLED")
        names.add(key)
        items.append(
            dict(schema=schema, table=table, name=name, enabled=enabled, definition=definition)
        )
    if not items:
        _reject("TRIGGER_CATALOG_INVALID")
    return sorted(items, key=lambda item: (item["schema"], item["table"], item["name"]))


def _ownership(value):
    if type(value) is not list:
        _reject("SEQUENCE_CATALOG_INVALID")
    items, names = [], set()
    for item in value:
        if (
            type(item) is not dict
            or set(item) != {"schema", "table", "column", "dependency"}
            or any(not _text(part) for part in item.values())
            or item["dependency"] not in {"a", "i"}
        ):
            _reject("SEQUENCE_CATALOG_INVALID")
        key = tuple(item[name] for name in ("schema", "table", "column", "dependency"))
        if key in names:
            _reject("SEQUENCE_CATALOG_INVALID")
        names.add(key)
        items.append(dict(item))
    return sorted(
        items,
        key=lambda item: (item["schema"], item["table"], item["column"], item["dependency"]),
    )


def _sequences(rows):
    items, names = [], set()
    for row in rows:
        if len(row) != 13:
            _reject("SEQUENCE_CATALOG_INVALID")
        (
            schema,
            name,
            data_type,
            start,
            minimum,
            maximum,
            increment,
            cache,
            cycle,
            owner,
            persistence,
            acl,
            owned_by,
        ) = row
        if (
            schema != "public"
            or not _text(name)
            or (schema, name) in names
            or data_type not in {"smallint", "integer", "bigint"}
            or any(type(value) is not int for value in (start, minimum, maximum, increment, cache))
            or not minimum <= start <= maximum
            or increment == 0
            or cache <= 0
            or type(cycle) is not bool
            or not _text(owner)
            or persistence not in {"p", "u"}
            or (acl is not None and type(acl) is not str)
        ):
            _reject("SEQUENCE_CATALOG_INVALID")
        names.add((schema, name))
        items.append(
            dict(
                schema=schema,
                name=name,
                data_type=data_type,
                start=start,
                minimum=minimum,
                maximum=maximum,
                increment=increment,
                cache=cache,
                cycle=cycle,
                owner=owner,
                persistence=persistence,
                acl=acl,
                owned_by=_ownership(owned_by),
            )
        )
    return sorted(items, key=lambda item: (item["schema"], item["name"]))


def _snapshot(connection):
    # fingerprint must be first: its SET TRANSACTION establishes RR/read-only.
    # No identity/catalog SELECT is allowed before it on this transaction.
    logical = fingerprint(connection)
    if tuple(connection.execute(TRANSACTION_SQL).fetchone()) != ("on", "repeatable read"):
        _reject("READ_ONLY_SNAPSHOT_REQUIRED")
    if connection.execute(REVISION_SQL).fetchall() != [(SCHEMA_REVISION,)]:
        _reject("SCHEMA_REVISION_MISMATCH")
    if type(logical) is not dict or "schema" not in logical or "alembic_version" not in logical:
        _reject("LOGICAL_FINGERPRINT_INVALID")
    tables = set(logical) - {"schema"}
    if len(tables) != TABLE_COUNT:
        _reject("TABLE_COUNT_MISMATCH")
    triggers = _triggers(connection.execute(TRIGGERS_SQL).fetchall())
    sequences = _sequences(connection.execute(SEQUENCES_SQL).fetchall())
    return {
        "logical": logical,
        "protection_and_sequences": {
            "contract": CONTRACT,
            "schema_revision": SCHEMA_REVISION,
            "table_count": len(tables),
            "triggers": {"count": len(triggers), "sha256": _digest(triggers), "items": triggers},
            "sequences": {
                "count": len(sequences),
                "sha256": _digest(sequences),
                "items": sequences,
            },
        },
    }


def snapshot(engine):
    """Return JSON-safe fingerprints on one borrowed, read-only transaction.

    Only the caller can verify the two owned identities and quiesce their writers.
    Generic table fingerprints contain counts/hashes, never the business rows.
    """
    try:
        with engine.connect() as connection, connection.begin():
            return _snapshot(connection.connection.driver_connection)
    except RestoreChecksRejected:
        raise
    except Exception:
        raise RestoreChecksRejected("CURRENT_RESTORE_READ_FAILED") from None
