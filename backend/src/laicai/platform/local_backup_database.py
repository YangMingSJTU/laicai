"""Owned PG17 backup snapshots and fresh-target restore checks.

Per-query server timeouts and cooperative absolute monotonic budgets do not
interrupt a blocked driver/socket/close. No DROP, migration, service startup,
retained-target adoption or sequence-value snapshot is provided here.
"""

import hashlib
import json
import math
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field

import psycopg
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings
from laicai.platform.health import SCHEMA_REVISION
from laicai.platform.local_backup_contract import MAX_SAFE, SourceInfo, canonical, digest

LOGICAL_CONTRACT = "local-backup-logical/v1"
MAX_DATABASE_SECONDS = 120.0
STATEMENT_MILLISECONDS = 3000
LOCK_MILLISECONDS = 1000
TABLE_COUNT, PROTECTION_COUNT, SEQUENCE_COUNT = 79, 129, 15
SUPPORTED_COUNTER_COUNT = 25
MAX_CATALOG_ROWS = 10000
MAX_ROW_BYTES = 4 * 1024 * 1024
MAX_TOTAL_ROW_BYTES = 512 * 1024 * 1024
MAX_LOGICAL_BYTES = 1024 * 1024
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,62}\Z", re.ASCII)
_TABLE = re.compile(r"[a-z_][a-z0-9_]{0,62}\Z", re.ASCII)
_HEX32 = re.compile(r"[0-9a-f]{32}\Z")
_HEX64 = re.compile(r"[0-9a-f]{64}\Z")
_SNAPSHOT = re.compile(r"[0-9A-F]{8}-[0-9A-F]{8}-[1-9][0-9]{0,9}\Z")
_CODES = frozenset(
    "LOCAL_BACKUP_" + code
    for code in (
        "DATABASE_TARGET_INVALID",
        "DATABASE_CLOCK_INVALID",
        "DATABASE_TIMEOUT",
        "DATABASE_QUERY_FAILED",
        "DATABASE_CONNECT_UNCONFIRMED",
        "DATABASE_CLOSE_UNCONFIRMED",
        "DATABASE_IDENTITY_INVALID",
        "DATABASE_SCHEMA_REJECTED",
        "DATABASE_LOGICAL_INVALID",
        "DATABASE_LOGICAL_MISMATCH",
        "DATABASE_LIMIT",
        "RESTORE_TARGET_REJECTED",
        "RESTORE_TARGET_UNCONFIRMED",
    )
)

