"""Finite owned TEST TCP/built-UI chain; never allocates resources on import."""

import hashlib
import json
import os
import struct
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen

import current_api_monitor_browser as browser
from process_database_support import RedactedEnvironment
from release_results_live_api import owned_api
from test_release_results_pg import IDENTITY_FIELDS, fingerprint, seed

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "release-results-normal-tcp-built/v1"
ORIGIN = "http://127.0.0.1:8048"
FLAGS = ("LAICAI_RELEASE_RESULTS_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
CONFIG = ROOT / "frontend/playwright.release-results-live.config.ts"


def now():
    return datetime.now(UTC).isoformat()


def save(output, name, value):
    body = json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2).encode()
    assert len(body) <= 8 * 1024 * 1024
    path = output / name
    with path.open("xb") as stream:
        stream.write(body)


def read(path):
    assert path.is_file() and not path.is_symlink() and path.stat().st_size <= 8 * 1024 * 1024
    return json.loads(path.read_bytes())


def leaf(root, relative):
    assert isinstance(relative, str) and relative and not Path(relative).is_absolute()
    path = (root / relative).resolve(strict=True)
    assert path.is_relative_to(root.resolve()) and path != root.resolve()
    return path


def verify_browser(output, manifest_path, *, assets=None):
    from urllib.parse import parse_qsl, unquote, urlsplit

    output = Path(output).resolve(strict=True)
    manifest = read(manifest_path)
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assets = _release_browser_assets(
        read(output.parent / "asset-before.json") if assets is None else assets
    )
    origin = "http://127.0.0.1:4187"
    assert manifest["origin"] == origin and manifest["api_origin"] == ORIGIN
    release = manifest["release"]
    instrument = release["config"]["instrument_ids"][0]
    prefix = f"/api/v1/strategies/releases/{release['id']}"
    report_path = f"/api/v1/backtests/reports/{manifest['report']['id']}"
    reference_path = prefix + "/backtests/" + manifest["normal_report_run_id"]
    normal_run = next(
        run for run in manifest["backtests"] if run["id"] == manifest["normal_report_run_id"]
    )
    assert normal_run["report_id"] == manifest["report"]["id"]
    projects = {
        "desktop": (1440, 900),
        "tablet": (1024, 768),
        "mobile": (390, 844),
        "narrow-320": (320, 844),
    }
    screenshots = {
        "core": {"core-fixed-release.png"},
        "pagination": {"accounts-complete-prefix.png"},
        "report": {
            "normal-fixed-report.png",
            "normal-report-complete-canvas.png",
            "normal-report-full-cash-and-evidence.png",
        },
        "navigation": {"frozen-configuration-inline.png", "account-identifiers-inline.png"},
    }
    result = read(output / "results.json")
    assert result["stats"]["expected"] == 16
    assert all(result["stats"][key] == 0 for key in ("unexpected", "flaky", "skipped"))
    assert result["errors"] == []
    proofs = list(output.glob("browser/**/release-results-live-proof.json"))
    assert len(proofs) == 16
    pairs, count, pictures = set(), 0, []
    for path in proofs:
        proof = read(path)
        assert proof["contract"] == "release-results-live-browser-proof/v1"
        assert proof["manifest_sha256"] == digest
        assert proof["body_assertions_completed"] is True
        assert proof["runner_status_at_seal"] == "passed"
        assert proof["document_capture"] == "actual" and proof["document_id"]
        assert all(proof[key] == [] for key in ("page_errors", "rejected", "runner_errors_at_seal"))
        assert proof["original_body_error"] is None
        assert proof["origin"] == origin and proof["api_origin"] == ORIGIN
        project, scenario = proof["project"], proof["scenario"]
        assert project in projects and scenario in screenshots
        assert (project, scenario) not in pairs
        pairs.add((project, scenario))
        assert proof["viewport"] == dict(zip(("width", "height"), projects[project], strict=True))
        assert proof["assets"] == assets
        requests = proof["received_http"]
        assert isinstance(requests, list) and requests
        assert [item["id"] for item in requests] == list(range(1, len(requests) + 1))
        captured, tokens, pages = set(), {}, {"accounts": [], "backtests": []}
        predictions, reports, references = [], 0, []
        body_files = set()
        for item in requests:
            assert item["method"] == "GET" and item["capture"] == "actual_bytes"
            assert item["status"] == 200 and item["failure"] is None
            body_path = leaf(output, item["body_file"])
            assert body_path.parent == path.parent and body_path not in body_files
            body_files.add(body_path)
            body = body_path.read_bytes()
            assert 0 < len(body) == item["body_bytes"] <= 8 * 1024 * 1024
            assert hashlib.sha256(body).hexdigest() == item["body_sha256"]
            count += 1
            url = urlsplit(item["url"])
            assert f"{url.scheme}://{url.netloc}" == origin and not url.fragment
            raw_query = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
            query = dict(raw_query)
            assert len(query) == len(raw_query)
            pathname = unquote(url.path)
            if not url.path.startswith("/api/"):
                assert url.path in assets and item["body_sha256"] == assets[url.path]
                assert query == (
                    {
                        "page": "strategies",
                        "strategy_from": "strategies",
                        "release": release["id"],
                        "release_scope": "fixture",
                        "release_instrument": instrument,
                    }
                    if url.path == "/"
                    else {}
                )
                captured.add(url.path)
                continue
            headers = item["headers"]
            assert isinstance(headers, list) and all(
                isinstance(header, dict)
                and set(header) == {"name", "value"}
                and isinstance(header["name"], str)
                and isinstance(header["value"], str)
                for header in headers
            )
            assert [
                header["value"] for header in headers if header["name"].lower() == "cache-control"
            ] == ["no-store"]
            value = json.loads(body)
            captured.add(pathname)
            if pathname in {prefix, prefix + "/runtime"}:
                assert query == {}
                if pathname == prefix:
                    assert value == release
            elif pathname == prefix + "/observations":
                assert query == {"limit": "20"}
                assert value["items"] == [] and value["next_cursor"] is None
            elif pathname == f"/api/v1/predictions/releases/{release['id']}":
                assert query in (
                    {"scope": "formal", "limit": "20"},
                    {"scope": "backfill", "limit": "20"},
                )
                assert value["scope"] == query["scope"]
                assert value["items"] == [] and value["next_cursor"] is None
                predictions.append(query["scope"])
            elif pathname in {prefix + "/accounts", prefix + "/backtests"}:
                kind = pathname.rsplit("/", 1)[1]
                base = {"scope": "fixture", "instrument_id": instrument, "limit": "20"}
                if kind == "accounts":
                    base["include_archived"] = "true"
                if set(query) == set(base):
                    assert query == base
                    offset = 0
                else:
                    assert set(query) == set(base) | {"context", "cursor"}
                    assert all(query[key] == expected for key, expected in base.items())
                    offset = tokens[(kind, query["context"], query["cursor"])]
                    assert value["context"] == query["context"]
                assert value["release_id"] == release["id"]
                assert value["instrument_id"] == instrument and value["scope"] == "fixture"
                assert value["config_hash"] == release["config_hash"]
                assert value["code_hash"] == release["code_hash"]
                assert value["contract"] == f"strategy-release-{kind}/v1"
                if kind == "accounts":
                    assert value["include_archived"] is True
                    assert value["simulation_enabled"] is False
                expected = manifest[kind]
                assert value["total_count"] == len(expected)
                assert value["items"] == expected[offset : offset + 20]
                assert bool(value["next_cursor"]) is (offset + 20 < len(expected))
                if value["next_cursor"] is not None:
                    tokens[(kind, value["context"], value["next_cursor"])] = offset + 20
                pages[kind].append(value)
            elif scenario == "report" and pathname == reference_path:
                assert query == {
                    "scope": "fixture",
                    "instrument_id": instrument,
                    "report_id": manifest["report"]["id"],
                }
                checked = _release_browser_reference(value, release, normal_run)
                references.append((item["id"], checked))
            elif scenario == "report" and pathname == report_path:
                assert query == {} and value == manifest["report"]
                assert len(references) == 1 and references[0][0] < item["id"]
                assert _release_browser_clock(value["created_at"]) <= references[0][1]
                reports += 1
            elif pathname in {
                "/api/v1/auth/session",
                "/api/v1/runtime",
                "/api/v1/market-categories",
                "/api/v1/instruments",
                "/api/v1/watchlist",
            }:
                assert query == {}
            elif pathname in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
                assert query == {"scope": "real"}
            else:
                assert pathname == "/api/v1/system/alerts"
                assert query == {"scope": "real", "status": "active", "limit": "20"}
        assert "/" in captured
        assert any(name.startswith("/assets/") and name.endswith(".js") for name in captured)
        assert any(name.startswith("/assets/") and name.endswith(".css") for name in captured)
        assert {prefix, prefix + "/runtime", prefix + "/observations"} <= captured
        assert predictions == (["formal", "backfill"] if scenario == "core" else ["formal"])
        assert reports == (1 if scenario == "report" else 0)
        assert len(references) == (1 if scenario == "report" else 0)
        for kind in ("accounts", "backtests"):
            assert pages[kind] and pages[kind][0]["items"] == manifest[kind][:20]
            if scenario == "pagination":
                assert [len(page["items"]) for page in pages[kind]] == (
                    [20, 1] if kind == "accounts" else [20, 20, 20, 20, 20, 11]
                )
                assert len({page["context"] for page in pages[kind]}) == 1
                assert [item for page in pages[kind] for item in page["items"]] == manifest[kind]
        assert len(proof["screenshots"]) == len(screenshots[scenario])
        assert {Path(shot["file"]).name for shot in proof["screenshots"]} == screenshots[scenario]
        for shot in proof["screenshots"]:
            shot_path = leaf(output, shot["file"])
            assert shot_path.parent == path.parent and shot["file"] not in pictures
            body = shot_path.read_bytes()
            assert body[:8] == b"\x89PNG\r\n\x1a\n"
            dimensions = (shot["width"], shot["height"])
            assert struct.unpack(">II", body[16:24]) == dimensions == projects[project]
            assert hashlib.sha256(body).hexdigest() == shot["sha256"]
            pictures.append(shot["file"])
    assert pairs == {
        (project, scenario)
        for project in ("desktop", "tablet", "mobile", "narrow-320")
        for scenario in ("core", "pagination", "report", "navigation")
    }
    assert len(pictures) == 28 and count > 0
    return {"cases": 16, "captured_bodies": count, "screenshots": pictures, "assets": assets}


