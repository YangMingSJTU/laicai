"""One owned normal-API browser run; stopped-original evidence is re-opened independently."""

import hashlib
import math
import os
import re
import time
from datetime import timedelta
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlsplit
from xml.etree import ElementTree

import current_api_monitor_browser as native
import local_api_control_live_pg as base
from account_read_performance_browser import file_record, load

from laicai.market.stock_profile_read_contract import admit_read

ROOT = base.ROOT
ORIGIN = "http://127.0.0.1:8057"
PROJECTS = {
    "desktop": (1440, 900),
    "tablet": (1024, 768),
    "mobile": (390, 844),
    "narrow320": (320, 844),
}
SPEC = "stock-financial-metrics-live.spec.ts"
CASE = (
    "normal current EPS and average ROE use the original profile "
    "and native same-page financial anchor"
)
PROFILE = "/api/v1/instruments/XSHG:600519/stock-profile"
PAGE_QUERY = {
    "page": "market",
    "market_experiment_scope": "real",
    "market_experiment_instrument": "XSHG:600519",
    "market_observation_scope": "real",
    "market_observation_instrument": "XSHG:600519",
    "market_observation_kind": "fixed",
}


def run(output, manifest_path, *, deadline):
    assert deadline - time.monotonic() >= 105
    output, manifest_path = Path(output), Path(manifest_path)
    directory = output / "ui"
    assert not directory.exists()
    directory.mkdir()
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ"}
    }
    environment.update(
        LAICAI_STOCK_FINANCIAL_METRICS_LIVE_E2E="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_STOCK_FINANCIAL_METRICS_BROWSER_MANIFEST=str(manifest_path.resolve()),
        LAICAI_STOCK_FINANCIAL_METRICS_BROWSER_OUTPUT=str(directory.resolve()),
    )
    execution = {"started_at": base.now(), "exit_code": None, "descendants_confirmed": False}
    try:
        execution["exit_code"] = native._execute(
            [
                str(native.NODE),
                str(ROOT / "frontend/node_modules/@playwright/test/cli.js"),
                "test",
                "--config",
                str(ROOT / "frontend/playwright.stock-financial-metrics-live.config.ts"),
                "--workers=1",
                "--retries=0",
                "--global-timeout=90000",
            ],
            environment,
            output / "browser.log",
            min(100, deadline - time.monotonic() - 5),
        )
        execution["descendants_confirmed"] = True
    finally:
        execution["finished_at"] = base.now()
        if (output / "browser.log").exists():
            execution["log"] = {"file": "browser.log", **file_record(output / "browser.log")}
        base.save(output, "browser-execution.json", execution)
    return verify(output, manifest_path)


def page_url(value, *, fragment):
    parsed = urlsplit(value)
    assert (parsed.scheme, parsed.netloc, parsed.path, parsed.fragment) == (
        "http",
        "127.0.0.1:8057",
        "/",
        fragment,
    )
    pairs = parse_qsl(parsed.query, keep_blank_values=True)
    assert len(pairs) == len(PAGE_QUERY) and dict(pairs) == PAGE_QUERY


def allowed_api(value):
    path = unquote(value.path)
    pairs = tuple(sorted(parse_qsl(value.query, keep_blank_values=True)))
    simple = {"/api/v1/market-categories", "/api/v1/instruments", "/api/v1/watchlist"}
    simple |= {
        f"/api/v1/instruments/XSHG:600519/{name}"
        for name in (
            "overview",
            "stock-profile",
            "stock-profile-refresh",
            "stock-daily",
            "stock-daily-refresh",
            "stock-cash-evidence",
        )
    }
    if path in simple:
        assert not pairs
    elif path in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
        assert pairs == (("scope", "real"),)
    else:
        assert path == "/api/v1/system/alerts" and pairs == (
            ("limit", "20"),
            ("scope", "real"),
            ("status", "active"),
        )


