"""Finite real-source stock UI acceptance in one owned disposable database.

No existing database is opened. This is not a daily service or an old-version
preview. Stop with the printed artifact marker; only this script's API is ended.
"""

import json
import os
import socket
import subprocess
import sys
import sysconfig
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

from laicai.platform.safe_logging import configure_safe_logging

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / "artifacts/stock-profile-ui-live-20261020.json"
STOP = ROOT / "artifacts/stock-profile-ui-stop-20261020"
PORT = 8040
STAGE = "preflight"


def _environment(lease):
    environment = lease.environment.copy()
    environment["PYTHONPATH"] = os.pathsep.join(
        (str(ROOT / "backend/src"), sysconfig.get_path("purelib"))
    )
    for flag in ("MARKET_COLLECTION", "FUND_DISTRIBUTIONS", "FUND_PROFILES", "INCIDENT_MONITOR"):
        environment[f"LAICAI_{flag}_ENABLED"] = "0"
    environment["LAICAI_STOCK_PROFILES_ENABLED"] = "1"
    environment["LAICAI_STATIC_DIR"] = str(ROOT / "frontend/dist")
    return environment


def _json(path):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(f"http://127.0.0.1:{PORT}{path}", timeout=3) as response:
        assert response.status == 200
        return json.load(response)


