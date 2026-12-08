"""Opt-in normal finite Workers -> saved source -> normal API -> built stock UI.

No fixture prices, retained database, shortened source clock, or fallback.
This is a finite display check, not research/simulation or graceful API shutdown.
Import and default test collection perform no source/PG/HTTP/process work.
"""

import http.client
import json
import os
import re
import shutil
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from pathlib import Path
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

import current_api_monitor_acceptance as resources
import current_api_monitor_browser as browser_resources
import current_api_monitor_process as files
import current_worker_restore_checks as catalog
import pytest
from process_database_support import RedactedEnvironment, isolated_process_database
from sqlalchemy import select, text
from sqlalchemy.orm import Session
from test_runtime_startup_pg import (
    CleanupUnconfirmed,
    _anchor,
    _get,
    _port_free_script,
    _powershell,
    _quote,
    _stop_owned,
)
from test_stock_daily_pg import _settings

from laicai.market import stock_dailies as storage
from laicai.market.providers.stock_daily_transport import ERROR_CODES as TRANSPORT_ERRORS
from laicai.market.stock_daily_contract import (
    admit,
    evidence_digest,
    fact_digest,
    fact_payload,
    receipt_digest,
)
from laicai.market.stock_daily_models import StockDailyReceipt, StockDailySnapshot
from laicai.market.stock_daily_refresh import load_status
from laicai.market.stock_daily_refresh_contract import KEYS as REFRESH_KEYS
from laicai.market.stock_daily_refresh_contract import RefreshStatus
from laicai.market.stock_daily_refresh_contract import decode_record as decode_refresh
from laicai.market.stock_daily_review import INSTRUMENT_ID, REVIEW_HASH, SOURCE_ID
from laicai.platform.database import create_database_engine
from laicai.platform.runtime_identity import expected_identity
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    encode_profile,
    encode_record,
    metadata_key,
)
from laicai.platform.worker_scans import ORDER

ROOT = Path(__file__).resolve().parents[2]
HEAD = "0046_forward_simulation"
ORIGIN = "http://127.0.0.1:8045"
DAILY_PATH = "/api/v1/instruments/XSHG:600519/stock-daily"
REFRESH_PATH = "/api/v1/instruments/XSHG:600519/stock-daily-refresh"
WORKER_CAPS = {"first": 60, "not-due-restart": 30}
CURSORS = {
    "prediction:issuance_cursor": "[]",
    "prediction:maturity_cursor": "[]",
    "registered_observation_cursor.real": "",
}
REGISTERED_SCAN = "registered_observation_scan.real"
FLAGS = (
    "LAICAI_STOCK_DAILY_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
    "LAICAI_STOCK_DAILY_SOURCE_LIVE",
)
GATES = (
    "LAICAI_MARKET_COLLECTION_ENABLED",
    "LAICAI_FUND_DISTRIBUTIONS_ENABLED",
    "LAICAI_FUND_PROFILES_ENABLED",
    "LAICAI_FUND_CASH_SOURCES_ENABLED",
    "LAICAI_STOCK_PROFILES_ENABLED",
    "LAICAI_STOCK_DAILY_DISPLAY_ENABLED",
    "LAICAI_INCIDENT_MONITOR_ENABLED",
    "LAICAI_STOCK_DISTRIBUTION_QUERIES_ENABLED",
)
UNKNOWN = "STOCK_DAILY_LIVE_OUTCOME_UNCONFIRMED"
PRESERVE = (
    frozenset({UNKNOWN, CleanupUnconfirmed.code, "STOCK_DAILY_CLEANUP_UNCONFIRMED"})
    | browser_resources.PRESERVE_ERRORS
    | resources.PRESERVE_ERRORS
)
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit real stock source, acceptance and owned TEST isolation flags required",
    ),
]


class OutcomeUnconfirmed(RuntimeError):
    def __init__(self):
        # The owned lease deliberately inspects instance attributes, not defaults.
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def _now():
    return datetime.now(UTC).isoformat()


def _save(output, leaf, value, cap=4 * 1024 * 1024):
    return files.write_new(output / leaf, value, cap=cap)


def _unknown(error):
    pending, seen = [error], set()
    while pending:
        item = pending.pop()
        if id(item) in seen or len(seen) >= 64:
            return True  # Ambiguous/cyclic error graphs never authorize a DROP.
        seen.add(id(item))
        code = vars(item).get("code")
        if type(code) is str and code in PRESERVE:
            return True
        if isinstance(item, BaseExceptionGroup):
            pending.extend(item.exceptions)
        pending.extend(link for link in (item.__cause__, item.__context__) if link is not None)
    return False


def _identity(engine, name):
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        row = (
            connection.execute(
                text(
                    "SELECT current_database() AS database,d.oid,current_user AS owner,"
                    "pg_get_userbyid(d.datdba) AS database_owner,"
                    "shobj_description(d.oid,'pg_database') AS marker "
                    "FROM pg_database d WHERE d.datname=current_database()"
                )
            )
            .mappings()
            .one()
        )
        result = dict(row)
    assert (
        result["database"] == name
        and re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", name)
        and type(result["oid"]) is int
        and result["oid"] > 0
        and result["owner"] == result["database_owner"] == "laicai"
        and re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", result["marker"])
    ), "STOCK_DAILY_LIVE_OWNERSHIP_INVALID"
    return result


