"""Read-only replay of original normal browser downloads; import starts no resources."""

import csv
import hashlib
import io
import json
import math
import os
import re
import struct
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree

from release_report_link_live_pg import _link_release_config, _link_report, _link_run

ROOT = Path(__file__).resolve().parents[2]
ARTIFACTS = ROOT / "artifacts"
DIST = ROOT / "frontend" / "dist"
ORIGIN = "http://127.0.0.1:4188"
API = "http://127.0.0.1:8048"
LIMIT = 8 * 1024 * 1024
QUANTUM = timedelta(microseconds=31_250)
PROJECTS = {
    "desktop": (1440, 900),
    "tablet": (1024, 768),
    "mobile": (390, 844),
    "narrow-320": (320, 844),
}
COLUMNS = (
    "report_id",
    "kind",
    "data_mode",
    "quality",
    "release_id",
    "instrument_id",
    "currency",
    "unit",
    "as_of",
    "known_at",
    "strategy_nav",
    "benchmark_nav",
    "strategy_equity",
    "benchmark_equity",
    "strategy_return",
    "benchmark_return",
)
RAW_KEYS = {
    "bars",
    "dividends",
    "splits",
    "sessions",
    "entitlements",
    "evidence",
    "historical_volume",
    "historical_volume_at",
    "historical_volume_available_at",
    "open",
    "high",
    "low",
    "close",
    "volume",
    "open_price",
    "source_hash",
    "gross_per_share",
    "withholding_rate",
    "record_at",
    "ex_at",
    "pay_at",
}


def _closed(value, keys):
    assert type(value) is dict and set(value) == set(keys)


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _digest(value):
    assert type(value) is str and re.fullmatch(r"[a-f0-9]{64}", value)
    return value


def _uuid(value):
    assert type(value) is str and re.fullmatch(
        r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}", value
    )
    return value


def _time(value):
    assert type(value) is str and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value
    )
    result = datetime.fromisoformat(value)
    assert result.utcoffset() == timedelta(0)
    return result


def _json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            assert key not in result
            result[key] = value
        return result

    def invalid(_value):
        raise AssertionError("NONFINITE_SAVED_JSON")

    value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)

    def safe(item, depth=0):
        assert depth <= 64
        if type(item) is float:
            assert math.isfinite(item)
        elif type(item) is int:
            assert abs(item) <= 9_007_199_254_740_991
        elif type(item) is dict:
            for key, child in item.items():
                assert type(key) is str
                safe(child, depth + 1)
        elif type(item) is list:
            for child in item:
                safe(child, depth + 1)
        else:
            assert item is None or type(item) in {str, bool}

    safe(value)
    return value


def _same(left, right):
    assert type(left) is type(right)
    if type(left) is dict:
        assert set(left) == set(right)
        for key in left:
            _same(left[key], right[key])
    elif type(left) is list:
        assert len(left) == len(right)
        for a, b in zip(left, right, strict=True):
            _same(a, b)
    else:
        assert left == right


def _guard(path):
    path = Path(path)
    assert path.is_absolute() and ".." not in path.parts
    assert all(not item.is_symlink() and not item.is_junction() for item in (path, *path.parents))
    return path.resolve(strict=True)


def _bytes(path, maximum=LIMIT):
    path = _guard(path)
    assert path.is_file() and path.stat().st_nlink == 1
    assert 0 < path.stat().st_size <= maximum
    with path.open("rb") as stream:
        raw = stream.read(maximum + 1)
    assert 0 < len(raw) <= maximum
    return raw


def _read(path):
    return _json(_bytes(path))


def _file(output, relative, parent, used):
    assert type(relative) is str and relative and "\\" not in relative and ":" not in relative
    pure = PurePosixPath(relative)
    assert not pure.is_absolute() and pure.as_posix() == relative and ".." not in pure.parts
    path = _guard(output / relative)
    assert path.is_relative_to(output) and path.parent == parent
    key = os.path.normcase(str(path))
    assert key not in used
    used.add(key)
    return _bytes(path)


