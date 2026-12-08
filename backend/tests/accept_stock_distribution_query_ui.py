"""One fresh public query and a bounded, owned, read-only current UI preview.

No captured fallback, seven-source profile collection, Worker or daily database.
Importing this file does not contact a database, source or listening socket.
"""

import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import sysconfig
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from laicai.platform.safe_logging import configure_safe_logging

ROOT = Path(__file__).resolve().parents[2]
PORT = 8042
HOLD_SECONDS = 900
STARTUP_SECONDS = 20
MAX_JSON_BYTES = 2 * 1024 * 1024
CONTRACT = "stock-distribution-query-ui/v1"
HASH_VARIABLE = "LAICAI_STOCK_DISTRIBUTION_QUERY_UI_MANIFEST_HASH"
SOURCE_GATE = "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED"
FLAGS = ("LAICAI_STOCK_DISTRIBUTION_QUERY_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED")
GATES = (
    "MARKET_COLLECTION",
    "FUND_DISTRIBUTIONS",
    "FUND_PROFILES",
    "FUND_CASH_SOURCES",
    "STOCK_PROFILES",
    "STOCK_DAILY_DISPLAY",
    "INCIDENT_MONITOR",
)
OS_KEYS = frozenset({"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ"})
PRESERVE_CODES = frozenset(
    {
        "QUERY_UI_PUBLICATION_UNCONFIRMED",
        "QUERY_UI_API_EXIT_UNCONFIRMED",
        "QUERY_UI_SOURCE_EXIT_UNCONFIRMED",
        "QUERY_UI_ENGINE_CLEANUP_UNCONFIRMED",
    }
)
ERROR_CODES = PRESERVE_CODES | frozenset(
    {
        "QUERY_UI_ARTIFACT_LIMIT",
        "QUERY_UI_STAGE_INVALID",
        "QUERY_UI_OPT_IN_REQUIRED",
        "QUERY_UI_VENV_REQUIRED",
        "QUERY_UI_BUILD_REQUIRED",
        "QUERY_UI_IDENTITY_MISMATCH",
        "QUERY_UI_HTTP_INVALID",
        "QUERY_UI_SECOND_SOURCE_FORBIDDEN",
        "QUERY_UI_SOURCE_FAILED",
        "QUERY_UI_PAGES_MISMATCH",
        "QUERY_UI_UNEXPECTED_PREPARATION_WRITE",
        "QUERY_UI_API_START_FAILED",
        "QUERY_UI_API_NOT_READY",
        "QUERY_UI_PUBLIC_READ_INVALID",
        "QUERY_UI_BROWSER_TIMED_OUT",
        "QUERY_UI_BROWSER_CHANGED_DATABASE",
        "QUERY_UI_API_RUNTIME_FAILED",
        "QUERY_UI_UNCONFIRMED",
        "QUERY_UI_DIAGNOSTIC_WRITE_FAILED",
    }
)
STAGES = frozenset(
    {
        "preflight",
        "artifact_created",
        "database_creating",
        "identity_verified",
        "source_collecting",
        "source_committed",
        "api_starting",
        "api_read_verified",
        "browser_readonly",
        "api_stopping",
        "database_cleanup",
        "complete",
    }
)
_BOOTSTRAP = """import contextlib,os,sys
try:
    with open(os.devnull,'w',encoding='utf-8') as quiet:
        with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
            sys.path[:0]=sys.argv[1:4]
            from laicai.platform.safe_logging import configure_safe_logging
    configure_safe_logging()
    from stock_distribution_query_ui_preview import serve
    serve(sys.argv[4])
except BaseException:
    print('STOCK_DISTRIBUTION_QUERY_UI_CHILD_UNCONFIRMED',file=sys.stderr,flush=True)
    raise SystemExit(1) from None
"""


class PreviewRejected(RuntimeError):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def reject(code):
    raise PreviewRejected(code)


def failure_code(error):
    if isinstance(error, PreviewRejected) and type(error.code) is str and error.code in ERROR_CODES:
        return error.code
    return "QUERY_UI_UNCONFIRMED"


def utc_now():
    return datetime.now(UTC)