def _instruments(engine):
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        return {
            row["id"]: row
            for row in connection.scalars(text("SELECT to_jsonb(t) FROM instruments t"))
        }


def _catalog(engine):
    result = catalog.snapshot(engine)
    guards = result["protection_and_sequences"]
    assert (
        guards["schema_revision"] == HEAD
        and guards["table_count"] == 69
        and guards["triggers"]["count"] == 106
        and guards["sequences"]["count"] == 13
    ), "STOCK_DAILY_LIVE_SCHEMA_INVALID"
    return result


def _metadata(engine):
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        rows = connection.execute(
            text("SELECT key,value FROM platform_metadata ORDER BY key")
        ).all()
    result = dict(rows)
    assert len(result) == len(rows) and all(
        type(key) is str and type(value) is str and len(key) <= 64 and len(value) <= 128
        for key, value in result.items()
    ), "STOCK_DAILY_LIVE_METADATA_INVALID"
    return result


def _sequence_runtime(engine, snapshot):
    names = sorted(
        item["name"] for item in snapshot["protection_and_sequences"]["sequences"]["items"]
    )
    with engine.connect() as connection, connection.begin():
        connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        quote = connection.dialect.identifier_preparer.quote
        result = {}
        for name in names:
            row = connection.exec_driver_sql(
                "SELECT last_value,is_called FROM public." + quote(name)
            ).one()
            result[name] = {"last_value": row[0], "is_called": row[1]}
    return result


def _sequence_hash(states):
    # Match the existing generic fingerprint's sequence component bytes.
    rows = [
        (name, (value["last_value"], value["is_called"])) for name, value in sorted(states.items())
    ]
    return files.digest_bytes(json.dumps(rows, default=str).encode())


def _worker_sequence_delta(before, after, old_states, new_states, ordinal):
    assert type(ordinal) is int and ordinal in {1, 2}
    assert before["protection_and_sequences"] == after["protection_and_sequences"]
    configs = before["protection_and_sequences"]["sequences"]["items"]
    assert len(configs) == 13 and set(old_states) == set(new_states) == {
        item["name"] for item in configs
    }
    for states in (old_states, new_states):
        for state in states.values():
            assert set(state) == {"last_value", "is_called"}
            assert type(state["last_value"]) is int and type(state["is_called"]) is bool
    name = "procrastinate_workers_id_seq"
    config = next(item for item in configs if item["name"] == name)
    assert (
        config["schema"] == "public"
        and config["data_type"] == "bigint"
        and all(
            type(config[key]) is int
            for key in ("start", "minimum", "maximum", "increment", "cache")
        )
        and (
            config["start"],
            config["minimum"],
            config["maximum"],
            config["increment"],
            config["cache"],
        )
        == (1, 1, 9223372036854775807, 1, 1)
        and config["cycle"] is False
        and config["persistence"] == "p"
        and config["owner"] == "laicai"
        and config["owned_by"]
        == [
            {
                "schema": "public",
                "table": "procrastinate_workers",
                "column": "id",
                "dependency": "i",
            }
        ]
    ), "STOCK_DAILY_LIVE_WORKER_SEQUENCE_CONFIG_INVALID"
    assert old_states[name] == {"last_value": 1, "is_called": ordinal == 2}
    assert new_states[name] == {"last_value": ordinal, "is_called": True}
    assert all(new_states[key] == value for key, value in old_states.items() if key != name)
    old, new = before["logical"]["schema"], after["logical"]["schema"]
    assert set(old) == set(new) == {"sha256", "trigger_count", "components"}
    assert old["trigger_count"] == new["trigger_count"] == 106
    components = {"columns", "triggers", "sequences", "constraints", "indexes", "functions"}
    assert set(old["components"]) == set(new["components"]) == components
    assert all(
        old["components"][key] == new["components"][key] for key in components - {"sequences"}
    )
    assert old["components"]["sequences"] == _sequence_hash(old_states)
    assert new["components"]["sequences"] == _sequence_hash(new_states)
    assert all(
        type(value["sha256"]) is str and re.fullmatch(r"[0-9a-f]{64}", value["sha256"])
        for value in (old, new)
    )
    assert old["sha256"] != new["sha256"]
    assert (
        before["logical"]["procrastinate_workers"]["count"]
        == after["logical"]["procrastinate_workers"]["count"]
        == 0
    )


