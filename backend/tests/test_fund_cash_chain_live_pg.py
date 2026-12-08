"""Opt-in normal cash-source Workers -> current TCP API -> built four-width UI.

Only a newly owned database is writable. Source clocks and current prices are
not changed to obtain a ready yield. Import/default collection performs no IO.
"""

import http.client
import os
import re
import shutil
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

import current_api_monitor_acceptance as resources
import current_api_monitor_browser as process_tree
import current_api_monitor_process as files
import pytest
import test_stock_daily_live_pg as catalog_tools
from fund_cash_chain_checks import (
    PRESERVE,
    OutcomeUnconfirmed,
    current_catalog,
    ready_yield,
    source_delta,
    source_rows,
    worker_metadata,
    worker_sequence_delta,
)
from process_database_support import RedactedEnvironment, isolated_process_database
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from test_fund_cash_yield_live_pg import _normal_quote
from test_runtime_startup_pg import (
    CleanupUnconfirmed,
    _anchor,
    _get,
    _powershell,
    _quote,
    _stop_owned,
)
from test_task_source_capture_pg import _safe_pg

from laicai.market.fund_cash_refresh_contract import KEYS, RefreshStatusV2, decode_record
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.runtime_identity import expected_identity

ROOT = Path(__file__).resolve().parents[2]
FLAGS = ("LAICAI_FUND_CASH_CHAIN_LIVE", "LAICAI_E2E_DATABASE_ISOLATED")
READY_FLAG = "LAICAI_FUND_CASH_CHAIN_REQUIRE_READY"
ADMIN = "LAICAI_FUND_CASH_CHAIN_TEST_ADMIN_URL"
ORIGIN = "http://127.0.0.1:8045"
BASE = "/api/v1/instruments/XSHG:510300"
RETAIN = (
    PRESERVE
    | process_tree.PRESERVE_ERRORS
    | resources.PRESERVE_ERRORS
    | frozenset({CleanupUnconfirmed.code})
)
GATES = catalog_tools.GATES
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        any(os.environ.get(key) != "1" for key in FLAGS),
        reason="Explicit normal fund cash source chain and owned TEST isolation required",
    ),
]


def _now():
    return datetime.now(UTC).isoformat()


def _save(output, name, value, cap=4 * 1024 * 1024):
    return files.write_new(output / name, value, cap=cap)


def _settings():
    value = os.environ.get(ADMIN, "")
    try:
        url = make_url(value)
        valid = (
            url.drivername == "postgresql+psycopg"
            and (url.host, url.port, url.username, url.database)
            == ("127.0.0.1", 15432, "laicai", "laicai_test_fund_cash_chain_admin")
            and bool(url.password)
            and not url.query
        )
    except Exception:
        valid = False
    if not valid:
        pytest.fail("FUND_CASH_CHAIN_ADMIN_INVALID", pytrace=False)
    return Settings(database_url=SecretStr(value), static_dir=None)


def _environment(lease, output):
    result = catalog_tools._environment(lease)
    result["LAICAI_STOCK_DAILY_DISPLAY_ENABLED"] = "0"
    result["LAICAI_FUND_CASH_SOURCES_ENABLED"] = "1"
    result["LAICAI_FUND_CASH_GUARD_DIR"] = str(output / "guards")
    return result


def _retained(error):
    pending, seen = [error], set()
    while pending:
        item = pending.pop()
        if id(item) in seen or len(seen) >= 64:
            return True
        seen.add(id(item))
        code = vars(item).get("code")
        if type(code) is str and code in RETAIN:
            return True
        if isinstance(item, BaseExceptionGroup):
            pending.extend(item.exceptions)
        pending.extend(value for value in (item.__cause__, item.__context__) if value is not None)
    return False


class CollectionOutcome:
    """Each new source owner invalidates the previous owner's completion proof."""

    def __init__(self):
        self.started = self.confirmed = False

    def begin(self):
        self.started, self.confirmed = True, False

    def confirm(self):
        self.confirmed = True

    def preserve(self, error):
        return _retained(error) or (self.started and not self.confirmed)


