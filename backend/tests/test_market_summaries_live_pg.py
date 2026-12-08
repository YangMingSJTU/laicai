"""Opt-in real daily source -> normal 8045 API -> built list quote companion.

The original finite daily test still owns its Worker/API/database lifecycle and
receipt. Only its browser callback is composed; no writer, clock, source, lease
or process cleanup is replaced. Default tests never start those resources.
"""

import base64
import http.client
import math
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import pytest
import test_stock_daily_live_pg as daily_live

from laicai.market.summary_contract import MarketSummaries
from laicai.platform.runtime_identity import RuntimeIdentity

ROOT = daily_live.ROOT
ORIGIN = daily_live.ORIGIN
SUMMARY_PATH = "/api/v1/market-summaries"
RUNTIME_PATH = "/api/v1/runtime"
CATALOG_PATH = "/api/v1/instruments"
FLAGS = (
    "LAICAI_MARKET_SUMMARIES_LIVE",
    "LAICAI_E2E_DATABASE_ISOLATED",
    "LAICAI_STOCK_DAILY_SOURCE_LIVE",
)
PROJECTS = {
    "desktop": {"width": 1440, "height": 900},
    "tablet": {"width": 1024, "height": 768},
    "mobile": {"width": 390, "height": 844},
    "engineering-305": {"width": 305, "height": 844},
}
files = daily_live.files
browser = daily_live.browser_resources
MAX_HTTP = 4 * 1024 * 1024
PROOF_KEYS = {
    "contract",
    "project",
    "manifest_sha256",
    "started_at",
    "finished_at",
    "browser_version",
    "viewport",
    "client_width",
    "summary",
    "daily",
    "runtime",
    "catalog",
    "summary_gets",
    "assets",
    "requests",
    "screenshots",
    "http_sha256",
    "layout",
    "rejected",
    "page_errors",
}


def _require():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise ValueError("MARKET_SUMMARIES_LIVE_OPT_IN_REQUIRED")


def _now():
    return datetime.now(UTC).isoformat()


def _same_json(left, right):
    # Preserve number/bool distinctions rather than Python's True == 1.
    return files.json_bytes(left) == files.json_bytes(right)


def _runtime(value):
    result = RuntimeIdentity.model_validate(value)
    assert set(value) == set(RuntimeIdentity.model_fields)
    assert result.schema_revision == daily_live.HEAD
    assert (
        type(result.api_instance_id) is str
        and str(UUID(result.api_instance_id)) == result.api_instance_id
    )
    assert files.utc(value["started_at"]) <= datetime.now(UTC)
    return value


def _summary(value, daily):
    assert MarketSummaries.model_validate(value).model_dump(mode="json") == value
    assert [item["instrument"]["id"] for item in value["items"]] == ["XSHG:510300", "XSHG:600519"]
    etf, stock = value["items"]
    assert etf["availability"] == "not_collected" and etf["quote"] is None
    assert stock["availability"] == "ready"
    row, quote = daily["snapshot"]["fact"]["rows"][-1], stock["quote"]
    assert quote["price"] == row["close"] and quote["trading_date"] == row["date"]
    assert quote["comparison"]["reference_price"] == row["preclose"]
    assert quote["trade_status"] == row["trade_status"]
    assert files.utc(quote["received_at"]) == files.utc(daily["receipt"]["completed_at"])
    assert files.utc(quote["recorded_at"]) == files.utc(daily["receipt"]["recorded_at"])
    assert quote["anchors"] == {
        "kind": "stock_daily_receipt",
        "snapshot_id": daily["snapshot"]["id"],
        "receipt_id": daily["receipt"]["id"],
        "receipt_ordinal": daily["receipt"]["ordinal"],
        "row_hash": row["raw_hash"],
    }
    return value


def _frozen_quotes(value):
    return [
        {key: item[key] for key in ("instrument", "availability", "reason_code", "quote")}
        for item in value["items"]
    ]


