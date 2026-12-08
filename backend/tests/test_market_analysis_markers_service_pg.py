"""Opt-in normal8046 registration metadata -> four real built browser widths.

No Worker, price publication, source, account or clock substitution is involved.
The small default tests exercise only local values/files and mocked resources.
"""

import base64
import http.client
import math
import os
import shutil
from contextlib import nullcontext
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import UUID, uuid4

import current_api_monitor_acceptance as resources
import current_api_monitor_browser as browser
import current_worker_restore_checks as catalog
import pytest
import strategy_overview_service_support as support
from process_database_support import RedactedEnvironment, isolated_process_database
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from laicai.market.analysis_marker_contract import AnalysisMarkers
from laicai.market.catalog import configured_instruments
from laicai.market.summary_contract import MarketSummaries
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.runtime_identity import RuntimeIdentity
from laicai.research.pipeline import digest
from laicai.research.strategies import service
from laicai.research.strategies.schemas import (
    CreateDraft,
    InstanceCommand,
    RevisionCommand,
    StrategyConfig,
    UpdateDraft,
    VisibilityCommand,
)

ROOT, ORIGIN = support.ROOT, support.ORIGIN
FLAGS = ("LAICAI_MARKET_ANALYSIS_MARKERS_LIVE", "LAICAI_E2E_DATABASE_ISOLATED")
ADMIN = "LAICAI_MARKET_ANALYSIS_MARKERS_TEST_ADMIN_URL"
ADMIN_NAME = "laicai_test_market_analysis_markers_admin"
MARKERS = "/api/v1/market-analysis-markers"
QUOTES = "/api/v1/market-summaries"
RUNTIME = "/api/v1/runtime"
CATALOG = "/api/v1/instruments"
MAX_HTTP = 4 * 1024 * 1024
PRESERVE = support.PRESERVE | resources.PRESERVE_ERRORS
PROJECTS = {
    "desktop": {"width": 1440, "height": 900},
    "tablet": {"width": 1024, "height": 768},
    "mobile": {"width": 390, "height": 844},
    "engineering-305": {"width": 305, "height": 844},
}
PROOF_KEYS = {
    "contract",
    "project",
    "manifest_sha256",
    "started_at",
    "finished_at",
    "browser_version",
    "viewport",
    "client_width",
    "markers",
    "quotes",
    "runtime",
    "catalog",
    "marker_gets",
    "assets",
    "requests",
    "screenshots",
    "http_sha256",
    "layout",
    "rejected",
    "page_errors",
}
files = support.files


def _settings():
    if any(os.environ.get(flag) != "1" for flag in FLAGS):
        raise support.ServiceRejected("OPT_IN_REQUIRED")
    try:
        url = make_url(os.environ.get(ADMIN, ""))
        valid = (
            (url.drivername, url.host, url.port, url.username, url.database)
            == ("postgresql+psycopg", "127.0.0.1", 15432, "laicai", ADMIN_NAME)
            and bool(url.password)
            and not url.query
            and not any(key.upper().startswith("PG") for key in os.environ)
        )
    except Exception:
        valid = False
    if not valid:
        raise support.ServiceRejected("ADMIN_INVALID") from None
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


def _same(left, right):
    return files.json_bytes(left) == files.json_bytes(right)


def _key():
    return "analysis-live-" + uuid4().hex


