"""Opt-in normal8046 API -> real built browser, without Worker/source IO."""

import base64
import hashlib
import json
import os
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import current_api_monitor_acceptance as resources
import current_api_monitor_browser as browser
import current_worker_restore_checks as catalog
import pytest
import strategy_overview_service_support as support
from process_database_support import isolated_process_database
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.tasks import create_task_app

ROOT = Path(__file__).resolve().parents[2]
ADMIN = "LAICAI_STRATEGY_OVERVIEW_LIVE_TEST_ADMIN_URL"
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(flag) != "1" for flag in support.FLAGS),
        reason="Explicit normal strategy-overview service and owned TEST flags required",
    ),
]
PRESERVE = support.PRESERVE | resources.PRESERVE_ERRORS


def _settings():
    if any(os.environ.get(flag) != "1" for flag in support.FLAGS):
        raise support.ServiceRejected("OPT_IN_REQUIRED")
    try:
        url = make_url(os.environ.get(ADMIN, ""))
    except Exception:
        raise support.ServiceRejected("ADMIN_INVALID") from None
    if (
        (url.drivername, url.host, url.port, url.username, url.database)
        != (
            "postgresql+psycopg",
            "127.0.0.1",
            15432,
            "laicai",
            "laicai_test_strategy_overview_live_admin",
        )
        or not url.password
        or url.query
        or any(key.upper().startswith("PG") for key in os.environ)
    ):
        raise support.ServiceRejected("ADMIN_INVALID")
    return Settings(
        database_url=SecretStr(os.environ[ADMIN]),
        static_dir=None,
        market_collection_enabled=False,
        fund_distributions_enabled=False,
        fund_profiles_enabled=False,
        fund_cash_sources_enabled=False,
        stock_profiles_enabled=False,
        stock_daily_display_enabled=False,
        incident_monitor_enabled=False,
        db_connect_timeout=3,
    )


def _catalog(engine):
    value = catalog.snapshot(engine)
    guard = value["protection_and_sequences"]
    if (
        guard["schema_revision"],
        guard["table_count"],
        guard["triggers"]["count"],
        guard["sequences"]["count"],
    ) != (support.HEAD, 69, 106, 13):
        raise support.ServiceRejected("SCHEMA_INVALID")
    return value


def _json_value(value):
    # JSON.parse may serialize 1.0 as 1. Keep that legitimate JSON-number
    # normalization separate from bool/int identity (true must never equal 1).
    if type(value) is float and value.is_integer():
        return int(value)
    if type(value) is list:
        return [_json_value(item) for item in value]
    if type(value) is dict:
        return {key: _json_value(item) for key, item in value.items()}
    return value


def _http_originals(http, lower, upper):
    total = 0
    for item in http["responses"]:
        if set(item) != {"path", "query", "status", "received_at", "sha256", "raw_base64", "body"}:
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        if not lower <= support.files.utc(item["received_at"]) <= upper:
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        raw = base64.b64decode(item["raw_base64"], validate=True)
        total += len(raw)
        if (
            total > support.MAX_HTTP
            or base64.b64encode(raw).decode() != item["raw_base64"]
            or hashlib.sha256(raw).hexdigest() != item["sha256"]
        ):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        decoded = support.files.strict_json(raw)
        if json.dumps(_json_value(decoded), sort_keys=True) != json.dumps(
            _json_value(item["body"]), sort_keys=True
        ):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")