def _http(output, leaf, path):
    assert path in {SUMMARY_PATH, RUNTIME_PATH}
    connection = http.client.HTTPConnection("127.0.0.1", 8045, timeout=4)
    started = _now()
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        raw = response.read(256 * 1024 + 1)
        assert response.status == 200 and 0 < len(raw) <= 256 * 1024
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("Content-Type", "").split(";", 1)[0] == "application/json"
        body = files.strict_json(raw)
        path_on_disk = files.local_path(output / leaf)
        with path_on_disk.open("xb") as target:
            assert target.write(raw) == len(raw)
        return body, {
            "path": path,
            "requested_at": started,
            "received_at": _now(),
            "sha256": files.digest_bytes(raw),
            "bytes": len(raw),
            "body_file": leaf,
        }
    finally:
        connection.close()


def _results(raw):
    result = files.strict_json(raw)
    assert result["errors"] == []
    stats = result["stats"]
    assert all(type(stats[key]) is int for key in ("expected", "unexpected", "flaky", "skipped"))
    assert [stats[key] for key in ("expected", "unexpected", "flaky", "skipped")] == [4, 0, 0, 0]
    pending, tests, visited = list(result["suites"]), [], 0
    while pending:
        suite = pending.pop()
        visited += 1
        assert visited <= 32
        pending.extend(suite.get("suites", []))
        for spec in suite.get("specs", []):
            assert spec["ok"] is True
            tests.extend(spec["tests"])
    assert len(tests) == 4 and {test["projectName"] for test in tests} == set(PROJECTS)
    for test in tests:
        assert test["expectedStatus"] == "passed" and test["status"] == "expected"
        assert len(test["results"]) == 1
        item = test["results"][0]
        assert item["status"] == "passed" and item["errors"] == []
        assert type(item["retry"]) is int and item["retry"] == 0


def _request_allowed(request, assets):
    return (
        (request["path"] in {SUMMARY_PATH, RUNTIME_PATH} and request["query"] == "")
        or (request["path"] == CATALOG_PATH and request["query"] == "?q=600519")
        or daily_live._browser_request_allowed(request, assets)
    )


def _originals(path, proof, manifest):
    raw = files.read_bounded(path, MAX_HTTP)
    assert files.digest_bytes(raw) == proof["http_sha256"]
    value = files.strict_json(raw)
    assert (
        set(value) == {"contract", "responses"}
        and value["contract"] == "market-summaries-live-http/v1"
    )
    assert type(value["responses"]) is list and 4 <= len(value["responses"]) <= 128
    bodies, total = {}, 0
    lower, upper = files.utc(proof["started_at"]), files.utc(proof["finished_at"])
    for response in value["responses"]:
        assert set(response) == {
            "path",
            "query",
            "status",
            "requested_at",
            "received_at",
            "sha256",
            "raw_base64",
            "body",
        }
        assert response["path"] in {SUMMARY_PATH, RUNTIME_PATH, CATALOG_PATH, daily_live.DAILY_PATH}
        assert (
            (
                response["query"] == ""
                or (response["path"] == CATALOG_PATH and response["query"] == "?q=600519")
            )
            and type(response["status"]) is int
            and response["status"] == 200
        )
        assert (
            lower
            <= files.utc(response["requested_at"])
            <= files.utc(response["received_at"])
            <= upper
        )
        original = base64.b64decode(response["raw_base64"], validate=True)
        total += len(original)
        assert 0 < len(original) and total <= MAX_HTTP
        assert base64.b64encode(original).decode("ascii") == response["raw_base64"]
        assert files.digest_bytes(original) == response["sha256"]
        assert _same_json(files.strict_json(original), response["body"])
        bodies.setdefault(response["path"], []).append(response["body"])
        if response["path"] == SUMMARY_PATH:
            _summary(response["body"], manifest["daily"])
            assert (
                files.utc(response["requested_at"])
                <= files.utc(response["body"]["checked_at"])
                <= files.utc(response["received_at"]) + timedelta(microseconds=999)
            )
            assert _same_json(_frozen_quotes(response["body"]), _frozen_quotes(manifest["summary"]))
    for key, endpoint in (
        ("summary", SUMMARY_PATH),
        ("daily", daily_live.DAILY_PATH),
        ("runtime", RUNTIME_PATH),
        ("catalog", CATALOG_PATH),
    ):
        assert endpoint in bodies and any(_same_json(body, proof[key]) for body in bodies[endpoint])
    assert len(bodies[SUMMARY_PATH]) == 1
    assert _same_json(proof["daily"], manifest["daily"])
    assert _same_json(proof["runtime"], manifest["runtime"])
    assert proof["catalog"]["catalog_source"] == "registered_catalog"
    catalog_rows = proof["catalog"]["items"]
    assert {row["id"] for row in catalog_rows} == {"XSHG:510300", "XSHG:600519"} and len(
        catalog_rows
    ) == 2
    for item in proof["summary"]["items"]:
        registered = next(row for row in catalog_rows if row["id"] == item["instrument"]["id"])
        assert {key: registered[key] for key in item["instrument"]} == item["instrument"]
    stock = next(row for row in catalog_rows if row["id"] == "XSHG:600519")
    assert all(
        stock["capabilities"][key]["status"] == "disabled" for key in ("research", "simulation")
    )


