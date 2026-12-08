"""Finite original-H1 normal API/Worker/built-UI acceptance; no import resources."""

import copy
import json
import os
import re
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener
from uuid import uuid4
from xml.etree import ElementTree

import current_api_monitor_browser as browser
import local_active_drain_pg as snapshots
import local_api_control_live_pg as api
import local_worker_control_live_pg as worker
import reviewed_dataset_originals as originals
from backtest_live_audit import audit_dual_ma_price_only
from process_database_support import RedactedEnvironment
from sqlalchemy.orm import Session
from test_release_results_pg import FLAGS, GATES

from laicai.platform import local_control as control
from laicai.platform import worker_control
from laicai.platform.scan_records import (
    COVERAGE,
    PROFILE_KEY,
    decode_profile,
    decode_record,
    metadata_key,
)
from laicai.platform.task_source_contract import validate_source_event
from laicai.research.backtest.types import input_from_dict
from laicai.research.backtests import service as backtests
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

ROOT = api.ROOT
PORT = 8053
ORIGIN = f"http://127.0.0.1:{PORT}"
CONTRACT = "reviewed-dataset-preparation-normal-process/v1"
FLAG = "LAICAI_DATASET_PREPARATION_LIVE_ACCEPTANCE"
BROWSER_FLAG = "LAICAI_DATASET_PREPARATION_LIVE_E2E"
CONFIG = ROOT / "frontend/playwright.dataset-preparation-live.config.ts"
EMPTY_CASE = "test_empty_preparation_is_readonly_and_registration_refuses_missing_original_context"
EMPTY_CLAIMS = {
    "empty_preparation_no_price_or_queue_fabrication",
    "preparation_unchanged_69_tables_106_protections_13_sequences",
}
CLAIMS = (
    "normal_reviewed_dataset_preparation_verified",
    "original_dataset_registered_once",
    "normal_worker_report_verified",
    "normal_four_width_browser_verified",
    "original_restricted_export_denied",
)
CAP = 8 * 1024 * 1024
ALLOWED = frozenset(
    {
        "backtest_datasets",
        "backtest_runs",
        "backtest_reports",
        "backtest_attempts",
        "procrastinate_jobs",
        "procrastinate_events",
        "procrastinate_workers",
        "platform_metadata",
        "platform_task_source_events",
    }
)
now, sha = api.now, api.sha


def save(output, name, value):
    body = json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False, indent=2).encode()
    assert len(body) <= CAP
    with (Path(output) / name).open("xb") as stream:
        stream.write(body)


def raw(path):
    path = Path(path)
    assert path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1
    assert 0 <= path.stat().st_size <= CAP
    body = path.read_bytes()
    assert len(body) <= CAP
    return body


def read(path):
    return originals.strict_json(raw(path))


def blob(output, name, body):
    assert type(body) is bytes and len(body) <= CAP
    with (Path(output) / name).open("xb") as stream:
        stream.write(body)
    return {"file": name, "bytes": len(body), "sha256": sha(body)}


def reopen(output, entry):
    assert set(entry) == {"file", "bytes", "sha256"}
    path = Path(output) / entry["file"]
    assert path.parent == Path(output) and path.name == entry["file"]
    body = raw(path)
    assert len(body) == entry["bytes"] and sha(body) == entry["sha256"]
    return body


def http(output, entries, path, *, expected=200):
    entry = {"url": ORIGIN + path, "method": "GET", "started_at": now()}
    try:
        response = build_opener(ProxyHandler({})).open(entry["url"], timeout=5)
    except HTTPError as error:
        response = error
    with response:
        body = response.read(CAP + 1)
        assert len(body) <= CAP
        entry.update(
            status=response.status,
            headers=[list(item) for item in response.headers.items()],
            body=blob(output, f"http-{len(entries):03d}.bin", body),
            finished_at=now(),
        )
    entries.append(entry)
    save(output, f"http-{len(entries) - 1:03d}.json", entry)
    assert entry["status"] == expected
    headers = {key.lower(): value for key, value in entry["headers"]}
    assert headers["content-type"].split(";")[0] == "application/json"
    assert headers["cache-control"] == "no-store"
    if expected == 403:
        assert (
            "content-disposition" not in headers and headers["x-content-type-options"] == "nosniff"
        )
    return originals.strict_json(body)