def _assets():
    directory = _guard(DIST)
    assert directory.is_dir()
    paths = sorted(directory.rglob("*"))
    assert len(paths) <= 256
    result, total = {}, 0
    for path in paths:
        _guard(path)
        if path.is_dir():
            continue
        relative = path.relative_to(directory).as_posix()
        assert relative == "index.html" or re.fullmatch(
            r"assets/[A-Za-z0-9_-][A-Za-z0-9._-]*", relative
        )
        raw = _bytes(path)
        total += len(raw)
        assert total <= 64 * 1024 * 1024
        result[relative] = _sha(raw)
    assert "index.html" in result and 1 <= len(result) <= 128
    return result


def _export(raw, report, format):
    assert 0 < len(raw) <= LIMIT
    if format == "json":
        _same(_json(raw), report)
        return
    assert format == "csv"
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    data = report["result"]
    spec = data["manifest"]["input"]
    for point in data["series"]:
        numbers = [
            point["strategy"]["nav"],
            point["benchmark"]["nav"],
            point["strategy"]["equity"],
            point["benchmark"]["equity"],
            point["strategy_daily_return"],
            point["benchmark_daily_return"],
        ]
        for number in numbers:
            assert number is None or (
                type(number) is str
                and re.fullmatch(r"-?\d+(?:\.\d+)?", number)
                and Decimal(number).is_finite()
            )
        writer.writerow(
            [
                report["id"],
                report["kind"],
                report["data_mode"],
                data["research_quality"],
                report["release_id"],
                spec["instrument_id"],
                spec["currency"],
                "nav=ratio;equity=currency",
                point["as_of"],
                point["known_at"],
                *numbers,
            ]
        )
    assert raw == ("\ufeff" + out.getvalue()).encode("utf-8")


def _source_free(value):
    if type(value) is dict:
        assert not RAW_KEYS.intersection(value)
        for item in value.values():
            _source_free(item)
    elif type(value) is list:
        for item in value:
            _source_free(item)


def _tcp_csv_originals(normal, targets, created_at):
    """Reopen actual TCP files; a decoded protocol body never substitutes for them."""
    from urllib.parse import parse_qsl, urlsplit

    expected = {target["report"]["id"]: target["report"] for target in targets}
    found, used = {}, set()
    receipts = sorted(normal.glob("http-*-receipt.json"))
    assert 2 <= len(receipts) <= 32
    for path in receipts:
        record = _read(path)
        _closed(
            record,
            ("url", "status", "file", "bytes", "sha256", "headers", "started_at", "finished_at"),
        )
        assert type(record["url"]) is str
        url = urlsplit(record["url"])
        assert f"{url.scheme}://{url.netloc}" == API and not url.fragment
        pairs = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
        assert len(pairs) == len(dict(pairs))
        if not (url.path.endswith("/export") and dict(pairs) == {"format": "csv"}):
            continue
        match = re.fullmatch(r"/api/v1/backtests/reports/([a-f0-9]{64})/export", url.path)
        assert match and match[1] in expected and match[1] not in found
        assert type(record["status"]) is int and record["status"] == 200
        assert _time(record["started_at"]) <= _time(record["finished_at"]) <= created_at
        assert type(record["file"]) is str and re.fullmatch(r"http-[0-9]{3}\.bin", record["file"])
        assert path.name == record["file"].removesuffix(".bin") + "-receipt.json"
        body = _file(normal, record["file"], normal, used)
        assert type(record["bytes"]) is int and record["bytes"] == len(body)
        assert _digest(record["sha256"]) == _sha(body)
        headers = record["headers"]
        assert type(headers) is list
        values = {}
        for header in headers:
            assert type(header) is list and len(header) == 2 and all(type(v) is str for v in header)
            values.setdefault(header[0].lower(), []).append(header[1])
        assert values.get("cache-control") == ["no-store"]
        assert values.get("x-content-type-options") == ["nosniff"]
        assert values.get("content-disposition") == [
            f'attachment; filename="backtest-{match[1]}.csv"'
        ]
        assert values.get("content-type") == ["text/csv; charset=utf-8"]
        assert values.get("content-length") == [str(len(body))]
        _export(body, expected[match[1]], "csv")
        found[match[1]] = body
    assert set(found) == set(expected)
    return found


