"""Finite stock-refresh UI audit in one owned current-version empty database.

An unchanged real capture keeps its original seven timestamps. Only one shared
check_once is called in one labelled engineering scan cycle; failures retain
dated facts and real retry telemetry. No persistent Worker or daily DB is used.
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
import urllib.request
import xml.etree.ElementTree as ET
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path

from laicai.platform.safe_logging import configure_safe_logging

ROOT = Path(__file__).resolve().parents[2]
CAPTURE = ROOT / "artifacts/stock-profile-source-live-direct-final-20261020.xml"
ARTIFACT = ROOT / "artifacts/stock-profile-refresh-ui-live-20261020.json"
STOP = ROOT / "artifacts/stock-profile-refresh-ui-stop-20261020"
SERVER_LOG = ROOT / "artifacts/stock-profile-refresh-ui-server-20261020.log"
PORT = 8040
STAGE = "preflight"
_OS_ENV = frozenset({"systemroot", "windir", "temp", "tmp", "lang", "lc_all"})
_SERVER_BOOTSTRAP = """
import contextlib,json,os,site,sys
try:
    packages=sys.argv[1]
    with open(os.devnull,'w',encoding='utf-8') as quiet:
        with contextlib.redirect_stdout(quiet),contextlib.redirect_stderr(quiet):
            site.addsitedir(packages)
            from laicai.server import main
    sys.argv[:]=['laicai.server','--host','127.0.0.1','--port','8040']
    main()
except BaseException:
    print('{"status":"unconfirmed","reason_code":"STOCK_REFRESH_UI_SERVER_UNCONFIRMED"}',flush=True)
    raise SystemExit(1)