def _prepare(engine):
    """Only normal strategy commands; one original draft, three frozen versions."""
    template = next(item for item in service.templates() if item["id"] == "dual-ma")
    releases, configs = [], []
    with Session(engine) as session, session.begin():
        for revision in (1, 2, 3):
            config = StrategyConfig.model_validate(
                {
                    **template["default_config"],
                    "instrument_ids": ["XSHG:510300"],
                    "name": f"正常登记但不运行的 ETF 发布 v{revision}",
                }
            )
            configs.append(config.model_dump(mode="json"))
            if revision == 1:
                draft = service.create_draft(
                    session, CreateDraft(config=config, idempotency_key=_key())
                )
            else:
                service.update_draft(
                    session,
                    draft["id"],
                    UpdateDraft(
                        config=config, expected_revision=revision - 1, idempotency_key=_key()
                    ),
                )
            command = RevisionCommand(expected_revision=revision, idempotency_key=_key())
            validated = service.validate_draft(session, draft["id"], command)
            assert validated["validation"]["passed"] is True
            releases.append(
                service.publish_draft(
                    session,
                    draft["id"],
                    RevisionCommand(expected_revision=revision, idempotency_key=_key()),
                )
            )
        paused = service.change_instance(
            session,
            releases[0]["id"],
            InstanceCommand(expected_revision=1, desired_state="paused", idempotency_key=_key()),
        )
        archived = service.change_visibility(
            session,
            releases[2]["id"],
            VisibilityCommand(expected_revision=1, archived=True, idempotency_key=_key()),
        )
        assert paused["desired_state"] == "paused" and archived["archived"] is True
    assert len({item["id"] for item in releases}) == 3
    assert [item["version"] for item in releases] == [1, 2, 3]
    assert all(
        _same(item["config"], config) and item["config_hash"] == digest(config)
        for item, config in zip(releases, configs, strict=True)
    )
    return {
        "contract": "market-analysis-markers-preparation/v1",
        "scope": "real",
        "draft_id": draft["id"],
        "releases": releases,
        "original_configs": configs,
        "config_fingerprints": [digest(item) for item in configs],
        "paused": paused,
        "archived": archived,
        "registered_release_count": {"XSHG:510300": 2, "XSHG:600519": 0},
        "research_or_worker_run": False,
    }


def _catalog(engine):
    value = catalog.snapshot(engine)
    guard = value["protection_and_sequences"]
    assert (
        guard["schema_revision"],
        guard["table_count"],
        guard["triggers"]["count"],
        guard["sequences"]["count"],
    ) == (support.HEAD, 69, 106, 13)
    # No preparation authority to produce observations, prices, jobs or finance.
    for table in (
        "observations",
        "data_snapshots",
        "snapshot_bars",
        "bar_revisions",
        "stock_daily_snapshots",
        "stock_daily_receipts",
        "simulation_accounts",
        "simulation_facts",
        "confirmation_runs",
        "confirmation_attempts",
        "procrastinate_jobs",
    ):
        assert value["logical"][table]["count"] == 0
    return value


def _wire(markers, quotes):
    assert _same(AnalysisMarkers.model_validate(markers).model_dump(mode="json"), markers)
    assert _same(MarketSummaries.model_validate(quotes).model_dump(mode="json"), quotes)
    assert markers["scope"] == "real"
    assert [item["instrument"]["id"] for item in markers["items"]] == ["XSHG:510300", "XSHG:600519"]
    assert _same(
        [item["instrument"] for item in markers["items"]],
        [item["instrument"] for item in quotes["items"]],
    )
    assert [item["registered_release_count"] for item in markers["items"]] == [2, 0]
    assert [item["fixed_ma"] for item in markers["items"]] == [
        {"state": "not_collected", "observation": None, "quality": None},
        {"state": "not_applicable", "observation": None, "quality": None},
    ]
    assert all(
        item["availability"] == "not_collected" and item["quote"] is None
        for item in quotes["items"]
    )


def _runtime(value):
    assert set(value) == set(RuntimeIdentity.model_fields)
    parsed = RuntimeIdentity.model_validate(value)
    assert parsed.schema_revision == support.HEAD
    assert str(UUID(parsed.api_instance_id)) == parsed.api_instance_id
    assert files.utc(value["started_at"]) <= datetime.now(UTC)


def _get(output, path, leaf):
    assert path in {MARKERS, QUOTES}
    connection = http.client.HTTPConnection("127.0.0.1", 8046, timeout=4)
    started = support.now()
    try:
        connection.request("GET", path, headers={"Accept": "application/json"})
        response = connection.getresponse()
        raw = response.read(256 * 1024 + 1)
        assert response.status == 200 and 0 < len(raw) <= 256 * 1024
        assert response.getheader("Cache-Control") == "no-store"
        assert response.getheader("Content-Type", "").split(";", 1)[0] == "application/json"
        finished = support.now()
        body = files.strict_json(raw)
        assert files.utc(started) <= files.utc(body["checked_at"]) <= files.utc(finished)
        support.save_bytes(output, leaf, raw)
        return body, {
            "path": path,
            "requested_at": started,
            "received_at": finished,
            "sha256": files.digest_bytes(raw),
            "body_file": leaf,
            "bytes": len(raw),
        }
    finally:
        connection.close()


