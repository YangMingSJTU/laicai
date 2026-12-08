"""Test-only current application factory; no collection, clock control or writes."""

import hashlib
import json
import os
import re
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi.responses import JSONResponse
from sqlalchemy import event
from sqlalchemy.engine import make_url

ROOT = Path(__file__).resolve().parents[2]
HEAD = "0046_forward_simulation"
FLAGS = ("LAICAI_STOCK_DISTRIBUTION_QUERY_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
HASH_VARIABLE = "LAICAI_STOCK_DISTRIBUTION_QUERY_UI_MANIFEST_HASH"
GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "incident_monitor_enabled",
)
MAX_MANIFEST_BYTES = 2 * 1024 * 1024


class PreviewRejected(RuntimeError):
    pass


def _reject():
    raise PreviewRejected("STOCK_DISTRIBUTION_QUERY_UI_PREVIEW_REFUSED")


def manifest_at(path):
    path = Path(path)
    if (
        not path.is_absolute()
        or path.name != "manifest.json"
        or path.is_symlink()
        or path.parent.is_symlink()
        or path.parent.parent.resolve() != (ROOT / "artifacts").resolve()
        or not re.fullmatch(r"stock-distribution-query-ui-[0-9TZ]+-[0-9a-f]{32}", path.parent.name)
    ):
        _reject()
    with path.open("rb") as source:
        raw = source.read(MAX_MANIFEST_BYTES + 1)
    if (
        not raw
        or len(raw) > MAX_MANIFEST_BYTES
        or hashlib.sha256(raw).hexdigest() != os.environ.get(HASH_VARIABLE)
    ):
        _reject()
    value = json.loads(raw)
    if type(value) is not dict or set(value) != {
        "contract",
        "identity",
        "port",
        "publication",
        "source_batch",
    }:
        _reject()
    if (
        value["contract"] != "stock-distribution-query-ui/v1"
        or value["port"] != 8042
        or type(value["port"]) is not int
    ):
        _reject()
    from laicai.market.stock_distribution_query_contract import validate_frozen

    batch = validate_frozen(value["source_batch"])
    if value["publication"] != {
        "snapshot_id": batch.semantic_digest,
        "receipt_id": batch.receipt_digest,
        "snapshot_created": True,
        "receipt_created": True,
    }:
        _reject()
    identity = value["identity"]
    if (
        type(identity) is not dict
        or set(identity)
        != {"name", "oid", "owner_oid", "owner", "marker_sha256", "head", "table_count"}
        or type(identity["name"]) is not str
        or not re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", identity["name"])
        or any(
            type(identity[name]) is not int or identity[name] <= 0 for name in ("oid", "owner_oid")
        )
        or identity["owner"] != "laicai"
        or identity["head"] != HEAD
        or type(identity["table_count"]) is not int
        or identity["table_count"] != 69
        or type(identity["marker_sha256"]) is not str
        or not re.fullmatch(r"[0-9a-f]{64}", identity["marker_sha256"])
    ):
        _reject()
    return value


def guard_sql(_connection, _cursor, statement, *_args):
    normalized = " ".join(statement.strip().split()).upper()
    if (
        ";" in normalized.rstrip(";")
        or (
            not normalized.startswith(("SELECT ", "SHOW "))
            and normalized.rstrip(";") != "SET TRANSACTION READ ONLY"
        )
        or any(
            word in normalized
            for word in (
                "FOR UPDATE",
                "FOR SHARE",
                "PG_ADVISORY",
                "NEXTVAL",
                "SETVAL",
                "SET_CONFIG",
                "PG_TERMINATE",
                "PG_CANCEL",
            )
        )
    ):
        _reject()


def readonly_connection(dbapi, _record):
    """Only this connection's session setting changes, before any transaction."""
    previous = dbapi.autocommit
    try:
        dbapi.autocommit = True
        with dbapi.cursor() as cursor:
            cursor.execute("SET default_transaction_read_only = on")
    finally:
        dbapi.autocommit = previous


def readonly_app(settings, manifest):
    from accept_stock_distribution_query_ui import identity

    from laicai.main import create_app
    from laicai.platform.database import create_database_engine

    if any(getattr(settings, gate) is not False for gate in GATES):
        _reject()
    application = create_app(settings)

    # Keep normal create_app routes/settings/static assets, but own a small
    # provider-free lifespan so its engine is read-only BEFORE first connection.
    @asynccontextmanager
    async def lifespan(app):
        from laicai.platform.incident_monitor_state import MonitorRuntime

        engine = create_database_engine(settings)
        event.listen(engine, "connect", readonly_connection)
        event.listen(engine, "before_cursor_execute", guard_sql)
        try:
            if identity(engine, manifest["identity"]["name"]) != manifest["identity"]:
                _reject()
            app.state.engine = engine
            app.state.incident_monitor_runtime = MonitorRuntime(engine, enabled=False)
            yield
        finally:
            engine.dispose()

    application.router.lifespan_context = lifespan

    @application.middleware("http")
    async def methods(request, call_next):
        if request.method not in {"GET", "HEAD"}:
            return JSONResponse(
                {"detail": {"code": "ACCEPTANCE_READ_ONLY"}},
                status_code=405,
                headers={"Allow": "GET, HEAD", "Cache-Control": "no-store"},
            )
        return await call_next(request)

    return application


def serve(path):
    import uvicorn

    from laicai.platform.config import Settings

    manifest = manifest_at(path)
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        _reject()
    settings = Settings(static_dir=ROOT / "frontend/dist", **dict.fromkeys(GATES, False))
    target = make_url(settings.require_database_url())
    if (
        (target.drivername, target.host, target.port, target.username, target.database)
        != ("postgresql+psycopg", "127.0.0.1", 15432, "laicai", manifest["identity"]["name"])
        or target.query
        or os.environ.get("LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED") != "0"
    ):
        _reject()
    config = uvicorn.Config(
        readonly_app(settings, manifest),
        host="127.0.0.1",
        port=8042,
        log_config=None,
        log_level=None,
        access_log=False,
        proxy_headers=False,
        lifespan="on",
        ws="none",
    )
    server = uvicorn.Server(config)
    server.run()
    lifecycle = server.lifespan
    if not server.started or any(
        getattr(lifecycle, name, False)
        for name in ("startup_failed", "shutdown_failed", "error_occurred")
    ):
        _reject()