def _release_browser_clock(value):
    import re

    assert isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value
    )
    return datetime.fromisoformat(value)


def _release_browser_reference(value, release, run):
    assert isinstance(value, dict) and set(value) == {
        "contract",
        "release_id",
        "instrument_id",
        "scope",
        "config_hash",
        "code_hash",
        "checked_at",
        "item",
    }
    assert value["contract"] == "strategy-release-backtest/v1"
    assert value["release_id"] == release["id"]
    assert value["instrument_id"] == release["config"]["instrument_ids"][0]
    assert value["scope"] == "fixture"
    assert value["config_hash"] == release["config_hash"]
    assert value["code_hash"] == release["code_hash"]
    assert isinstance(value["item"], dict)
    assert json.dumps(value["item"], sort_keys=True) == json.dumps(run, sort_keys=True)
    assert run["release_id"] == release["id"] and run["status"] == "succeeded"
    assert run["report_id"] is not None
    checked = _release_browser_clock(value["checked_at"])
    assert (
        max(
            _release_browser_clock(release["published_at"]),
            _release_browser_clock(run["created_at"]),
            _release_browser_clock(run["updated_at"]),
        )
        <= checked
    )
    return checked


def _release_browser_assets(value):
    import re

    assert isinstance(value, dict) and value
    normalized = {}
    for name, digest in value.items():
        assert isinstance(name, str) and isinstance(digest, str)
        assert re.fullmatch(r"[0-9a-f]{64}", digest)
        if name in {"index.html", "/"}:
            key = "/"
        else:
            key = name if name.startswith("/") else "/" + name
            assert re.fullmatch(r"/assets/[A-Za-z0-9_-][A-Za-z0-9._-]*", key)
        assert key not in normalized
        normalized[key] = digest
    assert "/" in normalized
    assert any(key.endswith(".js") for key in normalized)
    assert any(key.endswith(".css") for key in normalized)
    return normalized