def _allowed(request, assets):
    path, query = request["path"], request["query"]
    if path == "/":
        return query == (
            "?page=market&market_experiment_scope=real&market_experiment_instrument=XSHG%3A600519"
        )
    if path.startswith("/assets/"):
        return path[1:] in assets and query == ""
    if path == CATALOG:
        return query in {"", "?q=600519"}
    if path in {MARKERS, QUOTES, RUNTIME, "/api/v1/market-categories", "/api/v1/watchlist"}:
        return query == ""
    if path in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
        return query == "?scope=real"
    if path == "/api/v1/system/alerts":
        return query == "?scope=real&status=active&limit=20"
    stock = "/api/v1/instruments/XSHG:600519/"
    return (
        path.startswith(stock)
        and path[len(stock) :]
        in {
            "overview",
            "stock-profile",
            "stock-profile-refresh",
            "stock-daily",
            "stock-daily-refresh",
        }
        and query == ""
    )


def _results(raw):
    value = files.strict_json(raw)
    assert value["errors"] == []
    assert all(
        type(value["stats"][key]) is int for key in ("expected", "unexpected", "flaky", "skipped")
    )
    assert [value["stats"][key] for key in ("expected", "unexpected", "flaky", "skipped")] == [
        4,
        0,
        0,
        0,
    ]
    tests = browser._tests(value["suites"])
    assert len(tests) == 4 and {item["projectName"] for item in tests} == set(PROJECTS)
    for item in tests:
        assert item["expectedStatus"] == "passed" and item["status"] == "expected"
        assert len(item["results"]) == 1
        result = item["results"][0]
        assert result["status"] == "passed" and result["errors"] == []
        assert type(result["retry"]) is int and result["retry"] == 0


def _originals(path, proof, manifest):
    raw = files.read_bounded(path, MAX_HTTP)
    assert files.digest_bytes(raw) == proof["http_sha256"]
    value = files.strict_json(raw)
    assert set(value) == {"contract", "responses"}
    assert value["contract"] == "market-analysis-markers-live-http/v1"
    assert type(value["responses"]) is list and 4 <= len(value["responses"]) <= 128
    bodies, total = {}, 0
    lower, upper = files.utc(proof["started_at"]), files.utc(proof["finished_at"])
    for item in value["responses"]:
        assert set(item) == {
            "path",
            "query",
            "status",
            "requested_at",
            "received_at",
            "sha256",
            "raw_base64",
            "body",
        }
        assert item["path"] in {MARKERS, QUOTES, RUNTIME, CATALOG}
        assert item["query"] == "" or item["path"] == CATALOG and item["query"] == "?q=600519"
        assert type(item["status"]) is int and item["status"] == 200
        assert lower <= files.utc(item["requested_at"]) <= files.utc(item["received_at"]) <= upper
        original = base64.b64decode(item["raw_base64"], validate=True)
        total += len(original)
        assert 0 < len(original) and total <= MAX_HTTP
        assert base64.b64encode(original).decode("ascii") == item["raw_base64"]
        assert files.digest_bytes(original) == item["sha256"]
        assert _same(files.strict_json(original), item["body"])
        bodies.setdefault(item["path"], []).append(item["body"])
        if item["path"] in {MARKERS, QUOTES}:
            assert (
                files.utc(item["requested_at"])
                <= files.utc(item["body"]["checked_at"])
                <= (files.utc(item["received_at"]) + timedelta(microseconds=999))
            )
    for key, endpoint in (
        ("markers", MARKERS),
        ("quotes", QUOTES),
        ("runtime", RUNTIME),
        ("catalog", CATALOG),
    ):
        assert endpoint in bodies and any(_same(body, proof[key]) for body in bodies[endpoint])
    assert len(bodies[MARKERS]) == len(bodies[QUOTES]) == 1
    _wire(proof["markers"], proof["quotes"])
    assert _same(proof["markers"]["items"], manifest["markers"]["items"])
    assert _same(proof["quotes"]["items"], manifest["quotes"]["items"])
    assert _same(proof["runtime"], manifest["runtime"])
    _runtime(proof["runtime"])
    registered = proof["catalog"]
    assert registered["catalog_source"] == "registered_catalog"
    assert len(registered["items"]) == 2
    assert {item["id"] for item in registered["items"]} == {"XSHG:510300", "XSHG:600519"}
    for item in proof["markers"]["items"]:
        row = next(row for row in registered["items"] if row["id"] == item["instrument"]["id"])
        assert _same({key: row[key] for key in item["instrument"]}, item["instrument"])
        if row["asset_type"] == "stock":
            assert all(
                row["capabilities"][key]["status"] == "disabled"
                for key in ("research", "simulation")
            )