def _run_worker(output, environment, evidence, *, label, timeout):
    caps = {"first": 65, "not-due-restart": 25}
    assert label in caps and 5 < timeout <= caps[label]
    assert all(
        environment.get(key) == ("1" if key == "LAICAI_FUND_CASH_SOURCES_ENABLED" else "0")
        for key in GATES
    )
    env = environment.copy()
    env["PYTHONPATH"] = str(ROOT / "backend/src")
    env.pop("LAICAI_STATIC_DIR", None)
    command = [
        str(ROOT / "backend/.venv/Scripts/python.exe"),
        "-m",
        "laicai.worker",
        "--once",
        "--research-only",
    ]
    original, observed = process_tree._spawn_suspended, []

    def observe(command, environment):
        child = original(command, environment)
        observed.append(child.pid)
        return child

    log = output / f"worker-{label}.log"
    evidence.update(label=label, started_at=_now(), timeout_seconds=timeout, status="not_completed")
    try:
        with patch.object(process_tree, "_spawn_suspended", observe):
            code = process_tree._execute(command, env, log, timeout)
        assert code == 0 and len(observed) == 1
        raw = files.read_bounded(log, process_tree.MAX_LOG)
        evidence.update(
            status="exited",
            finished_at=_now(),
            runner_exit_code=code,
            direct_child_pid=observed[0],
            runner_exit_confirmed=True,
            descendants_confirmed=True,
            log_sha256=files.digest_bytes(raw),
        )
    except BaseException:
        evidence.update(status="unconfirmed", finished_at=_now(), direct_child_pids=observed)
        raise OutcomeUnconfirmed() from None
    finally:
        try:
            _save(output, f"worker-{label}-process.json", evidence)
        except BaseException:
            raise OutcomeUnconfirmed() from None


def _http(output, leaf, path):
    assert path.startswith(BASE + "/") and "#" not in path
    started = _now()
    connection = http.client.HTTPConnection("127.0.0.1", 8045, timeout=5)
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        raw = response.read(2 * 1024 * 1024 + 1)
        assert len(raw) <= 2 * 1024 * 1024
        with (output / leaf).open("xb") as stream:
            assert stream.write(raw) == len(raw)
        evidence = {
            "path": path,
            "started_at": started,
            "finished_at": _now(),
            "status": response.status,
            "cache_control": response.getheader("Cache-Control"),
            "capture": "actual_body_hashed",
            "sha256": files.digest_bytes(raw),
            "body_file": leaf,
        }
        _save(output, leaf + ".http.json", evidence)
        assert response.status == 200 and evidence["cache_control"] == "no-store"
        return files.strict_json(raw), evidence
    finally:
        connection.close()


def _refresh(value, original, evidence):
    parsed = RefreshStatusV2.model_validate(value)
    previous = RefreshStatusV2.model_validate(original)
    assert parsed.state == "scheduled" and parsed.collection_enabled is True
    assert parsed.outcome == "published" and parsed.consecutive_failures == 0
    assert parsed.current_attempt_id == previous.current_attempt_id is not None
    assert parsed.recovery is previous.recovery is None
    assert (
        files.utc(evidence["started_at"]) <= parsed.checked_at <= files.utc(evidence["finished_at"])
    )
    assert {
        key: item for key, item in value.items() if key not in {"checked_at", "expires_at"}
    } == {key: item for key, item in original.items() if key not in {"checked_at", "expires_at"}}


def _start_api(output, environment, lease, receipt):
    started = datetime.now(UTC)
    result = _powershell(f"& {_quote(ROOT / 'scripts/start-backend.ps1')} -Port 8045", environment)
    finished = datetime.now(UTC)
    receipt["startup_exit_code"] = result.returncode
    receipt["startup_diagnostic"] = catalog_tools._startup_diagnostic(result)
    assert result.returncode == 0, "FUND_CASH_CHAIN_STARTUP_FAILED"
    pids = re.findall(
        r"^Backend ready with the current runtime: http://127\.0\.0\.1:8045 "
        r"\(PID ([1-9][0-9]*)\)\r?$",
        result.stdout,
        re.MULTILINE,
    )
    assert len(pids) == 1, "FUND_CASH_CHAIN_NEW_API_REQUIRED"
    anchor = _anchor(environment)
    _save(output, "candidate-process-anchor.json", anchor)
    assert anchor["root_pid"] == int(pids[0])
    epoch = datetime(1, 1, 1, tzinfo=UTC)
    bounds = []
    for stamp in (started, finished):
        delta = stamp - epoch
        bounds.append(((delta.days * 86400 + delta.seconds) * 1_000_000 + delta.microseconds) * 10)
    assert bounds[0] <= anchor["root_created_at"] <= bounds[1]
    runtime, ready = _get("runtime"), _get("ready")
    expected = expected_identity(lease.settings).model_dump()
    assert all(
        runtime[key] == expected[key]
        for key in ("schema_revision", "source_fingerprint", "database_target_fingerprint")
    )
    assert runtime["schema_revision"] == "0046_forward_simulation"
    assert ready["database"]["status"] == "ready"
    assert ready["collection_enabled"] is ready["simulation_enabled"] is False
    assert _get("runtime") == runtime and _anchor(environment) == anchor
    receipt.update(runtime=runtime, ready=ready, process_anchor=anchor, api_confirmed_at=_now())
    _save(output, "process-anchor.json", anchor)
    return anchor