IDENTITY_SQL = """
    SELECT (pg_control_system()).system_identifier::text,d.oid::bigint,
           current_database()::text,current_user::text,pg_get_userbyid(d.datdba),
           current_setting('server_version_num')::integer,
           shobj_description(d.oid,'pg_database'),pg_encoding_to_char(d.encoding),
           d.datcollate,d.datctype,d.datlocprovider::text,d.datlocale,
           d.daticurules,d.datcollversion
    FROM pg_database d WHERE d.datname=current_database()
"""
TRANSACTION_SQL = (
    "SELECT current_setting('transaction_read_only'),current_setting('transaction_isolation')"
)
REVISION_SQL = "SELECT version_num FROM public.alembic_version ORDER BY version_num"
TABLES_SQL = """
    SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relkind IN ('r','p') ORDER BY c.relname LIMIT 10001
"""
SUPPORTED_SQL = """
    SELECT
      (SELECT count(*) FROM pg_namespace
       WHERE left(nspname,3)<>'pg_' AND nspname NOT IN ('public','information_schema')),
      (SELECT count(*) FROM pg_extension WHERE extname<>'plpgsql'),
      (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE n.nspname='public' AND c.relkind NOT IN ('r','p','S','i','I')
         AND NOT (c.relkind='c' AND c.relname='procrastinate_job_to_defer_v1')),
      (SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
       LEFT JOIN pg_class c ON c.oid=t.typrelid
       LEFT JOIN pg_type et ON et.oid=t.typelem
       LEFT JOIN pg_namespace en ON en.oid=et.typnamespace
       LEFT JOIN pg_class ec ON ec.oid=et.typrelid
       WHERE n.nspname='public' AND (
         (t.typtype='c' AND c.relkind IN ('r','p'))
         OR (t.typtype='e' AND t.typname IN
             ('procrastinate_job_status','procrastinate_job_event_type'))
         OR (t.typtype='c' AND t.typname='procrastinate_job_to_defer_v1' AND c.relkind='c')
         OR (t.typtype='b' AND t.typcategory='A' AND et.typarray=t.oid
             AND en.nspname='public' AND (
               (et.typtype='c' AND ec.relkind IN ('r','p'))
               OR (et.typtype='e' AND et.typname IN
                   ('procrastinate_job_status','procrastinate_job_event_type'))
               OR (et.typtype='c' AND et.typname='procrastinate_job_to_defer_v1'
                   AND ec.relkind='c')))
       ) IS NOT TRUE),
      (SELECT count(*) FROM pg_largeobject_metadata),
      (SELECT count(*) FROM pg_event_trigger),
      (SELECT count(*) FROM pg_rewrite r JOIN pg_class c ON c.oid=r.ev_class
       JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'),
      (SELECT count(*) FROM pg_operator o JOIN pg_namespace n ON n.oid=o.oprnamespace
       WHERE n.nspname='public'),
      (SELECT count(*) FROM pg_opclass o JOIN pg_namespace n ON n.oid=o.opcnamespace
       WHERE n.nspname='public'),
      (SELECT count(*) FROM pg_opfamily o JOIN pg_namespace n ON n.oid=o.opfnamespace
       WHERE n.nspname='public'),
      (SELECT count(*) FROM pg_collation c JOIN pg_namespace n ON n.oid=c.collnamespace
       WHERE n.nspname='public'),
      (SELECT count(*) FROM pg_conversion c JOIN pg_namespace n ON n.oid=c.connamespace
       WHERE n.nspname='public'),
      (SELECT count(*) FROM pg_language WHERE lanname NOT IN ('internal','c','sql','plpgsql')),
      (SELECT count(*) FROM pg_default_acl),
      (SELECT count(*) FROM pg_db_role_setting
       WHERE setdatabase=(SELECT oid FROM pg_database WHERE datname=current_database())),
      (SELECT count(*) FROM pg_policy),
      (SELECT count(*) FROM pg_cast c
       JOIN pg_type s ON s.oid=c.castsource JOIN pg_namespace sn ON sn.oid=s.typnamespace
       JOIN pg_type t ON t.oid=c.casttarget JOIN pg_namespace tn ON tn.oid=t.typnamespace
       LEFT JOIN pg_proc f ON f.oid=c.castfunc LEFT JOIN pg_namespace fn ON fn.oid=f.pronamespace
       WHERE sn.nspname='public' OR tn.nspname='public' OR fn.nspname='public'),
      (SELECT count(*) FROM pg_foreign_server),
      (SELECT count(*) FROM pg_foreign_data_wrapper),
      (SELECT count(*) FROM pg_publication),
      (SELECT count(*) FROM pg_subscription),
      ((SELECT count(*) FROM pg_ts_config c JOIN pg_namespace n ON n.oid=c.cfgnamespace
        WHERE n.nspname='public') +
       (SELECT count(*) FROM pg_ts_dict d JOIN pg_namespace n ON n.oid=d.dictnamespace
        WHERE n.nspname='public') +
       (SELECT count(*) FROM pg_ts_parser p JOIN pg_namespace n ON n.oid=p.prsnamespace
        WHERE n.nspname='public') +
       (SELECT count(*) FROM pg_ts_template t JOIN pg_namespace n ON n.oid=t.tmplnamespace
        WHERE n.nspname='public')),
      (SELECT count(*) FROM pg_inherits i JOIN pg_class c ON c.oid=i.inhrelid
       JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname='public'),
      (SELECT count(*) FROM pg_statistic_ext s JOIN pg_namespace n ON n.oid=s.stxnamespace
       WHERE n.nspname='public'),
      (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
       WHERE n.nspname='public' AND p.prokind NOT IN ('f','p'))
"""
CATALOG_SQL = {
    "types": """
        SELECT t.typname,t.typtype::text,pg_get_userbyid(t.typowner),t.typacl::text,
               COALESCE((SELECT jsonb_agg(e.enumlabel ORDER BY e.enumsortorder)
                         FROM pg_enum e WHERE e.enumtypid=t.oid),'[]'::jsonb),
               COALESCE((
                 SELECT jsonb_agg(jsonb_build_object(
                   'ordinal',a.attnum,'name',a.attname,
                   'type',format_type(a.atttypid,a.atttypmod),
                   'collation',CASE WHEN a.attcollation=0 THEN NULL
                     ELSE an.nspname||'.'||ac.collname END,
                   'dimensions',a.attndims,'not_null',a.attnotnull,
                   'identity',a.attidentity::text,'generated',a.attgenerated::text,
                   'storage',a.attstorage::text,'compression',a.attcompression::text)
                   ORDER BY a.attnum)
                 FROM pg_attribute a
                 LEFT JOIN pg_collation ac ON ac.oid=a.attcollation
                 LEFT JOIN pg_namespace an ON an.oid=ac.collnamespace
                 WHERE a.attrelid=t.typrelid AND a.attnum>0 AND NOT a.attisdropped
               ),'[]'::jsonb),c.relpersistence::text,c.reloptions
        FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
        LEFT JOIN pg_class c ON c.oid=t.typrelid
        WHERE n.nspname='public' AND t.typname IN
          ('procrastinate_job_status','procrastinate_job_event_type','procrastinate_job_to_defer_v1')
        ORDER BY t.typname LIMIT 10001
    """,
    "relations": """
        SELECT c.relname,c.relkind::text,c.relpersistence::text,pg_get_userbyid(c.relowner),
               c.relacl::text,c.relrowsecurity,c.relforcerowsecurity,c.relreplident::text,
               c.reloptions,COALESCE(ts.spcname,'default'),
               pg_get_userbyid(n.nspowner),n.nspacl::text
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        LEFT JOIN pg_tablespace ts ON ts.oid=c.reltablespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p') ORDER BY c.relname LIMIT 10001
    """,
    "columns": """
        SELECT c.relname,a.attnum,a.attname,format_type(a.atttypid,a.atttypmod),
               a.attnotnull,a.attidentity::text,a.attgenerated::text,
               pg_get_expr(d.adbin,d.adrelid),
               CASE WHEN a.attcollation=0 THEN NULL ELSE nc.nspname||'.'||co.collname END,
               a.attndims,a.attstorage::text,a.attcompression::text
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_attribute a ON a.attrelid=c.oid
        LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
        LEFT JOIN pg_collation co ON co.oid=a.attcollation
        LEFT JOIN pg_namespace nc ON nc.oid=co.collnamespace
        WHERE n.nspname='public' AND c.relkind IN ('r','p')
          AND a.attnum>0 AND NOT a.attisdropped
        ORDER BY c.relname,a.attnum LIMIT 10001
    """,
    "constraints": """
        SELECT r.relname,c.conname,c.contype::text,pg_get_constraintdef(c.oid),
               c.convalidated,c.condeferrable,c.condeferred
        FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid
        JOIN pg_namespace n ON n.oid=r.relnamespace
        WHERE n.nspname='public' ORDER BY r.relname,c.conname LIMIT 10001
    """,
    "indexes": """
        SELECT r.relname,c.relname,pg_get_indexdef(i.indexrelid),
               i.indisvalid,i.indisready,i.indislive
        FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid
        JOIN pg_class r ON r.oid=i.indrelid JOIN pg_namespace n ON n.oid=r.relnamespace
        WHERE n.nspname='public' ORDER BY r.relname,c.relname LIMIT 10001
    """,
    "functions": """
        SELECT p.proname,pg_get_function_identity_arguments(p.oid),pg_get_functiondef(p.oid),
               pg_get_userbyid(p.proowner),p.proacl::text
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.prokind IN ('f','p')
        ORDER BY p.proname,pg_get_function_identity_arguments(p.oid) LIMIT 10001
    """,
    "triggers": """
        SELECT c.relname,t.tgname,pg_get_triggerdef(t.oid),t.tgenabled::text
        FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY c.relname,t.tgname LIMIT 10001
    """,
    "sequences": """
        SELECT c.relname,format_type(s.seqtypid,NULL),s.seqstart::text,s.seqmin::text,
               s.seqmax::text,s.seqincrement::text,s.seqcache::text,s.seqcycle,
               pg_get_userbyid(c.relowner),c.relpersistence::text,c.relacl::text,
               COALESCE((
                 SELECT jsonb_agg(jsonb_build_object('schema',rn.nspname,'table',r.relname,
                   'column',a.attname,'dependency',d.deptype::text)
                   ORDER BY rn.nspname,r.relname,a.attname,d.deptype)
                 FROM pg_depend d JOIN pg_class r ON r.oid=d.refobjid
                 JOIN pg_namespace rn ON rn.oid=r.relnamespace
                 JOIN pg_attribute a ON a.attrelid=r.oid AND a.attnum=d.refobjsubid
                 WHERE d.classid='pg_class'::regclass AND d.objid=c.oid AND d.objsubid=0
                   AND d.refclassid='pg_class'::regclass AND d.refobjsubid>0
                   AND d.deptype IN ('a','i')
               ),'[]'::jsonb)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        JOIN pg_sequence s ON s.seqrelid=c.oid
        WHERE n.nspname='public' AND c.relkind='S' ORDER BY c.relname LIMIT 10001
    """,
}
EMPTY_SQL = """
    SELECT
      (SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
       WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'),
      (SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
       WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'),
      (SELECT count(*) FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace
       WHERE left(n.nspname,3)<>'pg_' AND n.nspname<>'information_schema'),
      (SELECT count(*) FROM pg_namespace
       WHERE left(nspname,3)<>'pg_' AND nspname NOT IN ('public','information_schema'))
"""
CLEAR_ACTIVITY_SQL = "SELECT pg_stat_clear_snapshot()"
FOREIGN_SESSIONS_SQL = """
    SELECT count(*) FROM pg_stat_activity
    WHERE datid=%s AND pid<>pg_backend_pid()
      AND (backend_type='client backend' OR backend_type IS NULL)
"""