def _write(path, value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2).encode(
        "utf-8"
    )
    if len(raw) > MAX_JSON_BYTES:
        reject("QUERY_UI_ARTIFACT_LIMIT")
    with path.open("xb") as destination:
        destination.write(raw)
    return hashlib.sha256(raw).hexdigest()


def stage(directory, receipt, name):
    if name not in STAGES:
        reject("QUERY_UI_STAGE_INVALID")
    receipt["stage"] = name
    entry = {"stage": name, "at": utc_now().isoformat()}
    receipt.setdefault("stages", []).append(entry)
    _write(
        directory / f"stage-{len(receipt['stages']):03d}.json",
        {
            "contract": CONTRACT,
            **entry,
            "identity": receipt.get("identity"),
            "api_started": receipt["api_started"],
            "api_exit_confirmed": receipt["api_exit_confirmed"],
            "publication_confirmed": receipt["publication_confirmed"],
        },
    )


def preflight():
    if any(os.environ.get(flag) != "1" for flag in FLAGS) or os.environ.get(SOURCE_GATE) != "1":
        reject("QUERY_UI_OPT_IN_REQUIRED")
    packages = Path(sysconfig.get_path("purelib")).resolve()
    if (
        Path(sys.executable).resolve() != (ROOT / "backend/.venv/Scripts/python.exe").resolve()
        or packages != (ROOT / "backend/.venv/Lib/site-packages").resolve()
        or not packages.is_dir()
        or Path(sys.prefix).resolve() == Path(sys.base_prefix).resolve()
    ):
        reject("QUERY_UI_VENV_REQUIRED")
    if not (ROOT / "frontend/dist/index.html").is_file():
        reject("QUERY_UI_BUILD_REQUIRED")
    # Only detect availability; never stop whatever already owns this port.
    with socket.socket() as check:
        check.bind(("127.0.0.1", PORT))
    return packages


def identity(engine, database):
    from sqlalchemy import text

    target = engine.url
    if (
        (target.drivername, target.host, target.port, target.username, target.database)
        != ("postgresql+psycopg", "127.0.0.1", 15432, "laicai", database)
        or target.query
        or type(database) is not str
        or not re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", database)
    ):
        reject("QUERY_UI_IDENTITY_MISMATCH")
    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT current_database(),d.oid,d.datdba,pg_get_userbyid(d.datdba),"
                "shobj_description(d.oid,'pg_database') FROM pg_database d "
                "WHERE d.datname=current_database()"
            )
        ).one()
        head = connection.scalar(text("SELECT version_num FROM alembic_version"))
        tables = connection.scalar(text("SELECT count(*) FROM pg_tables WHERE schemaname='public'"))
    if (
        row[0] != database
        or type(row[1]) is not int
        or row[1] <= 0
        or type(row[2]) is not int
        or row[2] <= 0
        or row[3] != "laicai"
        or type(row[4]) is not str
        or not re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", row[4])
        or head != "0046_forward_simulation"
        or tables != 69
    ):
        reject("QUERY_UI_IDENTITY_MISMATCH")
    return {
        "name": row[0],
        "oid": row[1],
        "owner_oid": row[2],
        "owner": row[3],
        "marker_sha256": hashlib.sha256(row[4].encode()).hexdigest(),
        "head": head,
        "table_count": tables,
    }


def api_environment(lease, manifest_hash):
    from process_database_support import RedactedEnvironment

    environment = RedactedEnvironment(
        (key, value) for key, value in os.environ.items() if key.upper() in OS_KEYS
    )
    environment["LAICAI_DATABASE_URL"] = lease.settings.require_database_url()
    environment["LAICAI_DB_CONNECT_TIMEOUT"] = str(lease.settings.db_connect_timeout)
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONUNBUFFERED"] = "1"
    environment[HASH_VARIABLE] = manifest_hash
    environment[SOURCE_GATE] = "0"
    for flag in FLAGS:
        environment[flag] = "1"
    for gate in GATES:
        environment[f"LAICAI_{gate}_ENABLED"] = "0"
    return environment


