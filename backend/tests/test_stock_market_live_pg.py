"""Owned current Worker -> new v2 profile + daily -> normal API -> real UI.

Explicit opt-ins only; no capture import, fixture source, clock adjustment,
daily database, finance, alternate server or forced-due collection is used.
"""

import http.client
import os
import re
import shutil
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from time import monotonic
from unittest.mock import patch
from uuid import uuid4

import pytest
import test_stock_daily_live_pg as daily
from process_database_support import RedactedEnvironment, isolated_process_database
from sqlalchemy.orm import Session
from test_stock_profiles_pg import _admin_settings

from laicai.market import stock_profiles
from laicai.market.stock_profile_current_contract import (
    admit,
    evidence_digest,
    receipt_id,
    semantic_digest,
)
from laicai.market.stock_profile_models import StockProfileReceipt, StockProfileSnapshot
from laicai.market.stock_profile_read_contract import admit_read, evidence_items
from laicai.market.stock_profile_refresh import load_status as load_profile_status
from laicai.market.stock_profile_refresh_contract import KEYS as PROFILE_KEYS
from laicai.market.stock_profile_refresh_contract import RefreshStatus as ProfileStatus
from laicai.market.stock_profile_refresh_contract import decode_record as decode_profile_refresh
from laicai.platform.database import create_database_engine
from laicai.platform.runtime_identity import expected_identity

ROOT, HEAD, ORIGIN = daily.ROOT, daily.HEAD, daily.ORIGIN
files, browser, resources = daily.files, daily.browser_resources, daily.resources
PROFILE_PATH = "/api/v1/instruments/XSHG:600519/stock-profile"
PROFILE_REFRESH_PATH = PROFILE_PATH + "-refresh"
PATHS = (daily.DAILY_PATH, daily.REFRESH_PATH, PROFILE_PATH, PROFILE_REFRESH_PATH)
FLAGS = (
    "LAICAI_STOCK_MARKET_SOURCE_LIVE",
    "LAICAI_STOCK_PROFILE_ACCEPTANCE",
    "LAICAI_E2E_DATABASE_ISOLATED",
)
WORKER_CAPS = {"first": 110, "not-due-restart": 20}
UNKNOWN = "STOCK_MARKET_LIVE_OUTCOME_UNCONFIRMED"
PRESERVE = daily.PRESERVE | {UNKNOWN, "STOCK_PROFILE_CLEANUP_UNCONFIRMED"}
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in FLAGS),
        reason="Explicit real stock-market source and new owned TEST isolation required",
    ),
]


class OutcomeUnconfirmed(RuntimeError):
    def __init__(self):
        self.code = UNKNOWN
        super().__init__(UNKNOWN)


def _unknown(error):
    pending, seen = [error], set()
    while pending:
        item = pending.pop()
        if id(item) in seen or len(seen) >= 64:
            return True
        seen.add(id(item))
        code = vars(item).get("code")
        if type(code) is str and code in PRESERVE:
            return True
        if isinstance(item, BaseExceptionGroup):
            pending.extend(item.exceptions)
        pending.extend(link for link in (item.__cause__, item.__context__) if link is not None)
    return False


def _environment(lease):
    environment = daily._environment(lease)
    environment["LAICAI_STOCK_PROFILES_ENABLED"] = "1"
    return environment