def _proofs(output, manifest, manifest_hash, *, started, finished):
    assert 0 <= (files.utc(finished) - files.utc(started)).total_seconds() <= 120
    raw_results = files.read_bounded(output / "results.json", MAX_HTTP)
    _results(raw_results)
    paths = list((output / "browser").glob("*/market-analysis-markers-live-proof.json"))
    assert len(paths) == 4
    hashes = {}
    for path in paths:
        raw = files.read_bounded(path, 256 * 1024)
        value = files.strict_json(raw)
        assert (
            set(value) == PROOF_KEYS
            and value["contract"] == "market-analysis-markers-live-proof/v1"
        )
        name = value["project"]
        assert name in PROJECTS and name not in hashes
        assert value["manifest_sha256"] == manifest_hash and _same(
            value["viewport"], PROJECTS[name]
        )
        assert (
            files.utc(started)
            <= files.utc(value["started_at"])
            <= files.utc(value["finished_at"])
            <= files.utc(finished)
        )
        assert (
            files.utc(value["finished_at"]) - files.utc(value["started_at"])
        ).total_seconds() <= 30
        assert type(value["browser_version"]) is str and 0 < len(value["browser_version"]) <= 128
        assert (
            type(value["client_width"]) is int
            and 0 < value["client_width"] <= PROJECTS[name]["width"]
        )
        assert _same(value["marker_gets"], {"cold": 0, "initial": 1, "after_filter": 1})
        assert value["rejected"] == value["page_errors"] == []
        assert type(value["assets"]) is dict and "index.html" in value["assets"]
        assert all(
            manifest["assets"].get(key) == expected for key, expected in value["assets"].items()
        )
        requests = value["requests"]
        assert type(requests) is list and 1 <= len(requests) <= 512
        for item in requests:
            assert set(item) == {"method", "path", "query", "status"}
            assert (
                item["method"] == "GET"
                and type(item["status"]) is int
                and 200 <= item["status"] < 600
            )
            assert _allowed(item, manifest["assets"])
            if item["path"] in {MARKERS, QUOTES, RUNTIME, CATALOG}:
                assert item["status"] == 200
            if item["path"] == "/" or item["path"].startswith("/assets/"):
                assert item["status"] == 200
        served = {
            "index.html" if item["path"] == "/" else item["path"][1:]
            for item in requests
            if item["path"] == "/" or item["path"].startswith("/assets/")
        }
        assert set(value["assets"]) == served
        assert any(item.endswith(".js") for item in served) and any(
            item.endswith(".css") for item in served
        )
        assert sum(item["path"] == MARKERS for item in requests) == 1
        assert sum(item["path"] == QUOTES for item in requests) == 1
        layout = value["layout"]
        assert set(layout) == {"client_width", "scroll_width", "stars"}
        assert (
            type(layout["client_width"]) is int and layout["client_width"] == value["client_width"]
        )
        assert (
            type(layout["scroll_width"]) is int
            and layout["scroll_width"] <= layout["client_width"] + 1
        )
        assert type(layout["stars"]) is list and len(layout["stars"]) == 2
        assert all(
            set(star) == {"width", "height"}
            and all(type(v) in (int, float) and math.isfinite(v) and v >= 44 for v in star.values())
            for star in layout["stars"]
        )
        assert set(value["screenshots"]) == {"normal.png", "evidence.png"}
        for leaf, expected in value["screenshots"].items():
            image = files.read_bounded(path.parent / leaf, 10 * 1024 * 1024)
            assert image.startswith(b"\x89PNG\r\n\x1a\n") and files.digest_bytes(image) == expected
        _originals(path.parent / "http-proof.json", value, manifest)
        hashes[name] = files.digest_bytes(raw)
    assert set(hashes) == set(PROJECTS) and browser.asset_manifest() == manifest["assets"]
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