class LocalBackupDatabaseError(ValueError):
    def __init__(self, code):
        self.code = (
            code if type(code) is str and code in _CODES else "LOCAL_BACKUP_DATABASE_QUERY_FAILED"
        )
        self.target_name = self.marker = self.oid = self.owner = None
        super().__init__(self.code)


def _reject(code):
    raise LocalBackupDatabaseError("LOCAL_BACKUP_" + code) from None


def _cleanup_unknown(primary):
    try:
        primary.backup_cleanup_unconfirmed = True
    except BaseException:
        if isinstance(primary, Exception):
            raise LocalBackupDatabaseError("LOCAL_BACKUP_DATABASE_CLOSE_UNCONFIRMED") from primary


def _query_failed(original):
    error = LocalBackupDatabaseError("LOCAL_BACKUP_DATABASE_QUERY_FAILED")
    if vars(original).get("backup_cleanup_unconfirmed") is True:
        error.backup_cleanup_unconfirmed = True
    raise error from None


class _Budget:
    def __init__(self, deadline, monotonic):
        self.monotonic = monotonic
        self.last = self._now()
        if (
            type(deadline) not in (int, float)
            or not math.isfinite(deadline)
            or type(self.last) not in (int, float)
            or not math.isfinite(self.last)
            or not 0 < deadline - self.last <= MAX_DATABASE_SECONDS
        ):
            _reject("DATABASE_CLOCK_INVALID")
        self.deadline = deadline

    def _now(self):
        try:
            return self.monotonic()
        except Exception:
            _reject("DATABASE_CLOCK_INVALID")

    def remaining(self):
        now = self._now()
        if type(now) not in (int, float) or not math.isfinite(now) or now < self.last:
            _reject("DATABASE_CLOCK_INVALID")
        self.last = now
        if now >= self.deadline:
            _reject("DATABASE_TIMEOUT")
        return self.deadline - now