def create_release(owned):
    config = copy.deepcopy(strategies.templates()[0]["default_config"])
    config["name"] = "已审H1数据准备 · " + uuid4().hex[:8]
    config["timing"]["delay_minutes"] = 180
    config["note"] = "原真实H1受限研究验收，不授权导出、预测或模拟。"
    key = uuid4().hex
    with Session(owned.engine) as session, session.begin():
        draft = strategies.create_draft(
            session,
            CreateDraft(
                config=StrategyConfig.model_validate(config), idempotency_key="dataset-draft-" + key
            ),
        )
        command = dict(expected_revision=draft["revision"])
        validation = strategies.validate_draft(
            session,
            draft["id"],
            RevisionCommand(**command, idempotency_key="dataset-validate-" + key),
        )
        assert validation["status"] == "validated"
        release = strategies.publish_draft(
            session,
            draft["id"],
            RevisionCommand(**command, idempotency_key="dataset-publish-" + key),
        )
    return release


def run_browser(output, manifest_path, deadline):
    from dataset_preparation_browser import verify_browser

    assert not output.exists() and output.parent == manifest_path.parent
    assert deadline - time.monotonic() >= 120
    environment = RedactedEnvironment(
        {
            key: value
            for key, value in os.environ.items()
            if key.upper()
            in {
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "LOCALAPPDATA",
                "APPDATA",
                "USERPROFILE",
                "PATH",
            }
        }
    )
    environment.update(
        {
            BROWSER_FLAG: "1",
            "LAICAI_E2E_DATABASE_ISOLATED": "1",
            "LAICAI_DATASET_PREPARATION_BROWSER_MANIFEST": str(manifest_path),
            "LAICAI_DATASET_PREPARATION_BROWSER_OUTPUT": str(output),
        }
    )
    execution = {"started_at": now(), "exit_code": None, "descendants_confirmed": False}
    try:
        code = browser._execute(
            [
                str(browser.NODE),
                str(browser.CLI),
                "test",
                "--config",
                str(CONFIG),
                "--workers=1",
                "--retries=0",
                "--global-timeout=90000",
            ],
            environment,
            output.parent / "browser-runner.log",
            100,
        )
        execution.update(exit_code=code, descendants_confirmed=True)
        assert type(code) is int and code == 0
    finally:
        execution["finished_at"] = now()
        save(output.parent, "browser-execution.json", execution)
    return verify_browser(output, manifest_path)


def finish_api(owned, output, phase, server, launcher, deadline):
    stop = api.command(
        output,
        "dataset-api-stop",
        api.cli(10, port=PORT),
        api.environment(owned.settings),
        deadline=deadline,
        seconds=11,
    )
    phase["children"].append(stop)
    assert stop["exit_code"] == 0 and stop["stderr"]["bytes"] == 0
    assert server.wait(min(deadline, time.monotonic() + 10)) == 0
    assert launcher.wait(min(deadline, time.monotonic() + 10)) == 0
    phase["native_exit"] = {
        "server": server.identity,
        "launcher": launcher.identity,
        "server_exit_code": 0,
        "launcher_exit_code": 0,
        "witness": "independently_held_windows_native_handles",
        "checked_at": now(),
    }
    assert not control._listeners(PORT)
    folder, launch, digest = control._launch(phase["ready"]["control_directory"], indexed=False)
    ready, ready_hash = control._ready(folder, launch, digest)
    result, result_hash = control._result(folder, launch, digest, ready, ready_hash)
    assert read(folder / "completed.json") == control._completed(folder, launch, result_hash, 0, 0)
    assert not control._index(PORT).exists()
    phase["result"] = result
    phase["controls"] = {
        name: {
            "file": str(folder / name),
            "bytes": len(raw(folder / name)),
            "sha256": sha(raw(folder / name)),
        }
        for name in api.CONTROL_FILES
    }
    phase["logs"] = {
        name: blob(
            output,
            f"dataset-api.{name}.log",
            raw(ROOT / "artifacts" / f"backend-{PORT}.{name}.log"),
        )
        for name in ("stdout", "stderr")
    }
    phase["finished_at"] = now()
    save(output, "dataset-api.json", phase)


def scan_state(snapshot, ready, release_id):
    from uuid import UUID

    metadata = {row["key"]: row["value"] for row in worker.rows(snapshot, "platform_metadata")}
    profile = decode_profile(metadata[PROFILE_KEY])
    assert profile.run_id == UUID(ready["presence"]["instance_id"]).hex
    assert (
        profile.mode == "research_only" and profile.fixture_database is True and profile.cycle >= 1
    )
    assert not any(
        (
            profile.market_enabled,
            profile.disclosures_enabled,
            profile.profiles_enabled,
            profile.fund_cash_sources_enabled,
            profile.stock_profiles_enabled,
            profile.stock_daily_enabled,
        )
    )
    records = {}
    disabled = {
        "market_collection",
        "fund_distributions",
        "fund_profiles",
        "fund_cash_sources",
        "stock_profiles",
        "stock_daily",
    }
    skipped = {
        "corporate_action",
        "account_valuation",
        "account_comparison",
        "decision_window",
        "order_confirmation",
    }
    for name in COVERAGE:
        record = decode_record(metadata[metadata_key(name)])
        assert record.run_id == profile.run_id and record.cycle == profile.cycle
        expected = "disabled" if name in disabled else "skipped" if name in skipped else "returned"
        assert record.phase == expected
        if expected == "returned":
            assert profile.started_at <= record.started_at <= record.finished_at
        records[name] = record
    assert metadata["prediction:issuance_cursor"] == metadata["prediction:maturity_cursor"] == "[]"
    assert metadata["registered_observation_cursor.real"] in ("", release_id)
    stamp = datetime.fromisoformat(metadata["registered_observation_scan.real"])
    assert stamp.utcoffset() == timedelta(0)
    registered = records["registered_observation"]
    assert registered.started_at <= stamp <= registered.finished_at
    return profile, max(
        record.finished_at for record in records.values() if record.finished_at is not None
    )