def _geometry(value, viewport, *, button=False):
    _closed(
        value,
        (
            "x",
            "y",
            "right",
            "bottom",
            "width",
            "height",
            "client_width",
            "viewport_height",
            "header_bottom",
            "texts",
        ),
    )
    for key in set(value) - {"texts"}:
        assert type(value[key]) in {int, float} and math.isfinite(value[key])
    width, height = viewport
    client = value["client_width"]
    assert type(client) is int and 0 <= width - client <= 17
    assert value["viewport_height"] == height
    assert 0 <= value["header_bottom"] < height
    assert 0 <= value["x"] < value["right"] <= client
    assert value["header_bottom"] <= value["y"] < value["bottom"] <= height
    assert abs(value["right"] - value["x"] - value["width"]) <= 0.01
    assert abs(value["bottom"] - value["y"] - value["height"]) <= 0.01
    assert value["height"] >= (44 if button else 1)
    assert type(value["texts"]) is list and 1 <= len(value["texts"]) <= 32
    for text in value["texts"]:
        _closed(text, ("x", "y", "right", "bottom", "width", "height"))
        assert all(type(v) in {int, float} and math.isfinite(v) for v in text.values())
        assert 0 <= text["x"] < text["right"] <= client
        assert value["header_bottom"] <= text["y"] < text["bottom"] <= height
        assert text["width"] > 0 and text["height"] > 0
    return client


def _runner(output):
    execution = _read(output.parent / "browser-execution.json")
    _closed(execution, ("started_at", "finished_at", "exit_code", "descendants_confirmed"))
    assert type(execution["exit_code"]) is int and execution["exit_code"] == 0
    assert execution["descendants_confirmed"] is True
    begin, end = _time(execution["started_at"]), _time(execution["finished_at"])
    assert begin <= end
    report = _read(output / "results.json")
    assert report["errors"] == []
    assert all(
        type(report["stats"][k]) is int for k in ("expected", "unexpected", "flaky", "skipped")
    )
    assert report["stats"]["expected"] == 8
    assert all(report["stats"][k] == 0 for k in ("unexpected", "flaky", "skipped"))
    terminal = {}

    def walk(suites):
        assert type(suites) is list
        for suite in suites:
            for spec in suite.get("specs", []):
                assert spec["ok"] is True
                for test in spec["tests"]:
                    assert test["status"] == "expected" and test["expectedStatus"] == "passed"
                    assert len(test["results"]) == 1
                    result = test["results"][0]
                    assert result["status"] == "passed" and result["errors"] == []
                    assert result.get("error") is None
                    assert type(result["retry"]) is int and result["retry"] == 0
                    key = (spec["id"], test["projectName"])
                    assert key not in terminal
                    terminal[key] = spec["title"]
            walk(suite.get("suites", []))

    walk(report["suites"])
    assert len(terminal) == 8
    xml_raw = _bytes(output / "junit.xml", 1024 * 1024)
    assert b"<!DOCTYPE" not in xml_raw and b"<!ENTITY" not in xml_raw
    xml = ElementTree.fromstring(xml_raw)
    assert xml.tag == "testsuites"
    assert xml.get("tests") == "8" and all(
        xml.get(k) == "0" for k in ("failures", "errors", "skipped")
    )
    assert not any(list(xml.iter(tag)) for tag in ("failure", "error", "skipped"))
    assert len(xml.findall("testsuite")) == 4
    junit = set()
    for suite in xml.findall("testsuite"):
        project = suite.get("hostname")
        assert project in PROJECTS
        assert suite.get("tests") == "2"
        assert len(suite.findall("testcase")) == 2
        assert all(suite.get(k) == "0" for k in ("failures", "errors", "skipped"))
        for case in suite.findall("testcase"):
            assert case.get("classname") == "release-report-export-live.spec.ts"
            key = (project, case.get("name"))
            assert key not in junit
            junit.add(key)
    assert junit == {(project, title) for (_, project), title in terminal.items()}
    return begin, end, terminal