@contextmanager
def _closing(resource):
    primary = None
    try:
        yield resource
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            resource.close()
        except BaseException as error:
            if primary is None:
                if not isinstance(error, Exception):
                    _cleanup_unknown(error)
                    raise
                _reject("DATABASE_CLOSE_UNCONFIRMED")
            _cleanup_unknown(primary)


def _raw(connection, query, parameters=None, *, fetch=True):
    try:
        cursor = connection.execute(query, parameters)
        with _closing(cursor):
            return cursor.fetchall() if fetch else None
    except LocalBackupDatabaseError:
        raise
    except Exception as error:
        _query_failed(error)


def _configure(connection, budget, *, local=True):
    milliseconds = max(1, min(STATEMENT_MILLISECONDS, int(budget.remaining() * 1000)))
    _raw(
        connection,
        "SELECT set_config('statement_timeout',%s,%s),set_config('lock_timeout',%s,%s)",
        (str(milliseconds), local, str(min(LOCK_MILLISECONDS, milliseconds)), local),
    )
    budget.remaining()


def _query(connection, budget, query, parameters=None, *, fetch=True, local=True, configure=True):
    budget.remaining()
    if configure:
        _configure(connection, budget, local=local)
    result = _raw(connection, query, parameters, fetch=fetch)
    budget.remaining()
    return result


def _target(settings):
    try:
        if type(settings) is not Settings or any(
            key.upper().startswith("PG") for key in os.environ
        ):
            raise ValueError
        url = make_url(settings.require_database_url())
        if (
            url.drivername != "postgresql+psycopg"
            or url.query
            or not url.host
            or type(url.port) is not int
            or not 1 <= url.port <= 65535
            or any(
                type(value) is not str or _NAME.fullmatch(value) is None
                for value in (url.database, url.username)
            )
            or type(url.password) is not str
            or not 1 <= len(url.password) <= 1024
            or "\0" in url.password
            or type(settings.db_connect_timeout) is not int
            or not 1 <= settings.db_connect_timeout <= 10
        ):
            raise ValueError
        return url
    except Exception:
        _reject("DATABASE_TARGET_INVALID")


def _connect(settings, budget, connect, *, autocommit=False):
    url = _target(settings)
    timeout = max(1, min(settings.db_connect_timeout, math.ceil(budget.remaining())))
    try:
        return connect(
            host=url.host,
            port=url.port,
            dbname=url.database,
            user=url.username,
            password=url.password,
            connect_timeout=timeout,
            autocommit=autocommit,
            options="-c statement_timeout=3000 -c lock_timeout=1000",
        )
    except Exception:
        _reject("DATABASE_CONNECT_UNCONFIRMED")


@contextmanager
def _session(settings, budget, connect, *, autocommit=False):
    connection = _connect(settings, budget, connect, autocommit=autocommit)
    primary = None
    try:
        budget.remaining()
        yield connection
        budget.remaining()
    except BaseException as error:
        primary = error
        raise
    finally:
        failed = False
        cleanup_primary = None
        if not autocommit:
            try:
                connection.rollback()
            except BaseException as error:
                failed = True
                if not isinstance(error, Exception):
                    cleanup_primary = error
        try:
            connection.close()
        except BaseException as error:
            failed = True
            if cleanup_primary is None and not isinstance(error, Exception):
                cleanup_primary = error
        if primary is None:
            if cleanup_primary is not None:
                _cleanup_unknown(cleanup_primary)
                raise cleanup_primary
            if failed:
                _reject("DATABASE_CLOSE_UNCONFIRMED")
            budget.remaining()
        elif failed:
            _cleanup_unknown(primary)