def first_scan(owned, ready, release_id, deadline):
    bound = min(deadline, time.monotonic() + 5)
    while time.monotonic() < bound:
        value = worker.capture(owned.engine)
        try:
            profile, _finished = scan_state(value, ready, release_id)
        except (AssertionError, KeyError):
            time.sleep(0.02)
        else:
            assert profile.cycle == 1
            return value
    raise AssertionError("ORIGINAL_WORKER_FIRST_SCAN_UNCONFIRMED")


def finish_worker(owned, output, phase, process, launcher, deadline, release_id):
    assert process.wait(min(deadline, time.monotonic() + 10)) == 0
    assert launcher.wait(min(deadline, time.monotonic() + 10)) == 0
    worker.presence(owned.engine, phase["ready"], present=False)
    phase["native_exit"] = {
        "worker": process.identity,
        "launcher": launcher.identity,
        "worker_exit_code": 0,
        "launcher_exit_code": 0,
        "witness": "independently_held_windows_native_handles",
        "checked_at": now(),
    }
    folder, launch, digest = worker_control._launch(
        phase["ready"]["control_directory"], indexed=False
    )
    ready, ready_hash = worker_control._ready(folder, launch, digest)
    result, result_hash = worker_control._result(folder, launch, digest, ready, ready_hash)
    assert result["cleanup"] == worker_control.CLEANUP
    assert read(folder / "completed.json") == worker_control._completion(
        folder, launch, result_hash
    )
    assert not Path(phase["index"]).exists()
    phase["controls"] = {
        name: {
            "file": str(folder / name),
            "bytes": len(raw(folder / name)),
            "sha256": sha(raw(folder / name)),
        }
        for name in worker.CONTROL_FILES
    }
    phase["logs"] = {
        name: blob(
            output,
            f"dataset-worker.{name}.log",
            raw(ROOT / "artifacts" / f"worker-{ready['launch_id']}.{name}.log"),
        )
        for name in ("stdout", "stderr")
    }
    phase["database_after"] = worker.capture(owned.engine)
    first, _returned = scan_state(phase["first_cycle"], ready, release_id)
    final, _finished = scan_state(phase["database_after"], ready, release_id)
    assert final.cycle >= first.cycle
    assert final.started_at >= first.started_at
    phase["finished_at"] = now()
    save(output, "dataset-worker.json", phase)


def validate_sources(rows, runs, attempts, release_id, dataset_id):
    """Admit both complete original run and attempt capture streams."""
    identifiers = {item["id"] for item in runs}
    sources = [validate_source_event(row) for row in rows]
    assert len(sources) == len(runs) * 7 and {item.run_id for item in sources} == identifiers
    assert sorted(item.id for item in sources) == list(range(1, len(runs) * 7 + 1))
    assert all(item.source_relation in {"backtest_runs", "backtest_attempts"} for item in sources)
    for identifier in identifiers:
        run_sources = sorted(
            (
                item
                for item in sources
                if item.run_id == identifier and item.source_relation == "backtest_runs"
            ),
            key=lambda item: item.id,
        )
        attempt_sources = sorted(
            (
                item
                for item in sources
                if item.run_id == identifier and item.source_relation == "backtest_attempts"
            ),
            key=lambda item: item.id,
        )
        assert [(item.after.status, item.after.attempt) for item in run_sources] == [
            ("queued", 0),
            ("queued", 1),
            ("running", 1),
            ("succeeded", 1),
        ]
        assert all(
            item.context is None
            and item.after.release_id == release_id
            and item.after.dataset_id == dataset_id
            and item.after.instrument_id == "XSHG:510300"
            and item.after.data_mode == "real"
            for item in run_sources
        )
        assert [(item.after.status, item.after.number) for item in attempt_sources] == [
            ("queued", 1),
            ("running", 1),
            ("succeeded", 1),
        ]
        assert all(
            item.context.release_id == release_id
            and item.context.dataset_id == dataset_id
            and item.context.instrument_id == "XSHG:510300"
            and item.context.data_mode == "real"
            for item in attempt_sources
        )
        for prefix in (run_sources, attempt_sources):
            assert prefix[0].operation == "insert" and prefix[0].before is None
            assert all(
                current.operation == "update" and current.before == previous.after
                for previous, current in zip(prefix, prefix[1:], strict=False)
            )
        expected_run = next(item for item in runs if item["id"] == identifier)
        expected_attempt = next(item for item in attempts if item["run_id"] == identifier)
        assert run_sources[-1].after.report_id == expected_run["report_id"]
        assert attempt_sources[-1].after.finished_at == datetime.fromisoformat(
            expected_attempt["finished_at"]
        )


