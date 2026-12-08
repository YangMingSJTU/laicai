"""Prepare only the new 2026-10-20 local DB; never start, upgrade, copy or drop.

An exclusive durable intent precedes CREATE. A missing acknowledgement is not
permission to retry: retain the target and receipt for a separate read-only audit.
"""

import json
import os
import subprocess
import sys
import sysconfig
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

TARGET = "laicai_local_20261020"
ADMIN_ENV = "LAICAI_CURRENT_LOCAL_ADMIN_URL"
HEAD = "0033_stock_profiles"
TABLE_COUNT = 53
STAGE = "not_started"
_OS_ENV = frozenset({"systemroot", "windir", "temp", "tmp", "lang", "lc_all"})
_MIGRATION = """
import runpy,site,sys
site.addsitedir(sys.argv[1])
from laicai.platform.safe_logging import configure_safe_logging
configure_safe_logging()
sys.argv[:]=['laicai.platform.migrate']
runpy.run_module('laicai.platform.migrate',run_name='__main__')
"""


class PrepareRejected(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


class PrivateEnvironment(dict):
    def __repr__(self):
        return "<migration environment redacted>"

    __str__ = __repr__


def _root():
    return Path(__file__).resolve().parents[1]


def _configure_logging():
    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()


def _installation(root):
    packages = Path(sysconfig.get_path("purelib")).resolve()
    base = Path(sys._base_executable).resolve()
    if (
        Path(sys.executable).resolve() != (root / "backend/.venv/Scripts/python.exe").resolve()
        or packages != (root / "backend/.venv/Lib/site-packages").resolve()
        or not packages.is_dir()
        or not base.is_file()
        or sys.prefix == sys.base_prefix
    ):
        raise PrepareRejected("CURRENT_LOCAL_VENV_REQUIRED")
    return base, packages


def _settings():
    from laicai.platform.config import Settings
    from pydantic import SecretStr
    from sqlalchemy.engine import make_url

    try:
        value = os.environ.get(ADMIN_ENV, "")
        url = make_url(value)
        if (url.drivername, url.host, url.port, url.username, url.database) != (
            "postgresql+psycopg",
            "127.0.0.1",
            15432,
            "laicai",
            "postgres",
        ) or url.query:
            raise ValueError
        closed = {
            "static_dir": None,
            "db_connect_timeout": 3,
            "market_collection_enabled": False,
            "fund_distributions_enabled": False,
            "fund_profiles_enabled": False,
            "fund_cash_sources_enabled": False,
            "stock_profiles_enabled": False,
            "stock_daily_display_enabled": False,
            "incident_monitor_enabled": False,
        }
        admin = Settings(database_url=SecretStr(value), **closed)
        target = Settings(
            database_url=SecretStr(url.set(database=TARGET).render_as_string(hide_password=False)),
            **closed,
        )
        return admin, target
    except BaseException:
        raise PrepareRejected("CURRENT_LOCAL_ADMIN_TARGET_INVALID") from None


class _Receipt:
    def __init__(self, path):
        self.path = path
        self.value = {
            "contract": "current-local-prepare/v1",
            "operation_id": uuid4().hex,
            "database": TARGET,
            "host": "127.0.0.1",
            "port": 15432,
            "owner": "laicai",
            "template": "template0",
            "status": "preparing",
            "stage": "reserved",
            "created_at": datetime.now(UTC).isoformat(),
            "creation_outcome": "not_attempted",
            "migration_outcome": "not_attempted",
            "services_started": False,
            "database_drop_performed": False,
            "old_database_opened": False,
        }
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            with path.open("x", encoding="utf-8") as stream:
                self._write(stream)
        except FileExistsError:
            raise PrepareRejected("CURRENT_LOCAL_RECEIPT_ALREADY_EXISTS") from None

    def _write(self, stream):
        json.dump(self.value, stream, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False)
        stream.flush()
        os.fsync(stream.fileno())

    def checkpoint(self, stage, **values):
        global STAGE
        with self.path.open(encoding="utf-8") as stream:
            current = json.load(stream)
        if current.get("operation_id") != self.value["operation_id"]:
            raise PrepareRejected("CURRENT_LOCAL_RECEIPT_OWNERSHIP_CHANGED")
        self.value.update(values, stage=stage, updated_at=datetime.now(UTC).isoformat())
        temporary = self.path.with_name(f".{self.path.name}.{uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                self._write(stream)
            os.replace(temporary, self.path)
        finally:
            if temporary.exists():
                temporary.unlink()
        STAGE = stage


def _connect(settings):
    import psycopg

    return psycopg.connect(
        settings.psycopg_conninfo(),
        autocommit=True,
        connect_timeout=3,
        options="-c statement_timeout=15000 -c lock_timeout=3000",
    )


def _catalog(connection):
    return connection.execute(
        "SELECT oid,datdba,shobj_description(oid,'pg_database') FROM pg_database WHERE datname=%s",
        (TARGET,),
    ).fetchone()


def _admin_identity(connection):
    row = connection.execute(
        "SELECT current_database(),current_user,host(inet_server_addr()),inet_server_port(),"
        "(SELECT oid FROM pg_roles WHERE rolname=current_user)"
    ).fetchone()
    if (
        not isinstance(row, tuple)
        or len(row) != 5
        or row[:4] != ("postgres", "laicai", "127.0.0.1", 15432)
        or type(row[4]) is not int
        or row[4] <= 0
    ):
        raise PrepareRejected("CURRENT_LOCAL_ADMIN_IDENTITY_MISMATCH")
    return row[4]


def _verify_target(settings, identity, marker, *, empty):
    from importlib.metadata import version

    from psycopg import sql

    connection = _connect(settings)
    try:
        row = connection.execute(
            "SELECT current_database(),oid,datdba,shobj_description(oid,'pg_database') "
            "FROM pg_database WHERE datname=current_database()"
        ).fetchone()
        if row != (TARGET, identity[0], identity[1], marker):
            raise PrepareRejected("CURRENT_LOCAL_TARGET_IDENTITY_MISMATCH")
        tables = [
            row[0]
            for row in connection.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename"
            ).fetchall()
        ]
        if empty:
            if tables:
                raise PrepareRejected("CURRENT_LOCAL_TARGET_NOT_EMPTY")
            return {"public_tables_before": 0}
        if len(tables) != TABLE_COUNT or len(set(tables)) != TABLE_COUNT:
            raise PrepareRejected("CURRENT_LOCAL_SCHEMA_INVALID")
        counts = {
            name: connection.execute(
                sql.SQL("SELECT count(*) FROM public.{}").format(sql.Identifier(name))
            ).fetchone()[0]
            for name in tables
        }
        expected_nonempty = {
            "alembic_version": 1,
            "instruments": 2,
            "platform_metadata": 1,
            "platform_task_source_capture": 1,
        }
        if (
            any(type(value) is not int or value < 0 for value in counts.values())
            or {name: count for name, count in counts.items() if count} != expected_nonempty
        ):
            raise PrepareRejected("CURRENT_LOCAL_BUSINESS_NOT_EMPTY")
        if connection.execute("SELECT version_num FROM alembic_version").fetchall() != [(HEAD,)]:
            raise PrepareRejected("CURRENT_LOCAL_SCHEMA_INVALID")
        if connection.execute("SELECT key,value FROM platform_metadata").fetchall() != [
            ("queue_schema_version", version("procrastinate"))
        ]:
            raise PrepareRejected("CURRENT_LOCAL_QUEUE_SCHEMA_INVALID")
        from laicai.market.catalog import configured_instruments

        instruments = [
            row[0]
            for row in connection.execute(
                "SELECT to_jsonb(i) FROM instruments i ORDER BY id"
            ).fetchall()
        ]
        expected = sorted(
            (item.model_dump(mode="json") for item in configured_instruments()),
            key=lambda item: item["id"],
        )
        if instruments != expected:
            raise PrepareRejected("CURRENT_LOCAL_CATALOG_INVALID")
        capture = connection.execute(
            "SELECT singleton,contract,started_at FROM platform_task_source_capture"
        ).fetchall()
        if (
            len(capture) != 1
            or capture[0][:2] != (True, "platform-task-source/v1")
            or not isinstance(capture[0][2], datetime)
            or capture[0][2].utcoffset() is None
            or capture[0][2] > datetime.now(UTC)
        ):
            raise PrepareRejected("CURRENT_LOCAL_CAPTURE_BOOTSTRAP_INVALID")
        return {
            "head": HEAD,
            "public_tables_after": len(tables),
            "table_counts": counts,
            "business_tables_empty": True,
            "queue_jobs": 0,
            "source_collection_started": False,
        }
    finally:
        connection.close()


def _migrate(settings, root, installation):
    base, packages = installation
    environment = PrivateEnvironment(
        {name: value for name, value in os.environ.items() if name.lower() in _OS_ENV}
    )
    environment["LAICAI_DATABASE_URL"] = settings.require_database_url()
    environment["PYTHONIOENCODING"] = "utf-8"
    for name in (
        "MARKET_COLLECTION",
        "FUND_DISTRIBUTIONS",
        "FUND_PROFILES",
        "FUND_CASH_SOURCES",
        "STOCK_PROFILES",
        "STOCK_DAILY_DISPLAY",
        "INCIDENT_MONITOR",
    ):
        environment[f"LAICAI_{name}_ENABLED"] = "0"
    # Direct base process avoids a Windows venv launcher leaving a migration
    # grandchild alive after timeout. It runs the normal current migrate module.
    process = None
    try:
        process = subprocess.Popen(
            [str(base), "-I", "-S", "-X", "utf8", "-c", _MIGRATION, str(packages)],
            cwd=root / "backend",
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        if process.wait(timeout=60) != 0:
            raise PrepareRejected("CURRENT_LOCAL_MIGRATION_UNCONFIRMED")
    except BaseException:
        if process is not None:
            try:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=10)
            except BaseException:
                pass
        raise PrepareRejected("CURRENT_LOCAL_MIGRATION_UNCONFIRMED") from None


def prepare():
    global STAGE
    from psycopg import sql

    root = _root()
    installation = _installation(root)
    admin_settings, target_settings = _settings()
    receipt = _Receipt(root / "artifacts/current-local-prepare-20261020.json")
    admin, failure = None, None
    evidence = {}
    try:
        receipt.checkpoint("admin_preflight")
        admin = _connect(admin_settings)
        owner = _admin_identity(admin)
        if _catalog(admin) is not None:
            raise PrepareRejected("CURRENT_LOCAL_TARGET_ALREADY_EXISTS")
        receipt.checkpoint("create_intent", creation_outcome="unconfirmed", owner_oid=owner)
        admin.execute(
            sql.SQL("CREATE DATABASE {} TEMPLATE template0 OWNER {}").format(
                sql.Identifier(TARGET), sql.Identifier("laicai")
            )
        )
        identity = _catalog(admin)
        if (
            identity is None
            or type(identity[0]) is not int
            or identity[0] <= 0
            or identity[1:] != (owner, None)
        ):
            raise PrepareRejected("CURRENT_LOCAL_CREATED_IDENTITY_UNCONFIRMED")
        receipt.checkpoint(
            "created_identified",
            creation_outcome="acknowledged",
            database_oid=identity[0],
            owner_oid=owner,
        )
        marker = "laicai-current-local:" + receipt.value["operation_id"]
        receipt.checkpoint("marker_intent")
        if _catalog(admin) != identity:
            raise PrepareRejected("CURRENT_LOCAL_CREATED_IDENTITY_UNCONFIRMED")
        admin.execute(
            sql.SQL("COMMENT ON DATABASE {} IS {}").format(
                sql.Identifier(TARGET), sql.Literal(marker)
            )
        )
        if _catalog(admin) != (identity[0], owner, marker):
            raise PrepareRejected("CURRENT_LOCAL_MARKER_UNCONFIRMED")
        receipt.checkpoint("marked", ownership_marker=marker)
        evidence.update(_verify_target(target_settings, identity, marker, empty=True))
        receipt.checkpoint("empty_verified", **evidence)
        receipt.checkpoint("migration_intent", migration_outcome="unconfirmed")
        _migrate(target_settings, root, installation)
        receipt.checkpoint("migration_acknowledged", migration_outcome="acknowledged")
        evidence.update(_verify_target(target_settings, identity, marker, empty=False))
    except BaseException as error:
        code = {
            "create_intent": "CURRENT_LOCAL_CREATE_UNCONFIRMED",
            "marker_intent": "CURRENT_LOCAL_MARKER_UNCONFIRMED",
            "migration_intent": "CURRENT_LOCAL_MIGRATION_UNCONFIRMED",
        }.get(STAGE, "CURRENT_LOCAL_PREPARATION_UNCONFIRMED")
        failure = error if isinstance(error, PrepareRejected) else PrepareRejected(code)
    finally:
        if admin is not None:
            try:
                admin.close()
            except BaseException:
                failure = failure or PrepareRejected("CURRENT_LOCAL_CONNECTION_CLOSE_UNCONFIRMED")
    if failure is not None:
        try:
            receipt.checkpoint(
                STAGE,
                status="unconfirmed",
                reason_code=failure.code,
                target_disposition="retained_never_dropped",
            )
        except BaseException:
            pass
        raise failure from None
    receipt.checkpoint("verified", status="prepared_not_started", **evidence)
    return {
        "status": "prepared_not_started",
        "database": TARGET,
        "oid": receipt.value["database_oid"],
        "head": HEAD,
        "public_tables": TABLE_COUNT,
        "receipt": str(receipt.path),
        "services_started": False,
    }


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            json.dumps(
                {"status": "help", "usage": "python scripts/prepare_current_local.py --prepare-new"}
            )
        )
        return 0
    if args != ["--prepare-new"]:
        print('{"status":"rejected","reason_code":"CURRENT_LOCAL_COMMAND_REQUIRED"}')
        return 2
    try:
        _configure_logging()
        result = prepare()
    except BaseException as error:
        code = (
            error.code
            if isinstance(error, PrepareRejected)
            else "CURRENT_LOCAL_PREPARATION_UNCONFIRMED"
        )
        print(json.dumps({"status": "unconfirmed", "reason_code": code, "stage": STAGE}))
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