def _browser_proof(output, manifest, manifest_hash, restarted):
    results = support.files.strict_json(
        support.files.read_bounded(output / "results.json", 4 * 1024 * 1024)
    )
    if (
        results["stats"]["expected"] != 4
        or results.get("errors") != []
        or any(results["stats"][key] != 0 for key in ("unexpected", "flaky", "skipped"))
    ):
        raise support.ServiceRejected("BROWSER_RESULTS_INVALID")
    tests = browser._tests(results.get("suites", []))
    names = []
    for test in tests:
        attempts = test.get("results")
        if (
            test.get("projectName") not in support.PROJECTS
            or test.get("expectedStatus") != "passed"
            or test.get("status") != "expected"
            or type(attempts) is not list
            or len(attempts) != 1
            or attempts[0].get("status") != "passed"
            or attempts[0].get("errors") != []
            or type(attempts[0].get("retry")) is not int
            or attempts[0]["retry"] != 0
        ):
            raise support.ServiceRejected("BROWSER_RESULTS_INVALID")
        names.append(test["projectName"])
    if len(names) != 4 or set(names) != support.PROJECTS:
        raise support.ServiceRejected("BROWSER_RESULTS_INVALID")
    if browser.asset_manifest() != manifest["assets"]:
        raise support.ServiceRejected("BROWSER_PROOF_INVALID")
    proofs = list((output / "browser").glob("*/strategy-overview-service-proof.json"))
    if len(proofs) != 4:
        raise support.ServiceRejected("BROWSER_PROOF_INVALID")
    projects = set()
    for path in proofs:
        value = support.files.strict_json(support.files.read_bounded(path, support.MAX_HTTP))
        projects.add(value["project"])
        if (
            set(value)
            != {
                "contract",
                "project",
                "manifest_sha256",
                "initial_runtime",
                "restarted_runtime",
                "started_at",
                "finished_at",
                "browser_version",
                "viewport",
                "assets",
                "http_sha256",
                "screenshots",
                "layout",
                "stages",
                "rejected",
                "page_errors",
                "write_requests",
                "dirty_same_node",
                "no_clock_patch",
            }
            or value["project"] not in support.PROJECTS
            or value["contract"] != "strategy-overview-live-proof/v1"
            or value["manifest_sha256"] != manifest_hash
            or value["initial_runtime"] != manifest["runtime"]
            or value["restarted_runtime"] != restarted
            or value["write_requests"] != []
            or value["rejected"] != []
            or value["page_errors"] != []
            or value["dirty_same_node"] is not True
            or value["no_clock_patch"] is not True
        ):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        viewport = browser.PROJECTS[value["project"]]
        if value["viewport"] != dict(zip(("width", "height"), viewport, strict=True)):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        lower, upper = map(support.files.utc, (value["started_at"], value["finished_at"]))
        stages = value["stages"]
        if set(stages) != {
            "started",
            "ready",
            "stopped",
            "offline_attempt",
            "offline",
            "recovered",
        }:
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        timeline = [
            support.files.utc(stages[key])
            for key in ("started", "ready", "stopped", "offline_attempt", "offline", "recovered")
        ]
        if (
            not lower <= min(timeline) <= max(timeline) <= upper
            or timeline != sorted(timeline)
            or not timedelta(0) <= upper - lower <= timedelta(seconds=95)
        ):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        stopped = support.files.strict_json(
            support.files.read_bounded(output / "server-stopped.json", 8192)
        )
        if (
            stages["stopped"] != stopped["stopped_at"]
            or support.files.utc(restarted["started_at"]) < timeline[2]
        ):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        for phase in ("ready", "offline"):
            control = support.files.strict_json(
                support.files.read_bounded(
                    output / f"browser-{phase}-{value['project']}.json", 8192
                )
            )
            if control != {
                "contract": support.CONTROL,
                "phase": phase,
                "nonce": manifest["control_nonce"],
                "manifest_sha256": manifest_hash,
                "project": value["project"],
            }:
                raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        if set(value["screenshots"]) != {
            "normal.png",
            "details.png",
            "offline.png",
            "recovered.png",
        } or set(value["layout"]) != {"normal", "details", "offline", "recovered"}:
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        for name, expected in value["screenshots"].items():
            raw = support.files.read_bounded(path.parent / name, support.MAX_HTTP)
            if (
                not raw.startswith(b"\x89PNG\r\n\x1a\n")
                or hashlib.sha256(raw).hexdigest() != expected
            ):
                raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        for layout in value["layout"].values():
            if (
                set(layout) != {"client_width", "scroll_width", "bad"}
                or type(layout["client_width"]) is not int
                or not 0 < layout["client_width"] <= viewport[0]
                or type(layout["scroll_width"]) is not int
                or layout["scroll_width"] > layout["client_width"] + 1
                or layout["bad"] != []
            ):
                raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        assets = value["assets"]
        if (
            not assets
            or "index.html" not in assets
            or not any(key.endswith(".js") for key in assets)
            or not any(key.endswith(".css") for key in assets)
            or any(manifest["assets"].get(key) != digest for key, digest in assets.items())
        ):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        raw_http = support.files.read_bounded(path.parent / "http-proof.json", support.MAX_HTTP)
        if hashlib.sha256(raw_http).hexdigest() != value["http_sha256"]:
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        http = support.files.strict_json(raw_http)
        if (
            set(http) != {"contract", "calls", "responses"}
            or http["contract"] != "strategy-overview-live-http/v1"
        ):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        _http_originals(http, lower, upper)
        for call in http["calls"]:
            if (
                set(call)
                != {"method", "path", "query", "started_at", "finished_at", "status", "failed"}
                or type(call["failed"]) is not bool
                or not lower <= support.files.utc(call["started_at"]) <= upper
            ):
                raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        if not http["calls"] or any(call.get("method") != "GET" for call in http["calls"]):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        if not any(
            call["path"] == "/api/v1/strategies/overview"
            and call["failed"] is True
            and support.files.utc(call["started_at"]) >= timeline[3]
            for call in http["calls"]
        ):
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
        runtime_bodies = [
            item["body"]
            for item in http["responses"]
            if item["path"] == "/api/v1/runtime" and item["status"] == 200
        ]
        if manifest["runtime"] not in runtime_bodies or restarted not in runtime_bodies:
            raise support.ServiceRejected("BROWSER_PROOF_INVALID")
    if projects != support.PROJECTS:
        raise support.ServiceRejected("BROWSER_PROOF_INVALID")
    return {"status": "passed", "projects": sorted(projects), "descendants_confirmed": True}