def _begin(connection, budget):
    _query(
        connection,
        budget,
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY",
        fetch=False,
        configure=False,
    )
    for statement in (
        "SET LOCAL TIME ZONE 'UTC'",
        "SET LOCAL DateStyle TO 'ISO, YMD'",
        "SET LOCAL extra_float_digits TO 3",
        "SET LOCAL search_path TO pg_catalog,public",
    ):
        _query(connection, budget, statement, fetch=False)
    if _query(connection, budget, TRANSACTION_SQL) != [("on", "repeatable read")]:
        _reject("DATABASE_SCHEMA_REJECTED")


@dataclass(frozen=True)
class ActualDatabaseIdentity:
    system_identifier: str = field(repr=False)
    database_oid: int = field(repr=False)
    database_name: str = field(repr=False)
    current_user: str = field(repr=False)
    owner: str = field(repr=False)
    server_version: int = field(repr=False)
    marker: str | None = field(repr=False)
    locale: dict = field(repr=False)

    @property
    def database_identity(self):
        return digest(
            {
                "contract": "local-backup-database-identity/v1",
                "system_identifier": self.system_identifier,
                "oid": self.database_oid,
                "name": self.database_name,
            }
        )

    @property
    def role_identity(self):
        return digest({"contract": "local-backup-role-identity/v1", "role": self.current_user})


def _identity(connection, budget, settings):
    rows = _query(connection, budget, IDENTITY_SQL)
    try:
        if len(rows) != 1 or len(rows[0]) != 14:
            raise ValueError
        system, oid, name, user, owner, version, marker, *locale = rows[0]
        if (
            type(system) is not str
            or not re.fullmatch(r"[1-9][0-9]{0,19}", system)
            or not int(system) < 2**64
            or type(oid) is not int
            or not 0 < oid < 2**32
            or any(
                type(value) is not str or not _NAME.fullmatch(value)
                for value in (name, user, owner)
            )
            or type(version) is not int
            or not 170000 <= version < 180000
            or (marker is not None and type(marker) is not str)
            or name != _target(settings).database
            or user != _target(settings).username
        ):
            raise ValueError
        locale = dict(
            zip(
                (
                    "encoding",
                    "collate",
                    "ctype",
                    "provider",
                    "locale",
                    "icu_rules",
                    "collation_version",
                ),
                locale,
                strict=True,
            )
        )
        _admit_locale(locale)
        return ActualDatabaseIdentity(system, oid, name, user, owner, version, marker, locale)
    except (ValueError, TypeError, KeyError):
        _reject("DATABASE_IDENTITY_INVALID")


def _scope(name):
    return "test" in name.lower().split("_")


def _admit_locale(value):
    if type(value) is not dict or set(value) != {
        "encoding",
        "collate",
        "ctype",
        "provider",
        "locale",
        "icu_rules",
        "collation_version",
    }:
        _reject("DATABASE_LOGICAL_INVALID")
    if value["encoding"] != "UTF8" or value["provider"] not in ("b", "c", "i"):
        _reject("DATABASE_LOGICAL_INVALID")
    for key in ("collate", "ctype", "locale", "icu_rules", "collation_version"):
        item = value[key]
        if item is None and key in ("locale", "icu_rules", "collation_version"):
            continue
        if (
            type(item) is not str
            or not 1 <= len(item) <= (16384 if key == "icu_rules" else 255)
            or "\0" in item
        ):
            _reject("DATABASE_LOGICAL_INVALID")


def normalize_constraint(definition):
    """Normalize only the reviewed equivalent varchar-array to text-array rewrite."""
    if type(definition) is not str:
        _reject("DATABASE_LOGICAL_INVALID")
    literal = r"'(?:[^']|'')*'::character varying"
    pattern = rf"\(ARRAY\[((?:{literal})(?:, {literal})*)\]\)::text\[\]"
    return re.sub(
        pattern,
        lambda match: (
            "ARRAY["
            + ", ".join(f"({value})::text" for value in re.findall(literal, match.group(1)))
            + "]"
        ),
        definition,
    )


def _rows_digest(connection, budget, name, total):
    try:
        cursor = connection.cursor(name="local_backup_rows")
        with _closing(cursor):
            _configure(connection, budget)
            cursor.execute(
                sql.SQL(
                    "SELECT to_jsonb(t)::text FROM public.{} t "
                    'ORDER BY to_jsonb(t)::text COLLATE "C"'
                ).format(sql.Identifier(name))
            )
            budget.remaining()
            checksum, count = hashlib.sha256(), 0
            while True:
                _configure(connection, budget)
                batch = cursor.fetchmany(256)
                budget.remaining()
                if type(batch) not in (list, tuple) or len(batch) > 256:
                    _reject("DATABASE_LOGICAL_INVALID")
                if not batch:
                    break
                for row in batch:
                    if type(row) not in (list, tuple) or len(row) != 1 or type(row[0]) is not str:
                        _reject("DATABASE_LOGICAL_INVALID")
                    raw = row[0].encode("utf-8")
                    total[0] += len(raw)
                    if (
                        len(raw) > MAX_ROW_BYTES
                        or total[0] > MAX_TOTAL_ROW_BYTES
                        or count >= MAX_SAFE
                    ):
                        _reject("DATABASE_LIMIT")
                    checksum.update(len(raw).to_bytes(8, "big"))
                    checksum.update(raw)
                    count += 1
                    budget.remaining()
            return {"count": count, "sha256": checksum.hexdigest()}
    except LocalBackupDatabaseError:
        raise
    except Exception as error:
        _query_failed(error)