def _json(path):
    if not path.startswith("/api/v1/") or "#" in path or "\\" in path:
        reject("QUERY_UI_HTTP_INVALID")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{PORT}{path}", timeout=3) as response:
        raw = response.read(MAX_JSON_BYTES + 1)
        if response.status != 200 or len(raw) > MAX_JSON_BYTES:
            reject("QUERY_UI_HTTP_INVALID")
        return json.loads(raw)


def collect_once(engine, receipt):
    from unittest.mock import patch

    from laicai.market import stock_distribution_query_collection as collection
    from laicai.market.providers.stock_distribution_query_transport import (
        StockDistributionQueryTransportError,
    )
    from laicai.market.stock_distribution_query_contract import validate_frozen

    collection._load_runtime()
    original, batches = collection.collect, []

    def observed():
        receipt["source_calls"] += 1
        if receipt["source_calls"] != 1:
            reject("QUERY_UI_SECOND_SOURCE_FORBIDDEN")
        batch = original()
        batches.append(validate_frozen(batch))
        return batch

    try:
        with patch.object(collection, "collect", observed):
            result = collection.collect_and_publish(engine)
    except StockDistributionQueryTransportError as error:
        code = error.args[0] if len(error.args) == 1 else None
        if code not in {
            "STOCK_DISTRIBUTION_QUERY_SOURCE_UNAVAILABLE",
            "STOCK_DISTRIBUTION_QUERY_TIMEOUT",
            "STOCK_DISTRIBUTION_QUERY_RESPONSE_INVALID",
            "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED",
        }:
            reject("QUERY_UI_PUBLICATION_UNCONFIRMED")
        receipt["source_failure_code"] = code
        if code == "STOCK_DISTRIBUTION_QUERY_CLEANUP_UNCONFIRMED":
            receipt["source_exit_confirmed"] = False
            if type(error.child_pid) is int and 0 < error.child_pid < 2**32:
                receipt["source_child_pid"] = error.child_pid
            reject("QUERY_UI_SOURCE_EXIT_UNCONFIRMED")
        receipt["source_exit_confirmed"] = True
        reject("QUERY_UI_SOURCE_FAILED")
    except BaseException:
        # A returned source followed by any unknown publication/COMMIT error
        # must retain the database; no rollback or failure fact is fabricated.
        reject("QUERY_UI_PUBLICATION_UNCONFIRMED")
    if len(batches) != 1 or receipt["source_calls"] != 1:
        reject("QUERY_UI_PUBLICATION_UNCONFIRMED")
    receipt["publication_confirmed"] = True
    receipt["source_exit_confirmed"] = True
    return result, batches[0]


def verify_pages(batch, publication, getter=_json, *, recorded_at=None):
    from laicai.market.stock_distribution_query_read_contract import admit_read

    path = "/api/v1/instruments/XSHG:600519/stock-distributions?limit=5"
    pages, rows, first = [], [], None
    for _ in range(8):
        page = getter(path)
        admit_read(page, now=datetime.fromisoformat(page["checked_at"]))
        if first is None:
            first = page
        if (
            page["snapshot"] != first["snapshot"]
            or page["receipt"] != first["receipt"]
            or page["context"]["offset"] != len(rows)
            or page["snapshot"]["id"] != publication["snapshot_id"]
            or page["receipt"]["id"] != publication["receipt_id"]
        ):
            reject("QUERY_UI_PAGES_MISMATCH")
        pages.append(page)
        rows.extend(page["items"])
        if page["next_cursor"] is None:
            break
        path = (
            "/api/v1/instruments/XSHG:600519/stock-distributions?limit=5&cursor="
            + urllib.parse.quote(page["next_cursor"], safe="")
        )
    else:
        reject("QUERY_UI_PAGES_MISMATCH")
    expected = [
        {
            **row.model_dump(mode="json"),
            "status": "reported",
            "implementation_status": "unverified",
            "payment_status": "unverified",
        }
        for row in batch.records
    ]
    expected_rounds = [
        {
            "number": turn.number,
            "pages": [page.model_dump(mode="json", exclude={"records"}) for page in turn.pages],
        }
        for turn in batch.rounds
    ]
    if (
        rows != expected
        or first["snapshot"]["total_reported"] != batch.total_reported
        or datetime.fromisoformat(first["snapshot"]["started_at"]) != batch.started_at
        or datetime.fromisoformat(first["snapshot"]["completed_at"]) != batch.completed_at
        or datetime.fromisoformat(first["receipt"]["started_at"]) != batch.started_at
        or datetime.fromisoformat(first["receipt"]["completed_at"]) != batch.completed_at
        or first["receipt"]["rounds"] != expected_rounds
        or first["snapshot"]["recorded_at"] != first["receipt"]["recorded_at"]
        or (
            recorded_at is not None
            and datetime.fromisoformat(first["receipt"]["recorded_at"]) != recorded_at
        )
    ):
        reject("QUERY_UI_PAGES_MISMATCH")
    return pages


