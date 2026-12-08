"""Finite TEST-only normal UI/API preview; no Worker or source adapters.

GET financial handlers retain their normal row locks. This is an engineering
SQL-write boundary, NOT PostgreSQL READ ONLY or a public SQL security sandbox.
"""

import hashlib
import json
import logging
import os
import re
import sys
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path

import current_worker_valuation_acceptance as coordinator
import current_worker_valuation_checks as checks
import current_worker_valuation_fixture as fixture
from fastapi.responses import JSONResponse
from sqlalchemy import event
from sqlalchemy.engine import make_url

from laicai.execution import replay
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.safe_logging import configure_safe_logging

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "current-worker-ui/v1"
HEAD = "0048_stock_share_evidence"
PORT = 8043
ORIGIN = "http://127.0.0.1:8043"
HASH_VARIABLE = "LAICAI_CURRENT_WORKER_UI_MANIFEST_SHA256"
MAX_MANIFEST_BYTES = 256 * 1024
FLAGS = (
    "LAICAI_CURRENT_WORKER_UI_ACCEPTANCE",
    "LAICAI_CURRENT_WORKER_VALUATION_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
GATES = coordinator.SETTING_GATES
KEYS = {
    "contract",
    "schema_revision",
    "created_at",
    "api_origin",
    "identity",
    "fixture",
    "worker_started_after",
    "final_snapshot_hash",
    "assets",
    "expected",
    "financial_environment",
    "valuation_environment",
    "comparison_environment",
}
IDENTITY_KEYS = {
    "database",
    "oid",
    "owner",
    "marker",
    "schema_revision",
    "table_count",
    "trigger_count",
    "trigger_hash",
}
ERROR_CODES = frozenset(
    {
        "CURRENT_UI_OPT_IN_REQUIRED",
        "CURRENT_UI_MANIFEST_INVALID",
        "CURRENT_UI_ASSETS_INVALID",
        "CURRENT_UI_SETTINGS_INVALID",
        "CURRENT_UI_SQL_REFUSED",
        "CURRENT_UI_PREFLIGHT_FAILED",
        "CURRENT_UI_SNAPSHOT_CHANGED",
        "CURRENT_UI_ENGINE_CLEANUP_UNCONFIRMED",
        "CURRENT_UI_SERVER_FAILED",
    }
)
STAGES = frozenset(
    {
        "entry",
        "sql_boundary",
        "identity",
        "retained_inputs",
        "final_snapshot",
        "snapshot_match",
        "asset_recheck",
        "normal_app",
    }
)
SOURCE_CODES = (
    ERROR_CODES
    | coordinator.ERROR_CODES
    | coordinator.common.SAFE_REJECTION_CODES
    | frozenset({"CURRENT_VALUATION_READ_INVALID", "CURRENT_VALUATION_NOT_READY"})
)
_DIAGNOSTIC_TOKEN = object()


class PreviewRejected(RuntimeError):
    def __init__(self, code):
        self.code = (
            code if type(code) is str and code in ERROR_CODES else "CURRENT_UI_PREFLIGHT_FAILED"
        )
        super().__init__(self.code)


def reject(code):
    raise PreviewRejected(code)


def safe_failure(error):
    """Closed metadata only; never format an exception, SQL, arguments or locals."""
    result = coordinator.common.safe_failure(error)
    fields = vars(error)
    original = (
        fields.get("_safe_origin") if fields.get("_safe_token") is _DIAGNOSTIC_TOKEN else None
    )
    source = original if type(original) is dict else result
    value = {"type": source["type"], "locations": source["locations"][-6:]}
    code, source_code = fields.get("code"), source.get("code")
    if type(code) is str and code in SOURCE_CODES:
        value["code"] = code
    if type(source_code) is str and source_code in SOURCE_CODES and source_code != code:
        value["source_code"] = source_code
    stage = fields.get("_safe_stage", "entry")
    value["stage"] = stage if type(stage) is str and stage in STAGES else "entry"
    return value


def _diagnostic_origin(error):
    value = coordinator.common.safe_failure(error)
    result = {"type": value["type"], "locations": value["locations"][-6:]}
    code = vars(error).get("code")
    if type(code) is str and code in SOURCE_CODES:
        result["code"] = code
    return result


def require_opt_in():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        reject("CURRENT_UI_OPT_IN_REQUIRED")


def utc_now():
    return datetime.now(UTC)


def _hash(value):
    return type(value) is str and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _plain_path(path):
    return (
        path.is_absolute()
        and not str(path).startswith(("\\\\", "//"))
        and not path.is_reserved()
        and not any(":" in part for part in path.parts[1:])
        and ".." not in path.parts
        and not any(p.is_symlink() or p.is_junction() for p in (path, *path.parents))
    )


def _stamp(value):
    if type(value) is not str:
        raise ValueError
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset().total_seconds() != 0:
        raise ValueError
    return parsed.astimezone(UTC)


def asset_manifest():
    """Hash every current build file, without following links or junctions."""
    directory = ROOT / "frontend" / "dist"
    try:
        if not _plain_path(directory) or not (directory / "index.html").is_file():
            raise ValueError
        result = {}
        total = 0
        entries = []
        for path in directory.rglob("*"):
            if len(entries) >= 2048:
                raise ValueError
            entries.append(path)
        for path in sorted(entries):
            if not _plain_path(path):
                raise ValueError
            if path.is_dir():
                continue
            if not path.is_file() or len(result) >= 1024:
                raise ValueError
            digest = hashlib.sha256()
            with path.open("rb") as source:
                while chunk := source.read(min(65536, 64 * 1024 * 1024 - total + 1)):
                    total += len(chunk)
                    if total > 64 * 1024 * 1024:
                        raise ValueError
                    digest.update(chunk)
            result[path.relative_to(directory).as_posix()] = digest.hexdigest()
        return result
    except Exception:
        reject("CURRENT_UI_ASSETS_INVALID")


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError
        value[key] = item
    return value


def _invalid(_value):
    raise ValueError


def load_manifest(path):
    """Read only a hash-pinned, bounded, explicitly selected local manifest."""
    require_opt_in()
    try:
        path = Path(path)
        expected_hash = os.environ.get(HASH_VARIABLE)
        if not _plain_path(path) or path.name != "ui-manifest.json" or not _hash(expected_hash):
            raise ValueError
        with path.open("rb") as source:
            raw = source.read(MAX_MANIFEST_BYTES + 1)
        if (
            not raw
            or len(raw) > MAX_MANIFEST_BYTES
            or hashlib.sha256(raw).hexdigest() != expected_hash
        ):
            raise ValueError
        value = json.loads(
            raw, object_pairs_hook=_pairs, parse_constant=_invalid, parse_float=_invalid
        )
        if type(value) is not dict or set(value) != KEYS:
            raise ValueError
        if (value["contract"], value["schema_revision"], value["api_origin"]) != (
            CONTRACT,
            HEAD,
            ORIGIN,
        ):
            raise ValueError
        now = utc_now()
        created, started = _stamp(value["created_at"]), _stamp(value["worker_started_after"])
        if not started <= created <= now:
            raise ValueError
        identity = value["identity"]
        if (
            type(identity) is not dict
            or set(identity) != IDENTITY_KEYS
            or type(identity["database"]) is not str
            or re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", identity["database"]) is None
            or type(identity["oid"]) is not int
            or identity["oid"] <= 0
            or identity["owner"] != "laicai"
            or identity["schema_revision"] != HEAD
            or type(identity["table_count"]) is not int
            or identity["table_count"] != 72
            or type(identity["trigger_count"]) is not int
            or identity["trigger_count"] != 112
            or type(identity["marker"]) is not str
            or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", identity["marker"]) is None
            or not _hash(identity["trigger_hash"])
            or not _hash(value["final_snapshot_hash"])
        ):
            raise ValueError
        descriptor = fixture.validate_descriptor(value["fixture"])
        if descriptor["variant"] != "priced" or descriptor["database"] != identity["database"]:
            raise ValueError
        if _stamp(descriptor["valuation"]["supplied"]["calendar"]["recorded_at"]) > started:
            raise ValueError
        expected = value["expected"]
        if type(expected) is not dict or set(expected) != {
            "strategy_account_id",
            "benchmark_account_id",
            "pair_id",
            "current",
            "export_hashes",
        }:
            raise ValueError
        if any(
            expected[key] != descriptor["dividend"][key]
            for key in ("strategy_account_id", "benchmark_account_id", "pair_id")
        ):
            raise ValueError
        current = expected["current"]
        if (
            type(current) is not dict
            or set(current) != {"valuation_report_ids", "comparison_report_id", "watermarks"}
            or type(current["valuation_report_ids"]) is not dict
            or set(current["valuation_report_ids"]) != {"strategy", "benchmark"}
            or any(not _hash(item) for item in current["valuation_report_ids"].values())
            or not _hash(current["comparison_report_id"])
            or type(current["watermarks"]) is not dict
            or set(current["watermarks"]) != {"strategy", "benchmark"}
            or any(type(mark) is not int or mark <= 0 for mark in current["watermarks"].values())
        ):
            raise ValueError
        exports = expected["export_hashes"]
        if type(exports) is not dict or set(exports) != {"strategy", "comparison"}:
            raise ValueError
        for item in exports.values():
            if (
                type(item) is not dict
                or set(item) != {"json", "csv"}
                or not all(map(_hash, item.values()))
            ):
                raise ValueError
        if any(value[key] != item for key, item in coordinator.runtime_environments().items()):
            raise ValueError
        if type(value["assets"]) is not dict or value["assets"] != asset_manifest():
            raise ValueError
        return value
    except PreviewRejected:
        raise
    except Exception:
        reject("CURRENT_UI_MANIFEST_INVALID")


# Only audited static built-ins used by the normal application/catalog reads.
# User-defined SELECT functions, comments and CTEs are deliberately not accepted.
_FUNCTIONS = frozenset(
    {
        "count",
        "max",
        "min",
        "sum",
        "avg",
        "coalesce",
        "nullif",
        "cast",
        "lower",
        "upper",
        "current_database",
        "current_schema",
        "host",
        "inet_server_addr",
        "inet_server_port",
        "version",
        "to_regclass",
        "pg_get_userbyid",
        "shobj_description",
        "pg_get_triggerdef",
        "pg_get_functiondef",
        "pg_get_constraintdef",
        "pg_get_function_identity_arguments",
        "to_jsonb",
        "jsonb_array_length",
        "length",
    }
)
_SYNTAX = frozenset(
    {
        "in",
        "as",
        "exists",
        "over",
        "filter",
        "any",
        "all",
        "row",
        "and",
        "or",
        "not",
        "from",
        "join",
        "where",
        "select",
        "when",
        "having",
        "varchar",
        "numeric",
    }
)
_SET = frozenset(
    {
        "SET TRANSACTION READ ONLY",
        "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ",
        "SET LOCAL TIME ZONE 'UTC'",
    }
)


def validate_sql(statement):
    if type(statement) is not str or len(statement) > 256 * 1024:
        reject("CURRENT_UI_SQL_REFUSED")
    normalized = " ".join(statement.strip().split())
    if normalized.endswith(";"):
        normalized = normalized[:-1].rstrip()
    if "--" in normalized or "/*" in normalized or ";" in normalized or "$" in normalized:
        reject("CURRENT_UI_SQL_REFUSED")
    upper = normalized.upper()
    if upper in _SET:
        return
    # Strip literal strings and DBAPI parameter markers before inspecting SQL.
    plain = re.sub(r"'(?:''|[^'])*'", "''", normalized)
    plain = re.sub(r"%\([A-Za-z0-9_]+\)s|:[A-Za-z0-9_]+", "?", plain)
    if not re.match(r"^(SELECT|SHOW)\s", plain, re.I):
        reject("CURRENT_UI_SQL_REFUSED")
    locks_removed = re.sub(r"\bFOR\s+(?:NO\s+KEY\s+)?UPDATE\b", "", plain, flags=re.I)
    if re.search(
        r"\b(INSERT|UPDATE|DELETE|MERGE|INTO|COPY|CREATE|ALTER|DROP|TRUNCATE|CALL|DO|GRANT|REVOKE|VACUUM|ANALYZE)\b",
        locks_removed,
        re.I,
    ):
        reject("CURRENT_UI_SQL_REFUSED")
    # DISTINCT ON is PostgreSQL SELECT syntax, not an ON() function. Remove
    # only that exact prefix from this inspection copy; keep every expression
    # inside its parentheses subject to the ordinary function/side-effect gate.
    function_scan = re.sub(r"\bSELECT\s+DISTINCT\s+ON\s*(?=\()", "SELECT ", plain, flags=re.I)
    for match in re.finditer(r'([\w."\\]+)\s*\(', function_scan):
        name = match.group(1).lower()
        if '"' in name or "\\" in name:
            reject("CURRENT_UI_SQL_REFUSED")
        parts = name.split(".")
        if len(parts) > 2 or (len(parts) == 2 and parts[0] != "pg_catalog"):
            reject("CURRENT_UI_SQL_REFUSED")
        if parts[-1] not in _FUNCTIONS | _SYNTAX:
            reject("CURRENT_UI_SQL_REFUSED")


class SQLBoundary:
    def __init__(self):
        self._lock = threading.Lock()
        self.write_attempts = 0
        self.sql_statements = 0
        self._failure = None

    def __call__(self, _connection, _cursor, statement, *_args):
        with self._lock:
            self.sql_statements += 1
        try:
            validate_sql(statement)
        except PreviewRejected as error:
            with self._lock:
                self.write_attempts += 1
                self._failure = _diagnostic_origin(error)
            raise

    def failure(self):
        with self._lock:
            return self._failure

    def counters(self):
        with self._lock:
            return {"write_attempts": self.write_attempts, "sql_statements": self.sql_statements}


def preview_settings(manifest):
    require_opt_in()
    try:
        if (
            any(os.environ.get("LAICAI_" + gate.upper()) != "0" for gate in GATES)
            or os.environ.get("LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED") != "0"
            or any(
                key.upper().startswith("PG") or key.upper().endswith("_PROXY") for key in os.environ
            )
        ):
            raise ValueError
        settings = Settings(static_dir=ROOT / "frontend/dist", **dict.fromkeys(GATES, False))
        target = make_url(settings.require_database_url())
        if (
            (target.drivername, target.host, target.port, target.username, target.database)
            != (
                "postgresql+psycopg",
                "127.0.0.1",
                15432,
                "laicai",
                manifest["identity"]["database"],
            )
            or target.query
            or not target.password
        ):
            raise ValueError
        return settings
    except Exception:
        reject("CURRENT_UI_SETTINGS_INVALID")


def _dispose(engine):
    try:
        engine.dispose()
    except BaseException:
        reject("CURRENT_UI_ENGINE_CLEANUP_UNCONFIRMED")


def create_preview(path):
    """Validate owned facts before constructing the unchanged normal API routes."""
    manifest = load_manifest(path)
    manifest_sha256 = os.environ[HASH_VARIABLE]
    settings = preview_settings(manifest)
    engine = create_database_engine(settings)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
    boundary = SQLBoundary()
    stage = "sql_boundary"
    try:
        event.listen(engine, "before_cursor_execute", boundary)
        stage = "identity"
        coordinator.identity(engine, manifest["identity"])
        with coordinator.read_session(engine) as session:
            stage = "retained_inputs"
            fixture.retained(session, manifest["fixture"], utc_now())
            stage = "final_snapshot"
            final = checks.snapshot(
                session, manifest["fixture"], started_at=_stamp(manifest["worker_started_after"])
            )
        stage = "snapshot_match"
        if (
            replay.digest(final) != manifest["final_snapshot_hash"]
            or final["current"] != manifest["expected"]["current"]
            or final["financial"]["strategy"]["export_hashes"]
            != manifest["expected"]["export_hashes"]["strategy"]
            or final["comparison_export_hashes"]
            != manifest["expected"]["export_hashes"]["comparison"]
        ):
            reject("CURRENT_UI_SNAPSHOT_CHANGED")
        # Recheck assets after DB preflight; no manifest/provider DTO substitutions.
        stage = "asset_recheck"
        if asset_manifest() != manifest["assets"]:
            reject("CURRENT_UI_ASSETS_INVALID")
        stage = "normal_app"
        from laicai.main import create_app
        from laicai.platform.incident_monitor_state import MonitorRuntime

        application = create_app(settings)
        disposed = False

        def dispose_once():
            nonlocal disposed
            if not disposed:
                _dispose(engine)
                disposed = True

        application.state.acceptance_dispose = dispose_once

        @asynccontextmanager
        async def lifespan(app):
            try:
                app.state.engine = engine
                app.state.incident_monitor_runtime = MonitorRuntime(engine, enabled=False)
                yield
            finally:
                dispose_once()

        application.router.lifespan_context = lifespan

        @application.middleware("http")
        async def methods(request, call_next):
            if request.method not in {"GET", "HEAD"}:
                return JSONResponse(
                    {"detail": {"code": "ACCEPTANCE_GET_ONLY"}},
                    status_code=405,
                    headers={"Allow": "GET, HEAD", "Cache-Control": "no-store"},
                )
            return await call_next(request)

        @application.get("/__acceptance/current-worker-ui", include_in_schema=False)
        def diagnostic():
            return JSONResponse(
                {
                    "contract": CONTRACT,
                    "manifest_sha256": manifest_sha256,
                    "database": manifest["identity"]["database"],
                    "oid": manifest["identity"]["oid"],
                    "snapshot_hash": manifest["final_snapshot_hash"],
                    **boundary.counters(),
                },
                headers={"Cache-Control": "no-store"},
            )

        return application
    except BaseException as error:
        try:
            original = boundary.failure() or _diagnostic_origin(error)
        except BaseException:
            original = {"type": "unexpected", "locations": []}
        finally:
            # Diagnostic machinery must never prevent owned-engine cleanup.
            _dispose(engine)
        if isinstance(error, PreviewRejected):
            error._safe_stage = stage
            raise
        wrapped = PreviewRejected("CURRENT_UI_PREFLIGHT_FAILED")
        wrapped._safe_token = _DIAGNOSTIC_TOKEN
        wrapped._safe_origin = original
        wrapped._safe_stage = stage
        raise wrapped from None


def serve(path):
    import uvicorn

    application = create_preview(path)
    try:
        config = uvicorn.Config(
            application,
            host="127.0.0.1",
            port=PORT,
            log_config=None,
            log_level=None,
            access_log=False,
            proxy_headers=False,
            lifespan="on",
            ws="none",
        )
        server = uvicorn.Server(config)
        server.run()
        if not server.started or any(
            getattr(server.lifespan, key, False)
            for key in ("startup_failed", "shutdown_failed", "error_occurred")
        ):
            reject("CURRENT_UI_SERVER_FAILED")
    finally:
        application.state.acceptance_dispose()


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if len(args) != 2 or args[0] != "--ui-manifest":
        print("CURRENT_UI_EXPLICIT_COMMAND_REQUIRED", file=sys.stderr)
        return 2
    try:
        configure_safe_logging()
        logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
        serve(Path(args[1]))
        return 0
    except BaseException as error:
        print(
            json.dumps(
                {
                    "contract": "current-worker-ui-failure/v1",
                    "failure": safe_failure(error),
                },
                separators=(",", ":"),
            ),
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