def run_browser(output, manifest_path, deadline):
    assert all(os.environ.get(flag) == "1" for flag in FLAGS)
    assert not output.exists() and output.parent == manifest_path.parent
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
    environment.update(dict.fromkeys(FLAGS, "1"))
    environment.update(
        LAICAI_RELEASE_RESULTS_BROWSER_MANIFEST=str(manifest_path),
        LAICAI_RELEASE_RESULTS_BROWSER_OUTPUT=str(output),
    )
    bound = min(100, deadline - time.monotonic() - 15)
    assert bound >= 20
    execution = {"started_at": now(), "exit_code": None, "descendants_confirmed": False}
    try:
        code = browser._execute(
            [
                str(browser.NODE),
                str(browser.CLI),
                "test",
                "--config",
                str(CONFIG),
                "--workers=2",
                "--retries=0",
                f"--global-timeout={int((bound - 10) * 1000)}",
            ],
            environment,
            output.parent / "browser-runner.log",
            bound,
        )
        execution.update(exit_code=code, descendants_confirmed=True)
        assert code == 0
    finally:
        execution["finished_at"] = now()
        save(output.parent, "browser-execution.json", execution)
    return verify_browser(output, manifest_path)


def exercise(owned, output, receipt, deadline):
    resources = seed(owned, compute_report=True)
    assets = browser.asset_manifest()
    save(output, "asset-before.json", assets)
    before = fingerprint(owned.engine)
    save(output, "database-before.json", before)
    receipt["identity"] = owned.identity
    receipt["schema_revision"] = "0046_forward_simulation"
    originals = []

    def get(path):
        started = now()
        with urlopen(ORIGIN + path, timeout=5) as response:
            body = response.read(8 * 1024 * 1024 + 1)
            assert response.status == 200 and 0 < len(body) <= 8 * 1024 * 1024
            assert response.headers.get("Cache-Control") == "no-store"
            name = f"http-{len(originals):03d}.json"
            with (output / name).open("xb") as stream:
                stream.write(body)
            originals.append(
                {
                    "url": ORIGIN + path,
                    "status": response.status,
                    "file": name,
                    "sha256": hashlib.sha256(body).hexdigest(),
                    "bytes": len(body),
                    "headers": list(response.headers.items()),
                    "started_at": started,
                    "finished_at": now(),
                }
            )
            return json.loads(body)

    prefix = f"/api/v1/strategies/releases/{resources.release['id']}"
    with owned_api(owned.settings, output, deadline, receipt):
        release = get(prefix)
        assert release == resources.release and release["archived"] is True
        directories = {}
        for kind, total in (("accounts", 21), ("backtests", 111)):
            parameters = {
                "scope": "fixture",
                "instrument_id": resources.instrument_id,
                "limit": "20",
            }
            if kind == "accounts":
                parameters["include_archived"] = "true"
            context, items, lengths = None, [], []
            while True:
                page = get(prefix + "/" + kind + "?" + urlencode(parameters))
                assert page["total_count"] == total
                if context is not None:
                    assert page["context"] == context
                context = page["context"]
                items.extend(page["items"])
                lengths.append(len(page["items"]))
                if page["next_cursor"] is None:
                    break
                parameters.update(context=context, cursor=page["next_cursor"])
            assert lengths == ([20, 1] if kind == "accounts" else [20, 20, 20, 20, 20, 11])
            assert {item["account_id" if kind == "accounts" else "id"] for item in items} == set(
                resources.account_ids if kind == "accounts" else resources.run_ids
            )
            directories[kind] = items
        normal_id = resources.tickets[-1][0]
        run = next(item for item in directories["backtests"] if item["id"] == normal_id)
        report = get(f"/api/v1/backtests/reports/{run['report_id']}")
        assert report["run_id"] == normal_id and report["release_id"] == release["id"]
        save(output, "http-originals.json", originals)
        manifest = {
            "contract": "release-results-live-browser/v1",
            "schema_revision": receipt["schema_revision"],
            "api_origin": ORIGIN,
            "origin": "http://127.0.0.1:4187",
            "created_at": now(),
            "release": release,
            "newer_draft_name": resources.newer_draft_name,
            **directories,
            "report": report,
            "normal_report_run_id": normal_id,
        }
        save(output, "browser-manifest.json", manifest)
        receipt["browser"] = run_browser(output / "ui", output / "browser-manifest.json", deadline)
    after = fingerprint(owned.engine)
    save(output, "database-after.json", after)
    final_assets = browser.asset_manifest()
    save(output, "asset-after.json", final_assets)
    assert after == before and final_assets == assets
    receipt.update(database_unchanged=True, assets_unchanged=True)