def _run_worker(output, environment, evidence, *, label, timeout):
    assert label in WORKER_CAPS and type(timeout) in (int, float)
    assert 5 < timeout <= WORKER_CAPS[label]
    assert environment.get("LAICAI_STOCK_DAILY_DISPLAY_ENABLED") == "1"
    assert all(
        environment.get(key) == "0" for key in GATES if key != "LAICAI_STOCK_DAILY_DISPLAY_ENABLED"
    )
    command = [
        str(ROOT / "backend/.venv/Scripts/python.exe"),
        "-m",
        "laicai.worker",
        "--once",
        "--research-only",
    ]
    env = environment.copy()
    env["PYTHONPATH"] = str(ROOT / "backend/src")
    env.pop("LAICAI_STATIC_DIR", None)
    original_spawn, observed = browser_resources._spawn_suspended, []

    def observe(actual_command, actual_environment):
        process = original_spawn(actual_command, actual_environment)
        # Do not assert or write a file after spawning but before _execute has
        # received the suspended child and assigned/resumed its owned Job.
        observed.append(process.pid)
        return process

    log = output / ("worker-" + label + ".log")
    evidence.update(label=label, timeout_seconds=timeout, started_at=_now(), status="not_completed")
    try:
        with patch.object(browser_resources, "_spawn_suspended", observe):
            code = browser_resources._execute(command, env, log, timeout)
        evidence.update(finished_at=_now(), runner_exit_code=code)
        assert (
            type(code) is int
            and code == 0
            and len(observed) == 1
            and type(observed[0]) is int
            and observed[0] > 0
        )
        raw = files.read_bounded(log, browser_resources.MAX_LOG)
        evidence.update(
            status="passed",
            direct_child_pid=observed[0],
            runner_exit_confirmed=True,
            descendants_confirmed=True,
            log_file=log.name,
            log_sha256=files.digest_bytes(raw),
        )
    except BaseException as error:
        evidence.update(status="unconfirmed", finished_at=_now(), direct_child_pids=observed)
        code = vars(error).get("code")
        evidence["reason_code"] = (
            code
            if type(code) is str and code in browser_resources.ERROR_CODES
            else "STOCK_DAILY_LIVE_WORKER_UNCONFIRMED"
        )
        # This harness cannot infer a financial/metadata commit's outcome from
        # a failed process command. Keep its owned database for inspection.
        raise OutcomeUnconfirmed() from None
    finally:
        try:
            _save(output, "worker-" + label + "-process.json", evidence)
        except BaseException:
            raise OutcomeUnconfirmed() from None


def _worker_metadata(before, after, worker, *, previous=None):
    scan_keys = {PROFILE_KEY, *(metadata_key(key) for key in COVERAGE)}
    mutable = scan_keys | set(REFRESH_KEYS) | set(CURSORS) | {REGISTERED_SCAN}
    assert len(COVERAGE) == 15 and PROFILE_KEY == "worker_scan.v5.profile"
    if previous is None:
        assert not set(before) & mutable, "STOCK_DAILY_LIVE_DATABASE_NOT_FRESH"
    assert set(after) == set(before) | mutable, "STOCK_DAILY_LIVE_METADATA_KEYS_INVALID"
    assert all(value == after[key] for key, value in before.items() if key not in mutable)
    assert all(after[key] == value for key, value in CURSORS.items())
    profile = decode_profile(after[PROFILE_KEY])
    assert encode_profile(profile) == after[PROFILE_KEY]
    assert (
        profile.cycle == 1 and profile.mode == "research_only" and profile.fixture_database is True
    )
    assert profile.stock_daily_enabled is True
    assert (
        profile.market_enabled,
        profile.disclosures_enabled,
        profile.profiles_enabled,
        profile.fund_cash_sources_enabled,
        profile.stock_profiles_enabled,
    ) == (False, False, False, False, False)
    lower, upper = files.utc(worker["started_at"]), files.utc(worker["finished_at"])
    assert lower <= profile.started_at <= upper
    records = {}
    for key in COVERAGE:
        record = decode_record(after[metadata_key(key)])
        assert encode_record(record) == after[metadata_key(key)]
        assert (record.run_id, record.cycle) == (profile.run_id, 1)
        expected = (
            "disabled"
            if key
            in {
                "market_collection",
                "fund_distributions",
                "fund_profiles",
                "fund_cash_sources",
                "stock_profiles",
            }
            else "skipped"
            if key
            in {
                "corporate_action",
                "account_valuation",
                "account_comparison",
                "decision_window",
                "order_confirmation",
            }
            else "returned"
        )
        if key == "stock_daily" and record.phase == "raised":
            raise OutcomeUnconfirmed()
        assert record.phase == expected
        if record.phase == "returned":
            assert profile.started_at <= record.started_at <= record.finished_at <= upper
        else:
            assert record.started_at is record.finished_at is None
        records[key] = record
    finished = profile.started_at
    for key in ORDER:
        record = records[key]
        if record.phase == "returned":
            assert finished <= record.started_at
            finished = record.finished_at
    stamp = files.utc(after[REGISTERED_SCAN])
    assert after[REGISTERED_SCAN] == stamp.isoformat()
    registered = records["registered_observation"]
    assert registered.started_at <= stamp <= registered.finished_at
    refresh = decode_refresh({key: after[key] for key in REFRESH_KEYS})
    if refresh is None or refresh.outcome == "in_progress":
        raise OutcomeUnconfirmed()
    assert refresh.outcome == "published" and refresh.failures == 0
    assert refresh.snapshot_id is not None and refresh.receipt_id is not None
    if previous is None:
        daily = records["stock_daily"]
        assert daily.started_at <= refresh.attempt <= refresh.finished <= daily.finished_at
    else:
        old_profile = decode_profile(previous[PROFILE_KEY])
        assert profile.run_id != old_profile.run_id
        assert profile.started_at > old_profile.started_at
        assert stamp > files.utc(previous[REGISTERED_SCAN])
        assert all(after[key] == previous[key] for key in (*REFRESH_KEYS, *CURSORS))
        assert records["stock_daily"].finished_at < refresh.next_attempt
    return {
        "run_id": profile.run_id,
        "cycle": 1,
        "coverage": list(COVERAGE),
        "registered_scan_at": after[REGISTERED_SCAN],
    }