def _browser_proofs(output, manifest, manifest_hash, *, started, finished):
    assert 0 <= (files.utc(finished) - files.utc(started)).total_seconds() <= 120
    raw_results = files.read_bounded(output / "results.json", MAX_HTTP)
    _results(raw_results)
    paths = list((output / "browser").glob("*/market-summaries-live-proof.json"))
    assert len(paths) == 4
    hashes = {}
    for path in paths:
        raw = files.read_bounded(path, 256 * 1024)
        proof = files.strict_json(raw)
        assert set(proof) == PROOF_KEYS and proof["contract"] == "market-summaries-live-proof/v1"
        name = proof["project"]
        assert name in PROJECTS and name not in hashes
        assert proof["manifest_sha256"] == manifest_hash and _same_json(
            proof["viewport"], PROJECTS[name]
        )
        assert (
            files.utc(started)
            <= files.utc(proof["started_at"])
            <= files.utc(proof["finished_at"])
            <= files.utc(finished)
        )
        assert type(proof["browser_version"]) is str and 0 < len(proof["browser_version"]) <= 128
        assert (
            type(proof["client_width"]) is int
            and 0 < proof["client_width"] <= PROJECTS[name]["width"]
        )
        assert proof["summary_gets"] == {"cold": 0, "initial": 1, "after_filter": 1} and all(
            type(value) is int for value in proof["summary_gets"].values()
        )
        assert proof["rejected"] == proof["page_errors"] == []
        assert type(proof["assets"]) is dict and "index.html" in proof["assets"]
        assert all(manifest["assets"].get(key) == value for key, value in proof["assets"].items())
        requests = proof["requests"]
        assert type(requests) is list and 1 <= len(requests) <= 512
        for request in requests:
            assert set(request) == {"method", "path", "query", "status"}
            assert (
                request["method"] in {"GET", "HEAD"}
                and type(request["status"]) is int
                and request["status"] == 200
            )
            assert _request_allowed(request, manifest["assets"])
        served = {
            "index.html" if request["path"] == "/" else request["path"][1:]
            for request in requests
            if request["path"] == "/" or request["path"].startswith("/assets/")
        }
        assert set(proof["assets"]) == served
        assert any(name.endswith(".js") for name in served) and any(
            name.endswith(".css") for name in served
        )
        assert sum(request["path"] == SUMMARY_PATH for request in requests) == 1
        layout = proof["layout"]
        assert set(layout) == {"client_width", "scroll_width", "stars", "price_rects"}
        assert (
            type(layout["client_width"]) is int and layout["client_width"] == proof["client_width"]
        )
        assert (
            type(layout["scroll_width"]) is int
            and layout["scroll_width"] <= layout["client_width"] + 1
        )
        assert type(layout["stars"]) is list and len(layout["stars"]) == 2
        assert all(
            set(star) == {"width", "height"}
            and all(
                type(value) in (int, float) and math.isfinite(value) and value >= 44
                for value in star.values()
            )
            for star in layout["stars"]
        )
        assert type(layout["price_rects"]) is list and len(layout["price_rects"]) == 1
        for rect in layout["price_rects"]:
            assert set(rect) == {"left", "right", "client_width", "scroll_width"}
            assert all(
                type(value) in (int, float) and math.isfinite(value) and value >= 0
                for value in rect.values()
            )
            assert 0 <= rect["left"] <= rect["right"] <= layout["client_width"] + 1
            assert rect["scroll_width"] <= rect["client_width"] + 1
        assert set(proof["screenshots"]) == {"normal.png", "evidence.png"}
        for leaf, expected in proof["screenshots"].items():
            image = files.read_bounded(path.parent / leaf, 10 * 1024 * 1024)
            assert image.startswith(b"\x89PNG\r\n\x1a\n") and files.digest_bytes(image) == expected
        _originals(path.parent / "http-proof.json", proof, manifest)
        hashes[name] = files.digest_bytes(raw)
    assert set(hashes) == set(PROJECTS)
    return {
        "status": "passed",
        "projects": 4,
        "proof_sha256": hashes,
        "results_sha256": files.digest_bytes(raw_results),
        "manifest_sha256": manifest_hash,
        "started_at": started,
        "finished_at": finished,
        "runner_exit_confirmed": True,
        "descendants_confirmed": True,
    }