def _browser(output, manifest, environment):
    path = output / "browser-manifest.json"
    support.save(output, path.name, manifest, cap=256 * 1024)
    manifest_hash = files.digest_bytes(files.read_bounded(path, 256 * 1024))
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
    env.update(dict.fromkeys(FLAGS, "1"))
    env.update(
        LAICAI_MARKET_ANALYSIS_MARKERS_LIVE_MANIFEST=str(path),
        LAICAI_MARKET_ANALYSIS_MARKERS_LIVE_SHA256=manifest_hash,
        LAICAI_MARKET_ANALYSIS_MARKERS_LIVE_OUTPUT=str(output / "browser"),
        LAICAI_MARKET_ANALYSIS_MARKERS_LIVE_RESULTS=str(output / "results.json"),
        CI="1",
        NO_COLOR="1",
    )
    started = support.now()
    code = browser._execute(
        [
            str(browser.NODE),
            str(browser.CLI),
            "test",
            "--config",
            str(ROOT / "frontend/playwright.market-analysis-markers-live.config.ts"),
            "--workers=1",
            "--retries=0",
            "--global-timeout=110000",
        ],
        env,
        output / "browser.log",
        120,
    )
    finished = support.now()
    assert type(code) is int and code == 0
    return _proofs(output, manifest, manifest_hash, started=started, finished=finished)


def _exercise(lease, output, receipt):
    engine = current = None
    launched = False
    before = primary = None
    cleanup = []
    environment = support.environment(lease)
    try:
        receipt["stage"] = "preparing"
        engine = create_database_engine(lease.settings)
        receipt["identity"] = resources.identity(engine)
        prepared = _prepare(engine)
        support.save(output, "preparation.json", prepared)
        resources.quiesce(engine)
        before = _catalog(engine)
        support.save(output, "catalog-before.json", before)
        receipt["stage"] = "starting_normal_api"
        support.require_port_free(environment)
        launched = True
        current, runtime = support.start(output, lease, environment, receipt, label="first")
        _runtime(runtime)
        markers, marker_http = _get(output, MARKERS, "public-analysis-markers.json")
        quotes, quote_http = _get(output, QUOTES, "public-quotes.json")
        _wire(markers, quotes)
        assets = browser.asset_manifest()
        manifest = {
            "contract": "market-analysis-markers-live/v1",
            "api_origin": ORIGIN,
            "created_at": support.now(),
            "runtime": runtime,
            "assets": assets,
            "markers": markers,
            "quotes": quotes,
        }
        receipt.update(
            stage="reading_built_browser", markers_http=marker_http, quotes_http=quote_http
        )
        receipt["browser"] = _browser(output, manifest, environment)
        _, _, runtime_raw = support.get(RUNTIME)
        assert _same(files.strict_json(runtime_raw), runtime)
        assert support.anchor(environment) == current
        receipt["normal_api_http_actual"] = True
    except BaseException as error:
        primary = error
    finally:
        if current is not None:
            try:
                support.stop(current, environment)
                current, launched = None, False
                receipt["first"]["stop_confirmed"] = True
                receipt["api_stopped_at"] = support.now()
                receipt["final_api_logs"] = support.seal_logs(output, "final-stopped")
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
        elif launched:
            cleanup.append(support.OutcomeUnconfirmed())
        if engine is not None:
            try:
                resources.quiesce(engine)
                after = _catalog(engine)
                support.save(output, "catalog-after.json", after)
                assert before is not None and after == before
                receipt["all_64_tables_protection_and_sequences_unchanged"] = True
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
            try:
                engine.dispose()
            except BaseException:
                cleanup.append(support.OutcomeUnconfirmed())
        outcome = support.final_failure(primary, cleanup)
        if outcome is not None:
            if support.unknown(outcome) or resources.preserved(outcome):
                raise support.OutcomeUnconfirmed() from None
            raise outcome from None