def _refresh_value(value, expected=None, *, lower=None, upper=None):
    parsed = RefreshStatus.model_validate(value)
    assert parsed.collection_enabled is True and parsed.state == "scheduled"
    assert parsed.outcome == "published" and parsed.consecutive_failures == 0
    if expected is not None:
        assert {
            key: item for key, item in value.items() if key not in {"checked_at", "expires_at"}
        } == {
            key: item for key, item in expected.items() if key not in {"checked_at", "expires_at"}
        }
    if lower is not None:
        assert files.utc(lower) <= parsed.checked_at
    if upper is not None:
        assert parsed.checked_at <= files.utc(upper)
    return parsed


def _source_delta(before, after, old_instruments, new_instruments):
    allowed = {"instruments", "stock_daily_snapshots", "stock_daily_receipts", "platform_metadata"}
    assert before["protection_and_sequences"] == after["protection_and_sequences"]
    assert set(before["logical"]) == set(after["logical"])
    for table, fingerprint in before["logical"].items():
        if table not in allowed and table != "schema":
            assert after["logical"][table] == fingerprint, "STOCK_DAILY_LIVE_UNRELATED_WRITE"
    for table in ("stock_daily_snapshots", "stock_daily_receipts"):
        assert before["logical"][table]["count"] == 0
        assert after["logical"][table]["count"] == 1
    assert set(old_instruments) == set(new_instruments) == {INSTRUMENT_ID, "XSHG:510300"}
    assert old_instruments["XSHG:510300"] == new_instruments["XSHG:510300"]
    old, new = deepcopy(old_instruments[INSTRUMENT_ID]), deepcopy(new_instruments[INSTRUMENT_ID])
    assert old.pop("verification_status") == "unverified"
    assert new.pop("verification_status") == "verified"
    assert old["capabilities"].pop("daily_bars")["status"] == "disabled"
    daily = new["capabilities"].pop("daily_bars")
    assert (daily["status"], daily["reason_code"]) == ("available", "STOCK_DAILY_DISPLAY_VERIFIED")
    assert old == new, "STOCK_DAILY_LIVE_PERMISSION_EXPANDED"
    for key in ("research", "simulation"):
        assert new["capabilities"][key]["status"] == "disabled"
    for table in (
        "simulation_accounts",
        "simulation_facts",
        "simulation_commands",
        "research_runs",
        "observations",
        "data_snapshots",
        "snapshot_bars",
        "bar_revisions",
        "calendar_snapshots",
        "stock_profile_snapshots",
        "stock_profile_receipts",
        "procrastinate_jobs",
    ):
        assert after["logical"][table]["count"] == 0, "STOCK_DAILY_LIVE_UNEXPECTED_BUSINESS_DATA"


def _receipt_batch(receipt):
    return admit(receipt.payload, now=receipt.recorded_at.astimezone(UTC))


def _published(engine, published, call_started_at, call_completed_at):
    with Session(engine, autoflush=False) as session:
        receipt = session.get(StockDailyReceipt, published["receipt_id"])
        snapshot = session.get(StockDailySnapshot, published["snapshot_id"])
        assert receipt is not None and snapshot is not None
        batch = _receipt_batch(receipt)
        fact = fact_payload(batch)
        assert published == {
            "status": "published",
            "snapshot_id": fact_digest(fact),
            "receipt_id": receipt_digest(batch),
            "snapshot_created": True,
            "receipt_created": True,
        }
        assert snapshot.payload == fact and snapshot.first_receipt_id == receipt.id
        assert snapshot.instrument_id == receipt.instrument_id == INSTRUMENT_ID
        assert receipt.ordinal == 1 and snapshot.id == receipt.snapshot_id
        assert snapshot.started_at == receipt.started_at == batch.started_at
        assert snapshot.completed_at == receipt.completed_at == batch.completed_at
        assert snapshot.recorded_at == receipt.recorded_at
        assert (
            files.utc(call_started_at)
            <= batch.started_at
            <= batch.completed_at
            <= receipt.recorded_at
            <= files.utc(call_completed_at)
        ), "STOCK_DAILY_LIVE_SOURCE_CLOCK_INVALID"
        assert batch.source_id == SOURCE_ID and batch.review_hash == REVIEW_HASH
        assert len(batch.rows) == len(fact["rows"]) > 0
        daily = storage.load_daily(session, INSTRUMENT_ID)
        assert daily["snapshot"]["fact"] == fact
        assert daily["receipt"]["evidence_digest"] == evidence_digest(batch)
        return batch.model_dump(mode="json"), daily


def _http(output, leaf, path):
    # Fixed loopback only, no proxy/redirect and enough bytes for all real rows.
    assert path in {DAILY_PATH, REFRESH_PATH, "/api/v1/instruments?asset_type=stock"}
    connection = http.client.HTTPConnection("127.0.0.1", 8045, timeout=4)
    started = _now()
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        raw = response.read(2 * 1024 * 1024 + 1)
        assert response.status == 200 and len(raw) <= 2 * 1024 * 1024
        assert response.getheader("Cache-Control") == "no-store"
        value = files.strict_json(raw)
        raw_path = output / leaf
        with raw_path.open("xb") as target:
            assert target.write(raw) == len(raw)
        return value, {
            "path": path,
            "started_at": started,
            "completed_at": _now(),
            "bytes": len(raw),
            "sha256": files.digest_bytes(raw),
            "body_file": leaf,
        }
    finally:
        connection.close()