def run(*, captured):
    global STAGE
    from datetime import UTC, datetime

    from accept_account_matrix import fingerprint
    from process_database_support import isolated_process_database
    from sqlalchemy import text
    from sqlalchemy.orm import Session
    from test_stock_profiles_pg import _admin_settings

    from laicai.market.stock_profile_collection import check_once
    from laicai.market.stock_profile_contract import admit, evidence_digest
    from laicai.market.stock_profiles import publish
    from laicai.platform.database import create_database_engine

    assert not STOP.exists(), "STOCK_UI_STALE_STOP_MARKER"
    assert (ROOT / "frontend/dist/index.html").is_file(), "STOCK_UI_BUILD_REQUIRED"
    with socket.socket() as check:
        check.bind(("127.0.0.1", PORT))
    with isolated_process_database(_admin_settings()) as lease:
        STAGE = "new_database_migrated"
        environment = _environment(lease)
        engine = create_database_engine(lease.settings)
        server = None
        try:
            before = fingerprint(engine)
            if not captured:
                with Session(engine) as session:
                    metadata_before = dict(
                        session.execute(text("SELECT key,value FROM platform_metadata")).all()
                    )
            STAGE = "finite_real_collection"
            try:
                if captured:
                    # Previously captured real public receipt, never a fixture
                    # or a fabricated new collection time. No provider retry.
                    source = ET.parse(
                        ROOT / "artifacts/stock-profile-source-live-direct-final-20261020.xml"
                    )
                    batch = admit(
                        json.loads(
                            source.find(".//property[@name='stock_profile_source_batch']").get(
                                "value"
                            )
                        ),
                        now=datetime.now(UTC),
                    )
                    assert evidence_digest(batch) == source.find(
                        ".//property[@name='stock_profile_evidence_digest']"
                    ).get("value")
                    assert batch.received_at.isoformat() == "2026-10-20T07:04:22.734433+00:00"
                    with Session(engine) as session, session.begin():
                        result = {"status": "published", **publish(session, batch)}
                else:
                    result = check_once(engine)
                    if result["status"] not in {"published", "unchanged"}:
                        STAGE = result.get("reason_code", "STOCK_UI_" + result["status"].upper())
                        raise RuntimeError("STOCK_UI_COLLECTION_NOT_PUBLISHED")
            except BaseException as error:
                # Only locally generated typed codes may diagnose this harness;
                # never stringify a database exception or provider response.
                from laicai.market.providers.stock_profile_transport import (
                    StockProfileTransportError,
                )
                from laicai.market.stock_profiles import StockProfileStorageRejected

                if isinstance(error, StockProfileTransportError) and error.args in {
                    ("STOCK_PROFILE_TIMEOUT",),
                    ("STOCK_PROFILE_SOURCE_UNAVAILABLE",),
                    ("STOCK_PROFILE_RESPONSE_INVALID",),
                }:
                    STAGE = error.args[0]
                elif isinstance(error, StockProfileStorageRejected) and error.code in {
                    "STOCK_PROFILE_DATABASE_NOT_READY",
                    "STOCK_PROFILE_IDENTITY_MISMATCH",
                    "STOCK_PROFILE_DISABLED",
                    "DATABASE_IDENTITY_MISMATCH",
                    "STOCK_PROFILE_SNAPSHOT_MISMATCH",
                    "STOCK_PROFILE_RECEIPT_MISMATCH",
                    "STOCK_PROFILE_RECEIPT_ORDER_INVALID",
                    "STOCK_PROFILE_PAYLOAD_INVALID",
                }:
                    STAGE = error.code
                raise
            assert result["snapshot_created"] is True and result["receipt_created"] is True
            baseline = fingerprint(engine)
            STAGE = "publication_write_boundary"
            assert set(before) == set(baseline)
            allowed = {"stock_profile_snapshots", "stock_profile_receipts", "instruments"}
            if not captured:
                # Shared sweep also atomically writes only its own schedule,
                # result and receipt keys; captured publication has no such IO.
                from laicai.market.stock_profile_refresh_contract import KEYS

                allowed.add("platform_metadata")
                with Session(engine) as session:
                    metadata_after = dict(
                        session.execute(text("SELECT key,value FROM platform_metadata")).all()
                    )
                assert set(metadata_after) == set(metadata_before) | set(KEYS)
                assert {
                    key: value for key, value in metadata_after.items() if key not in KEYS
                } == metadata_before
            assert all(
                baseline[key] == value for key, value in before.items() if key not in allowed
            ), "STOCK_UI_UNEXPECTED_COLLECTION_WRITE"
            with (ROOT / "artifacts/stock-profile-ui-server-20261020.log").open("wb") as output:
                STAGE = "api_startup"
                server = subprocess.Popen(
                    [
                        sys._base_executable,
                        "-m",
                        "laicai.server",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(PORT),
                    ],
                    env=environment,
                    cwd=ROOT / "backend",
                    stdout=output,
                    stderr=output,
                    creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
                )
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline:
                    assert server.poll() is None, "STOCK_UI_API_EXITED"
                    try:
                        if _json("/api/v1/ready")["database"]["status"] == "ready":
                            break
                    except Exception:
                        time.sleep(0.2)
                else:
                    raise RuntimeError("STOCK_UI_API_NOT_READY")
                profile = _json("/api/v1/instruments/XSHG:600519/stock-profile")
                STAGE = "public_profile_read"
                assert profile["data_mode"] == "real"
                assert profile["profile"]["snapshot_id"] == result["snapshot_id"]
                with engine.connect() as connection:
                    assert connection.scalar(text("SELECT count(*) FROM simulation_accounts")) == 0
                    assert connection.scalar(text("SELECT count(*) FROM watchlist_items")) == 0
                    head = connection.scalar(text("SELECT version_num FROM alembic_version"))
                receipt = {
                    "status": "ready",
                    "scope": "owned_isolated_real_source_ui_acceptance",
                    "database": lease.name,
                    "head": head,
                    "api_pid": server.pid,
                    "url": f"http://127.0.0.1:{PORT}/?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519",
                    "source_collection": "captured_20261020_070422Z"
                    if captured
                    else "collected_this_run",
                    "publication": result,
                    "profile": profile,
                    "worker_started": False,
                    "retained_database_opened": False,
                }
                ARTIFACT.write_text(
                    json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
                )
                print(
                    json.dumps(
                        {"status": "ready", "url": receipt["url"], "stop_marker": str(STOP)},
                        ensure_ascii=False,
                    ),
                    flush=True,
                )
                STAGE = "browser_readonly_acceptance"
                deadline = time.monotonic() + 1200
                while not STOP.exists() and time.monotonic() < deadline:
                    assert server.poll() is None, "STOCK_UI_API_EXITED"
                    time.sleep(0.25)
                assert STOP.exists(), "STOCK_UI_ACCEPTANCE_TIMED_OUT"
                assert fingerprint(engine) == baseline, "STOCK_UI_BROWSER_CHANGED_DATABASE"
                receipt["status"] = "browser_complete_readonly"
                receipt["browser_database_unchanged"] = True
                ARTIFACT.write_text(
                    json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8"
                )
        finally:
            if server is not None and server.poll() is None:
                server.terminate()
                try:
                    server.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    server.kill()
                    server.wait(timeout=5)
            engine.dispose()
    # The owned context verifies OID/owner/marker before dropping only its DB.
    receipt["owned_database_removed"] = True
    receipt["owned_api_stopped"] = True
    ARTIFACT.write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
    print('{"status":"accepted_and_owned_resources_cleaned"}', flush=True)


def main():
    configure_safe_logging()
    if sys.argv[1:] not in (["--serve"], ["--serve-captured"]):
        print('{"status":"rejected","reason_code":"STOCK_UI_COMMAND_REQUIRED"}')
        return 2
    try:
        run(captured=sys.argv[1:] == ["--serve-captured"])
        return 0
    except BaseException:
        # Never render credential-bearing database/provider/process exceptions.
        print(
            json.dumps(
                {
                    "status": "unconfirmed",
                    "reason_code": "STOCK_UI_ACCEPTANCE_UNCONFIRMED",
                    "stage": STAGE,
                }
            ),
            flush=True,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