def verify(output, manifest_path):
    output, manifest_path = Path(output), Path(manifest_path)
    directory = output / "ui"
    manifest, execution = load(manifest_path), load(output / "browser-execution.json")
    digest = file_record(manifest_path)["sha256"]
    assert set(manifest) == {
        "contract",
        "schema_revision",
        "origin",
        "created_at",
        "identity",
        "profile",
        "assets",
    }
    assert (
        manifest["contract"] == "stock-financial-metrics-browser/v1"
        and manifest["schema_revision"] == "0046_forward_simulation"
        and manifest["origin"] == ORIGIN
    )
    assert set(manifest["identity"]) == {
        "database",
        "oid",
        "owner",
        "owner_oid",
        "marker",
        "system_identifier",
    }
    assert "test" in manifest["identity"]["database"].split("_")
    assert (
        type(execution["exit_code"]) is int
        and execution["exit_code"] == 0
        and execution["descendants_confirmed"] is True
    )
    assert base.reopen(output, execution["log"])
    start, end = (
        base.control.clock(execution["started_at"]),
        base.control.clock(execution["finished_at"]),
    )
    assert base.control.clock(manifest["created_at"]) <= start <= end
    expected = manifest["profile"]
    admitted = admit_read(expected, now=base.control.clock(manifest["created_at"]))
    assert admitted.model_dump(mode="json") == expected
    assert (
        expected["contract"] == "stock-profile-read/v3"
        and expected["current_source_contract"] == "stock-profile/v3"
    )
    assert (
        expected["profile"]["contract"] == "stock-profile-projection/v2"
        and expected["profile"]["source_contract"] == "stock-profile/v3"
    )
    financials = expected["profile"]["financials"]
    assert (
        financials["eps_ttm_unit"] == "yuan_per_share" and financials["roe_average_unit"] == "ratio"
    )
    assert all(
        financials[key]["value"] is not None
        for key in ("revenue", "net_profit", "eps_ttm", "roe_average")
    )
    results = load(directory / "results.json")
    assert results["errors"] == [] and results["stats"]["expected"] == 4
    assert all(results["stats"][key] == 0 for key in ("unexpected", "flaky", "skipped"))
    terminals = []

    def walk(suites):
        for suite in suites:
            for spec in suite.get("specs", []):
                assert spec["ok"] is True and spec["title"] == CASE
                for test in spec["tests"]:
                    assert test["status"] == "expected" and len(test["results"]) == 1
                    terminal = test["results"][0]
                    assert (
                        terminal["status"] == "passed"
                        and terminal["errors"] == []
                        and terminal.get("error") is None
                    )
                    terminals.append(test["projectName"])
            walk(suite.get("suites", []))

    walk(results["suites"])
    assert sorted(terminals) == sorted(PROJECTS)
    xml = ElementTree.fromstring((directory / "junit.xml").read_bytes())
    assert xml.tag == "testsuites" and all(
        xml.get(key) == value
        for key, value in {"tests": "4", "failures": "0", "errors": "0", "skipped": "0"}.items()
    )
    suites = xml.findall("testsuite")
    assert len(suites) == 4 and sorted(item.get("hostname") for item in suites) == sorted(PROJECTS)
    for suite in suites:
        assert suite.get("name") == SPEC and all(
            suite.get(key) == value
            for key, value in {"tests": "1", "failures": "0", "errors": "0", "skipped": "0"}.items()
        )
        cases = suite.findall("testcase")
        assert (
            len(cases) == 1 and cases[0].get("name") == CASE and cases[0].get("classname") == SPEC
        )
    assert len(list(xml.iter("testcase"))) == 4 and not any(
        list(xml.iter(key)) for key in ("failure", "error", "skipped")
    )

    def reopen(relative, expected_file):
        assert (
            type(relative) is str
            and not Path(relative).is_absolute()
            and ".." not in Path(relative).parts
        )
        path = directory / relative
        assert path.resolve(strict=True).is_relative_to(directory.resolve())
        for parent in (path, *path.parents):
            assert not parent.is_symlink() and not parent.is_junction()
            if parent == directory:
                break
        assert path.stat().st_nlink == 1 and file_record(path) == expected_file
        return path.read_bytes()

    references, body_count, byte_count, screenshot_count = [], 0, 0, 0
    document_ids = set()
    for project, (width, height) in PROJECTS.items():
        proof_path = directory / project / "proof.json"
        proof = load(proof_path)
        assert set(proof) == {
            "contract",
            "project",
            "viewport",
            "manifest_sha256",
            "started_at",
            "finished_at",
            "completed",
            "context_closed",
            "url",
            "requests",
            "screenshots",
            "geometry",
            "anchor",
            "profile_reads",
            "financials",
            "errors",
            "rejected",
        }
        assert (
            proof["contract"] == "stock-financial-metrics-browser-proof/v1"
            and proof["project"] == project
            and proof["manifest_sha256"] == digest
        )
        assert (
            proof["viewport"] == {"width": width, "height": height}
            and proof["completed"] is proof["context_closed"] is True
        )
        assert (
            proof["errors"] == proof["rejected"] == []
            and type(proof["profile_reads"]) is int
            and proof["profile_reads"] == 1
        )
        assert proof["financials"] == financials
        proof_start = base.control.clock(proof["started_at"])
        proof_end = base.control.clock(proof["finished_at"])
        assert start <= proof_start <= proof_end <= end
        page_url(proof["url"], fragment="stock-financials")
        anchor = proof["anchor"]
        assert set(anchor) == {
            "from",
            "to",
            "document_id_before",
            "document_id_after",
            "header_bottom",
            "heading_top",
            "company_top",
            "financial_top",
            "current_section",
        }
        page_url(anchor["from"], fragment="")
        assert (
            anchor["to"] == proof["url"]
            and anchor["document_id_before"] == anchor["document_id_after"]
        )
        assert re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}",
            anchor["document_id_before"],
        )
        assert anchor["document_id_before"] not in document_ids
        document_ids.add(anchor["document_id_before"])
        assert all(
            type(anchor[key]) in (int, float) and math.isfinite(anchor[key])
            for key in ("header_bottom", "heading_top", "company_top", "financial_top")
        )
        assert 0 < anchor["header_bottom"] <= anchor["heading_top"] < height
        expected_section = (
            "stock-company"
            if abs(anchor["company_top"] - anchor["financial_top"]) <= 1
            else "stock-financials"
        )
        assert anchor["current_section"] == expected_section
        measure = proof["geometry"]
        assert set(measure) == {"client_width", "scroll_width", "controls", "text"}
        assert (
            type(measure["client_width"]) is int
            and 0 < measure["client_width"] <= width
            and type(measure["scroll_width"]) is int
            and measure["scroll_width"] > 0
            and measure["scroll_width"] <= measure["client_width"]
        )
        assert measure["controls"] and measure["text"]
        for item in measure["controls"]:
            assert set(item) == {"tag", "height", "left", "right"} and item["tag"] in {
                "button",
                "summary",
            }
            assert all(
                type(item[key]) in (int, float) and math.isfinite(item[key])
                for key in ("height", "left", "right")
            )
            assert (
                item["height"] >= 44
                and item["left"] >= -0.5
                and item["right"] <= measure["client_width"] + 0.5
            )
        for item in measure["text"]:
            assert set(item) == {"left", "right"} and all(
                type(item[key]) in (int, float) and math.isfinite(item[key])
                for key in ("left", "right")
            )
            assert item["left"] >= -0.5 and item["right"] <= measure["client_width"] + 0.5
        document_rows, profile_rows, asset_types = [], [], set()
        for sequence, row in enumerate(proof["requests"], 1):
            assert set(row) == {
                "id",
                "method",
                "url",
                "resource_type",
                "started_at",
                "finished_at",
                "status",
                "headers",
                "capture",
                "body_file",
                "body_bytes",
                "body_sha256",
            }
            assert (
                type(row["id"]) is int
                and row["id"] == sequence
                and row["method"] == "GET"
                and type(row["status"]) is int
                and row["status"] == 200
                and row["capture"] == "actual_bytes"
            )
            assert (
                type(row["body_bytes"]) is int
                and row["body_bytes"] > 0
                and row["body_file"].startswith(project + "/")
            )
            assert type(row["headers"]) is dict and all(
                type(k) is str and type(v) is str for k, v in row["headers"].items()
            )
            assert (
                proof_start
                <= base.control.clock(row["started_at"])
                <= base.control.clock(row["finished_at"])
                <= proof_end
            )
            body = reopen(
                row["body_file"], {"bytes": row["body_bytes"], "sha256": row["body_sha256"]}
            )
            body_count += 1
            byte_count += len(body)
            url = urlsplit(row["url"])
            assert (url.scheme, url.netloc, url.fragment) == ("http", "127.0.0.1:8057", "")
            if url.path.startswith("/api/"):
                allowed_api(url)
                assert (
                    row["headers"]["cache-control"] == "no-store"
                    and row["headers"]["content-type"].split(";")[0] == "application/json"
                )
                actual = base.control.decode(body)
                if unquote(url.path) == PROFILE:
                    profile_rows.append(row)
                    admitted = admit_read(
                        actual,
                        now=base.control.clock(row["finished_at"]) + timedelta(microseconds=31250),
                    )
                    assert admitted.model_dump(mode="json") == actual
                    assert actual == expected
            elif url.path == "/":
                page_url(row["url"], fragment="")
                assert hashlib.sha256(body).hexdigest() == manifest["assets"]["index.html"]
                assert row["resource_type"] == "document"
                document_rows.append(row)
            else:
                assert (
                    not url.query
                    and url.path[1:] in manifest["assets"]
                    and url.path != "/index.html"
                )
                assert hashlib.sha256(body).hexdigest() == manifest["assets"][url.path[1:]]
                asset_types.add(Path(url.path).suffix)
        assert len(document_rows) == len(profile_rows) == 1
        assert {".js", ".css"} <= asset_types
        assert len(proof["screenshots"]) == 2
        assert {shot["kind"] for shot in proof["screenshots"]} == {"cards", "expanded"}
        for shot in proof["screenshots"]:
            assert set(shot) == {"file", "bytes", "sha256", "width", "height", "kind"}
            assert shot["file"] == project + "/" + shot["kind"] + ".png"
            png = reopen(shot["file"], {"bytes": shot["bytes"], "sha256": shot["sha256"]})
            assert (
                png[:8] == b"\x89PNG\r\n\x1a\n"
                and int.from_bytes(png[16:20], "big") == shot["width"] == width
            )
            assert int.from_bytes(png[20:24], "big") == shot["height"]
            assert shot["height"] == height if shot["kind"] == "cards" else shot["height"] >= height
            screenshot_count += 1
        references.append({"project": project, **file_record(proof_path)})
    return {
        "contract": "stock-financial-metrics-browser-verified/v1",
        "cases": 4,
        "screenshots": screenshot_count,
        "captured_bodies": body_count,
        "captured_bytes": byte_count,
        "manifest_sha256": digest,
        "proofs": references,
    }