"""


def _require_venv_parent():
    expected = (ROOT / "backend/.venv/Scripts/python.exe").resolve()
    packages = Path(sysconfig.get_path("purelib")).resolve()
    if (
        Path(sys.executable).resolve() != expected
        or packages != (ROOT / "backend/.venv/Lib/site-packages").resolve()
        or not packages.is_dir()
        or Path(sys.prefix).resolve() == Path(sys.base_prefix).resolve()
    ):
        raise RuntimeError("STOCK_REFRESH_UI_VENV_PARENT_REQUIRED")
    return packages


def _captured_batch():
    from laicai.market.stock_profile_contract import admit, evidence_digest

    source = ET.parse(CAPTURE)
    suites = list(source.iter("testsuite"))
    batches = source.findall(".//property[@name='stock_profile_source_batch']")
    digests = source.findall(".//property[@name='stock_profile_evidence_digest']")
    if (
        not suites
        or len(batches) != 1
        or len(digests) != 1
        or sum(int(suite.get("tests", "0")) for suite in suites) != 1
        or any(
            int(suite.get(key, "0"))
            for suite in suites
            for key in ("failures", "errors", "skipped")
        )
    ):
        raise RuntimeError("STOCK_REFRESH_UI_CAPTURE_INVALID")
    batch = admit(json.loads(batches[0].get("value", "")), now=datetime.now(UTC))
    if evidence_digest(batch) != digests[0].get("value") or batch.received_at != datetime(
        2026, 10, 20, 7, 4, 22, 734433, tzinfo=UTC
    ):
        raise RuntimeError("STOCK_REFRESH_UI_CAPTURE_INVALID")
    return batch


def _environment(lease):
    from process_database_support import RedactedEnvironment

    environment = RedactedEnvironment(
        {name: value for name, value in os.environ.items() if name.lower() in _OS_ENV}
    )
    environment["LAICAI_DATABASE_URL"] = lease.environment["LAICAI_DATABASE_URL"]
    environment["LAICAI_DB_CONNECT_TIMEOUT"] = str(lease.settings.db_connect_timeout)
    environment["LAICAI_STATIC_DIR"] = str(ROOT / "frontend/dist")
    environment["LAICAI_STOCK_PROFILES_ENABLED"] = "1"
    environment["PYTHONIOENCODING"] = "utf-8"
    environment["PYTHONUNBUFFERED"] = "1"
    for name in ("MARKET_COLLECTION", "FUND_DISTRIBUTIONS", "FUND_PROFILES", "INCIDENT_MONITOR"):
        environment[f"LAICAI_{name}_ENABLED"] = "0"
    return environment


def _json(path):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{PORT}{path}", timeout=3) as response:
        if response.status != 200:
            raise RuntimeError("STOCK_REFRESH_UI_HTTP_UNAVAILABLE")
        raw = response.read(256 * 1024 + 1)
        if len(raw) > 256 * 1024:
            raise RuntimeError("STOCK_REFRESH_UI_HTTP_INVALID")
        return json.loads(raw)


def _identity(engine, lease):
    from sqlalchemy import text

    with engine.connect() as connection:
        row = connection.execute(
            text(
                "SELECT current_database(),d.oid,d.datdba,pg_get_userbyid(d.datdba),"
                "shobj_description(d.oid,'pg_database') FROM pg_database d "
                "WHERE d.datname=current_database()"
            )
        ).one()
        head = connection.scalar(text("SELECT version_num FROM alembic_version"))
    if (
        row[0] != lease.name
        or not re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", row[0])
        or type(row[1]) is not int
        or row[1] <= 0
        or type(row[2]) is not int
        or row[2] <= 0
        or row[3] != "laicai"
        or not isinstance(row[4], str)
        or not re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", row[4])
        or head != "0046_forward_simulation"
    ):
        raise RuntimeError("STOCK_REFRESH_UI_DATABASE_IDENTITY_MISMATCH")
    return {
        "name": row[0],
        "oid": row[1],
        "owner_oid": row[2],
        "owner": row[3],
        "marker_sha256": hashlib.sha256(row[4].encode()).hexdigest(),
        "head": head,
    }


def _metadata(engine):
    from sqlalchemy import text

    with engine.connect() as connection:
        return dict(connection.execute(text("SELECT key,value FROM platform_metadata")).all())


def _instruments(engine):
    from sqlalchemy import select
    from sqlalchemy.orm import Session

    from laicai.market.models import Instrument

    with Session(engine) as session:
        return {
            item.id: {
                column.name: deepcopy(getattr(item, column.name))
                for column in item.__table__.columns
            }
            for item in session.scalars(select(Instrument))
        }


def _only_profile_authority(before, after):
    if set(before) != set(after):
        raise RuntimeError("STOCK_REFRESH_UI_UNEXPECTED_IDENTITY_WRITE")
    for instrument_id, original in before.items():
        current = after[instrument_id]
        if instrument_id != "XSHG:600519":
            valid = current == original
        else:
            valid = (
                {key: value for key, value in current.items() if key != "capabilities"}
                == {key: value for key, value in original.items() if key != "capabilities"}
                and {
                    key: value for key, value in current["capabilities"].items() if key != "profile"
                }
                == {
                    key: value
                    for key, value in original["capabilities"].items()
                    if key != "profile"
                }
                and current["capabilities"]["profile"]["status"] == "available"
            )
        if not valid:
            raise RuntimeError("STOCK_REFRESH_UI_UNEXPECTED_IDENTITY_WRITE")


def _write_artifact(receipt, *, new=False):
    # This run owns the new artifact. Refuse any prior run instead of overwriting
    # it during preflight; subsequent writes only update this run's safe receipt.
    with ARTIFACT.open("x" if new else "w", encoding="utf-8") as target:
        json.dump(receipt, target, ensure_ascii=False, indent=2, allow_nan=False)


def _stop_server(server):
    if server is None:
        return
    if server.poll() is None:
        # Popen owns the original process handle, not a rediscovered/stale PID.
        # Direct base Python runs server.main without reload/launcher children.
        server.terminate()
        try:
            server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            server.kill()
            server.wait(timeout=5)
    if server.poll() is None:
        raise RuntimeError("STOCK_REFRESH_UI_API_STOP_UNCONFIRMED")


def run():
    global STAGE
    from accept_account_matrix import fingerprint
    from process_database_support import isolated_process_database
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    from test_stock_profiles_pg import _admin_settings

    from laicai.market.profile_collection import _dispose
    from laicai.market.stock_profile_collection import check_once
    from laicai.market.stock_profile_models import StockProfileSnapshot
    from laicai.market.stock_profile_refresh_contract import KEYS
    from laicai.market.stock_profiles import publish
    from laicai.platform import scan_records
    from laicai.platform.database import create_database_engine
    from laicai.platform.worker_presence import WorkerPresence
    from laicai.platform.worker_scans import WorkerScans

    packages = _require_venv_parent()
    if os.environ.get("LAICAI_STOCK_PROFILES_ENABLED") != "1":
        raise RuntimeError("STOCK_REFRESH_UI_SOURCE_GATE_REQUIRED")
    if any(path.exists() for path in (STOP, ARTIFACT, SERVER_LOG)):
        raise RuntimeError("STOCK_REFRESH_UI_PRIOR_RUN_REFUSED")
    if not (ROOT / "frontend/dist/index.html").is_file():
        raise RuntimeError("STOCK_REFRESH_UI_BUILD_REQUIRED")
    captured = _captured_batch()
    # Fail before creating a database if another application owns the fixed port.
    with socket.socket() as check:
        check.bind(("127.0.0.1", PORT))
    receipt = None
    with isolated_process_database(_admin_settings()) as lease:
        STAGE = "new_owned_database_migrated"
        engine, server = create_database_engine(lease.settings), None
        try:
            identity = _identity(engine, lease)
            before, metadata_before = fingerprint(engine), _metadata(engine)
            identities_before = _instruments(engine)
            STAGE = "publish_original_real_capture"
            with Session(engine) as session, session.begin():
                original = publish(session, captured)
            if original["snapshot_created"] is not True or original["receipt_created"] is not True:
                raise RuntimeError("STOCK_REFRESH_UI_CAPTURE_PUBLICATION_INVALID")

            STAGE = "single_finite_real_check_and_engineering_scan_cycle"
            checked, called = [], []
            producers = {key: lambda key=key: called.append(key) for key in scan_records.COVERAGE}

            def stock():
                # The sole network-capable entrypoint in this driver. Never call
                # again for a retry, force, page GET, browser action or second cycle.
                if checked:
                    raise RuntimeError("STOCK_REFRESH_UI_SECOND_CHECK_FORBIDDEN")
                checked.append(None)
                result = check_once(engine)
                checked[0] = result
                called.append("stock_profiles")
                return result

            producers["stock_profiles"] = stock
            with WorkerPresence(engine) as presence:
                boundary = WorkerScans(
                    engine,
                    presence,
                    research_only=True,
                    market_enabled=False,
                    disclosures_enabled=False,
                    profiles_enabled=False,
                    fund_cash_sources_enabled=False,
                    stock_profiles_enabled=True,
                    stock_daily_enabled=False,
                )
                boundary.run_cycle(producers)
                presence.assert_owned()
            if (
                len(checked) != 1
                or not isinstance(checked[0], dict)
                or checked[0].get("status") not in {"published", "unchanged", "failed"}
            ):
                raise RuntimeError("STOCK_REFRESH_UI_CHECK_UNCONFIRMED")
            result = checked[0]
            with Session(engine) as session:
                if session.get(
                    StockProfileSnapshot, original["snapshot_id"]
                ).payload != captured.model_dump(mode="json"):
                    raise RuntimeError("STOCK_REFRESH_UI_ORIGINAL_CAPTURE_CHANGED")
                if any(
                    session.scalar(text(f"SELECT count(*) FROM {table}")) != 0
                    for table in (
                        "simulation_accounts",
                        "watchlist_items",
                        "bar_revisions",
                        "data_snapshots",
                        "observations",
                    )
                ):
                    raise RuntimeError("STOCK_REFRESH_UI_UNEXPECTED_BUSINESS_FACTS")
            _only_profile_authority(identities_before, _instruments(engine))
            prepared = fingerprint(engine)
            allowed = {
                "platform_metadata",
                "stock_profile_snapshots",
                "stock_profile_receipts",
                "instruments",
            }
            if set(before) != set(prepared) or any(
                prepared[key] != value for key, value in before.items() if key not in allowed
            ):
                raise RuntimeError("STOCK_REFRESH_UI_UNEXPECTED_PREPARATION_WRITE")
            metadata_after = _metadata(engine)
            expected_keys = {
                *KEYS,
                scan_records.PROFILE_KEY,
                *(scan_records.metadata_key(key) for key in scan_records.COVERAGE),
            }
            if set(metadata_after) != set(metadata_before) | expected_keys or any(
                metadata_after[key] != value for key, value in metadata_before.items()
            ):
                raise RuntimeError("STOCK_REFRESH_UI_UNEXPECTED_METADATA_WRITE")
            if _identity(engine, lease) != identity:
                raise RuntimeError("STOCK_REFRESH_UI_DATABASE_IDENTITY_MISMATCH")

            with SERVER_LOG.open("xb") as output:
                STAGE = "owned_current_api_startup"
                server = subprocess.Popen(
                    [
                        sys._base_executable,
                        "-I",
                        "-S",
                        "-X",
                        "utf8",
                        "-c",
                        _SERVER_BOOTSTRAP,
                        str(packages),
                    ],
                    env=_environment(lease),
                    cwd=ROOT / "backend",
                    stdin=subprocess.DEVNULL,
                    stdout=output,
                    stderr=output,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                )
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    if server.poll() is not None:
                        raise RuntimeError("STOCK_REFRESH_UI_API_EXITED")
                    try:
                        if _json("/api/v1/ready")["database"]["status"] == "ready":
                            break
                    except Exception:
                        time.sleep(0.2)
                else:
                    raise RuntimeError("STOCK_REFRESH_UI_API_NOT_READY")
                profile = _json("/api/v1/instruments/XSHG:600519/stock-profile")
                refresh_status = _json("/api/v1/instruments/XSHG:600519/stock-profile-refresh")
                scans = _json("/api/v1/system/scans?scope=real")
                if (
                    profile["data_mode"] != "real"
                    or len(scans["items"]) != 15
                    or refresh_status["outcome"] != result["status"]
                    or fingerprint(engine) != prepared
                ):
                    raise RuntimeError("STOCK_REFRESH_UI_PUBLIC_READ_INVALID")
                baseline = fingerprint(engine)
                receipt = {
                    "status": "ready",
                    "scope": "owned_isolated_stock_refresh_ui_acceptance",
                    "database_identity": identity,
                    "api_pid": server.pid,
                    "url": f"http://127.0.0.1:{PORT}/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519",
                    "stop_marker": str(STOP),
                    "capture_publication": original,
                    "captured_original_received_at": captured.model_dump(mode="json")[
                        "received_at"
                    ],
                    "source_check": result,
                    "check_once_calls": len(checked),
                    "source_io_calls_at_most_one": True,
                    "engineering_scan_cycle": {
                        "mode": "engineering_entrypoint_records",
                        "count": 1,
                        "coverage": list(scan_records.COVERAGE),
                        "other_producers": "engineering_noop_not_business_success",
                        "called": called,
                        "persistent_worker_started": False,
                    },
                    "persistent_worker_started": False,
                    "profile": profile,
                    "refresh": refresh_status,
                    "scans": scans,
                    "browser_baseline_fingerprint": baseline,
                    "retained_database_opened": False,
                    "daily_services_changed": False,
                }
                _write_artifact(receipt, new=True)
                print(
                    json.dumps(
                        {
                            "status": "ready",
                            "url": receipt["url"],
                            "stop_marker": str(STOP),
                            "source_status": result["status"],
                            "engineering_scan_cycle": True,
                        }
                    ),
                    flush=True,
                )
                STAGE = "browser_readonly_acceptance"
                deadline = time.monotonic() + 1200
                while not STOP.exists() and time.monotonic() < deadline:
                    if server.poll() is not None:
                        raise RuntimeError("STOCK_REFRESH_UI_API_EXITED")
                    time.sleep(0.25)
                if not STOP.exists():
                    raise RuntimeError("STOCK_REFRESH_UI_ACCEPTANCE_TIMED_OUT")
                final = fingerprint(engine)
                if final != baseline or _identity(engine, lease) != identity:
                    raise RuntimeError("STOCK_REFRESH_UI_BROWSER_CHANGED_DATABASE")
                receipt.update(
                    {
                        "status": "browser_complete_readonly",
                        "browser_database_unchanged": True,
                        "browser_final_fingerprint": final,
                        "database_ownership_unchanged": True,
                    }
                )
                _write_artifact(receipt)
        finally:
            try:
                _stop_server(server)
            finally:
                if _dispose(engine) is not True:
                    raise RuntimeError("STOCK_REFRESH_UI_ENGINE_CLEANUP_UNCONFIRMED")
    # Only after lease cleanup has rechecked exact name/OID/owner/marker and
    # successfully dropped that single owned DB can cleanup be asserted.
    receipt.update({"owned_database_removed": True, "owned_api_stopped": True})
    _write_artifact(receipt)
    print('{"status":"accepted_and_owned_resources_cleaned"}', flush=True)


def main(argv=None):
    try:
        configure_safe_logging()
    except BaseException:
        print('{"status":"unconfirmed","reason_code":"STOCK_REFRESH_UI_LOGGING_UNAVAILABLE"}')
        return 1
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            json.dumps(
                {
                    "status": "help",
                    "usage": "python backend/tests/accept_stock_profile_refresh_ui.py --serve",
                }
            )
        )
        return 0
    if args != ["--serve"]:
        print('{"status":"rejected","reason_code":"STOCK_REFRESH_UI_COMMAND_REQUIRED"}')
        return 2
    try:
        run()
        return 0
    except BaseException:
        print(
            json.dumps(
                {
                    "status": "unconfirmed",
                    "reason_code": "STOCK_REFRESH_UI_ACCEPTANCE_UNCONFIRMED",
                    "stage": STAGE,
                }
            ),
            flush=True,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
