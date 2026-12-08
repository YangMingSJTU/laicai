"""Fixed TEST-only 8044 normal API, with STOP control outside its lifespan.

No provider, fixture writer, monitor replacement or resource starts on import.
"""

import argparse
import asyncio
import logging
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

import current_api_monitor_process as process
import current_worker_restore_checks as catalog
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.execution import replay
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.incident_monitor_state import database_context
from laicai.platform.safe_logging import (
    configure_safe_logging,
    safe_asyncio_exception_handler,
)

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "frontend" / "dist"
IDENTITY_SQL = (
    "SELECT current_database(),d.oid,pg_get_userbyid(d.datdba),current_user,"
    "shobj_description(d.oid,'pg_database') FROM pg_database d "
    "WHERE d.datname=current_database()"
)
GUARDS_SQL = (
    "SELECT c.relname,t.tgname,pg_get_triggerdef(t.oid),pg_get_functiondef(t.tgfoid) "
    "FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid "
    "JOIN pg_namespace n ON n.oid=c.relnamespace "
    "WHERE n.nspname='public' AND NOT t.tgisinternal ORDER BY 1,2"
)
LIFESPAN_FLAGS = ("startup_failed", "shutdown_failed", "error_occurred")


def _settings(manifest):
    try:
        allowed = (
            process.OS_KEYS
            | set(process.EXTERNAL_GATES)
            | set(process.FLAGS)
            | {
                "LAICAI_DATABASE_URL",
                "LAICAI_TEST_DATABASE_URL",
                "LAICAI_INCIDENT_MONITOR_ENABLED",
                "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
                "LAICAI_DB_CONNECT_TIMEOUT",
                "PYTHONUNBUFFERED",
                "PYTHONIOENCODING",
                process.MANIFEST_HASH,
            }
        )
        if (
            set(os.environ) - allowed
            or any(os.environ.get(key) != "0" for key in process.EXTERNAL_GATES)
            or os.environ.get("LAICAI_INCIDENT_MONITOR_ENABLED") != "1"
            or os.environ.get("LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED") != "0"
            or os.environ.get("PYTHONUNBUFFERED") != "1"
            or os.environ.get("PYTHONIOENCODING") != "utf-8"
        ):
            raise ValueError
        settings = Settings()
        if (
            settings.static_dir is not None
            or settings.incident_monitor_enabled is not True
            or any(getattr(settings, key) is not False for key in process.SETTING_GATES[:-1])
            or not process._target(
                make_url(settings.require_database_url()), manifest["identity"]["database"]
            )
            or make_url(os.environ["LAICAI_TEST_DATABASE_URL"])
            != make_url(settings.require_database_url())
        ):
            raise ValueError
        return settings.model_copy(update={"static_dir": DIST})
    except Exception:
        process.reject("CURRENT_API_MONITOR_ENVIRONMENT_INVALID")


def static_catalog():
    try:
        process.local_path(DIST)
        result, size = {}, 0
        for path in sorted(DIST.rglob("*")):
            process.local_path(path)
            if path.is_dir():
                continue
            leaf = path.relative_to(DIST).as_posix()
            if leaf != "index.html" and not leaf.startswith("assets/"):
                raise ValueError
            raw = process.read_bounded(path, 8 * 1024 * 1024)
            result[leaf] = process.digest_bytes(raw)
            size += len(raw)
            if len(result) > 256 or size > 16 * 1024 * 1024:
                raise ValueError
        if "index.html" not in result:
            raise ValueError
        return result
    except Exception:
        process.reject("CURRENT_API_MONITOR_PREFLIGHT_FAILED")


def preflight(settings, manifest):
    """One RR/read-only pre-monitor snapshot; all connections disposed before serve."""
    engine, result, failed = None, None, False
    try:
        engine = create_database_engine(settings)
        with engine.connect() as connection, connection.begin():
            actual = catalog._snapshot(connection.connection.driver_connection)
            row = tuple(connection.execute(text(IDENTITY_SQL)).one())
            guards = connection.execute(text(GUARDS_SQL)).all()
            identity = manifest["identity"]
            if (
                actual != manifest["startup_catalog"]
                or identity["owner"] != "laicai"
                or row
                != (identity["database"], identity["oid"], "laicai", "laicai", identity["marker"])
                or type(row[1]) is not int
                or len(guards) != identity["trigger_count"]
                or replay.digest([list(item) for item in guards]) != identity["trigger_hash"]
                or actual["protection_and_sequences"]["schema_revision"] != process.HEAD
                or actual["protection_and_sequences"]["table_count"] != 72
                or actual["protection_and_sequences"]["triggers"]["count"] != 112
                or actual["protection_and_sequences"]["sequences"]["count"] != 13
            ):
                raise ValueError
            with Session(connection, autoflush=False) as session:
                result = database_context(session, scope="fixture")
        if not process.is_hash(result):
            raise ValueError
    except BaseException:
        failed = True
    finally:
        if engine is not None:
            try:
                engine.dispose()
            except BaseException:
                process.reject("CURRENT_API_MONITOR_GRACEFUL_UNCONFIRMED")
    if failed:
        process.reject("CURRENT_API_MONITOR_PREFLIGHT_FAILED")
    return result


def _stop_document(path, manifest, manifest_hash, pid):
    try:
        process.local_path(path)
        if not path.exists():
            return None
        raw = process.read_bounded(path, process.MAX_CONTROL_BYTES)
        expected = process.control_value(manifest, manifest_hash, pid)
        if process.strict_json(raw) != expected or raw != process.json_bytes(expected):
            raise ValueError
        return process.digest_bytes(raw)
    except Exception:
        process.reject("CURRENT_API_MONITOR_CONTROL_INVALID")