def _fingerprint(connection, budget):
    if _query(connection, budget, TRANSACTION_SQL) != [("on", "repeatable read")]:
        _reject("DATABASE_SCHEMA_REJECTED")
    if _query(connection, budget, REVISION_SQL) != [(SCHEMA_REVISION,)]:
        _reject("DATABASE_SCHEMA_REJECTED")
    if _query(connection, budget, SUPPORTED_SQL) != [(0,) * SUPPORTED_COUNTER_COUNT]:
        _reject("DATABASE_SCHEMA_REJECTED")
    table_rows = _query(connection, budget, TABLES_SQL)
    try:
        names = [row[0] for row in table_rows if len(row) == 1]
        if (
            len(names) != TABLE_COUNT
            or len(names) != len(table_rows)
            or len(set(names)) != TABLE_COUNT
            or names != sorted(names)
            or "alembic_version" not in names
            or any(type(name) is not str or not _TABLE.fullmatch(name) for name in names)
        ):
            raise ValueError
    except (ValueError, TypeError):
        _reject("DATABASE_SCHEMA_REJECTED")
    total = [0]
    tables = {name: _rows_digest(connection, budget, name, total) for name in names}
    components = {}
    widths = {
        "types": 8,
        "relations": 12,
        "columns": 12,
        "constraints": 7,
        "indexes": 6,
        "functions": 5,
        "triggers": 4,
        "sequences": 12,
    }
    for key, statement in CATALOG_SQL.items():
        rows = _query(connection, budget, statement)
        if (
            type(rows) not in (list, tuple)
            or not 0 < len(rows) <= MAX_CATALOG_ROWS
            or any(type(row) not in (list, tuple) or len(row) != widths[key] for row in rows)
        ):
            _reject("DATABASE_LOGICAL_INVALID")
        rows = [list(row) for row in rows]
        if key == "types" and [(row[0], row[1]) for row in rows] != [
            ("procrastinate_job_event_type", "e"),
            ("procrastinate_job_status", "e"),
            ("procrastinate_job_to_defer_v1", "c"),
        ]:
            _reject("DATABASE_SCHEMA_REJECTED")
        if key == "constraints":
            for row in rows:
                row[3] = normalize_constraint(row[3])
        if key == "indexes":
            for row in rows:
                row[2] = normalize_constraint(row[2])
        if key == "triggers" and (
            len(rows) != PROTECTION_COUNT or any(row[3] != "O" for row in rows)
        ):
            _reject("DATABASE_SCHEMA_REJECTED")
        if key == "sequences" and len(rows) != SEQUENCE_COUNT:
            _reject("DATABASE_SCHEMA_REJECTED")
        if key == "relations" and len(rows) != TABLE_COUNT:
            _reject("DATABASE_SCHEMA_REJECTED")
        try:
            components[key] = {"count": len(rows), "sha256": digest(rows)}
        except Exception:
            _reject("DATABASE_LOGICAL_INVALID")
    return {"tables": tables, "components": components}


def fingerprint(connection, *, deadline, monotonic=None):
    """Fingerprint an already RR/read-only connection; never commit or close it."""
    return _fingerprint(connection, _Budget(deadline, monotonic or time.monotonic))


def _json_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            _reject("DATABASE_LOGICAL_INVALID")
        result[key] = value
    return result


def admit_logical(value):
    """Re-admit the complete sidecar before target creation; bytes reject duplicate keys."""
    try:
        if type(value) is bytes:
            if not 0 < len(value) <= MAX_LOGICAL_BYTES:
                raise ValueError
            value = json.loads(value.decode("utf-8"), object_pairs_hook=_json_pairs)
        if type(value) is not dict or set(value) != {
            "contract",
            "schema_revision",
            "test_scope",
            "pg_major",
            "locale",
            "fingerprint",
        }:
            raise ValueError
        if (
            value["contract"] != LOGICAL_CONTRACT
            or value["schema_revision"] != SCHEMA_REVISION
            or type(value["test_scope"]) is not bool
            or type(value["pg_major"]) is not int
            or value["pg_major"] != 17
        ):
            raise ValueError
        _admit_locale(value["locale"])
        tree = value["fingerprint"]
        if (
            type(tree) is not dict
            or set(tree) != {"tables", "components"}
            or type(tree["tables"]) is not dict
            or len(tree["tables"]) != TABLE_COUNT
            or "alembic_version" not in tree["tables"]
        ):
            raise ValueError
        if any(type(name) is not str or not _TABLE.fullmatch(name) for name in tree["tables"]):
            raise ValueError
        components = tree["components"]
        if type(components) is not dict or set(components) != set(CATALOG_SQL):
            raise ValueError
        for item in [*tree["tables"].values(), *components.values()]:
            if (
                type(item) is not dict
                or set(item) != {"count", "sha256"}
                or type(item["count"]) is not int
                or not 0 <= item["count"] <= MAX_SAFE
                or type(item["sha256"]) is not str
                or not _HEX64.fullmatch(item["sha256"])
            ):
                raise ValueError
        if (
            components["relations"]["count"] != TABLE_COUNT
            or components["types"]["count"] != 3
            or components["triggers"]["count"] != PROTECTION_COUNT
            or components["sequences"]["count"] != SEQUENCE_COUNT
            or any(not 0 < item["count"] <= MAX_CATALOG_ROWS for item in components.values())
        ):
            raise ValueError
        raw = canonical(value)
        if len(raw) > MAX_LOGICAL_BYTES:
            raise ValueError
        return json.loads(raw)
    except LocalBackupDatabaseError:
        raise
    except Exception:
        _reject("DATABASE_LOGICAL_INVALID")