def validate_database(before, after, release_id, dataset_id):
    snapshots.bind_tables(before)
    snapshots.bind_tables(after)
    a, b = before["fingerprint"], after["fingerprint"]
    for name in set(before["tables"]) - ALLOWED:
        assert a[name] == b[name]
    assert a["triggers"] == b["triggers"]
    assert [item[:-1] for item in a["sequence_definition"]] == [
        item[:-1] for item in b["sequence_definition"]
    ]
    tables = {
        name: [originals.strict_json(row) for row in after["tables"][name]] for name in ALLOWED
    }
    assert len(tables["backtest_datasets"]) == 1
    dataset = tables["backtest_datasets"][0]
    assert dataset["id"] == dataset_id and dataset["derived_export_allowed"] is False
    assert (
        backtests.dataset_content_id(input_from_dict(dataset["input"]), dataset["evidence"])
        == dataset_id
    )
    assert (
        len(tables["backtest_runs"])
        == len(tables["backtest_attempts"])
        == len(tables["backtest_reports"])
        == 4
    )
    runs = tables["backtest_runs"]
    identifiers = {run["id"] for run in runs}
    assert len(identifiers) == 4 and all(
        run["release_id"] == release_id
        and run["dataset_id"] == dataset_id
        and run["status"] == "succeeded"
        and run["attempt"] == 1
        for run in runs
    )
    reports = {report["run_id"]: report for report in tables["backtest_reports"]}
    assert set(reports) == identifiers
    for run in runs:
        payload = reports[run["id"]]["payload"]
        assert (
            reports[run["id"]]["id"]
            == run["report_id"]
            == backtests.digest({"run_id": run["id"], "payload": payload})
        )
        assert payload["environment"] == run["environment"] == backtests.environment_manifest()
        assert payload["result"]["manifest"]["input"] == run["request"]["input"]
        spec = input_from_dict(payload["result"]["manifest"]["input"])
        assert spec.data_mode == "real" and len(spec.bars) == 116
        audit_dual_ma_price_only(spec, payload)
    jobs = tables["procrastinate_jobs"]
    assert len(jobs) == 4 and {job["args"]["run_id"] for job in jobs} == identifiers
    assert all(
        job["task_name"] == "research.backtest"
        and job["queue_name"] == "research"
        and job["status"] == "succeeded"
        and job["attempts"] == 1
        and job["abort_requested"] is False
        for job in jobs
    )
    events = tables["procrastinate_events"]
    for job in jobs:
        assert [
            event["type"]
            for event in sorted(events, key=lambda item: item["id"])
            if event["job_id"] == job["id"]
        ] == ["deferred", "started", "succeeded"]
    assert len(events) == 12 and tables["procrastinate_workers"] == []
    attempts = tables["backtest_attempts"]
    assert {attempt["run_id"] for attempt in attempts} == identifiers
    assert all(
        attempt["number"] == 1
        and attempt["status"] == "succeeded"
        and attempt["reason_code"] is None
        for attempt in attempts
    )
    validate_sources(tables["platform_task_source_events"], runs, attempts, release_id, dataset_id)
    sa, sb = dict(a["sequence_state"]), dict(b["sequence_state"])
    assert len(sa) == len(sb) == 13 and set(sa) == set(sb)
    increments = {
        "procrastinate_jobs_id_seq": 4,
        "procrastinate_events_id_seq": 12,
        "procrastinate_workers_id_seq": 1,
        "platform_task_source_events_id_seq": 28,
    }
    for name in sa:
        assert sb[name] == ([increments[name], True] if name in increments else sa[name])
    before_metadata = {
        originals.strict_json(row)["key"]: originals.strict_json(row)["value"]
        for row in before["tables"]["platform_metadata"]
    }
    after_metadata = {row["key"]: row["value"] for row in tables["platform_metadata"]}
    assert set(after_metadata) == set(before_metadata) | worker.SCAN_KEYS | worker.PRODUCER_KEYS
    assert all(
        after_metadata[name] == value
        for name, value in before_metadata.items()
        if name not in worker.SCAN_KEYS | worker.PRODUCER_KEYS
    )
    return {
        "run_ids": sorted(identifiers),
        "report_ids": sorted(run["report_id"] for run in runs),
        "dataset_id": dataset_id,
    }