async def _watch_stop(server, path, manifest, manifest_hash, pid):
    deadline = time.monotonic() + process.MAX_API_SECONDS + process.GRACEFUL_SECONDS
    try:
        while True:
            value = _stop_document(path, manifest, manifest_hash, pid)
            if value is not None:
                server.should_exit = True
                return {"stop_sha256": value, "stop_requested_at": datetime.now(UTC).isoformat()}
            if time.monotonic() >= deadline:
                process.reject("CURRENT_API_MONITOR_TIMEOUT")
            await asyncio.sleep(0.05)
    except BaseException:
        server.should_exit = True
        raise


def _runtime_checkpoint(application, server, manifest, manifest_hash, stop, database):
    try:
        lifecycle = server.lifespan
        flags = {name: getattr(lifecycle, name) for name in LIFESPAN_FLAGS}
        if (
            server.started is not True
            or server.force_exit is not False
            or any(value is not False for value in flags.values())
        ):
            raise ValueError
        returned = datetime.now(UTC)
        runtime = application.state.incident_monitor_runtime
        if runtime.engine is not application.state.engine or runtime.enabled is not True:
            raise ValueError
        monitor = runtime.read(scope="fixture", database=database)
        if monitor.state != "stopped" or monitor.enabled is not True:
            raise ValueError
        return {
            "contract": "current-api-monitor-shutdown/v1",
            "api_id": manifest["api_id"],
            "pid": os.getpid(),
            "manifest_sha256": manifest_hash,
            "stop_nonce": manifest["stop_nonce"],
            **stop,
            "serve_returned_at": returned.isoformat(),
            "recorded_at": datetime.now(UTC).isoformat(),
            "server_started": server.started,
            "force_exit": server.force_exit,
            "lifespan": flags,
            "monitor": monitor.model_dump(mode="json"),
        }
    except Exception:
        process.reject("CURRENT_API_MONITOR_RUNTIME_INVALID")


async def _serve(application, path, manifest, manifest_hash, database):
    import uvicorn

    class SafeServer(uvicorn.Server):
        async def serve(self, sockets=None):
            asyncio.get_running_loop().set_exception_handler(safe_asyncio_exception_handler)
            await super().serve(sockets=sockets)

    config = uvicorn.Config(
        application,
        host=process.HOST,
        port=process.PORT,
        log_config=None,
        log_level=None,
        access_log=False,
        proxy_headers=False,
        lifespan="on",
        ws="none",
        timeout_graceful_shutdown=10,
    )
    server = SafeServer(config)
    watcher = asyncio.create_task(
        _watch_stop(server, path.with_name("STOP"), manifest, manifest_hash, os.getpid())
    )
    try:
        await server.serve()
        if not watcher.done() or watcher.cancelled():
            process.reject("CURRENT_API_MONITOR_SERVER_FAILED")
        stop = watcher.result()
        result = _runtime_checkpoint(application, server, manifest, manifest_hash, stop, database)
        # Recheck build bytes, never claim a mixed static bundle as the sealed one.
        if static_catalog() != manifest["static_catalog"]:
            process.reject("CURRENT_API_MONITOR_PREFLIGHT_FAILED")
        process.write_new(
            path.with_name("shutdown-checkpoint.json"), result, cap=process.MAX_CHECKPOINT_BYTES
        )
    finally:
        if not watcher.done():
            watcher.cancel()
        await asyncio.gather(watcher, return_exceptions=True)


def serve(path):
    process.require_opt_in()
    manifest, manifest_hash = process.load_manifest(
        path, expected_hash=os.environ.get(process.MANIFEST_HASH)
    )
    if os.environ.get(process.MANIFEST_HASH) is None:
        process.reject("CURRENT_API_MONITOR_MANIFEST_INVALID")
    try:
        path = process.local_path(path)
        if any(
            path.with_name(leaf).exists()
            for leaf in ("STOP", "STOP.pending", "shutdown-checkpoint.json")
        ):
            raise ValueError
    except Exception:
        process.reject("CURRENT_API_MONITOR_PATH_INVALID")
    settings = _settings(manifest)
    if static_catalog() != manifest["static_catalog"]:
        process.reject("CURRENT_API_MONITOR_PREFLIGHT_FAILED")
    database = preflight(settings, manifest)
    # This is the normal create_app and original lifespan, not a preview wrapper.
    from fastapi.responses import JSONResponse

    from laicai.main import create_app

    application = create_app(settings)

    @application.get("/__acceptance/current-api-monitor", include_in_schema=False)
    def diagnostic():
        return JSONResponse(
            {
                "contract": process.CONTRACT,
                "api_id": manifest["api_id"],
                "manifest_sha256": manifest_hash,
                "database": manifest["identity"]["database"],
                "oid": manifest["identity"]["oid"],
                "startup_catalog_sha256": process.digest_bytes(
                    process.json_bytes(manifest["startup_catalog"])
                ),
                "static_catalog_sha256": process.digest_bytes(
                    process.json_bytes(manifest["static_catalog"])
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    asyncio.run(_serve(application, path, manifest, manifest_hash, database))


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError


def main(argv=None):
    parser = _Parser(prog="current_api_monitor_child", allow_abbrev=False)
    parser.add_argument("--manifest", required=True)
    try:
        args = parser.parse_args(argv)
        configure_safe_logging()
        logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
        serve(Path(args.manifest))
        return 0
    except SystemExit as error:
        return 0 if error.code == 0 else 2
    except BaseException:
        # Never format original exception, SQL, environment, argv or locals.
        print("CURRENT_API_MONITOR_CHILD_FAILED", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