def _environment(lease):
    # Only the owned DSN is inherited by the API; never pass admin/source secrets.
    result = RedactedEnvironment(
        {
            key: value
            for key, value in lease.environment.items()
            if key.upper()
            in {
                "SYSTEMROOT",
                "WINDIR",
                "PATH",
                "PATHEXT",
                "TEMP",
                "TMP",
                "COMSPEC",
                "LOCALAPPDATA",
                "APPDATA",
                "USERPROFILE",
                "PROGRAMFILES",
                "PROGRAMFILES(X86)",
            }
        }
    )
    result.update({key: "0" for key in GATES})
    result.update(
        LAICAI_STOCK_DAILY_DISPLAY_ENABLED="1",
        LAICAI_DATABASE_URL=lease.settings.require_database_url(),
        LAICAI_DB_CONNECT_TIMEOUT="3",
        LAICAI_STATIC_DIR=str(ROOT / "frontend/dist"),
        PYTHONUNBUFFERED="1",
    )
    return result


def _startup_diagnostic(result):
    # Classify only fixed local script text. Never persist arbitrary output,
    # which can contain private paths/DSNs from shell or dependency failures.
    diagnostic = " ".join((result.stdout + "\n" + result.stderr).split())
    reason = "STOCK_DAILY_LIVE_STARTUP_FAILED"
    if result.returncode == 0:
        reason = "STOCK_DAILY_LIVE_STARTUP_RETURNED_ZERO"
    elif "Cannot verify the current backend configuration." in diagnostic:
        reason = "STOCK_DAILY_LIVE_EXPECTED_RUNTIME_UNAVAILABLE"
    return {
        "stage": "startup_script_returned",
        "exit_code": result.returncode,
        "reason_code": reason,
    }


def _browser(output, daily, refresh, assets, environment):
    manifest_path = output / "browser-manifest.json"
    created_at = _now()
    manifest_hash = _save(
        output,
        manifest_path.name,
        {
            "contract": "stock-daily-browser/v2",
            "schema_revision": HEAD,
            "api_origin": ORIGIN,
            "created_at": created_at,
            "daily": daily,
            "refresh": refresh,
            "assets": assets,
        },
        256 * 1024,
    )
    ui = output / "ui"
    ui.mkdir()
    env = RedactedEnvironment(
        {
            key: environment[key]
            for key in (
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "LOCALAPPDATA",
                "APPDATA",
                "USERPROFILE",
            )
            if key in environment
        }
    )
    env.update(
        LAICAI_STOCK_DAILY_SOURCE_LIVE="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_STOCK_DAILY_BROWSER_MANIFEST=str(manifest_path),
        LAICAI_STOCK_DAILY_BROWSER_MANIFEST_SHA256=manifest_hash,
        LAICAI_STOCK_DAILY_BROWSER_OUTPUT=str(ui / "browser"),
        LAICAI_STOCK_DAILY_BROWSER_RESULTS=str(ui / "results.json"),
        CI="1",
        NO_COLOR="1",
    )
    # All descendants belong to the existing suspended/assigned Windows Job.
    # Its successful return confirms the direct Node exit AND the empty tree.
    started_at = _now()
    exit_code = browser_resources._execute(
        [
            str(browser_resources.NODE),
            str(browser_resources.CLI),
            "test",
            "--config",
            str(ROOT / "frontend/playwright.stock-daily-live.config.ts"),
            "--workers=1",
            "--retries=0",
            "--global-timeout=100000",
        ],
        env,
        ui / "browser.log",
        115,
    )
    finished_at = _now()
    assert exit_code == 0, "STOCK_DAILY_LIVE_BROWSER_FAILED"
    results_raw = files.read_bounded(ui / "results.json", 4 * 1024 * 1024)
    results = files.strict_json(results_raw)
    stats = results["stats"]
    assert all(type(stats[key]) is int for key in ("expected", "unexpected", "flaky", "skipped"))
    assert [stats[key] for key in ("expected", "unexpected", "flaky", "skipped")] == [4, 0, 0, 0]
    assert results["errors"] == []
    projects = {
        "desktop": {"width": 1440, "height": 900},
        "tablet": {"width": 1024, "height": 768},
        "mobile": {"width": 390, "height": 844},
        "engineering-305": {"width": 305, "height": 844},
    }
    pending, tests, visits = list(results["suites"]), [], 0
    while pending:
        suite = pending.pop()
        visits += 1
        assert visits <= 32
        pending.extend(suite.get("suites", []))
        for spec in suite.get("specs", []):
            assert spec["ok"] is True
            tests.extend(spec["tests"])
    assert len(tests) == 4 and {test["projectName"] for test in tests} == set(projects)
    for test in tests:
        assert test["expectedStatus"] == "passed" and test["status"] == "expected"
        assert len(test["results"]) == 1
        result = test["results"][0]
        assert result["status"] == "passed" and result["errors"] == []
        assert type(result["retry"]) is int and result["retry"] == 0
    proof_paths = list((ui / "browser").glob("*/stock-daily-proof.json"))
    assert len(proof_paths) == 4, "STOCK_DAILY_LIVE_BROWSER_PROOF_MISSING"
    proof_hashes, widths = {}, {}
    for path in proof_paths:
        raw = files.read_bounded(path, 256 * 1024)
        proof = files.strict_json(raw)
        assert set(proof) == {
            "contract",
            "project",
            "manifest_sha256",
            "started_at",
            "finished_at",
            "browser_version",
            "viewport",
            "client_width",
            "layout_checked",
            "daily",
            "refresh",
            "snapshot_id",
            "receipt_id",
            "initial_daily_gets",
            "final_daily_gets",
            "range_switches",
            "assets",
            "requests",
            "screenshots",
            "rejected",
            "page_errors",
        }
        name = proof["project"]
        assert name in projects and name not in proof_hashes
        assert proof["contract"] == "stock-daily-browser-proof/v2"
        assert proof["manifest_sha256"] == manifest_hash and proof["daily"] == daily
        assert proof["snapshot_id"] == daily["snapshot"]["id"]
        assert proof["receipt_id"] == daily["receipt"]["id"]
        _refresh_value(
            proof["refresh"],
            refresh,
            lower=proof["started_at"],
            upper=(files.utc(proof["finished_at"]) + timedelta(microseconds=999)).isoformat(),
        )
        assert proof["viewport"] == projects[name] and proof["layout_checked"] is True
        assert type(proof["client_width"]) is int
        assert 0 < proof["client_width"] <= projects[name]["width"]
        assert (
            files.utc(created_at)
            <= files.utc(started_at)
            <= files.utc(proof["started_at"])
            <= files.utc(proof["finished_at"])
            <= files.utc(finished_at)
        )
        assert type(proof["browser_version"]) is str and 0 < len(proof["browser_version"]) <= 128
        assert type(proof["initial_daily_gets"]) is type(proof["final_daily_gets"]) is int
        assert proof["initial_daily_gets"] == proof["final_daily_gets"] == 1
        assert proof["range_switches"] == ["1m", "6m", "1y", "3m"]
        assert proof["assets"] == assets and proof["rejected"] == proof["page_errors"] == []
        requests = proof["requests"]
        assert type(requests) is list and 1 <= len(requests) <= 512
        for request in requests:
            assert set(request) == {"method", "path", "query", "status"}
            assert request["method"] in {"GET", "HEAD"} and type(request["status"]) is int
            assert request["status"] == 200
            assert _browser_request_allowed(request, assets), "STOCK_DAILY_LIVE_REQUEST_REJECTED"
        assert [request for request in requests if request["path"] == DAILY_PATH] == [
            {"method": "GET", "path": DAILY_PATH, "query": "", "status": 200}
        ]
        assert [request for request in requests if request["path"] == REFRESH_PATH] == [
            {"method": "GET", "path": REFRESH_PATH, "query": "", "status": 200}
        ]
        assert set(proof["screenshots"]) == {"summary.png", "details.png"}
        for leaf, digest in proof["screenshots"].items():
            image = files.read_bounded(path.parent / leaf, 10 * 1024 * 1024)
            assert image.startswith(b"\x89PNG\r\n\x1a\n") and files.digest_bytes(image) == digest
        proof_hashes[name] = files.digest_bytes(raw)
        widths[name] = proof["client_width"]
    assert set(proof_hashes) == set(projects)
    return {
        "status": "passed",
        "projects": 4,
        "manifest_sha256": manifest_hash,
        "results_sha256": files.digest_bytes(results_raw),
        "proof_sha256": proof_hashes,
        "client_widths": widths,
        "started_at": started_at,
        "finished_at": finished_at,
        "runner_exit_code": exit_code,
        "runner_exit_confirmed": True,
        "descendants_confirmed": True,
    }