def _browser_companion(output, daily, assets, environment):
    runtime, runtime_http = _http(output, "market-summaries-runtime-http.json", RUNTIME_PATH)
    summary, summary_http = _http(output, "market-summaries-http.json", SUMMARY_PATH)
    _runtime(runtime)
    _summary(summary, daily)
    assert (
        files.utc(summary_http["requested_at"])
        <= files.utc(summary["checked_at"])
        <= files.utc(summary_http["received_at"])
    )
    manifest = {
        "contract": "market-summaries-live/v1",
        "api_origin": ORIGIN,
        "created_at": _now(),
        "runtime": runtime,
        "assets": assets,
        "daily": daily,
        "summary": summary,
    }
    manifest_path = output / "market-summaries-live-manifest.json"
    digest = daily_live._save(output, manifest_path.name, manifest, 256 * 1024)
    ui = output / "market-summaries-ui"
    ui.mkdir()
    env = daily_live.RedactedEnvironment(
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
    env.update(dict.fromkeys(FLAGS, "1"))
    env.update(
        LAICAI_MARKET_SUMMARIES_LIVE_MANIFEST=str(manifest_path),
        LAICAI_MARKET_SUMMARIES_LIVE_MANIFEST_SHA256=digest,
        LAICAI_MARKET_SUMMARIES_LIVE_OUTPUT=str(ui / "browser"),
        LAICAI_MARKET_SUMMARIES_LIVE_RESULTS=str(ui / "results.json"),
        CI="1",
        NO_COLOR="1",
    )
    started = _now()
    code = browser._execute(
        [
            str(browser.NODE),
            str(browser.CLI),
            "test",
            "--config",
            str(ROOT / "frontend/playwright.market-summaries-live.config.ts"),
            "--workers=1",
            "--retries=0",
            "--global-timeout=110000",
        ],
        env,
        ui / "browser.log",
        120,
    )
    finished = _now()
    assert type(code) is int and code == 0
    verified = _browser_proofs(ui, manifest, digest, started=started, finished=finished)
    assert browser.asset_manifest() == assets
    return {
        "browser": verified,
        "runtime": runtime,
        "runtime_http": runtime_http,
        "summary_http": summary_http,
        "manifest_file": manifest_path.name,
        "manifest_sha256": digest,
    }


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in FLAGS),
    reason="Explicit real-source market list, source and owned TEST flags required",
)
def test_real_stock_daily_source_reaches_market_list_over_normal_api(monkeypatch, record_property):
    _require()
    original = daily_live._browser
    state = {
        "contract": "market-summaries-live-acceptance/v1",
        "status": "not_completed",
        "started_at": _now(),
        "source_actual": False,
        "summary_http_actual": False,
        "owned_database_cleaned": False,
    }
    output = None
    failure = None

    def properties(key, value):
        nonlocal output
        record_property(key, value)
        if key == "artifact_directory":
            output = Path(value)
            record_property("market_summaries_artifact_directory", value)

    def composed(actual_output, daily, refresh, assets, environment):
        state["source_actual"] = True
        original_result = original(actual_output, daily, refresh, assets, environment)
        try:
            state.update(_browser_companion(actual_output, daily, assets, environment))
            state["summary_http_actual"] = True
        except BaseException as error:
            if daily_live._unknown(error):
                raise daily_live.OutcomeUnconfirmed() from None
            raise
        return original_result

    monkeypatch.setattr(daily_live, "_browser", composed)
    try:
        daily_live.test_normal_worker_collects_once_restart_is_not_due_and_api_browser_read_same_saved_daily(
            monkeypatch, properties
        )
        assert output is not None and state.get("browser", {}).get("status") == "passed"
        old_raw = files.read_bounded(output / "receipt.json", MAX_HTTP)
        old = files.strict_json(old_raw)
        assert old["contract"] == "stock-daily-live-acceptance/v2" and old["status"] == "passed"
        assert all(
            old[key] is True
            for key in (
                "source_actual",
                "http_actual",
                "owned_database_cleaned",
                "owned_api_exit_confirmed",
                "api_browser_all_tables_structure_sequences_unchanged",
                "not_due_restart_preserved_receipt_and_schedule",
            )
        )
        assert old["runtime"] == state["runtime"] and old["browser"]["status"] == "passed"
        source_raw = files.read_bounded(output / "source-collection.json", 2 * 1024 * 1024)
        assert files.digest_bytes(source_raw) == old["collection_json_sha256"]
        manifest = files.strict_json(
            files.read_bounded(output / state["manifest_file"], 256 * 1024)
        )
        assert (
            files.digest_bytes(files.read_bounded(output / state["manifest_file"], 256 * 1024))
            == state["manifest_sha256"]
        )
        batch = daily_live.admit(
            files.strict_json(source_raw),
            now=files.utc(manifest["daily"]["receipt"]["recorded_at"]),
        )
        assert daily_live.fact_payload(batch) == manifest["daily"]["snapshot"]["fact"]
        state.update(
            status="passed",
            source_actual=True,
            owned_database_cleaned=True,
            original_receipt_file="receipt.json",
            original_receipt_sha256=files.digest_bytes(old_raw),
            original_source_collection_sha256=old["collection_json_sha256"],
            owned_database_identity=old["identity"],
            row_count=old["row_count"],
            api_browser_all_tables_structure_sequences_unchanged=True,
        )
    except BaseException as error:
        failure = error
        state.update(
            status="failed",
            reason_code="MARKET_SUMMARIES_LIVE_OUTCOME_UNCONFIRMED"
            if daily_live._unknown(error)
            else "MARKET_SUMMARIES_LIVE_CHECK_FAILED",
        )
        raise
    finally:
        state["finished_at"] = _now()
        if output is not None:
            try:
                daily_live._save(output, "market-summaries-receipt.json", state)
            except BaseException:
                if failure is not None and daily_live._unknown(failure):
                    raise daily_live.OutcomeUnconfirmed() from None
                raise