def validate_empty_pg(output, entry, original_identity):
    assert read(output / "empty-pg-child.json") == entry
    assert entry["contract"] == "reviewed-dataset-preparation-original-child/v1"
    assert (
        type(entry["exit_code"]) is int
        and entry["exit_code"] == 0
        and entry["exit_confirmed"] is True
    )
    api.reopen(output, entry["stdout"])
    api.reopen(output, entry["stderr"])
    xml = raw(output / "empty-pg-junit.xml")
    assert len(xml) <= 64 * 1024
    report = ElementTree.fromstring(xml)
    suites, cases = list(report.iter("testsuite")), list(report.iter("testcase"))
    assert len(suites) == len(cases) == 1
    assert all(
        suites[0].get(key) == value
        for key, value in {"tests": "1", "failures": "0", "errors": "0", "skipped": "0"}.items()
    )
    assert not any(list(report.iter(key)) for key in ("failure", "error", "skipped"))
    assert (
        cases[0].get("name") == EMPTY_CASE
        and cases[0].get("classname") == "tests.test_dataset_preparation_pg"
    )
    properties = {}
    for item in cases[0].findall("properties/property"):
        name = item.get("name")
        assert type(name) is str and name not in properties
        properties[name] = item.get("value")
    assert set(properties) == EMPTY_CLAIMS | {
        "owned_test_identity",
        "owned_database_cleanup_confirmed",
    }
    assert all(
        properties[key] == "True" for key in EMPTY_CLAIMS | {"owned_database_cleanup_confirmed"}
    )
    identity = originals.strict_json(properties["owned_test_identity"])
    assert set(identity) == set(originals.IDENTITY)
    assert re.fullmatch(r"laicai_test_process_[a-f0-9]{32}", identity["database"])
    assert (
        identity["database"] != original_identity["database"]
        and identity["oid"] != original_identity["oid"]
    )
    assert identity["system_identifier"] == original_identity["system_identifier"]
    assert (
        identity["owner"] == original_identity["owner"] == "laicai"
        and identity["owner_oid"] == original_identity["owner_oid"]
    )
    assert type(identity["oid"]) is int and identity["oid"] > 0
    assert re.fullmatch(r"laicai-process-smoke-owner:[a-f0-9]{32}", identity["marker"])
    assert identity["marker"] != original_identity["marker"]
    assert entry["arguments"] == [
        str(api.PYTHON),
        "-m",
        "pytest",
        "backend/tests/test_dataset_preparation_pg.py::" + EMPTY_CASE,
        "-q",
        "--tb=no",
        "--junitxml=" + str(output / "empty-pg-junit.xml"),
    ]
    assert entry["process_identity"]["pid"] == entry["pid"]
    assert entry["process_identity"]["witness"] == "original_windows_process_handle"
    return {
        "identity": identity,
        "junit_sha256": sha(raw(output / "empty-pg-junit.xml")),
        "original_exit_code": 0,
        "kind": "normal_ASGI_owned_PG_no_listener_no_worker",
        "cleanup_confirmed": True,
    }


def run_empty_pg(output, original_identity, deadline):
    assert deadline - time.monotonic() >= 35
    environment = RedactedEnvironment(
        {
            key: value
            for key, value in os.environ.items()
            if key.upper()
            in {
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "LOCALAPPDATA",
                "APPDATA",
                "USERPROFILE",
                "PATH",
            }
        }
    )
    environment.update(dict.fromkeys((*FLAGS, "LAICAI_DATASET_PREPARATION_PG_ACCEPTANCE"), "1"))
    environment["LAICAI_RELEASE_RESULTS_TEST_ADMIN_URL"] = os.environ[
        "LAICAI_RELEASE_RESULTS_TEST_ADMIN_URL"
    ]
    environment["PYTHONPATH"] = str(ROOT / "backend/src")
    arguments = [
        str(api.PYTHON),
        "-m",
        "pytest",
        "backend/tests/test_dataset_preparation_pg.py::" + EMPTY_CASE,
        "-q",
        "--tb=no",
        "--junitxml=" + str(output / "empty-pg-junit.xml"),
    ]
    process, proof = api.spawn(output, "empty-pg-child", arguments, environment, deadline=deadline)
    proof["contract"] = "reviewed-dataset-preparation-original-child/v1"
    entry = api.finish_child(output, process, proof, deadline=deadline, seconds=30)
    return entry, validate_empty_pg(output, entry, original_identity)