def _browser(output, environment, overview, cash_yield, refresh, assets, *, ready_expected=None):
    # The dedicated spec reads real TCP responses. No route fulfillment, stored
    # old responses, replacement price or browser clock is accepted.
    manifest = {
        "contract": "fund-cash-chain-browser/v1",
        "schema_revision": "0046_forward_simulation",
        "api_origin": ORIGIN,
        "created_at": _now(),
        "overview": overview,
        "cash_yield": cash_yield,
        "refresh": refresh,
        "assets": assets,
    }
    if ready_expected is not None:
        manifest.update(acceptance_profile="cash-yield-ready", ready_expected=ready_expected)
    manifest_path = output / "browser-manifest.json"
    manifest_hash = _save(output, manifest_path.name, manifest, 2 * 1024 * 1024)
    ui = output / "ui"
    ui.mkdir()
    env = RedactedEnvironment(
        {key: value for key, value in environment.items() if not key.startswith("LAICAI_")}
    )
    env.update(
        LAICAI_FUND_CASH_CHAIN_LIVE_E2E="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_FUND_CASH_CHAIN_BROWSER_MANIFEST=str(manifest_path),
        LAICAI_FUND_CASH_CHAIN_BROWSER_MANIFEST_SHA256=manifest_hash,
        LAICAI_FUND_CASH_CHAIN_BROWSER_OUTPUT=str(ui / "browser"),
        LAICAI_FUND_CASH_CHAIN_BROWSER_RESULTS=str(ui / "results.json"),
        LAICAI_FUND_CASH_CHAIN_API_BASE=ORIGIN,
        LAICAI_OFFLINE_E2E_PORT="4190",
        CI="1",
        NO_COLOR="1",
    )
    started = _now()
    code = process_tree._execute(
        [
            str(process_tree.NODE),
            str(process_tree.CLI),
            "test",
            "--config",
            str(ROOT / "frontend/playwright.fund-cash-chain.config.ts"),
            "--workers=1",
            "--retries=0",
            "--global-timeout=150000",
        ],
        env,
        ui / "browser.log",
        165,
    )
    finished = _now()
    raw = files.read_bounded(ui / "results.json", 4 * 1024 * 1024)
    results = files.strict_json(raw)
    stats = results["stats"]
    assert code == 0 and results["errors"] == []
    assert [stats[key] for key in ("expected", "unexpected", "flaky", "skipped")] == [4, 0, 0, 0]
    proofs = list((ui / "browser").glob("*/fund-cash-chain-proof.json"))
    assert len(proofs) == 4
    hashes = {}
    for path in proofs:
        proof_raw = files.read_bounded(path, 2 * 1024 * 1024)
        proof = files.strict_json(proof_raw)
        assert proof["completed"] is True and proof["manifest_sha256"] == manifest_hash
        assert proof["project"] not in hashes
        assert proof["errors"] == proof["rejected"] == []
        if ready_expected is not None:
            assert proof["acceptance_profile"] == "cash-yield-ready"
            assert proof["ready_expected"] == ready_expected
        hashes[proof["project"]] = files.digest_bytes(proof_raw)
    assert set(hashes) == {"desktop", "tablet", "mobile", "engineering-305"}
    return {
        "status": "passed",
        "started_at": started,
        "finished_at": finished,
        "runner_exit_code": code,
        "runner_exit_confirmed": True,
        "descendants_confirmed": True,
        "manifest_sha256": manifest_hash,
        "results_sha256": files.digest_bytes(raw),
        "proof_hashes": hashes,
    }


@_safe_pg()
def test_normal_cash_worker_restart_and_current_tcp_to_four_width_page(
    monkeypatch, record_property
):
    _run_chain(monkeypatch, record_property, require_ready=False)