@pytest.mark.integration
@pytest.mark.skipif(
    any(os.environ.get(flag) != "1" for flag in FLAGS),
    reason="Explicit normal analysis-marker service and owned TEST flags required",
)
def test_normal_registration_metadata_reaches_four_widths_over_normal_api(
    monkeypatch, record_property
):
    for key in support.GATES:
        monkeypatch.setenv(key, "0")
    settings = _settings()
    if os.name != "nt" or not shutil.which("pwsh"):
        raise support.ServiceRejected("PLATFORM_REQUIRED")
    output = (
        ROOT
        / "artifacts"
        / (
            "market-analysis-markers-service-"
            + datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ-")
            + uuid4().hex
        )
    )
    output.mkdir()
    record_property("artifact_directory", str(output))
    receipt = {
        "contract": "market-analysis-markers-service-acceptance/v1",
        "status": "not_completed",
        "started_at": support.now(),
        "source_or_worker_started": False,
        "owned_database_cleaned": False,
        "browser": {"status": "not_run"},
    }
    try:
        with isolated_process_database(settings, preserve_on_error_codes=PRESERVE) as lease:
            _exercise(lease, output, receipt)
        receipt.update(status="passed", owned_database_cleaned=True, finished_at=support.now())
    except BaseException as error:
        receipt.update(
            status="unconfirmed" if support.unknown(error) else "failed",
            reason_code=support.safe_reason(error),
            finished_at=support.now(),
        )
        raise
    finally:
        if "identity" in receipt:
            record_property("owned_database_name", receipt["identity"]["database"])
            record_property("owned_database_oid", receipt["identity"]["oid"])
        support.save(output, "receipt.json", receipt)


def _example():
    """Explicit pure protocol examples, never inserted or labelled actual output."""
    identities = [
        {
            key: getattr(item, key)
            for key in ("id", "symbol", "venue", "name", "asset_type", "currency", "timezone")
        }
        for item in configured_instruments()
    ]
    clock = "2026-10-21T04:00:00Z"
    markers = {
        "contract": "market-analysis-markers/v1",
        "scope": "real",
        "checked_at": clock,
        "expires_at": "2026-10-21T04:01:00Z",
        "capacity": 200,
        "items": [
            {
                "instrument": identity,
                "registered_release_count": 2 if index == 0 else 0,
                "fixed_ma": {
                    "state": "not_collected" if index == 0 else "not_applicable",
                    "observation": None,
                    "quality": None,
                },
            }
            for index, identity in enumerate(identities)
        ],
    }
    quotes = {
        "contract": "market-summaries/v1",
        "checked_at": clock,
        "expires_at": "2026-10-21T04:01:00Z",
        "items": [
            {
                "instrument": identity,
                "availability": "not_collected",
                "reason_code": "MARKET_SUMMARY_NOT_COLLECTED",
                "quote": None,
                "quality": {"status": "unavailable", "reason_code": "NOT_COLLECTED"},
            }
            for identity in identities
        ],
    }
    runtime = {
        "contract": "local-runtime/v2",
        "scope": "api_process",
        "schema_revision": support.HEAD,
        "source_fingerprint": "a" * 64,
        "database_target_fingerprint": "b" * 64,
        "access_policy_fingerprint": "c" * 64,
        "api_instance_id": "2ae704ae-7b43-4116-9299-af938596b634",
        "started_at": "2026-10-21T03:59:00+00:00",
    }
    return markers, quotes, runtime


def test_registration_protocol_keeps_unknown_prices_and_no_ma():
    markers, quotes, _ = _example()
    _wire(markers, quotes)
    changed = deepcopy(markers)
    changed["items"][0]["registered_release_count"] = 3
    with pytest.raises(AssertionError):
        _wire(changed, quotes)