def exercise(owned, output, receipt, deadline):
    assert owned.outcome_unconfirmed is True and all(
        getattr(owned.settings, key) is False for key in GATES
    )
    assert api.identity(owned.engine) == owned.identity and not control._listeners(PORT)
    receipt.update(
        identity=owned.identity,
        schema_revision=originals.HEAD,
        api_port=PORT,
        scope={
            "real_h1_originals": True,
            "normal_api": True,
            "persistent_research_worker": True,
            "four_width_built_ui": True,
            "actual_no_input": False,
            "scanner_exact_cross_cycle_interval": False,
            "source_io": False,
            "simulation": False,
        },
    )
    value = originals.load_originals(ROOT)
    receipt["originals"] = value.descriptor()
    receipt["copy_stdout"] = blob(output, "original-market-copy.stdout.bin", value.copy_stdout)
    receipt["publication"] = originals.seed_original_market(owned, value)
    release = create_release(owned)
    receipt["release"] = release
    save(output, "release-original.json", release)
    before = snapshots.capture(owned.engine)
    save(output, "database-before.json", before)
    assets = browser.asset_manifest()
    save(output, "asset-before.json", assets)
    environment = api.environment(owned.settings)
    environment["LAICAI_STATIC_DIR"] = str(ROOT / "frontend/dist")
    phase, server, launcher = api._normal_start(
        owned, output, "dataset-api", environment, deadline, port=PORT
    )
    receipt["api"] = phase
    worker_phase = worker_process = worker_launcher = None
    entries = []
    try:
        public_release = http(output, entries, "/api/v1/strategies/releases/" + release["id"])
        assert public_release == release
        prepared = http(
            output, entries, "/api/v1/backtests/dataset-preparation?release_id=" + release["id"]
        )
        assert prepared["state"] == "ready" and prepared["candidate"]["basis"]["bar_count"] == 116
        receipt["preview"] = prepared
        save(
            output,
            "browser-manifest.json",
            {
                "contract": "reviewed-dataset-preparation-live-browser/v1",
                "schema_revision": originals.HEAD,
                "origin": ORIGIN,
                "created_at": now(),
                "release": release,
                "preview": prepared,
                "identity": owned.identity,
            },
        )
        worker_phase, worker_process, worker_launcher = worker.start(
            owned, output, "dataset-worker", api.environment(owned.settings), deadline
        )
        receipt["worker"] = worker_phase
        worker_phase["first_cycle"] = first_scan(
            owned, worker_phase["ready"], release["id"], deadline
        )
        receipt["browser"] = run_browser(output / "ui", output / "browser-manifest.json", deadline)
        stop = worker.child(
            output,
            "dataset-worker-stop",
            worker.stop_cli(worker_phase["ready"]["control_directory"], 10),
            api.environment(owned.settings),
            deadline=deadline,
            seconds=11,
        )
        worker_phase["children"].append(stop)
        assert stop["exit_code"] == 0 and stop["stderr"]["bytes"] == 0
        finish_worker(
            owned, output, worker_phase, worker_process, worker_launcher, deadline, release["id"]
        )
        finished = snapshots.capture(owned.engine)
        receipt["database_proof"] = validate_database(
            before, finished, release["id"], prepared["dataset_id"]
        )
        assert set(receipt["browser"]["run_ids"]) == set(receipt["database_proof"]["run_ids"])
        assert set(receipt["browser"]["report_ids"]) == set(receipt["database_proof"]["report_ids"])
        assert receipt["browser"]["dataset_id"] == prepared["dataset_id"]
        save(output, "database-after.json", finished)
        for report_id in receipt["database_proof"]["report_ids"]:
            for extension in ("json", "csv"):
                value = http(
                    output,
                    entries,
                    f"/api/v1/backtests/reports/{report_id}/export?format={extension}",
                    expected=403,
                )
                assert value["detail"]["code"] == "DERIVED_EXPORT_NOT_ALLOWED"
        assert snapshots.capture(owned.engine) == finished
        finish_api(owned, output, phase, server, launcher, deadline)
        assert snapshots.capture(owned.engine) == finished
        assert browser.asset_manifest() == assets
        save(output, "asset-after.json", assets)
        save(output, "http-originals.json", entries)
        child, proof = run_empty_pg(output, owned.identity, deadline)
        receipt["empty_pg_child"], receipt["empty_pg_proof"] = child, proof
        receipt["scope"].update(actual_no_input_pg_asgi=True, normal_tcp_no_input=False)
        assert (
            api.identity(owned.engine) == owned.identity
            and snapshots.capture(owned.engine) == finished
        )
    finally:
        if worker_process is not None:
            worker_process.close()
        if worker_launcher is not None:
            worker_launcher.close()
        server.close()
        launcher.close()