@pytest.mark.skipif(
    os.environ.get(READY_FLAG) != "1", reason="Explicit required-ready acceptance profile needed"
)
@_safe_pg()
def test_ready_cash_worker_restart_and_current_tcp_to_four_width_page(monkeypatch, record_property):
    _run_chain(monkeypatch, record_property, require_ready=True)


def _run_chain(monkeypatch, record_property, *, require_ready):
    assert type(require_ready) is bool
    if require_ready:
        assert os.environ.get(READY_FLAG) == "1"
    assert os.name == "nt" and shutil.which("pwsh")
    for key in GATES:
        monkeypatch.setenv(key, "0")
    for key in tuple(os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    preflight = _powershell(
        "$taskTcp=@(Get-NetTCPConnection -ErrorAction SilentlyContinue | "
        "Where-Object {$_.LocalPort -in @(8045,4190)}); if($taskTcp.Count){exit 1};exit 0",
        RedactedEnvironment(os.environ),
        timeout=15,
    )
    assert preflight.returncode == 0, "FUND_CASH_CHAIN_PORT_OCCUPIED"
    output = (
        ROOT
        / "artifacts"
        / ("fund-cash-chain-live-" + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-") + uuid4().hex)
    )
    output.mkdir(exist_ok=False)
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": "fund-cash-chain-live-acceptance/v1",
        "status": "not_completed",
        "started_at": _now(),
        "workers": [],
        "worker_mode": "two_normal_finite_once_research_only_not_continuous",
        "source_actual": False,
        "http_actual": False,
        "browser": {"status": "not_run"},
        "owned_database_cleaned": False,
        "api_stop_kind": "exact_owned_native_handle_kill_not_graceful",
        "acceptance_profile": "cash-yield-ready" if require_ready else "normal-cash-chain",
    }
    descriptor = {}
    try:
        with isolated_process_database(_settings(), preserve_on_error_codes=RETAIN) as lease:
            engine = create_database_engine(lease.settings)
            anchor, attempted, failure = None, False, None
            collection_outcome = CollectionOutcome()
            environment = _environment(lease, output)
            try:
                receipt["identity"] = catalog_tools._identity(engine, lease.name)
                record_property("owned_database_name", lease.name)
                record_property("owned_database_oid", receipt["identity"]["oid"])
                admitted_catalog = current_catalog(engine)
                descriptor = {key: receipt["identity"][key] for key in ("database", "oid")}
                definition = admitted_catalog["protection_and_sequences"]
                descriptor.update(
                    schema_revision=definition["schema_revision"],
                    table_count=definition["table_count"],
                    protection_count=definition["triggers"]["count"],
                    sequence_count=definition["sequences"]["count"],
                )
                _save(output, "resource.json", descriptor)
                collection_outcome.begin()
                published, batch = _normal_quote(engine, output)
                collection_outcome.confirm()
                receipt["price_snapshot_id"] = published.snapshot_id
                receipt["price_date"] = batch.decision_date.isoformat()
                resources.quiesce(engine)
                before = current_catalog(engine)
                sequences = catalog_tools._sequence_runtime(engine, before)
                metadata = catalog_tools._metadata(engine)
                _save(output, "catalog-before-workers.json", before, 16 * 1024 * 1024)
                _save(output, "sequences-before-workers.json", sequences)
                _save(output, "metadata-before-workers.json", metadata)
                deadline = monotonic() + 90
                previous_catalog, previous_sequences, previous_metadata = (
                    before,
                    sequences,
                    metadata,
                )
                for ordinal, label in enumerate(("first", "not-due-restart"), 1):
                    worker = {}
                    receipt["workers"].append(worker)
                    collection_outcome.begin()
                    _run_worker(
                        output,
                        environment,
                        worker,
                        label=label,
                        timeout=min(65 if ordinal == 1 else 25, deadline - monotonic()),
                    )
                    resources.quiesce(engine)
                    current = current_catalog(engine)
                    current_sequences = catalog_tools._sequence_runtime(engine, current)
                    current_metadata = catalog_tools._metadata(engine)
                    _save(
                        output,
                        f"catalog-after-worker-{ordinal}.json",
                        current,
                        16 * 1024 * 1024,
                    )
                    _save(output, f"sequences-after-worker-{ordinal}.json", current_sequences)
                    _save(output, f"metadata-after-worker-{ordinal}.json", current_metadata)
                    worker["scan"] = worker_metadata(
                        previous_metadata,
                        current_metadata,
                        worker,
                        previous=previous_metadata if ordinal == 2 else None,
                    )
                    worker_sequence_delta(
                        previous_catalog,
                        current,
                        previous_sequences,
                        current_sequences,
                        ordinal,
                    )
                    if ordinal == 1:
                        record = decode_record({key: current_metadata[key] for key in KEYS})
                        source = source_rows(engine, record, worker)
                        _save(output, "normal-source-rows.json", source, 4 * 1024 * 1024)
                        source_delta(before, current)
                        receipt.update(
                            source_actual=True,
                            snapshot_id=source["snapshot_id"],
                            receipt_id=source["receipt_id"],
                        )
                    else:
                        for table, fingerprint in previous_catalog["logical"].items():
                            if table not in {"schema", "platform_metadata"}:
                                assert current["logical"][table] == fingerprint
                    collection_outcome.confirm()
                    previous_catalog = current
                    previous_sequences = current_sequences
                    previous_metadata = current_metadata
                assert monotonic() <= deadline
                assert (
                    receipt["workers"][0]["direct_child_pid"]
                    != receipt["workers"][1]["direct_child_pid"]
                )
                receipt["not_due_restart_preserved_receipt_and_schedule"] = True
                after_workers = previous_catalog
                assets = process_tree.asset_manifest()
                attempted = True
                anchor = _start_api(output, environment, lease, receipt)
                overview, receipt["overview_http"] = _http(
                    output, "overview-http.json", BASE + "/overview"
                )
                context = overview["view_context"]
                assert context["snapshot_id"] == published.snapshot_id
                cash, receipt["cash_yield_http"] = _http(
                    output,
                    "cash-yield-http.json",
                    BASE + "/cash-yield?" + urlencode({"view_context": context["id"]}),
                )
                assert cash["view_context"] == context
                assert cash["price"]["bar_id"] == overview["quote"]["id"]
                assert cash["price"]["close"] == overview["quote"]["close"]
                assert cash["status"] in {"ready", "unknown"}
                assert cash["payment_status"] == "unverified"
                assert cash["source"]["snapshot_id"] == source["snapshot_id"]
                assert cash["source"]["receipt_id"] == source["receipt_id"]
                receipt.update(
                    cash_yield_status=cash["status"], cash_yield_reason=cash["reason_code"]
                )
                ready_expected = None
                if require_ready:
                    ready_expected = ready_yield(
                        cash, overview, source, expected_price_date=batch.decision_date
                    )
                    receipt["ready_expected"] = ready_expected
                refresh, receipt["refresh_http"] = _http(
                    output, "refresh-http.json", BASE + "/fund-cash-refresh"
                )
                _refresh(refresh, source["refresh"], receipt["refresh_http"])
                receipt["http_actual"] = True
                receipt["browser"] = _browser(
                    output,
                    environment,
                    overview,
                    cash,
                    refresh,
                    assets,
                    ready_expected=ready_expected,
                )
                assert _anchor(environment) == anchor and _get("runtime") == receipt["runtime"]
                assert process_tree.asset_manifest() == assets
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
                    if receipt.get("not_due_restart_preserved_receipt_and_schedule"):
                        final = current_catalog(engine)
                        _save(output, "catalog-after-api-browser.json", final, 16 * 1024 * 1024)
                        assert final == after_workers
                        assert catalog_tools._identity(engine, lease.name) == receipt["identity"]
                        receipt["api_browser_all_tables_structure_sequences_unchanged"] = True
                except BaseException as error:
                    if failure is None or _retained(error):
                        failure = error
                finally:
                    try:
                        engine.dispose()
                    except BaseException:
                        failure = OutcomeUnconfirmed()
            if failure is not None:
                if collection_outcome.preserve(failure):
                    receipt["owned_database_retained_for_unknown_outcome"] = True
                    raise OutcomeUnconfirmed() from None
                raise failure
        _save(output, "cleanup.json", {**descriptor, "owned_database_cleanup_confirmed": True})
        receipt.update(status="passed", owned_database_cleaned=True, finished_at=_now())
    except BaseException as error:
        receipt.update(status="failed", finished_at=_now())
        code = vars(error).get("code")
        receipt["reason_code"] = (
            code if type(code) is str and code in RETAIN else "FUND_CASH_CHAIN_CHECK_FAILED"
        )
        raise
    finally:
        _save(output, "receipt.json", receipt)