def _synthetic_inputs(monkeypatch):
    """Detached unit-only prices, never a source/HTTP/PG acceptance artifact."""
    from market_summaries_test_support import example

    from laicai.market import summaries
    from laicai.market.catalog import candidate_instrument

    case = example()
    case.observation = None
    case.configured[0] = case.identities[0] = candidate_instrument()
    monkeypatch.setattr(summaries, "configured_instruments", lambda: case.configured)
    value = summaries.load_summaries(case.session, checked_at=case.now)
    daily = daily_live.storage.load_daily(case.session, "XSHG:600519", now=case.now)
    runtime = {
        "contract": "local-runtime/v2",
        "scope": "api_process",
        "schema_revision": daily_live.HEAD,
        "api_instance_id": "00000000-0000-4000-8000-000000000001",
        "started_at": case.now.isoformat(),
        "source_fingerprint": "a" * 64,
        "database_target_fingerprint": "b" * 64,
        "access_policy_fingerprint": "c" * 64,
    }
    manifest = {
        "contract": "market-summaries-live/v1",
        "api_origin": ORIGIN,
        "created_at": _now(),
        "summary": value,
        "daily": daily,
        "runtime": runtime,
        "assets": {"index.html": "c" * 64},
    }
    return case, manifest


@pytest.mark.parametrize("missing", FLAGS)
def test_companion_opt_in_is_required_before_calling_any_original_resource(monkeypatch, missing):
    for flag in FLAGS:
        monkeypatch.setenv(flag, "1")
    monkeypatch.delenv(missing)
    touched = []
    monkeypatch.setattr(
        daily_live,
        "test_normal_worker_collects_once_restart_is_not_due_and_api_browser_read_same_saved_daily",
        lambda *_args: touched.append(True),
    )
    with pytest.raises(ValueError, match="MARKET_SUMMARIES_LIVE_OPT_IN_REQUIRED"):
        test_real_stock_daily_source_reaches_market_list_over_normal_api(
            monkeypatch, lambda *_args: None
        )
    assert touched == []