@dataclass(frozen=True)
class SourceSnapshot:
    source: SourceInfo
    snapshot_id: str
    logical: dict
    test_scope: bool
    actual_identity: ActualDatabaseIdentity = field(repr=False)


@contextmanager
def source_snapshot(settings, *, deadline, connect=None, monotonic=None):
    """Keep the exported RR snapshot alive through the caller's confirmed dump exit."""
    budget = _Budget(deadline, monotonic or time.monotonic)
    with _session(settings, budget, connect or psycopg.connect) as connection:
        _begin(connection, budget)
        identity = _identity(connection, budget, settings)
        rows = _query(connection, budget, "SELECT pg_export_snapshot()")
        if (
            len(rows) != 1
            or len(rows[0]) != 1
            or type(rows[0][0]) is not str
            or not _SNAPSHOT.fullmatch(rows[0][0])
        ):
            _reject("DATABASE_IDENTITY_INVALID")
        logical = admit_logical(
            {
                "contract": LOGICAL_CONTRACT,
                "schema_revision": SCHEMA_REVISION,
                "test_scope": _scope(identity.database_name),
                "pg_major": 17,
                "locale": identity.locale,
                "fingerprint": _fingerprint(connection, budget),
            }
        )
        yield SourceSnapshot(
            SourceInfo(
                database_identity=identity.database_identity,
                role_identity=identity.role_identity,
                schema_revision=SCHEMA_REVISION,
                pg_server_version=identity.server_version,
            ),
            rows[0][0],
            logical,
            logical["test_scope"],
            identity,
        )


@dataclass(frozen=True)
class OwnedRestoreTarget:
    settings: Settings = field(repr=False)
    marker: str
    oid: int
    actual_identity: ActualDatabaseIdentity = field(repr=False)
    name: str
    owner: str = field(repr=False)


def _source(value):
    try:
        value = SourceInfo.model_validate(value)
        if value.schema_revision != SCHEMA_REVISION:
            raise ValueError
        return value
    except Exception:
        _reject("DATABASE_SCHEMA_REJECTED")


def _owned(target, source):
    try:
        if (
            type(target) is not OwnedRestoreTarget
            or type(target.actual_identity) is not ActualDatabaseIdentity
        ):
            raise ValueError
        matched = re.fullmatch(r"laicai_(test_restore|restored)_([0-9a-f]{32})", target.name)
        if (
            not matched
            or target.marker != "laicai-local-backup-restore:" + matched[2]
            or type(target.oid) is not int
            or not 0 < target.oid < 2**32
            or _target(target.settings).database != target.name
            or target.actual_identity.database_oid != target.oid
            or target.actual_identity.database_name != target.name
            or target.owner != target.actual_identity.owner
            or target.actual_identity.role_identity != source.role_identity
            or target.actual_identity.database_identity == source.database_identity
        ):
            raise ValueError
    except Exception:
        _reject("RESTORE_TARGET_REJECTED")


def _check_owned(connection, budget, target, source, *, empty=False):
    actual = _identity(connection, budget, target.settings)
    if (
        actual.database_oid != target.oid
        or actual.database_name != target.name
        or actual.system_identifier != target.actual_identity.system_identifier
        or actual.marker != target.marker
        or actual.owner != target.owner
        or actual.current_user != target.owner
        or actual.role_identity != source.role_identity
        or actual.database_identity == source.database_identity
    ):
        _reject("RESTORE_TARGET_REJECTED")
    # Point-in-time admission only: this does not prevent a later client or writer.
    _query(connection, budget, CLEAR_ACTIVITY_SQL, fetch=False)
    sessions = _query(connection, budget, FOREIGN_SESSIONS_SQL, (actual.database_oid,))
    if (
        type(sessions) not in (list, tuple)
        or len(sessions) != 1
        or type(sessions[0]) not in (list, tuple)
        or len(sessions[0]) != 1
        or type(sessions[0][0]) is not int
        or sessions[0][0] != 0
    ):
        _reject("RESTORE_TARGET_REJECTED")
    if empty and _query(connection, budget, EMPTY_SQL) != [(0, 0, 0, 0)]:
        _reject("RESTORE_TARGET_REJECTED")
    return actual