def _run_worker(output, environment, evidence, *, label, timeout):
    assert label in WORKER_CAPS and type(timeout) in (int, float)
    assert 5 < timeout <= WORKER_CAPS[label]
    enabled = {"LAICAI_STOCK_PROFILES_ENABLED", "LAICAI_STOCK_DAILY_DISPLAY_ENABLED"}
    assert all(environment.get(key) == ("1" if key in enabled else "0") for key in daily.GATES)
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
    original_spawn, observed = browser._spawn_suspended, []

    def observe(actual_command, actual_environment):
        process = original_spawn(actual_command, actual_environment)
        observed.append(process.pid)  # No assertion/IO before the Job owns this child.
        return process

    log = output / ("worker-" + label + ".log")
    evidence.update(label=label, started_at=daily._now(), timeout_seconds=timeout)
    try:
        with patch.object(browser, "_spawn_suspended", observe):
            code = browser._execute(command, env, log, timeout)
        assert type(code) is int and code == 0 and len(observed) == 1
        assert type(observed[0]) is int and observed[0] > 0
        raw = files.read_bounded(log, browser.MAX_LOG)
        evidence.update(
            status="passed",
            finished_at=daily._now(),
            direct_child_pid=observed[0],
            runner_exit_code=code,
            runner_exit_confirmed=True,
            descendants_confirmed=True,
            log_file=log.name,
            log_sha256=files.digest_bytes(raw),
        )
    except BaseException:
        evidence.update(status="unconfirmed", finished_at=daily._now(), direct_child_pids=observed)
        raise OutcomeUnconfirmed() from None
    finally:
        try:
            daily._save(output, "worker-" + label + "-process.json", evidence)
        except BaseException:
            raise OutcomeUnconfirmed() from None