@pytest.mark.parametrize("change", ["none", "price", "anchor", "preclose", "etf_price"])
def test_companion_only_accepts_original_daily_bound_quotes(monkeypatch, change):
    from copy import deepcopy

    _, manifest = _synthetic_inputs(monkeypatch)
    value = deepcopy(manifest["summary"])
    if change == "price":
        value["items"][1]["quote"]["price"] = "102"
    elif change == "anchor":
        value["items"][1]["quote"]["anchors"]["receipt_id"] = "e" * 64
    elif change == "preclose":
        value["items"][1]["quote"]["comparison"]["reference_price"] = "99"
    elif change == "etf_price":
        value["items"][0]["availability"] = "ready"
    if change == "none":
        assert _summary(value, manifest["daily"]) is value
    else:
        with pytest.raises((AssertionError, ValueError)):
            _summary(value, manifest["daily"])


@pytest.mark.parametrize(
    "change",
    ["none", "raw_mismatch", "duplicate_json", "future_received", "bool_status", "missing_runtime"],
)
def test_http_originals_require_real_raw_body_hash_time_and_all_four_public_bodies(
    monkeypatch, tmp_path, change
):
    _, manifest = _synthetic_inputs(monkeypatch)
    summary, daily, runtime = manifest["summary"], manifest["daily"], manifest["runtime"]
    catalog_rows = []
    for item in summary["items"]:
        catalog_rows.append(
            {
                **item["instrument"],
                "capabilities": {
                    "research": {"status": "disabled"},
                    "simulation": {"status": "disabled"},
                },
            }
        )
    catalog_body = {"catalog_source": "registered_catalog", "items": catalog_rows}
    checked = files.utc(summary["checked_at"])
    proof = {
        "started_at": (checked - timedelta(seconds=1)).isoformat(),
        "finished_at": (checked + timedelta(seconds=1)).isoformat(),
        "summary": summary,
        "daily": daily,
        "runtime": runtime,
        "catalog": catalog_body,
    }
    responses = []
    for path, body in (
        (SUMMARY_PATH, summary),
        (daily_live.DAILY_PATH, daily),
        (RUNTIME_PATH, runtime),
        (CATALOG_PATH, catalog_body),
    ):
        raw = files.json_bytes(body)
        responses.append(
            {
                "path": path,
                "query": "",
                "status": 200,
                "requested_at": proof["started_at"],
                "received_at": proof["finished_at"],
                "sha256": files.digest_bytes(raw),
                "raw_base64": base64.b64encode(raw).decode("ascii"),
                "body": body,
            }
        )
    if change == "raw_mismatch":
        responses[0]["body"] = {"PRIVATE_SYNTHETIC": "not the original body"}
    elif change == "duplicate_json":
        raw = b'{"x":1,"x":2}'
        responses[0].update(
            raw_base64=base64.b64encode(raw).decode("ascii"),
            sha256=files.digest_bytes(raw),
            body={"x": 2},
        )
    elif change == "future_received":
        responses[0]["received_at"] = (checked + timedelta(seconds=2)).isoformat()
    elif change == "bool_status":
        responses[0]["status"] = True
    elif change == "missing_runtime":
        responses.pop(2)
    raw = files.json_bytes({"contract": "market-summaries-live-http/v1", "responses": responses})
    path = tmp_path / "http-proof.json"
    path.write_bytes(raw)
    proof["http_sha256"] = files.digest_bytes(raw)
    if change == "none":
        _originals(path, proof, manifest)
    else:
        with pytest.raises((AssertionError, ValueError)):
            _originals(path, proof, manifest)