def create_restore_target(
    admin_settings, *, source, test_scope, restore_id, deadline, connect=None, monotonic=None
):
    """Create only a new template0 target. Any ambiguous DDL/close retains its name."""
    source = _source(source)
    if (
        type(test_scope) is not bool
        or type(restore_id) is not str
        or not _HEX32.fullmatch(restore_id)
        or _target(admin_settings).database != "postgres"
    ):
        _reject("RESTORE_TARGET_REJECTED")
    name = ("laicai_test_restore_" if test_scope else "laicai_restored_") + restore_id
    marker = "laicai-local-backup-restore:" + restore_id
    budget, connect = _Budget(deadline, monotonic or time.monotonic), connect or psycopg.connect
    attempted = False
    owner = oid = None
    try:
        with _session(admin_settings, budget, connect, autocommit=True) as admin:
            actual = _identity(admin, budget, admin_settings)
            owner = actual.current_user
            if actual.database_name != "postgres" or actual.role_identity != source.role_identity:
                _reject("RESTORE_TARGET_REJECTED")
            if _query(
                admin, budget, "SELECT oid FROM pg_database WHERE datname=%s", (name,), local=False
            ):
                _reject("RESTORE_TARGET_REJECTED")
            attempted = True
            _query(
                admin,
                budget,
                sql.SQL("CREATE DATABASE {} WITH TEMPLATE template0 OWNER {}").format(
                    sql.Identifier(name), sql.Identifier(owner)
                ),
                fetch=False,
                local=False,
            )
            _query(
                admin,
                budget,
                sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                    sql.Identifier(name), sql.Literal(marker)
                ),
                fetch=False,
                local=False,
            )
            url = _target(admin_settings).set(database=name)
            settings = admin_settings.model_copy(
                update={
                    "database_url": SecretStr(url.render_as_string(hide_password=False)),
                    "market_collection_enabled": False,
                    "fund_distributions_enabled": False,
                    "fund_profiles_enabled": False,
                    "fund_cash_sources_enabled": False,
                    "stock_profiles_enabled": False,
                    "stock_daily_display_enabled": False,
                    "incident_monitor_enabled": False,
                }
            )
            with _session(settings, budget, connect) as connection:
                _begin(connection, budget)
                target_identity = _identity(connection, budget, settings)
                oid = target_identity.database_oid
                target = OwnedRestoreTarget(settings, marker, oid, target_identity, name, owner)
                _owned(target, source)
                _check_owned(connection, budget, target, source, empty=True)
        return target
    except Exception:
        if not attempted:
            raise
        error = LocalBackupDatabaseError("LOCAL_BACKUP_RESTORE_TARGET_UNCONFIRMED")
        error.target_name, error.marker, error.oid, error.owner = name, marker, oid, owner
        raise error from None
    except BaseException as original:
        if attempted:
            for key, value in (
                ("target_name", name),
                ("marker", marker),
                ("oid", oid),
                ("owner", owner),
            ):
                try:
                    setattr(original, key, value)
                except BaseException:
                    pass
        raise


@contextmanager
def restore_target_guard(target, *, expected_source, deadline, connect=None, monotonic=None):
    """Hold an admitted empty target connection over restore, blocking ordinary replacement.

    This is not protection against privileged force-disconnection. The later
    verification must use a new transaction, not this original empty snapshot.
    """
    source = _source(expected_source)
    _owned(target, source)
    budget = _Budget(deadline, monotonic or time.monotonic)
    with _session(target.settings, budget, connect or psycopg.connect) as connection:
        _begin(connection, budget)
        _check_owned(connection, budget, target, source, empty=True)
        yield target.settings


def verify_restore_target(
    target, *, expected_source, expected_logical, deadline, connect=None, monotonic=None
):
    """Re-open a new RR snapshot and compare all rows/static schema, not TOC alone."""
    source, expected = _source(expected_source), admit_logical(expected_logical)
    _owned(target, source)
    if _scope(target.name) != expected["test_scope"]:
        _reject("RESTORE_TARGET_REJECTED")
    budget = _Budget(deadline, monotonic or time.monotonic)
    with _session(target.settings, budget, connect or psycopg.connect) as connection:
        _begin(connection, budget)
        actual = _check_owned(connection, budget, target, source)
        logical = admit_logical(
            {
                "contract": LOGICAL_CONTRACT,
                "schema_revision": SCHEMA_REVISION,
                "test_scope": _scope(actual.database_name),
                "pg_major": 17,
                "locale": actual.locale,
                "fingerprint": _fingerprint(connection, budget),
            }
        )
        if canonical(logical) != canonical(expected):
            _reject("DATABASE_LOGICAL_MISMATCH")
    return {
        "verified": True,
        "table_count": TABLE_COUNT,
        "protection_count": PROTECTION_COUNT,
        "sequence_count": SEQUENCE_COUNT,
        "logical_sha256": digest(expected),
    }