def verify_browser(output: Path, manifest_path: Path) -> dict:
    """Reopen original bounded files and original runner outcomes; never starts IO services."""
    from urllib.parse import parse_qsl, unquote, urlsplit

    output, manifest_path = _guard(output), _guard(manifest_path)
    assert output.is_dir() and output.is_relative_to(_guard(ARTIFACTS))
    assert manifest_path.parent == output.parent
    manifest_raw = _bytes(manifest_path)
    manifest = _json(manifest_raw)
    _closed(
        manifest,
        (
            "contract",
            "schema_revision",
            "api_origin",
            "origin",
            "created_at",
            "release",
            "accounts",
            "backtests",
            "targets",
        ),
    )
    assert manifest["contract"] == "release-report-export-live-browser/v1"
    assert manifest["schema_revision"] == "0046_forward_simulation"
    assert manifest["origin"] == ORIGIN and manifest["api_origin"] == API
    original_assets = _read(output.parent / "asset-before.json")
    _same(original_assets, _assets())
    assets = {
        "/" if name == "index.html" else "/" + name: _digest(digest)
        for name, digest in original_assets.items()
    }
    begin, end, terminal = _runner(output)
    assert _time(manifest["created_at"]) <= begin
    release = manifest["release"]
    _uuid(release["id"])
    _link_release_config(release)
    instrument = release["config"]["instrument_ids"][0]
    assert type(instrument) is str and re.fullmatch(r"TEST:[A-Za-z0-9._-]{1,47}", instrument)
    targets = manifest["targets"]
    assert type(targets) is list and len(targets) == 2
    for target in targets:
        _closed(target, ("target", "reference", "report"))
        _link_report(target, release)
        _source_free(target["report"])
    assert targets[0]["target"]["reportId"] != targets[1]["target"]["reportId"]
    assert targets[0]["target"]["runId"] != targets[1]["target"]["runId"]
    assert targets[1]["report"]["result"]["manifest"]["input"]["initial_cash"] == "999999999999.99"
    tcp_csv = _tcp_csv_originals(output.parent, targets, _time(manifest["created_at"]))
    prefix = f"/api/v1/strategies/releases/{release['id']}"
    used, documents, pairs, shots, downloaded = set(), set(), set(), [], []
    captured = total_bytes = 0
    paths = sorted(output.glob("browser/**/proof.json"))
    assert len(paths) == 8
    for proof_path in paths:
        proof = _read(proof_path)
        _closed(
            proof,
            (
                "contract",
                "scenario",
                "project",
                "title",
                "test_id",
                "started_at",
                "finished_at",
                "origin",
                "api_origin",
                "manifest_sha256",
                "assets",
                "viewport",
                "browser_version",
                "received_http",
                "screenshots",
                "downloads",
                "observations",
                "rejected",
                "page_errors",
                "body_assertions_completed",
                "original_body_error",
                "owned_context_closed",
                "runner_status_at_seal",
                "runner_errors_at_seal",
                "scope",
            ),
        )
        project, format = proof["project"], proof["scenario"]
        assert project in PROJECTS and format in {"json", "csv"} and (project, format) not in pairs
        pairs.add((project, format))
        title = (
            f"normal {format} export downloads exact admitted report and preserves source labels"
        )
        assert terminal.pop((proof["test_id"], project)) == proof["title"] == title
        assert proof["contract"] == "release-report-export-browser-proof/v2"
        assert proof["origin"] == ORIGIN and proof["api_origin"] == API
        assert proof["manifest_sha256"] == _sha(manifest_raw)
        _same(proof["assets"], assets)
        assert proof["body_assertions_completed"] is True and proof["owned_context_closed"] is True
        assert proof["original_body_error"] is False and proof["runner_status_at_seal"] == "passed"
        assert all(proof[k] == [] for k in ("rejected", "page_errors", "runner_errors_at_seal"))
        _same(
            proof["scope"],
            {
                "normal_tcp": True,
                "actual_download_files": True,
                "fixture_only": True,
                "live_policy_403": False,
                "worker": False,
            },
        )
        viewport = PROJECTS[project]
        _same(proof["viewport"], dict(zip(("width", "height"), viewport, strict=True)))
        started, finished = _time(proof["started_at"]), _time(proof["finished_at"])
        assert begin - QUANTUM <= started <= finished <= end + QUANTUM
        target = targets[0 if format == "json" else 1]
        selected, reference, report = target["target"], target["reference"], target["report"]
        expected_query = {
            "page": "strategies",
            "strategy_from": "strategies",
            "release": release["id"],
            "release_scope": "fixture",
            "release_instrument": instrument,
            "release_run": selected["runId"],
            "release_report": selected["reportId"],
        }

        def address(value, *, page=False, expected=expected_query):
            assert type(value) is str
            parsed = urlsplit(value)
            assert f"{parsed.scheme}://{parsed.netloc}" == ORIGIN and not parsed.fragment
            assert not parsed.username and not parsed.password
            entries = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
            assert len(entries) == len(dict(entries))
            query = dict(entries)
            if page:
                assert parsed.path == "/" and query == expected
            return parsed, unquote(parsed.path), query

        observations = proof["observations"]
        fields = {
            "no_export_before_click",
            "document_id",
            "entry_url",
            "control_geometry",
            "same_document",
        }
        if format == "csv":
            fields |= {"large_cash_text", "large_cash_geometry"}
        _closed(observations, fields)
        assert observations["no_export_before_click"] is True
        document = _uuid(observations["document_id"])
        assert observations["same_document"] == document and document not in documents
        documents.add(document)
        address(observations["entry_url"], page=True)
        controls = observations["control_geometry"]
        assert type(controls) is list and len(controls) == 2
        clients = {_geometry(g, viewport, button=True) for g in controls}
        if format == "csv":
            assert observations["large_cash_text"].split() == [
                "初始资金",
                "999,999,999,999.99",
                "CNY",
            ]
            clients.add(_geometry(observations["large_cash_geometry"], viewport))
        assert len(clients) == 1
        rows = proof["received_http"]
        assert type(rows) is list and 1 <= len(rows) <= 128
        assert [row["id"] for row in rows] == list(range(1, len(rows) + 1))
        report_path = f"/api/v1/backtests/reports/{selected['reportId']}"
        reference_path = prefix + "/backtests/" + selected["runId"]
        exports, references, reports, pages = {}, [], [], []
        page_assets, directory_counts = set(), {"accounts": 0, "backtests": 0}
        for row in rows:
            _closed(
                row,
                (
                    "id",
                    "phase",
                    "resource_type",
                    "method",
                    "url",
                    "requested_at",
                    "received_at",
                    "finished_at",
                    "status",
                    "headers",
                    "failure",
                    "capture",
                    "body_file",
                    "body_sha256",
                    "body_bytes",
                    "body_representation",
                ),
            )
            assert type(row["id"]) is int and type(row["status"]) is int
            assert row["method"] == "GET" and row["status"] == 200
            assert row["failure"] is None and row["capture"] == "actual_bytes"
            assert row["body_representation"] in {"protocol_body", "decoded_utf8_text_bom_removed"}
            assert row["phase"] in {"initial", "export-1", "export-2"}
            requested, received, ended = map(
                _time, (row["requested_at"], row["received_at"], row["finished_at"])
            )
            assert started <= requested <= received <= ended <= finished
            raw = _file(output, row["body_file"], proof_path.parent, used)
            assert type(row["body_bytes"]) is int and len(raw) == row["body_bytes"]
            assert _sha(raw) == _digest(row["body_sha256"])
            total_bytes += len(raw)
            assert total_bytes <= 512 * 1024 * 1024
            captured += 1
            parsed, pathname, query = address(row["url"])
            headers = row["headers"]
            assert type(headers) is list
            header_values = {}
            for header in headers:
                _closed(header, ("name", "value"))
                assert type(header["name"]) is str and type(header["value"]) is str
                header_values.setdefault(header["name"].lower(), []).append(header["value"])
            if not pathname.startswith("/api/"):
                assert row["body_representation"] == "protocol_body"
                assert parsed.path in assets and _sha(raw) == assets[parsed.path]
                page_assets.add(parsed.path)
                if parsed.path == "/":
                    address(row["url"], page=True)
                    assert row["resource_type"] == "document" and row["phase"] == "initial"
                    pages.append(row)
                else:
                    assert query == {} and row["resource_type"] in {"script", "stylesheet"}
                continue
            assert row["resource_type"] in {"fetch", "xhr"}
            assert header_values.get("cache-control") == ["no-store"]
            types = header_values.get("content-type")
            assert types and len(types) == 1
            if pathname == report_path + "/export":
                assert query == {"format": format}
                assert header_values.get("x-content-type-options") == ["nosniff"]
                assert header_values.get("content-disposition") == [
                    f'attachment; filename="backtest-{report["id"]}.{format}"'
                ]
                assert types[0].split(";", 1)[0].strip().lower() == (
                    "application/json" if format == "json" else "text/csv"
                )
                if format == "json" or row["body_representation"] == "protocol_body":
                    assert row["body_representation"] == "protocol_body"
                    _export(raw, report, format)
                else:
                    assert format == "csv" and not raw.startswith(b"\xef\xbb\xbf")
                assert row["phase"] not in exports and row["phase"] != "initial"
                exports[row["phase"]] = (row, raw)
                continue
            assert row["body_representation"] == "protocol_body"
            assert types[0].split(";", 1)[0].strip().lower() == "application/json"
            value = _json(raw)
            if pathname == prefix:
                assert query == {}
                _same(value, release)
            elif pathname == reference_path:
                assert query == {
                    "scope": "fixture",
                    "instrument_id": instrument,
                    "report_id": selected["reportId"],
                }
                _same(
                    {k: v for k, v in value.items() if k != "checked_at"},
                    {k: v for k, v in reference.items() if k != "checked_at"},
                )
                assert set(value) == set(reference)
                _link_run(value["item"], release, value["checked_at"])
                assert requested - QUANTUM <= _time(value["checked_at"]) <= ended + QUANTUM
                references.append(row)
            elif pathname == report_path:
                assert query == {}
                _same(value, report)
                reports.append(row)
            elif pathname in {prefix + "/accounts", prefix + "/backtests"}:
                kind = pathname.rsplit("/", 1)[-1]
                assert query == {
                    "scope": "fixture",
                    "instrument_id": instrument,
                    "limit": "20",
                    **({"include_archived": "true"} if kind == "accounts" else {}),
                }
                original = manifest[kind]
                assert set(value) == set(original)
                _same(
                    {k: v for k, v in value.items() if k != "checked_at"},
                    {k: v for k, v in original.items() if k != "checked_at"},
                )
                assert requested - QUANTUM <= _time(value["checked_at"]) <= ended + QUANTUM
                directory_counts[kind] += 1
            elif pathname == prefix + "/runtime":
                assert query == {} and value["release_id"] == release["id"]
            elif pathname in {
                prefix + "/observations",
                f"/api/v1/predictions/releases/{release['id']}",
            }:
                prediction = pathname.startswith("/api/v1/predictions/")
                assert query == (
                    {"scope": "formal", "limit": "20"} if prediction else {"limit": "20"}
                )
                assert value["release_id"] == release["id"] and value["instrument_id"] == instrument
                assert (
                    value["data_mode"] == "fixture"
                    and value["items"] == []
                    and value["next_cursor"] is None
                )
                _time(value["as_of"])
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
                assert pathname == "/api/v1/system/alerts" and query == {
                    "scope": "real",
                    "status": "active",
                    "limit": "20",
                }
        assert len(pages) == len(references) == len(reports) == 1
        assert directory_counts == {"accounts": 1, "backtests": 1}
        assert pages[0]["id"] < references[0]["id"] < reports[0]["id"]
        # finished_at includes the Node observer's independent file write. It
        # can finish after the browser has already consumed the thin response.
        assert _time(references[0]["received_at"]) <= _time(reports[0]["requested_at"])
        assert any(name.endswith(".js") for name in page_assets) and any(
            name.endswith(".css") for name in page_assets
        )
        expected_downloads = 2 if format == "json" else 1
        assert set(exports) == {f"export-{n}" for n in range(1, expected_downloads + 1)}
        assert type(proof["downloads"]) is list and len(proof["downloads"]) == expected_downloads
        previous_end = _time(reports[0]["finished_at"])
        for ordinal, download in enumerate(proof["downloads"], 1):
            _closed(
                download,
                (
                    "ordinal",
                    "requested_at",
                    "finished_at",
                    "file",
                    "filename",
                    "bytes",
                    "sha256",
                    "response_request_id",
                ),
            )
            assert type(download["ordinal"]) is int and download["ordinal"] == ordinal
            row, raw = exports[f"export-{ordinal}"]
            assert (
                type(download["response_request_id"]) is int
                and download["response_request_id"] == row["id"]
            )
            requested, ended = _time(download["requested_at"]), _time(download["finished_at"])
            assert (
                previous_end
                <= requested
                <= _time(row["requested_at"])
                <= _time(row["finished_at"])
                <= ended
                <= finished
            )
            previous_end = ended
            assert download["filename"] == f"backtest-{report['id']}.{format}"
            assert PurePosixPath(download["file"]).name == f"download-{ordinal}.{format}"
            downloaded_bytes = _file(output, download["file"], proof_path.parent, used)
            assert type(download["bytes"]) is int and download["bytes"] == len(downloaded_bytes)
            assert _digest(download["sha256"]) == _sha(downloaded_bytes)
            _export(downloaded_bytes, report, format)
            if row["body_representation"] == "decoded_utf8_text_bom_removed":
                assert format == "csv" and downloaded_bytes.startswith(b"\xef\xbb\xbf")
                assert raw == downloaded_bytes[3:]
            else:
                assert raw == downloaded_bytes
            if format == "csv":
                assert tcp_csv[report["id"]] == downloaded_bytes
            downloaded.append(download["file"])
        expected_shots = {"export-controls.png", "download-ready.png"}
        if format == "csv":
            expected_shots.add("full-cash-before-export.png")
        assert type(proof["screenshots"]) is list and len(proof["screenshots"]) == len(
            expected_shots
        )
        assert {PurePosixPath(s["file"]).name for s in proof["screenshots"]} == expected_shots
        for shot in proof["screenshots"]:
            _closed(shot, ("file", "sha256", "width", "height"))
            assert type(shot["width"]) is int and type(shot["height"]) is int
            assert (shot["width"], shot["height"]) == viewport
            raw = _file(output, shot["file"], proof_path.parent, used)
            assert raw[:16] == b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" and len(raw) >= 24
            assert struct.unpack(">II", raw[16:24]) == viewport
            assert _sha(raw) == _digest(shot["sha256"])
            shots.append(shot["file"])
    assert pairs == {(project, format) for project in PROJECTS for format in ("json", "csv")}
    assert not terminal and len(shots) == 20 and len(downloaded) == 12 and len(documents) == 8
    return {
        "cases": 8,
        "captured_bodies": captured,
        "screenshots": shots,
        "downloads": downloaded,
        "documents": 8,
        "assets": assets,
    }