@pytest.mark.parametrize("nested", [False, True])
def test_new_browser_cleanup_unknown_is_bridged_before_original_owned_lease_can_drop(
    monkeypatch, tmp_path, nested
):
    for flag in FLAGS:
        monkeypatch.setenv(flag, "1")
    preserved = []
    monkeypatch.setattr(daily_live, "_browser", lambda *_args: {"status": "passed"})

    def failed(*_args):
        error = browser.BrowserRejected("CURRENT_API_MONITOR_BROWSER_CLEANUP_UNCONFIRMED")
        if nested:
            raise ExceptionGroup("synthetic cleanup graph", [ValueError("synthetic"), error])
        raise error

    monkeypatch.setattr(__import__(__name__), "_browser_companion", failed)

    def original(_monkeypatch, record):
        record("artifact_directory", str(tmp_path))
        try:
            daily_live._browser(tmp_path, {}, {}, {}, {})
        except BaseException as error:
            preserved.append(
                type(error) is daily_live.OutcomeUnconfirmed
                and vars(error).get("code") == daily_live.UNKNOWN
            )
            raise

    monkeypatch.setattr(
        daily_live,
        "test_normal_worker_collects_once_restart_is_not_due_and_api_browser_read_same_saved_daily",
        original,
    )
    with pytest.raises(daily_live.OutcomeUnconfirmed):
        test_real_stock_daily_source_reaches_market_list_over_normal_api(
            monkeypatch, lambda *_args: None
        )
    assert preserved == [True]
    receipt = files.strict_json(
        files.read_bounded(tmp_path / "market-summaries-receipt.json", MAX_HTTP)
    )
    assert receipt["status"] == "failed" and receipt["owned_database_cleaned"] is False
    assert receipt["reason_code"] == "MARKET_SUMMARIES_LIVE_OUTCOME_UNCONFIRMED"


@pytest.mark.parametrize("unknown", [False, True])
def test_new_browser_success_alone_never_marks_companion_passed_before_original_cleanup(
    monkeypatch, tmp_path, unknown
):
    for flag in FLAGS:
        monkeypatch.setenv(flag, "1")
    original_proof = {"status": "passed", "original_daily_only": True}
    monkeypatch.setattr(daily_live, "_browser", lambda *_args: original_proof)
    monkeypatch.setattr(
        __import__(__name__), "_browser_companion", lambda *_args: {"browser": {"status": "passed"}}
    )

    def original(_monkeypatch, record):
        record("artifact_directory", str(tmp_path))
        assert daily_live._browser(tmp_path, {}, {}, {}, {}) is original_proof
        assert not (tmp_path / "market-summaries-receipt.json").exists()
        if unknown:
            raise daily_live.OutcomeUnconfirmed()
        raise ValueError("SYNTHETIC_ORIGINAL_CHECK_REJECTED")

    monkeypatch.setattr(
        daily_live,
        "test_normal_worker_collects_once_restart_is_not_due_and_api_browser_read_same_saved_daily",
        original,
    )
    with pytest.raises((ValueError, daily_live.OutcomeUnconfirmed)):
        test_real_stock_daily_source_reaches_market_list_over_normal_api(
            monkeypatch, lambda *_args: None
        )
    result = files.strict_json(
        files.read_bounded(tmp_path / "market-summaries-receipt.json", MAX_HTTP)
    )
    assert result["browser"]["status"] == "passed" and result["status"] == "failed"
    assert result["owned_database_cleaned"] is False