def _exercise(lease, output, receipt):
    from strategy_overview_live_fixtures import prepare

    engine = task = current = None
    current_label = None
    launched = False
    future = thread = None
    deadline = before = None
    primary, cleanup = None, []
    environment = support.environment(lease)
    try:
        engine = create_database_engine(lease.settings)
        receipt["identity"] = resources.identity(engine)
        task = create_task_app(lease.settings, synchronous=True)
        fixture = prepare(engine, task.tasks["research.observe_registered"])
        support.save(output, "private-prepared.json", fixture)
        task.connector.close()
        task = None
        resources.quiesce(engine)
        before = _catalog(engine)
        support.save(output, "catalog-before.json", before)
        support.require_port_free(environment)
        launched = True
        current_label = "first"
        current, initial = support.start(output, lease, environment, receipt, label="first")
        overview, http, raw = support.get(
            "/api/v1/strategies/overview?scope=fixture&include_archived=true"
        )
        support.save_bytes(output, "public-overview.json", raw)
        receipt["overview_http"] = http
        editor, _, raw_editor = support.get("/api/v1/strategies/drafts/" + fixture["editor"]["id"])
        if editor != fixture["editor"]:
            raise support.ServiceRejected("EDITOR_MISMATCH")
        support.save_bytes(output, "public-editor.json", raw_editor)
        manifest = support.build_manifest(initial, browser.asset_manifest(), overview, fixture)
        manifest_path = output / "browser-manifest.json"
        manifest_hash = support.save(output, manifest_path.name, manifest)
        receipt["manifest_sha256"] = manifest_hash
        future, thread, deadline = support.launch_browser(output, manifest_path, manifest_hash)
        support.wait_projects(
            output, "ready", manifest_hash, manifest["control_nonce"], future, deadline
        )
        support.stop(current, environment)
        current, launched = None, False
        receipt["first"]["stop_confirmed"] = True
        receipt["first"]["logs"] = support.seal_logs(output, "first-stopped")
        support.control(output, "stopped", manifest_hash, manifest["control_nonce"])
        support.wait_projects(
            output, "offline", manifest_hash, manifest["control_nonce"], future, deadline
        )
        support.require_port_free(environment)
        launched = True
        current_label = "restart"
        current, restarted = support.start(output, lease, environment, receipt, label="restart")
        if (
            any(
                initial[key] != restarted[key]
                for key in ("schema_revision", "source_fingerprint", "database_target_fingerprint")
            )
            or initial["api_instance_id"] == restarted["api_instance_id"]
        ):
            raise support.ServiceRejected("RESTART_IDENTITY_MISMATCH")
        support.control(
            output, "restarted", manifest_hash, manifest["control_nonce"], runtime=restarted
        )
        support.finish_browser(future, thread, deadline)
        receipt["browser"] = _browser_proof(output, manifest, manifest_hash, restarted)
    except BaseException as error:
        primary = error
    finally:
        if current is not None:
            try:
                support.stop(current, environment)
                current, launched = None, False
                receipt.setdefault(current_label, {})["stop_confirmed"] = True
                receipt["final_api_stopped_at"] = support.now()
                receipt["final_api_logs"] = support.seal_logs(output, "final-stopped")
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
        elif launched:
            cleanup.append(support.OutcomeUnconfirmed())
        if future is not None and thread is not None:
            try:
                support.finish_browser(future, thread, deadline)
            except BaseException as error:
                cleanup.append(error)
        if task is not None:
            try:
                task.connector.close()
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
        if engine is not None:
            try:
                resources.quiesce(engine)
                after = _catalog(engine)
                support.save(output, "catalog-after.json", after)
                if before is not None and after != before:
                    raise support.ServiceRejected("DATABASE_CHANGED")
                receipt["all_tables_protection_and_sequences_unchanged"] = before is not None
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
            try:
                engine.dispose()
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
        outcome = support.final_failure(primary, cleanup)
        if outcome is not None:
            if support.unknown(outcome) or resources.preserved(outcome):
                outcome = support.OutcomeUnconfirmed()
            raise outcome from None


def test_normal_service_real_http_four_widths_disconnect_and_same_database_restart():
    if os.name != "nt" or not shutil.which("pwsh"):
        raise support.ServiceRejected("PLATFORM_REQUIRED")
    settings = _settings()
    support.require_port_free(
        support.RedactedEnvironment(
            {key: value for key, value in os.environ.items() if key.upper() in support.OS_KEYS}
        )
    )
    output = (
        ROOT
        / "artifacts"
        / (
            "strategy-overview-service-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-")
            + uuid4().hex
        )
    )
    output.mkdir()
    receipt = {
        "contract": "strategy-overview-service-acceptance/v1",
        "status": "not_completed",
        "started_at": support.now(),
        "browser": {"status": "not_run"},
    }
    try:
        with isolated_process_database(settings, preserve_on_error_codes=PRESERVE) as lease:
            _exercise(lease, output, receipt)
        receipt.update(status="passed", owned_database_cleaned=True, finished_at=support.now())
    except BaseException as error:
        receipt.update(
            status="unconfirmed" if support.unknown(error) else "failed", finished_at=support.now()
        )
        receipt["reason_code"] = support.safe_reason(error)
        raise
    finally:
        support.save(output, "receipt.json", receipt)