@pytest.mark.parametrize("target", ["no_flags", "wrong_database", "query", "pg_override"])
def test_live_settings_reject_before_any_resource(monkeypatch, target):
    for key in list(os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    for key in FLAGS:
        monkeypatch.setenv(key, "1")
    url = "postgresql+psycopg://laicai:SYNTHETIC_LOCAL_ONLY@127.0.0.1:15432/" + ADMIN_NAME
    if target == "no_flags":
        monkeypatch.delenv(FLAGS[0])
    elif target == "wrong_database":
        url += "_other"
    elif target == "query":
        url += "?application_name=unexpected"
    else:
        monkeypatch.setenv("PGSERVICE", "SYNTHETIC_ONLY")
    monkeypatch.setenv(ADMIN, url)
    with pytest.raises(support.ServiceRejected) as captured:
        _settings()
    assert "SYNTHETIC" not in str(captured.value)


def test_preparation_uses_only_normal_service_commands(monkeypatch):
    calls, configs = [], {}
    session = SimpleNamespace(begin=lambda: nullcontext())
    monkeypatch.setattr(__import__(__name__), "Session", lambda _engine: nullcontext(session))

    def create(_session, command):
        calls.append("create")
        configs[1] = command.config.model_dump(mode="json")
        return {"id": "original-public-draft"}

    def update(_session, _identifier, command):
        calls.append("update")
        configs[command.expected_revision + 1] = command.config.model_dump(mode="json")

    def publish(_session, _identifier, command):
        calls.append("publish")
        revision = command.expected_revision
        return {
            "id": "public-release-" + str(revision),
            "version": revision,
            "config": configs[revision],
            "config_hash": digest(configs[revision]),
        }

    monkeypatch.setattr(service, "create_draft", create)
    monkeypatch.setattr(service, "update_draft", update)
    monkeypatch.setattr(service, "validate_draft", lambda *_: {"validation": {"passed": True}})
    monkeypatch.setattr(service, "publish_draft", publish)
    monkeypatch.setattr(service, "change_instance", lambda *_: {"desired_state": "paused"})
    monkeypatch.setattr(service, "change_visibility", lambda *_: {"archived": True})
    result = _prepare(object())
    assert calls == ["create", "publish", "update", "publish", "update", "publish"]
    assert result["registered_release_count"] == {"XSHG:510300": 2, "XSHG:600519": 0}
    assert all(item["instrument_ids"] == ["XSHG:510300"] for item in result["original_configs"])
    assert result["research_or_worker_run"] is False


def _pure_http(tmp_path):
    markers, quotes, runtime = _example()
    catalog_value = {
        "catalog_source": "registered_catalog",
        "items": [item.model_dump(mode="json") for item in configured_instruments()],
    }
    proof = {
        "started_at": "2026-10-21T03:59:59+00:00",
        "finished_at": "2026-10-21T04:00:01+00:00",
        "markers": markers,
        "quotes": quotes,
        "runtime": runtime,
        "catalog": catalog_value,
    }
    responses = []
    for path, body in (
        (MARKERS, markers),
        (QUOTES, quotes),
        (RUNTIME, runtime),
        (CATALOG, catalog_value),
    ):
        raw = files.json_bytes(body)
        responses.append(
            {
                "path": path,
                "query": "",
                "status": 200,
                "requested_at": "2026-10-21T04:00:00+00:00",
                "received_at": "2026-10-21T04:00:00+00:00",
                "sha256": files.digest_bytes(raw),
                "raw_base64": base64.b64encode(raw).decode("ascii"),
                "body": body,
            }
        )
    value = {"contract": "market-analysis-markers-live-http/v1", "responses": responses}
    path = tmp_path / "http-proof.json"
    return path, proof, {"markers": markers, "quotes": quotes, "runtime": runtime}, value


@pytest.mark.parametrize("mutation", [None, "raw_body", "base64", "future", "wrong_runtime"])
def test_browser_original_bytes_and_clocks_are_bound(tmp_path, mutation):
    path, proof, manifest, value = _pure_http(tmp_path)
    if mutation == "raw_body":
        value["responses"][0]["body"] = {"fabricated": True}
    elif mutation == "base64":
        value["responses"][0]["raw_base64"] += "!"
    elif mutation == "future":
        value["responses"][0]["received_at"] = "2026-10-22T04:00:00+00:00"
    elif mutation == "wrong_runtime":
        manifest = deepcopy(manifest)
        manifest["runtime"]["api_instance_id"] = str(uuid4())
    raw = files.json_bytes(value)
    path.write_bytes(raw)
    proof["http_sha256"] = files.digest_bytes(raw)
    if mutation is None:
        _originals(path, proof, manifest)
    else:
        with pytest.raises((AssertionError, ValueError)):
            _originals(path, proof, manifest)


@pytest.mark.parametrize("unknown", [False, True])
def test_browser_runner_has_fixed_command_public_env_and_budget(tmp_path, monkeypatch, unknown):
    manifest = {"contract": "SYNTHETIC_PURE_ONLY"}
    seen = []

    def execute(command, environment, _log, timeout):
        seen.append((command, environment, timeout))
        assert timeout == 120
        assert not any(
            key.upper().startswith("PG") or key.endswith("DATABASE_URL") for key in environment
        )
        assert environment["LAICAI_MARKET_ANALYSIS_MARKERS_LIVE_SHA256"]
        assert command[-3:] == ["--workers=1", "--retries=0", "--global-timeout=110000"]
        if unknown:
            raise support.OutcomeUnconfirmed()
        return 0

    monkeypatch.setattr(browser, "_execute", execute)
    monkeypatch.setattr(
        __import__(__name__), "_proofs", lambda *_args, **_kwargs: {"status": "passed"}
    )
    if unknown:
        with pytest.raises(support.OutcomeUnconfirmed):
            _browser(tmp_path, manifest, {"LAICAI_DATABASE_URL": "SYNTHETIC_PRIVATE"})
    else:
        assert _browser(tmp_path, manifest, {}) == {"status": "passed"}
    assert len(seen) == 1


@pytest.mark.parametrize(
    "failure", ["start", "stop", "dispose", "browser_known", "browser_unknown"]
)
def test_owned_cleanup_graph_preserves_unknown_and_cleans_known_failures(
    tmp_path, monkeypatch, failure
):
    module = __import__(__name__)
    calls = []
    engine = SimpleNamespace(dispose=lambda: calls.append("dispose"))
    if failure == "dispose":

        def dispose():
            raise ValueError("SYNTHETIC_DISPOSE")

        engine.dispose = dispose
    monkeypatch.setattr(support, "environment", lambda _: {})
    monkeypatch.setattr(module, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(resources, "identity", lambda _: {})
    monkeypatch.setattr(module, "_prepare", lambda _: {})
    monkeypatch.setattr(resources, "quiesce", lambda _: calls.append("quiesce"))
    monkeypatch.setattr(module, "_catalog", lambda _: {"unchanged": True})
    monkeypatch.setattr(support, "require_port_free", lambda _: None)
    monkeypatch.setattr(support, "seal_logs", lambda *_: {})
    monkeypatch.setattr(support, "save", lambda *_args, **_kwargs: None)
    markers, quotes, runtime = _example()

    def start(*_args, **_kwargs):
        calls.append("start")
        if failure == "start":
            raise ValueError("SYNTHETIC_POST_LAUNCH")
        return {"owned": True}, runtime

    def stop(*_args):
        calls.append("stop")
        if failure == "stop":
            raise ValueError("SYNTHETIC_STOP")

    def run(*_args):
        if failure == "browser_unknown":
            error = RuntimeError("SYNTHETIC_WRAPPER")
            error.__cause__ = support.OutcomeUnconfirmed()
            raise error
        if failure == "browser_known":
            raise ValueError("SYNTHETIC_BROWSER_CHECK")
        return {"status": "passed"}

    monkeypatch.setattr(support, "start", start)
    monkeypatch.setattr(support, "stop", stop)
    monkeypatch.setattr(
        module, "_get", lambda _out, path, _leaf: (markers if path == MARKERS else quotes, {})
    )
    monkeypatch.setattr(browser, "asset_manifest", lambda: {})
    monkeypatch.setattr(module, "_browser", run)
    monkeypatch.setattr(support, "get", lambda _: (runtime, {}, files.json_bytes(runtime)))
    monkeypatch.setattr(support, "anchor", lambda _: {"owned": True})
    expected = ValueError if failure == "browser_known" else support.OutcomeUnconfirmed
    with pytest.raises(expected):
        _exercise(SimpleNamespace(settings=None), tmp_path, {"first": {}})
    assert calls.count("stop") == (0 if failure == "start" else 1)
    assert calls.count("quiesce") == 2