def _metadata(before, after, worker, *, previous=None):
    scans = {daily.PROFILE_KEY, *(daily.metadata_key(key) for key in daily.COVERAGE)}
    immutable = {*daily.REFRESH_KEYS, *PROFILE_KEYS, *daily.CURSORS}
    mutable = scans | immutable | {daily.REGISTERED_SCAN}
    assert len(daily.COVERAGE) == 15 and len(mutable) == 26
    if previous is None:
        assert not set(before) & mutable, "STOCK_MARKET_LIVE_NOT_FRESH"
    assert set(after) == set(before) | mutable
    assert all(after[key] == value for key, value in before.items() if key not in mutable)
    assert all(after[key] == value for key, value in daily.CURSORS.items())
    profile = daily.decode_profile(after[daily.PROFILE_KEY])
    assert daily.encode_profile(profile) == after[daily.PROFILE_KEY]
    assert (
        profile.cycle == 1 and profile.mode == "research_only" and profile.fixture_database is True
    )
    assert (
        profile.market_enabled,
        profile.disclosures_enabled,
        profile.profiles_enabled,
        profile.fund_cash_sources_enabled,
        profile.stock_profiles_enabled,
        profile.stock_daily_enabled,
    ) == (False, False, False, False, True, True)
    lower, upper = files.utc(worker["started_at"]), files.utc(worker["finished_at"])
    assert lower <= profile.started_at <= upper
    records = {}
    for key in daily.COVERAGE:
        record = daily.decode_record(after[daily.metadata_key(key)])
        assert daily.encode_record(record) == after[daily.metadata_key(key)]
        assert (record.run_id, record.cycle) == (profile.run_id, 1)
        expected = (
            "disabled"
            if key
            in {"market_collection", "fund_distributions", "fund_profiles", "fund_cash_sources"}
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
        if key in {"stock_profiles", "stock_daily"} and record.phase in {
            "pending",
            "running",
            "raised",
        }:
            raise OutcomeUnconfirmed()
        assert record.phase == expected
        if expected == "returned":
            assert profile.started_at <= record.started_at <= record.finished_at <= upper
        else:
            assert record.started_at is record.finished_at is None
        records[key] = record
    finished = profile.started_at
    for key in daily.ORDER:
        record = records[key]
        if record.phase == "returned":
            assert finished <= record.started_at
            finished = record.finished_at
    registered = records["registered_observation"]
    stamp = files.utc(after[daily.REGISTERED_SCAN])
    assert stamp.isoformat() == after[daily.REGISTERED_SCAN]
    assert registered.started_at <= stamp <= registered.finished_at
    for key, decode, keys in (
        ("stock_daily", daily.decode_refresh, daily.REFRESH_KEYS),
        ("stock_profiles", decode_profile_refresh, PROFILE_KEYS),
    ):
        refresh = decode({name: after[name] for name in keys})
        if refresh is None or refresh.outcome == "in_progress":
            raise OutcomeUnconfirmed()
        assert refresh.outcome == "published" and refresh.failures == 0
        assert refresh.snapshot_id is not None and refresh.receipt_id is not None
        if previous is None:
            assert (
                records[key].started_at
                <= refresh.attempt
                <= refresh.finished
                <= records[key].finished_at
            )
        else:
            assert all(after[name] == previous[name] for name in keys)
            assert records[key].finished_at < refresh.next_attempt
    if previous is not None:
        old = daily.decode_profile(previous[daily.PROFILE_KEY])
        assert profile.run_id != old.run_id and profile.started_at > old.started_at
        assert stamp > files.utc(previous[daily.REGISTERED_SCAN])
        assert all(after[key] == previous[key] for key in immutable)
    return {"run_id": profile.run_id, "cycle": 1, "coverage": list(daily.COVERAGE)}


def _source_delta(before, after, old_instruments, new_instruments):
    allowed = {
        "instruments",
        "platform_metadata",
        "stock_daily_snapshots",
        "stock_daily_receipts",
        "stock_profile_snapshots",
        "stock_profile_receipts",
    }
    assert before["protection_and_sequences"] == after["protection_and_sequences"]
    assert set(before["logical"]) == set(after["logical"])
    for table, fingerprint in before["logical"].items():
        if table not in allowed and table != "schema":
            assert after["logical"][table] == fingerprint
    for table in allowed - {"instruments", "platform_metadata"}:
        assert before["logical"][table]["count"] == 0 and after["logical"][table]["count"] == 1
    assert set(old_instruments) == set(new_instruments) == {"XSHG:600519", "XSHG:510300"}
    assert old_instruments["XSHG:510300"] == new_instruments["XSHG:510300"]
    old, new = deepcopy(old_instruments["XSHG:600519"]), deepcopy(new_instruments["XSHG:600519"])
    assert (
        old.pop("verification_status") == "unverified"
        and new.pop("verification_status") == "verified"
    )
    old_profile, new_profile = (
        old["capabilities"].pop("profile"),
        new["capabilities"].pop("profile"),
    )
    assert old_profile["status"] == "not_connected"
    assert old_profile["reason_code"] == "STOCK_PROFILE_NOT_COLLECTED"
    assert new_profile == {**stock_profiles.REAL_QUALITY, "status": "available"}
    assert old["capabilities"].pop("daily_bars")["status"] == "disabled"
    new_daily = new["capabilities"].pop("daily_bars")
    assert (new_daily["status"], new_daily["reason_code"]) == (
        "available",
        "STOCK_DAILY_DISPLAY_VERIFIED",
    )
    assert old == new
    assert all(
        new["capabilities"][key]["status"] == "disabled" for key in ("research", "simulation")
    )


def _profile_published(engine, record, worker):
    with Session(engine, autoflush=False) as session:
        receipt = session.get(StockProfileReceipt, record.receipt_id)
        snapshot = session.get(StockProfileSnapshot, record.snapshot_id)
        assert receipt is not None and snapshot is not None
        batch = admit(receipt.payload, now=record.success)
        assert snapshot.payload == receipt.payload == batch.model_dump(mode="json")
        assert snapshot.id == receipt.snapshot_id == semantic_digest(batch)
        assert receipt.id == receipt_id(batch) and receipt.ordinal == 1
        assert snapshot.received_at == receipt.received_at == batch.received_at
        assert (
            files.utc(worker["started_at"]) <= record.attempt <= batch.received_at <= record.success
        )
        assert record.success <= files.utc(worker["finished_at"])
        assert all(
            record.attempt <= item.received_at <= batch.received_at
            for item in evidence_items(batch)
        )
        assert len(evidence_items(batch)) == 7
        assert all(
            item.parser_version == "600519-display-profile/v2" for item in evidence_items(batch)
        )
        assert batch.shares.exact_total_shares is batch.shares.market_cap_cny is None
        assert batch.distributions.ttm_yield.value is None
        assert batch.quote.pe_ttm.value is not None and batch.quote.pb_mrq.value is not None
        assert batch.financials.net_profit.value is not None and batch.distributions.records
        assert all(
            row.status == "reported"
            and row.implementation_status == row.payment_status == "unverified"
            for row in batch.distributions.records
        )
        value = stock_profiles.load_profile(session, "XSHG:600519")
        assert value["profile"]["source_contract"] == "stock-profile/v2"
        assert value["latest_receipt"]["evidence_digest"] == evidence_digest(batch)
        return batch.model_dump(mode="json"), value


def _refresh(value, expected, *, lower=None, upper=None, profile=False):
    parsed = (ProfileStatus if profile else daily.RefreshStatus).model_validate(value)
    assert parsed.collection_enabled is True and parsed.state == "scheduled"
    assert parsed.outcome == "published" and parsed.consecutive_failures == 0
    if expected is not None:
        assert {k: v for k, v in value.items() if k not in {"checked_at", "expires_at"}} == {
            k: v for k, v in expected.items() if k not in {"checked_at", "expires_at"}
        }
    if lower is not None:
        assert files.utc(lower) <= parsed.checked_at
    if upper is not None:
        assert parsed.checked_at <= files.utc(upper)
    return parsed


def _http(output, leaf, path):
    assert path in PATHS
    connection = http.client.HTTPConnection("127.0.0.1", 8045, timeout=4)
    started = daily._now()
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        raw = response.read(2 * 1024 * 1024 + 1)
        assert response.status == 200 and len(raw) <= 2 * 1024 * 1024
        assert response.getheader("Cache-Control") == "no-store"
        value = files.strict_json(raw)
        with (output / leaf).open("xb") as target:
            assert target.write(raw) == len(raw)
        return value, {
            "path": path,
            "started_at": started,
            "completed_at": daily._now(),
            "body_file": leaf,
            "sha256": files.digest_bytes(raw),
            "bytes": len(raw),
        }
    finally:
        connection.close()


def _start_api(output, lease, environment, evidence):
    started = datetime.now(UTC)
    result = daily._powershell(
        f"& {daily._quote(ROOT / 'scripts/start-backend.ps1')} -Port 8045", environment
    )
    finished = datetime.now(UTC)
    evidence["startup_diagnostic"] = daily._startup_diagnostic(result)
    assert result.returncode == 0, "STOCK_MARKET_LIVE_STARTUP_FAILED"
    pids = re.findall(
        r"^Backend ready with the current runtime: http://127\.0\.0\.1:8045 "
        r"\(PID ([1-9][0-9]*)\)\r?$",
        result.stdout,
        re.MULTILINE,
    )
    assert len(pids) == 1
    anchor = daily._anchor(environment)
    daily._save(output, "candidate-process-anchor.json", anchor)
    evidence["candidate_process_anchor"] = anchor
    assert anchor["root_pid"] == int(pids[0])
    epoch = datetime(1, 1, 1, tzinfo=UTC)

    def ticks(value):
        delta = value - epoch
        return ((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 10

    assert ticks(started) <= anchor["root_created_at"] <= ticks(finished)
    runtime, ready = daily._get("runtime"), daily._get("ready")
    expected = expected_identity(lease.settings).model_dump()
    assert all(
        runtime[key] == expected[key]
        for key in ("schema_revision", "source_fingerprint", "database_target_fingerprint")
    )
    assert runtime["schema_revision"] == HEAD and ready["database"]["status"] == "ready"
    assert ready["collection_enabled"] is ready["simulation_enabled"] is False
    assert daily._get("runtime") == runtime and daily._anchor(environment) == anchor
    evidence.update(
        runtime=runtime, ready=ready, process_anchor=anchor, api_confirmed_at=daily._now()
    )
    return anchor


def _browser(output, facts, assets, environment):
    manifest = {
        "contract": "stock-market-browser/v1",
        "schema_revision": HEAD,
        "api_origin": ORIGIN,
        "created_at": daily._now(),
        **facts,
        "assets": assets,
    }
    manifest_path = output / "browser-manifest.json"
    digest = daily._save(output, manifest_path.name, manifest, 256 * 1024)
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
        LAICAI_STOCK_MARKET_SOURCE_LIVE="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_STOCK_MARKET_BROWSER_MANIFEST=str(manifest_path),
        LAICAI_STOCK_MARKET_BROWSER_MANIFEST_SHA256=digest,
        LAICAI_STOCK_MARKET_BROWSER_OUTPUT=str(ui / "browser"),
        LAICAI_STOCK_MARKET_BROWSER_RESULTS=str(ui / "results.json"),
        CI="1",
        NO_COLOR="1",
    )
    started = daily._now()
    code = browser._execute(
        [
            str(browser.NODE),
            str(browser.CLI),
            "test",
            "--config",
            str(ROOT / "frontend/playwright.stock-market-live.config.ts"),
            "--workers=1",
            "--retries=0",
            "--global-timeout=100000",
        ],
        env,
        ui / "browser.log",
        115,
    )
    finished = daily._now()
    assert code == 0
    return _verify_browser(ui, manifest, digest, started, finished)


def _verify_browser(ui, manifest, digest, started, finished):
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
    assert len(tests) == 4 and {item["projectName"] for item in tests} == set(projects)
    for item in tests:
        assert item["expectedStatus"] == "passed" and item["status"] == "expected"
        assert len(item["results"]) == 1
        attempt = item["results"][0]
        assert attempt["status"] == "passed" and attempt["errors"] == []
        assert type(attempt["retry"]) is int and attempt["retry"] == 0
    paths = list((ui / "browser").glob("*/stock-market-proof.json"))
    assert len(paths) == 4
    hashes, widths = {}, {}
    for path in paths:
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
            "daily_refresh",
            "profile",
            "profile_refresh",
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
        assert name in projects and name not in hashes
        assert proof["contract"] == "stock-market-browser-proof/v1"
        assert proof["manifest_sha256"] == digest
        assert proof["daily"] == manifest["daily"] and proof["profile"] == manifest["profile"]
        assert proof["snapshot_id"] == manifest["daily"]["snapshot"]["id"]
        assert proof["receipt_id"] == manifest["daily"]["receipt"]["id"]
        for key in ("daily_refresh", "profile_refresh"):
            _refresh(
                proof[key],
                manifest[key],
                lower=proof["started_at"],
                upper=(files.utc(proof["finished_at"]) + timedelta(microseconds=999)).isoformat(),
                profile=key == "profile_refresh",
            )
        assert proof["viewport"] == projects[name] and proof["layout_checked"] is True
        assert (
            type(proof["client_width"]) is int
            and 0 < proof["client_width"] <= projects[name]["width"]
        )
        assert (
            files.utc(manifest["created_at"])
            <= files.utc(started)
            <= files.utc(proof["started_at"])
        )
        assert (
            files.utc(proof["started_at"]) <= files.utc(proof["finished_at"]) <= files.utc(finished)
        )
        assert type(proof["browser_version"]) is str and 0 < len(proof["browser_version"]) <= 128
        assert type(proof["initial_daily_gets"]) is type(proof["final_daily_gets"]) is int
        assert proof["initial_daily_gets"] == proof["final_daily_gets"] == 1
        assert proof["range_switches"] == ["1m", "6m", "1y", "3m"]
        assert (
            proof["assets"] == manifest["assets"]
            and proof["rejected"] == proof["page_errors"] == []
        )
        requests = proof["requests"]
        assert type(requests) is list and 1 <= len(requests) <= 512
        for request in requests:
            assert set(request) == {"method", "path", "query", "status"}
            assert request["method"] in {"GET", "HEAD"} and type(request["status"]) is int
            assert request["status"] == 200 and daily._browser_request_allowed(
                request, manifest["assets"]
            )
        for target in PATHS:
            assert [request for request in requests if request["path"] == target] == [
                {"method": "GET", "path": target, "query": "", "status": 200}
            ]
        assert set(proof["screenshots"]) == {"summary.png", "details.png"}
        for leaf, sha in proof["screenshots"].items():
            image = files.read_bounded(path.parent / leaf, 10 * 1024 * 1024)
            assert image.startswith(b"\x89PNG\r\n\x1a\n") and files.digest_bytes(image) == sha
            assert (int.from_bytes(image[16:20], "big"), int.from_bytes(image[20:24], "big")) == (
                projects[name]["width"],
                projects[name]["height"],
            )
        hashes[name], widths[name] = files.digest_bytes(raw), proof["client_width"]
    assert set(hashes) == set(projects)
    return {
        "status": "passed",
        "projects": 4,
        "manifest_sha256": digest,
        "results_sha256": files.digest_bytes(results_raw),
        "proof_sha256": hashes,
        "client_widths": widths,
        "started_at": started,
        "finished_at": finished,
        "runner_exit_code": 0,
        "runner_exit_confirmed": True,
        "descendants_confirmed": True,
    }


def test_normal_worker_new_v2_profile_and_daily_restart_api_four_widths(
    monkeypatch, record_property
):
    assert os.name == "nt" and shutil.which("pwsh")
    assert (
        daily._powershell(daily._port_free_script(), RedactedEnvironment(os.environ)).returncode
        == 0
    )
    for key in daily.GATES:
        monkeypatch.setenv(key, "0")
    for key in tuple(os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    output = (
        ROOT
        / "artifacts"
        / ("stock-market-live-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    output.mkdir(parents=True)
    record_property("artifact_directory", str(output))
    evidence = {
        "contract": "stock-market-live-acceptance/v1",
        "status": "not_completed",
        "started_at": daily._now(),
        "workers": [],
        "owned_database_cleaned": False,
        "worker_mode": "two_normal_once_research_only_not_continuous",
        "api_stop_kind": "exact_owned_native_handle_kill_not_graceful",
    }
    try:
        with isolated_process_database(
            _admin_settings(), preserve_on_error_codes=PRESERVE
        ) as lease:
            engine = create_database_engine(lease.settings)
            anchor, attempted, failure, stopped_catalog = None, False, None, None
            environment = _environment(lease)
            try:
                evidence["identity"] = daily._identity(engine, lease.name)
                record_property("owned_database_name", lease.name)
                record_property("owned_database_oid", evidence["identity"]["oid"])
                before = daily._catalog(engine)
                sequences = daily._sequence_runtime(engine, before)
                metadata = daily._metadata(engine)
                instruments = daily._instruments(engine)
                for leaf, value in (
                    ("catalog-before-workers.json", before),
                    ("sequences-before-workers.json", sequences),
                    ("metadata-before-workers.json", metadata),
                    ("instruments-before-workers.json", instruments),
                ):
                    daily._save(output, leaf, value, 16 * 1024 * 1024)
                resources.quiesce(engine)
                deadline = monotonic() + 130
                first = {}
                evidence["workers"].append(first)
                _run_worker(output, environment, first, label="first", timeout=110)
                resources.quiesce(engine)
                first_catalog = daily._catalog(engine)
                first_sequences = daily._sequence_runtime(engine, first_catalog)
                first_metadata = daily._metadata(engine)
                first_instruments = daily._instruments(engine)
                for leaf, value in (
                    ("catalog-after-first-worker.json", first_catalog),
                    ("sequences-after-first-worker.json", first_sequences),
                    ("metadata-after-first-worker.json", first_metadata),
                    ("instruments-after-first-worker.json", first_instruments),
                ):
                    daily._save(output, leaf, value, 16 * 1024 * 1024)
                first["scan"] = _metadata(metadata, first_metadata, first)
                daily._worker_sequence_delta(before, first_catalog, sequences, first_sequences, 1)
                _source_delta(before, first_catalog, instruments, first_instruments)
                profile_record = decode_profile_refresh(
                    {key: first_metadata[key] for key in PROFILE_KEYS}
                )
                profile_batch, profile_value = _profile_published(engine, profile_record, first)
                daily_record = daily.decode_refresh(
                    {key: first_metadata[key] for key in daily.REFRESH_KEYS}
                )
                daily_batch, daily_value = daily._published(
                    engine,
                    {
                        "status": "published",
                        "snapshot_id": daily_record.snapshot_id,
                        "receipt_id": daily_record.receipt_id,
                        "snapshot_created": True,
                        "receipt_created": True,
                    },
                    first["started_at"],
                    first["finished_at"],
                )
                daily._save(output, "profile-source-batch.json", profile_batch)
                daily._save(output, "daily-source-collection.json", daily_batch)
                second = {}
                evidence["workers"].append(second)
                _run_worker(
                    output,
                    environment,
                    second,
                    label="not-due-restart",
                    timeout=min(20, deadline - monotonic()),
                )
                assert (
                    monotonic() <= deadline
                    and first["direct_child_pid"] != second["direct_child_pid"]
                )
                resources.quiesce(engine)
                stopped_catalog = daily._catalog(engine)
                second_sequences = daily._sequence_runtime(engine, stopped_catalog)
                second_metadata = daily._metadata(engine)
                for leaf, value in (
                    ("catalog-after-second-worker.json", stopped_catalog),
                    ("sequences-after-second-worker.json", second_sequences),
                    ("metadata-after-second-worker.json", second_metadata),
                ):
                    daily._save(output, leaf, value, 16 * 1024 * 1024)
                second["scan"] = _metadata(
                    first_metadata, second_metadata, second, previous=first_metadata
                )
                daily._worker_sequence_delta(
                    first_catalog, stopped_catalog, first_sequences, second_sequences, 2
                )
                assert all(
                    stopped_catalog["logical"][key] == value
                    for key, value in first_catalog["logical"].items()
                    if key not in {"schema", "platform_metadata"}
                )
                assert daily._instruments(engine) == first_instruments
                with Session(engine, autoflush=False) as session:
                    daily_refresh = daily.load_status(
                        session, checked_at=datetime.now(UTC), enabled=True
                    ).model_dump(mode="json")
                    profile_refresh = load_profile_status(
                        session, checked_at=datetime.now(UTC), enabled=True
                    ).model_dump(mode="json")
                _refresh(daily_refresh, None)
                _refresh(profile_refresh, None, profile=True)
                facts = {
                    "daily": daily_value,
                    "daily_refresh": daily_refresh,
                    "profile": profile_value,
                    "profile_refresh": profile_refresh,
                }
                for key, value in facts.items():
                    daily._save(output, key + "-after-workers.json", value)
                evidence.update(sources_actual=True, not_due_restart_preserved_both_receipts=True)
                assets = browser.asset_manifest()
                attempted = True
                anchor = _start_api(output, lease, environment, evidence)
                for key, path in zip(facts, PATHS, strict=True):
                    value, http = _http(output, key + "-http.json", path)
                    evidence[key + "_http"] = http
                    if key.endswith("refresh"):
                        _refresh(
                            value,
                            facts[key],
                            lower=http["started_at"],
                            upper=http["completed_at"],
                            profile=key == "profile_refresh",
                        )
                    else:
                        assert value == facts[key]
                        if key == "profile":
                            admit_read(value, now=datetime.now(UTC))
                    facts[key] = value
                evidence["browser"] = _browser(output, facts, assets, environment)
                assert daily._anchor(environment) == anchor
                assert daily._get("runtime") == evidence["runtime"]
                assert browser.asset_manifest() == assets
            except BaseException as error:
                failure = error
            finally:
                if attempted:
                    try:
                        if anchor is None:
                            raise daily.CleanupUnconfirmed()
                        daily._stop_owned(anchor, environment)
                        evidence.update(owned_api_exit_confirmed=True, api_stopped_at=daily._now())
                    except BaseException:
                        failure = OutcomeUnconfirmed()
                try:
                    resources.quiesce(engine)
                    if stopped_catalog is not None:
                        after = daily._catalog(engine)
                        daily._save(
                            output, "catalog-after-api-browser.json", after, 16 * 1024 * 1024
                        )
                        assert after == stopped_catalog
                        assert daily._identity(engine, lease.name) == evidence["identity"]
                        evidence["api_browser_all_tables_structure_sequences_unchanged"] = True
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
                    evidence["owned_database_retained_for_unknown_outcome"] = True
                    raise OutcomeUnconfirmed() from None
                raise failure
        evidence.update(status="passed", owned_database_cleaned=True, finished_at=daily._now())
    except BaseException:
        evidence.update(status="failed", finished_at=daily._now())
        raise
    finally:
        daily._save(output, "receipt.json", evidence)