def revalidate(output, *, receipt_name="receipt.json"):
    output = Path(output).resolve(strict=True)
    assert output.is_relative_to((ROOT / "artifacts").resolve())
    assert receipt_name in {"receipt.json", "receipt-candidate.json"}
    receipt = read(output / receipt_name)
    assert receipt["contract"] == CONTRACT and receipt["status"] == "passed"
    assert receipt["database_unchanged"] is True and receipt["assets_unchanged"] is True
    assert read(output / "database-before.json") == read(output / "database-after.json")
    assert read(output / "asset-before.json") == read(output / "asset-after.json")
    assert set(receipt["identity"]) == set(IDENTITY_FIELDS)
    originals = read(output / "http-originals.json")
    assert len(originals) == 10
    manifest = read(output / "browser-manifest.json")
    prefix = f"/api/v1/strategies/releases/{manifest['release']['id']}"
    parsed = []
    for original in originals:
        body = leaf(output, original["file"]).read_bytes()
        assert original["status"] == 200 and len(body) == original["bytes"]
        assert hashlib.sha256(body).hexdigest() == original["sha256"]
        assert datetime.fromisoformat(original["started_at"]) <= datetime.fromisoformat(
            original["finished_at"]
        )
        parsed.append(json.loads(body))
    assert originals[0]["url"] == ORIGIN + prefix and parsed[0] == manifest["release"]
    for kind, start, stop, counts in (
        ("accounts", 1, 3, [20, 1]),
        ("backtests", 3, 9, [20, 20, 20, 20, 20, 11]),
    ):
        pages = parsed[start:stop]
        assert [len(page["items"]) for page in pages] == counts
        context, items = pages[0]["context"], []
        for index, page in enumerate(pages):
            assert page["context"] == context and page["total_count"] == sum(counts)
            query = {
                "scope": "fixture",
                "instrument_id": manifest["release"]["config"]["instrument_ids"][0],
                "limit": "20",
                **({"include_archived": "true"} if kind == "accounts" else {}),
            }
            if index:
                query.update(context=context, cursor=pages[index - 1]["next_cursor"])
            assert originals[start + index][
                "url"
            ] == ORIGIN + prefix + "/" + kind + "?" + urlencode(query)
            assert (page["next_cursor"] is None) is (index == len(pages) - 1)
            items.extend(page["items"])
        assert items == manifest[kind]
    report = parsed[-1]
    assert report == manifest["report"]
    assert originals[-1]["url"] == ORIGIN + f"/api/v1/backtests/reports/{report['id']}"
    run = next(
        item for item in manifest["backtests"] if item["id"] == manifest["normal_report_run_id"]
    )
    assert (
        run["report_id"] == report["id"]
        and run["release_id"] == report["release_id"] == manifest["release"]["id"]
    )
    assert report["run_id"] == run["id"] and run["initial_cash"] == "999999999999.99"
    execution = read(output / "browser-execution.json")
    assert execution["exit_code"] == 0 and execution["descendants_confirmed"] is True
    assert verify_browser(output / "ui", output / "browser-manifest.json") == receipt["browser"]
    lifecycle = read(output / "api-lifecycle.json")
    assert lifecycle == receipt["api"]
    assert all(
        lifecycle[key] is True
        for key in (
            "thread_exit_confirmed",
            "socket_closed",
            "lifespan_shutdown_confirmed",
            "engine_dispose_confirmed",
            "sessions_returned",
        )
    )
    return receipt["identity"]