def validate_lifecycle_log(body, kind):
    """Validate retained safe logs; HTTP bytes and native exits are separate witnesses."""
    assert type(body) is bytes and kind in {"server", "worker"}
    lifecycle = []
    for line in body.splitlines():
        event = originals.strict_json(line)
        assert type(event) is dict and {"time", "level", "event"} <= set(event)
        assert type(event["time"]) is str
        clock = datetime.fromisoformat(event["time"])
        assert clock.utcoffset() == timedelta(0)
        assert clock.isoformat(timespec="milliseconds") == event["time"]
        name = event["event"]
        if name == "process_diagnostic":
            assert set(event) == {"time", "level", "event"}
            assert event["level"] in {"DEBUG", "INFO", "WARNING"}
        elif name == "http_completed":
            assert kind == "server"
            assert set(event) == {"time", "level", "event", "method", "request_id", "status"}
            assert event["level"] == "INFO" and event["method"] in {"GET", "POST", "HEAD"}
            assert type(event["status"]) is int and event["status"] in {200, 403}
            assert type(event["request_id"]) is str
            assert re.fullmatch(r"[0-9a-f]{32}", event["request_id"]) is not None
        else:
            assert set(event) == {"time", "level", "event"}
            assert name in {kind + "_started", kind + "_stopped"} and event["level"] == "INFO"
            lifecycle.append(name)
    assert lifecycle == [kind + "_started", kind + "_stopped"]