def _browser_request_allowed(request, assets):
    path, query = request["path"], request["query"]
    if path == "/":
        return query in {
            "",
            "?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519",
        }
    if path.startswith("/assets/"):
        return path[1:] in assets and query == ""
    stock = "/api/v1/instruments/XSHG:600519"
    if path in {
        "/api/v1/market-categories",
        "/api/v1/instruments",
        "/api/v1/watchlist",
        stock + "/overview",
        stock + "/stock-profile",
        stock + "/stock-profile-refresh",
        DAILY_PATH,
        REFRESH_PATH,
    }:
        return query == ""
    if path in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
        return query == "?scope=real"
    return path == "/api/v1/system/alerts" and query == "?scope=real&status=active&limit=20"


def test_normal_worker_collects_once_restart_is_not_due_and_api_browser_read_same_saved_daily(
    monkeypatch, record_property
):
    assert os.name == "nt" and shutil.which("pwsh"), "STOCK_DAILY_LIVE_WINDOWS_REQUIRED"
    assert not _powershell(_port_free_script(), RedactedEnvironment(os.environ)).returncode, (
        "STOCK_DAILY_LIVE_PORT_OCCUPIED"
    )
    # The lease recreates Settings; disable inherited gates before that boundary.
    for key in GATES:
        monkeypatch.setenv(key, "0")
    for key in tuple(os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    output = (
        ROOT
        / "artifacts"
        / ("stock-daily-live-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    output.mkdir(parents=True)
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": "stock-daily-live-acceptance/v2",
        "status": "not_completed",
        "started_at": _now(),
        "source_actual": False,
        "http_actual": False,
        "browser": {"status": "not_run"},
        "owned_database_cleaned": False,
        "api_stop_kind": "exact_owned_native_handle_kill_not_graceful",
        "workers": [],
        "worker_mode": "two_normal_finite_once_research_only_not_continuous",
    }
    try:
        with isolated_process_database(_settings(), preserve_on_error_codes=PRESERVE) as lease:
            engine = create_database_engine(lease.settings)
            anchor, attempted, failure = None, False, None
            environment = _environment(lease)
            try:
                receipt["identity"] = _identity(engine, lease.name)
                record_property("owned_database_name", lease.name)
                record_property("owned_database_oid", receipt["identity"]["oid"])
                before = _catalog(engine)
                before_sequences = _sequence_runtime(engine, before)
                before_metadata = _metadata(engine)
                old_instruments = _instruments(engine)
                _save(output, "catalog-before-source.json", before, 16 * 1024 * 1024)
                _save(output, "sequences-before-workers.json", before_sequences)
                _save(output, "metadata-before-workers.json", before_metadata)
                _save(output, "instruments-before-source.json", old_instruments)
                resources.quiesce(engine)
                worker_deadline = monotonic() + 90
                first_worker = {}
                receipt["workers"].append(first_worker)
                _run_worker(output, environment, first_worker, label="first", timeout=60)
                resources.quiesce(engine)
                first_catalog = _catalog(engine)
                first_sequences = _sequence_runtime(engine, first_catalog)
                first_metadata = _metadata(engine)
                new_instruments = _instruments(engine)
                # Seal the stopped Worker's original read-only evidence before
                # any pure oracle can reject it; never reconstruct after failure.
                _save(output, "catalog-after-first-worker.json", first_catalog, 16 * 1024 * 1024)
                _save(output, "sequences-after-first-worker.json", first_sequences)
                _save(output, "metadata-after-first-worker.json", first_metadata)
                _save(output, "instruments-after-source.json", new_instruments)
                first_worker["scan"] = _worker_metadata(
                    before_metadata, first_metadata, first_worker
                )
                _worker_sequence_delta(before, first_catalog, before_sequences, first_sequences, 1)
                record = decode_refresh({key: first_metadata[key] for key in REFRESH_KEYS})
                published = {
                    "status": record.outcome,
                    "snapshot_id": record.snapshot_id,
                    "receipt_id": record.receipt_id,
                    "snapshot_created": True,
                    "receipt_created": True,
                }
                receipt["source_enclosing_worker_started_at"] = first_worker["started_at"]
                receipt["source_enclosing_worker_finished_at"] = first_worker["finished_at"]
                collection, expected_daily = _published(
                    engine,
                    published,
                    first_worker["started_at"],
                    first_worker["finished_at"],
                )
                receipt.update(source_actual=True, publication_derived_from_fresh_rows=published)
                receipt["collection_json_sha256"] = _save(
                    output, "source-collection.json", collection
                )
                receipt["row_count"] = len(collection["rows"])
                receipt["source_review_hash"] = REVIEW_HASH
                receipt["source_started_at"] = collection["started_at"]
                receipt["source_completed_at"] = collection["completed_at"]
                _source_delta(before, first_catalog, old_instruments, new_instruments)
                second_worker = {}
                receipt["workers"].append(second_worker)
                remaining = min(30, worker_deadline - monotonic())
                _run_worker(
                    output, environment, second_worker, label="not-due-restart", timeout=remaining
                )
                assert monotonic() <= worker_deadline, "STOCK_DAILY_LIVE_WORKER_BUDGET_EXCEEDED"
                assert first_worker["direct_child_pid"] != second_worker["direct_child_pid"]
                resources.quiesce(engine)
                after_source = _catalog(engine)
                second_sequences = _sequence_runtime(engine, after_source)
                second_metadata = _metadata(engine)
                _save(output, "sequences-after-second-worker.json", second_sequences)
                _save(output, "metadata-after-second-worker.json", second_metadata)
                _save(output, "catalog-after-source.json", after_source, 16 * 1024 * 1024)
                second_worker["scan"] = _worker_metadata(
                    first_metadata,
                    second_metadata,
                    second_worker,
                    previous=first_metadata,
                )
                _worker_sequence_delta(
                    first_catalog, after_source, first_sequences, second_sequences, 2
                )
                for table, fingerprint in first_catalog["logical"].items():
                    if table not in {"schema", "platform_metadata"}:
                        assert after_source["logical"][table] == fingerprint
                assert _instruments(engine) == new_instruments
                with Session(engine, autoflush=False) as session:
                    assert len(session.scalars(select(StockDailyReceipt)).all()) == 1
                    expected_refresh = load_status(
                        session, checked_at=datetime.now(UTC), enabled=True
                    ).model_dump(mode="json")
                _refresh_value(expected_refresh)
                assert expected_refresh["receipt_id"] == published["receipt_id"]
                _save(output, "refresh-after-workers.json", expected_refresh)
                receipt["source_only_expected_tables_and_capability_changed"] = True
                receipt["not_due_restart_preserved_receipt_and_schedule"] = True
                assets = browser_resources.asset_manifest()
                receipt["assets"] = assets
                attempted = True
                startup_started = datetime.now(UTC)
                receipt["startup_stage"] = "invoking_normal_startup_script"
                try:
                    result = _powershell(
                        f"& {_quote(ROOT / 'scripts/start-backend.ps1')} -Port 8045", environment
                    )
                except BaseException:
                    receipt["primary_failure"] = {
                        "stage": "startup_script_invocation",
                        "reason_code": "STOCK_DAILY_LIVE_STARTUP_INVOKE_UNCONFIRMED",
                    }
                    raise
                startup_finished = datetime.now(UTC)
                receipt["startup_exit_code"] = result.returncode
                receipt["startup_diagnostic"] = _startup_diagnostic(result)
                receipt["startup_stage"] = "startup_script_returned"
                if result.returncode != 0:
                    receipt["primary_failure"] = dict(receipt["startup_diagnostic"])
                assert result.returncode == 0, "STOCK_DAILY_LIVE_STARTUP_FAILED"
                started_pids = re.findall(
                    r"^Backend ready with the current runtime: http://127\.0\.0\.1:8045 "
                    r"\(PID ([1-9][0-9]*)\)\r?$",
                    result.stdout,
                    re.MULTILINE,
                )
                assert len(started_pids) == 1, "STOCK_DAILY_LIVE_NEW_PROCESS_REQUIRED"
                candidate = _anchor(environment)
                receipt["candidate_process_anchor"] = candidate
                _save(output, "candidate-process-anchor.json", candidate)
                assert candidate["root_pid"] == int(started_pids[0])
                epoch = datetime(1, 1, 1, tzinfo=UTC)
                ticks = []
                for stamp in (startup_started, startup_finished):
                    elapsed = stamp - epoch
                    ticks.append(
                        (
                            (elapsed.days * 86400 + elapsed.seconds) * 1_000_000
                            + elapsed.microseconds
                        )
                        * 10
                    )
                assert ticks[0] <= candidate["root_created_at"] <= ticks[1]
                runtime, ready = _get("runtime"), _get("ready")
                expected = expected_identity(lease.settings).model_dump()
                assert (
                    all(
                        runtime[key] == expected[key]
                        for key in (
                            "schema_revision",
                            "source_fingerprint",
                            "database_target_fingerprint",
                        )
                    )
                    and runtime["schema_revision"] == HEAD
                )
                assert ready["database"]["status"] == "ready"
                assert ready["collection_enabled"] is ready["simulation_enabled"] is False
                assert _get("runtime") == runtime and _anchor(environment) == candidate
                # Only this fresh script-created, target/source-bound process
                # becomes a cleanup target. An arbitrary occupant is preserved.
                anchor = candidate
                receipt["process_anchor"] = anchor
                _save(output, "process-anchor.json", anchor)
                receipt.update(runtime=runtime, ready=ready, api_confirmed_at=_now())
                daily, receipt["daily_http"] = _http(output, "stock-daily-http.json", DAILY_PATH)
                assert daily == expected_daily, "STOCK_DAILY_LIVE_HTTP_FACT_MISMATCH"
                refreshed, receipt["refresh_http"] = _http(
                    output, "stock-daily-refresh-http.json", REFRESH_PATH
                )
                _refresh_value(
                    refreshed,
                    expected_refresh,
                    lower=receipt["refresh_http"]["started_at"],
                    upper=receipt["refresh_http"]["completed_at"],
                )
                instruments, receipt["catalog_http"] = _http(
                    output, "instrument-http.json", "/api/v1/instruments?asset_type=stock"
                )
                assert instruments["catalog_source"] == "registered_catalog"
                assert len(instruments["items"]) == 1
                instrument = instruments["items"][0]
                assert instrument["id"] == INSTRUMENT_ID
                for key in ("research", "simulation"):
                    assert instrument["capabilities"][key]["status"] == "disabled"
                receipt["http_actual"] = True
                # The fixed stock browser protocol is supplied by its own spec;
                # no old monitor business proof is accepted here.
                receipt["browser"] = _browser(output, daily, refreshed, assets, environment)
                assert _anchor(environment) == anchor and _get("runtime") == runtime
                assert browser_resources.asset_manifest() == assets
            except BaseException as error:
                failure = error
            finally:
                if attempted:
                    try:
                        if anchor is None:
                            raise CleanupUnconfirmed()
                        _stop_owned(anchor, environment)
                        receipt.update(owned_api_exit_confirmed=True, api_stopped_at=_now())
                    except BaseException:
                        failure = OutcomeUnconfirmed()
                try:
                    resources.quiesce(engine)
                    if receipt.get("source_only_expected_tables_and_capability_changed"):
                        after = _catalog(engine)
                        _save(output, "catalog-after-api-browser.json", after, 16 * 1024 * 1024)
                        assert after == after_source, "STOCK_DAILY_LIVE_READ_CHANGED_DATABASE"
                        assert _identity(engine, lease.name) == receipt["identity"]
                        receipt["api_browser_all_tables_structure_sequences_unchanged"] = True
                except BaseException as error:
                    if failure is None or _unknown(error):
                        failure = error
                finally:
                    try:
                        engine.dispose()
                    except BaseException:
                        failure = OutcomeUnconfirmed()
            if failure is not None:
                if _unknown(failure):
                    receipt["owned_database_retained_for_unknown_outcome"] = True
                    raise OutcomeUnconfirmed() from None
                raise failure
        receipt.update(status="passed", owned_database_cleaned=True, finished_at=_now())
    except BaseException as error:
        receipt.update(status="failed", finished_at=_now())
        receipt["reason_code"] = (
            vars(error).get("code")
            if vars(error).get("code") in PRESERVE | TRANSPORT_ERRORS
            else "STOCK_DAILY_LIVE_CHECK_FAILED"
        )
        raise
    finally:
        _save(output, "receipt.json", receipt)