def registered_at(engine, batch):
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from laicai.market.stock_distribution_queries import load_query

    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection:
        with connection.begin():
            connection.execute(text("SET TRANSACTION READ ONLY"))
            with Session(connection, autoflush=False) as session:
                loaded = load_query(session, batch.instrument_id, now=utc_now())
    if (
        loaded is None
        or loaded["batch"] != batch
        or loaded["original_batch"] != batch
        or loaded["snapshot"]["recorded_at"] != loaded["receipt"]["recorded_at"]
    ):
        reject("QUERY_UI_PUBLIC_READ_INVALID")
    return loaded["receipt"]["recorded_at"]


def run():
    from accept_account_matrix import fingerprint
    from current_worker_process_support import (
        OwnedWorker,
        WorkerProcessError,
        _reap_direct,
        external_sources_disabled,
    )
    from process_database_support import isolated_process_database
    from test_stock_distribution_queries_pg import _admin_settings

    from laicai.market.profile_collection import _dispose
    from laicai.platform.database import create_database_engine

    packages = preflight()
    directory = (
        ROOT
        / "artifacts"
        / (
            "stock-distribution-query-ui-"
            + utc_now().strftime("%Y%m%dT%H%M%SZ")
            + "-"
            + uuid4().hex
        )
    )
    directory.mkdir()
    receipt = {
        "contract": CONTRACT,
        "status": "preparing",
        "started_at": utc_now().isoformat(),
        "api_started": False,
        "api_exit_confirmed": None,
        "publication_confirmed": False,
        "source_calls": 0,
        "worker_started": False,
        "daily_services_changed": False,
        "owned_database_created": False,
        "database_cleanup_confirmed": None,
    }
    body_failure = None
    stage(directory, receipt, "artifact_created")
    try:
        with external_sources_disabled():
            stage(directory, receipt, "database_creating")
            with isolated_process_database(
                _admin_settings(), preserve_on_error_codes=PRESERVE_CODES
            ) as lease:
                engine, process, api = None, None, None
                receipt["owned_database_created"] = True
                try:
                    try:
                        engine = create_database_engine(lease.settings)
                        receipt["identity"] = identity(engine, lease.name)
                        _write(directory / "identity.json", receipt["identity"])
                        stage(directory, receipt, "identity_verified")
                        before = fingerprint(engine)
                        stage(directory, receipt, "source_collecting")
                        try:
                            publication, batch = collect_once(engine, receipt)
                        finally:
                            os.environ[SOURCE_GATE] = "0"
                        receipt["publication"] = publication
                        _write(directory / "source.json", batch.model_dump(mode="json"))
                        baseline = fingerprint(engine)
                        allowed = {
                            "stock_distribution_query_snapshots",
                            "stock_distribution_query_receipts",
                        }
                        if set(before) != set(baseline) or any(
                            baseline[key] != value
                            for key, value in before.items()
                            if key not in allowed
                        ):
                            reject("QUERY_UI_UNEXPECTED_PREPARATION_WRITE")
                        if publication != {
                            "snapshot_id": batch.semantic_digest,
                            "receipt_id": batch.receipt_digest,
                            "snapshot_created": True,
                            "receipt_created": True,
                        }:
                            reject("QUERY_UI_PUBLICATION_UNCONFIRMED")
                        receipt["baseline"] = baseline
                        registered = registered_at(engine, batch)
                        receipt["source_recorded_at"] = registered.isoformat()
                        stage(directory, receipt, "source_committed")
                        manifest = {
                            "contract": CONTRACT,
                            "identity": receipt["identity"],
                            "port": PORT,
                            "publication": publication,
                            "source_batch": batch.model_dump(mode="json"),
                        }
                        manifest_path = directory / "manifest.json"
                        manifest_hash = _write(manifest_path, manifest)
                        stage(directory, receipt, "api_starting")
                        logfile = (directory / "api.log").open("xb")
                        try:
                            process = subprocess.Popen(
                                [
                                    sys._base_executable,
                                    "-I",
                                    "-S",
                                    "-X",
                                    "utf8",
                                    "-c",
                                    _BOOTSTRAP,
                                    str(packages),
                                    str(ROOT / "backend/src"),
                                    str(ROOT / "backend/tests"),
                                    str(manifest_path),
                                ],
                                env=api_environment(lease, manifest_hash),
                                cwd=ROOT / "backend",
                                stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT,
                                creationflags=subprocess.CREATE_NO_WINDOW
                                if sys.platform == "win32"
                                else 0,
                            )
                            receipt["api_started"] = True
                            receipt["api_pid"] = process.pid
                            api = OwnedWorker(process, logfile, STARTUP_SECONDS + HOLD_SECONDS + 30)
                            api.start()
                        except BaseException:
                            if process is not None:
                                receipt["api_exit_confirmed"] = _reap_direct(process)
                            if api is None:
                                for resource in (
                                    (process.stdout,) if process is not None else ()
                                ) + (logfile,):
                                    try:
                                        resource.close()
                                    except BaseException:
                                        receipt["api_exit_confirmed"] = False
                            if receipt["api_exit_confirmed"] is False:
                                reject("QUERY_UI_API_EXIT_UNCONFIRMED")
                            reject("QUERY_UI_API_START_FAILED")
                        deadline = time.monotonic() + STARTUP_SECONDS
                        while time.monotonic() < deadline:
                            api.check()
                            try:
                                if _json("/api/v1/ready")["database"]["status"] == "ready":
                                    break
                            except Exception:
                                time.sleep(0.2)
                        else:
                            reject("QUERY_UI_API_NOT_READY")
                        pages = verify_pages(batch, publication, recorded_at=registered)
                        profile = _json("/api/v1/instruments/XSHG:600519/stock-profile")
                        if (
                            profile["data_mode"] != "unavailable"
                            or profile["profile"] is not None
                            or fingerprint(engine) != baseline
                        ):
                            reject("QUERY_UI_PUBLIC_READ_INVALID")
                        receipt["pages"] = pages
                        receipt["source_record_count"] = len(batch.records)
                        receipt["profile_empty"] = True
                        stage(directory, receipt, "api_read_verified")
                        receipt["url"] = (
                            f"http://127.0.0.1:{PORT}/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519"
                        )
                        receipt["stop_marker"] = str(directory / "STOP")
                        receipt["status"] = "ready"
                        _write(directory / "ready.json", receipt)
                        print(
                            json.dumps(
                                {
                                    "status": "ready",
                                    "url": receipt["url"],
                                    "stop_marker": receipt["stop_marker"],
                                    "artifact": str(directory),
                                    "record_count": len(batch.records),
                                }
                            ),
                            flush=True,
                        )
                        stage(directory, receipt, "browser_readonly")
                        deadline = time.monotonic() + HOLD_SECONDS
                        while not (directory / "STOP").exists() and time.monotonic() < deadline:
                            api.check()
                            time.sleep(0.25)
                        if not (directory / "STOP").is_file():
                            reject("QUERY_UI_BROWSER_TIMED_OUT")
                        if (
                            fingerprint(engine) != baseline
                            or identity(engine, lease.name) != receipt["identity"]
                        ):
                            reject("QUERY_UI_BROWSER_CHANGED_DATABASE")
                        receipt["browser_database_unchanged"] = True
                    except BaseException as error:
                        receipt["failure_stage"] = receipt["stage"]
                        receipt["primary_failure_code"] = failure_code(error)
                        raise
                    finally:
                        diagnostic_failed = False
                        try:
                            stage(directory, receipt, "api_stopping")
                        except BaseException:
                            # Disk/diagnostic failures must never bypass a live
                            # direct-child stop or the database cleanup policy.
                            diagnostic_failed = True
                        try:
                            if api is not None:
                                try:
                                    api.stop()
                                    receipt["api_exit_confirmed"] = True
                                except WorkerProcessError as error:
                                    receipt["api_exit_confirmed"] = (
                                        error.code != "CURRENT_WORKER_CLEANUP_UNCONFIRMED"
                                    )
                                    if not receipt["api_exit_confirmed"]:
                                        reject("QUERY_UI_API_EXIT_UNCONFIRMED")
                                    reject("QUERY_UI_API_RUNTIME_FAILED")
                                except BaseException:
                                    receipt["api_exit_confirmed"] = False
                                    reject("QUERY_UI_API_EXIT_UNCONFIRMED")
                        finally:
                            cleaned = True
                            if engine is not None:
                                try:
                                    cleaned = _dispose(engine) is True
                                except BaseException:
                                    cleaned = False
                            if not cleaned:
                                reject("QUERY_UI_ENGINE_CLEANUP_UNCONFIRMED")
                            try:
                                stage(directory, receipt, "database_cleanup")
                            except BaseException:
                                diagnostic_failed = True
                        if diagnostic_failed and "primary_failure_code" not in receipt:
                            reject("QUERY_UI_DIAGNOSTIC_WRITE_FAILED")
                except BaseException as error:
                    body_failure = error
                    raise
        receipt.update(
            status="accepted_and_owned_resources_cleaned",
            database_cleanup_confirmed=True,
            owned_database_removed=True,
        )
        stage(directory, receipt, "complete")
        try:
            _write(directory / "receipt.json", receipt)
        except BaseException:
            receipt.update(status="unconfirmed", failure_code="QUERY_UI_DIAGNOSTIC_WRITE_FAILED")
        print(json.dumps({"status": receipt["status"], "artifact": str(directory)}), flush=True)
        return receipt
    except BaseException as error:
        # Closed code only. No traceback/source lines, exception text, args,
        # locals, SQL, URL, environment or credential-bearing process repr.
        code = failure_code(error)
        receipt.update(status="unconfirmed", failure_code=code, finished_at=utc_now().isoformat())
        if error is body_failure and receipt["owned_database_created"]:
            if code in PRESERVE_CODES:
                receipt.update(database_cleanup_confirmed=False, owned_database_retained=True)
            else:
                receipt.update(database_cleanup_confirmed=True, owned_database_removed=True)
        try:
            _write(directory / "receipt.json", receipt)
        except BaseException:
            receipt["receipt_write_confirmed"] = False
        print(
            json.dumps(
                {
                    "status": "unconfirmed",
                    "reason_code": code,
                    "artifact": str(directory),
                    "receipt_write_confirmed": receipt.get("receipt_write_confirmed", True),
                    "owned_database_retained": receipt.get("owned_database_retained"),
                    "database_cleanup_confirmed": receipt["database_cleanup_confirmed"],
                }
            ),
            flush=True,
        )
        return receipt


def main(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        print('{"status":"unconfirmed","reason_code":"QUERY_UI_LOGGING_UNAVAILABLE"}')
        return 1
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: python backend/tests/accept_stock_distribution_query_ui.py --serve "
            "(new owned TEST DB; one public query; read-only API; max 15 minute hold)"
        )
        return 0
    if args != ["--serve"]:
        print('{"status":"rejected","reason_code":"QUERY_UI_COMMAND_REQUIRED"}')
        return 2
    try:
        receipt = run()
    except BaseException:
        print('{"status":"unconfirmed","reason_code":"QUERY_UI_PREFLIGHT_UNCONFIRMED"}')
        return 1
    return 0 if receipt["status"] == "accepted_and_owned_resources_cleaned" else 1


if __name__ == "__main__":
    raise SystemExit(main())