def revalidate(output, *, receipt_name="receipt.json"):
    from dataset_preparation_browser import verify_browser

    output = Path(output).resolve(strict=True)
    receipt = read(output / receipt_name)
    assert receipt["contract"] == CONTRACT and receipt["status"] == "passed"
    assert receipt["api_port"] == PORT and receipt["schema_revision"] == originals.HEAD
    stdout = reopen(output, receipt["copy_stdout"])
    batch, _instrument = originals.admitted_batch(stdout)
    value = originals.validate_originals(
        originals.Originals(originals.ARCHIVE_BYTES, originals.ARCHIVE_SHA256, stdout, batch)
    )
    assert value.descriptor() == receipt["originals"]
    assert {key: receipt["publication"][key] for key in receipt["originals"]} == receipt[
        "originals"
    ]
    assert receipt["publication"]["kind"] == "backfill"
    assert receipt["publication"]["new_observation_id"] != originals.OBSERVATION_ID
    assert read(output / "release-original.json") == receipt["release"]
    assert read(output / "asset-before.json") == read(output / "asset-after.json")
    before, after = read(output / "database-before.json"), read(output / "database-after.json")
    observations = [json.loads(row) for row in before["tables"]["observations"]]
    assert len(observations) == 1
    observation = observations[0]
    assert observation["id"] == receipt["publication"]["new_observation_id"]
    assert observation["run_id"] == receipt["publication"]["new_run_id"]
    assert observation["kind"] == "backfill" and observation["sequence"] == 1
    assert datetime.fromisoformat(observation["observed_at"]) == datetime.fromisoformat(
        receipt["publication"]["new_observed_at"]
    )
    assert (
        validate_database(before, after, receipt["release"]["id"], receipt["preview"]["dataset_id"])
        == receipt["database_proof"]
    )
    execution = read(output / "browser-execution.json")
    assert (
        type(execution["exit_code"]) is int
        and execution["exit_code"] == 0
        and execution["descendants_confirmed"] is True
    )
    assert verify_browser(output / "ui", output / "browser-manifest.json") == receipt["browser"]
    assert set(receipt["browser"]["run_ids"]) == set(receipt["database_proof"]["run_ids"])
    assert set(receipt["browser"]["report_ids"]) == set(receipt["database_proof"]["report_ids"])
    assert receipt["browser"]["dataset_id"] == receipt["database_proof"]["dataset_id"]
    manifest = read(output / "browser-manifest.json")
    assert manifest["release"] == receipt["release"] and manifest["preview"] == receipt["preview"]
    assert manifest["identity"] == receipt["identity"] and manifest["origin"] == ORIGIN
    for label, phase, module, objects in (
        ("dataset-worker", receipt["worker"], worker_control, ("worker", "launcher")),
        ("dataset-api", receipt["api"], control, ("server", "launcher")),
    ):
        assert read(output / (label + ".json")) == phase
        ready = phase["ready"]
        assert read(output / (label + "-ready-original.json")) == ready
        folder, launch, digest = module._launch(ready["control_directory"], indexed=False)
        admitted, ready_hash = module._ready(folder, launch, digest)
        result, result_hash = module._result(folder, launch, digest, admitted, ready_hash)
        assert admitted == ready
        assert phase["native_exit"]["witness"] == "independently_held_windows_native_handles"
        assert [child["name"] for child in phase["children"]] == [label + "-start", label + "-stop"]
        start, stop = phase["children"]
        assert ready["launcher"]["parent_pid"] == start["pid"]
        assert (
            int(start["process_identity"]["created_at_ticks"])
            <= ready["launcher"]["created_at_ticks"]
        )
        for kind in objects:
            assert (
                phase["native_exit"][kind] == ready[kind]
                and phase["native_exit"][kind + "_exit_code"] == 0
            )
        for child in phase["children"]:
            assert (
                type(child["exit_code"]) is int
                and child["exit_code"] == 0
                and child["exit_confirmed"] is True
            )
            assert child["process_identity"]["pid"] == child["pid"]
            assert child["process_identity"]["witness"] == "original_windows_process_handle"
            assert read(output / (child["name"] + ".json")) == child
            api.reopen(output, child["stdout"])
            assert api.reopen(output, child["stderr"]) == b""
        for name, entry in phase["controls"].items():
            body = raw(folder / name)
            assert entry == {"file": str(folder / name), "bytes": len(body), "sha256": sha(body)}
        completed = read(folder / "completed.json")
        assert completed == (
            module._completion(folder, launch, result_hash)
            if module is worker_control
            else module._completed(folder, launch, result_hash, 0, 0)
        )
        assert (
            originals.strict_json(api.reopen(output, phase["children"][-1]["stdout"])) == completed
        )
        assert set(phase["controls"]) == set(api.CONTROL_FILES)
        if module is worker_control:
            assert stop["arguments"] == worker.stop_cli(ready["control_directory"], 10)
            first, _returned = scan_state(phase["first_cycle"], ready, receipt["release"]["id"])
            final, _finished = scan_state(phase["database_after"], ready, receipt["release"]["id"])
            assert first.cycle == 1 and final.cycle >= first.cycle
            assert final.started_at >= first.started_at
        else:
            assert stop["arguments"] == api.cli(10, port=PORT)
            assert phase["result"] == result
            assert [(entry["url"], entry["status"]) for entry in phase["http"]] == [
                (ORIGIN + path, 200)
                for path in ("/api/v1/runtime", "/api/v1/ready", "/api/v1/watchlist")
            ]
            for entry in phase["http"]:
                body = api.reopen(output, entry["body"])
                assert api.read(output / (Path(entry["body"]["file"]).stem + ".json")) == entry
                data = originals.strict_json(body)
                headers = {key.lower(): item for key, item in entry["headers"]}
                assert entry["method"] == "GET" and len(headers) == len(entry["headers"])
                assert headers["content-type"].split(";")[0] == "application/json"
                if entry["url"].endswith("/runtime"):
                    assert data == ready["runtime"] and headers["cache-control"] == "no-store"
                elif entry["url"].endswith("/watchlist"):
                    assert (
                        data == {"items": [], "total": 0} and headers["cache-control"] == "no-store"
                    )
                else:
                    assert data["database"]["status"] == "ready"
        for entry in phase["logs"].values():
            reopen(output, entry)
        assert reopen(output, phase["logs"]["stdout"]) == b""
        prefix = "worker" if module is worker_control else "server"
        validate_lifecycle_log(reopen(output, phase["logs"]["stderr"]), prefix)
    entries = read(output / "http-originals.json")
    assert len(entries) == 10
    expected = [
        "/api/v1/strategies/releases/" + receipt["release"]["id"],
        "/api/v1/backtests/dataset-preparation?release_id=" + receipt["release"]["id"],
        *[
            f"/api/v1/backtests/reports/{identifier}/export?format={extension}"
            for identifier in receipt["database_proof"]["report_ids"]
            for extension in ("json", "csv")
        ],
    ]
    for index, entry in enumerate(entries):
        assert read(output / f"http-{index:03d}.json") == entry
        value = originals.strict_json(reopen(output, entry["body"]))
        assert entry["url"] == ORIGIN + expected[index] and entry["method"] == "GET"
        headers = {key.lower(): item for key, item in entry["headers"]}
        assert (
            len(headers) == len(entry["headers"])
            and headers["content-type"].split(";")[0] == "application/json"
        )
        assert headers["cache-control"] == "no-store"
        if index >= 2:
            assert (
                entry["status"] == 403 and value["detail"]["code"] == "DERIVED_EXPORT_NOT_ALLOWED"
            )
            assert (
                "content-disposition" not in headers
                and headers["x-content-type-options"] == "nosniff"
            )
        else:
            assert entry["status"] == 200 and value == (
                receipt["release"] if index == 0 else receipt["preview"]
            )
    assert (
        validate_empty_pg(output, receipt["empty_pg_child"], receipt["identity"])
        == receipt["empty_pg_proof"]
    )
    assert (
        receipt["scope"]["actual_no_input_pg_asgi"] is True
        and receipt["scope"]["normal_tcp_no_input"] is False
    )
    return receipt["identity"]
