"""Finite normal TEST download acceptance; import allocates no resources."""

import csv
import hashlib
import io
import json
import os
import re
import time
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qsl, urlencode, urlsplit
from urllib.request import urlopen

import current_api_monitor_browser as native_browser
from process_database_support import RedactedEnvironment
from release_report_link_live_pg import _link_json, _link_release_config, _link_report, clock
from release_results_live_api import owned_api
from release_results_live_pg import leaf, now, read, save
from sqlalchemy.orm import Session
from test_release_report_export_pg import seed_export_report
from test_release_results_pg import IDENTITY_FIELDS, fingerprint

from laicai.research.backtests import jobs
from laicai.research.backtests.models import BacktestRun

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://127.0.0.1:8048"
FRONTEND = "http://127.0.0.1:4188"
CONTRACT = "release-report-export-normal-tcp-built/v1"
FLAGS = ("LAICAI_RELEASE_REPORT_EXPORT_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
CONFIG = ROOT / "frontend/playwright.release-report-export-live.config.ts"
ERROR_MESSAGE = "报告导出未通过核验；未生成下载文件，请核对原报告或稍后重试。"
CSV_COLUMNS = [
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
]


def canonical(value):
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
    )


def expected_csv(report):
    """Independent wire oracle: no float conversion or calls to the export producer."""
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(CSV_COLUMNS)
    data = report["result"]
    frozen = data["manifest"]["input"]
    for point in data["series"]:
        writer.writerow(
            [
                report["id"],
                report["kind"],
                report["data_mode"],
                data["research_quality"],
                report["release_id"],
                frozen["instrument_id"],
                frozen["currency"],
                "nav=ratio;equity=currency",
                point["as_of"],
                point["known_at"],
                point["strategy"]["nav"],
                point["benchmark"]["nav"],
                point["strategy"]["equity"],
                point["benchmark"]["equity"],
                point["strategy_daily_return"],
                point["benchmark_daily_return"],
            ]
        )
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def export_headers(headers, report_id, format):
    values = {k.lower(): v for k, v in headers}
    assert values["cache-control"] == "no-store" and values["x-content-type-options"] == "nosniff"
    assert values["content-disposition"] == f'attachment; filename="backtest-{report_id}.{format}"'
    assert values["content-type"].split(";", 1)[0] == (
        "application/json" if format == "json" else "text/csv"
    )


def check_export(body, report, format):
    assert 0 < len(body) <= 8 * 1024 * 1024
    if format == "json":
        assert canonical(_link_json(body)) == canonical(report)
    else:
        assert body == expected_csv(report)


def run_browser(output, manifest, deadline):
    from release_report_export_browser import verify_browser

    assert all(os.environ.get(flag) == "1" for flag in FLAGS)
    assert not output.exists() and output.parent == manifest.parent
    environment = RedactedEnvironment(
        {
            k: v
            for k, v in os.environ.items()
            if k.upper()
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
        LAICAI_RELEASE_REPORT_EXPORT_BROWSER_MANIFEST=str(manifest),
        LAICAI_RELEASE_REPORT_EXPORT_BROWSER_OUTPUT=str(output),
    )
    bound = min(100, deadline - time.monotonic() - 15)
    assert bound >= 20
    execution = {"started_at": now(), "exit_code": None, "descendants_confirmed": False}
    try:
        code = native_browser._execute(
            [
                str(native_browser.NODE),
                str(native_browser.CLI),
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
    return verify_browser(output, manifest)


def exercise(owned, output, receipt, deadline):
    resources = seed_export_report(owned)
    jobs.execute(owned.engine, *resources.tickets[-1])
    with Session(owned.engine) as session:
        other = session.get(BacktestRun, resources.tickets[-1][0])
        assert other.status == "succeeded" and other.report_id
        pairs = [
            (resources.target_run["id"], resources.target_run["report_id"]),
            (other.id, other.report_id),
        ]
    receipt.update(identity=owned.identity, schema_revision="0046_forward_simulation")
    assets, before = native_browser.asset_manifest(), fingerprint(owned.engine)
    save(output, "asset-before.json", assets)
    save(output, "database-before.json", before)
    originals = []

    def get(path, status=200):
        started = now()
        try:
            response = urlopen(ORIGIN + path, timeout=5)
        except HTTPError as error:
            response = error
        with response:
            body = response.read(8 * 1024 * 1024 + 1)
            name = f"http-{len(originals):03d}.bin"
            with (output / name).open("xb") as stream:
                stream.write(body)
            originals.append(
                {
                    "url": ORIGIN + path,
                    "status": response.status,
                    "file": name,
                    "bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                    "headers": [list(row) for row in response.headers.items()],
                    "started_at": started,
                    "finished_at": now(),
                }
            )
            save(output, name.removesuffix(".bin") + "-receipt.json", originals[-1])
            assert response.status == status and response.headers.get("Cache-Control") == "no-store"
            assert 0 < len(body) <= 8 * 1024 * 1024
            return body

    with owned_api(owned.settings, output, deadline, receipt):
        prefix = "/api/v1/strategies/releases/" + resources.release["id"]
        base = {"scope": "fixture", "instrument_id": resources.instrument_id, "limit": "20"}
        release = json.loads(get(prefix))
        directories = {
            "accounts": json.loads(
                get(prefix + "/accounts?" + urlencode({**base, "include_archived": "true"}))
            ),
            "backtests": json.loads(get(prefix + "/backtests?" + urlencode(base))),
        }
        targets = []
        for run_id, report_id in pairs:
            query = urlencode(
                {
                    "scope": "fixture",
                    "instrument_id": resources.instrument_id,
                    "report_id": report_id,
                }
            )
            reference = json.loads(get(prefix + "/backtests/" + run_id + "?" + query))
            report = json.loads(get("/api/v1/backtests/reports/" + report_id))
            target = {
                "target": {"runId": run_id, "reportId": report_id},
                "reference": reference,
                "report": report,
            }
            _link_report(target, release)
            targets.append(target)
        for target in targets:
            for format in ("json", "csv"):
                body = get(
                    f"/api/v1/backtests/reports/{target['report']['id']}/export?format={format}"
                )
                export_headers(originals[-1]["headers"], target["report"]["id"], format)
                check_export(body, target["report"], format)
        missing = get("/api/v1/backtests/reports/" + "0" * 64 + "/export?format=json", 404)
        invalid = get(
            f"/api/v1/backtests/reports/{targets[0]['report']['id']}/export?format=xml", 422
        )
        assert _link_json(missing) == {
            "detail": {"code": "REPORT_NOT_FOUND", "message": ERROR_MESSAGE}
        }
        assert _link_json(invalid) == {
            "detail": {"code": "BACKTEST_EXPORT_INVALID_QUERY", "message": ERROR_MESSAGE}
        }
        for row in originals[-2:]:
            assert (
                dict((k.lower(), v) for k, v in row["headers"])["x-content-type-options"]
                == "nosniff"
            )
        save(output, "http-originals.json", originals)
        save(
            output,
            "browser-manifest.json",
            {
                "contract": "release-report-export-live-browser/v1",
                "schema_revision": receipt["schema_revision"],
                "api_origin": ORIGIN,
                "origin": FRONTEND,
                "created_at": now(),
                "release": release,
                **directories,
                "targets": targets,
            },
        )
        receipt["browser"] = run_browser(output / "ui", output / "browser-manifest.json", deadline)
    after, final_assets = fingerprint(owned.engine), native_browser.asset_manifest()
    save(output, "database-after.json", after)
    save(output, "asset-after.json", final_assets)
    assert before == after and assets == final_assets
    receipt.update(database_unchanged=True, assets_unchanged=True)


def revalidate(output, *, receipt_name="receipt.json"):
    from release_report_export_browser import verify_browser

    output = Path(output)
    receipt = read(output / receipt_name)
    assert set(receipt) == {
        "contract",
        "status",
        "started_at",
        "finished_at",
        "identity",
        "schema_revision",
        "api",
        "browser",
        "database_unchanged",
        "assets_unchanged",
    }
    assert receipt["contract"] == CONTRACT and receipt["status"] == "passed"
    assert receipt["schema_revision"] == "0046_forward_simulation"
    assert receipt["database_unchanged"] is True and receipt["assets_unchanged"] is True
    assert set(receipt["identity"]) == set(IDENTITY_FIELDS)
    assert re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", receipt["identity"]["database"])
    assert receipt["identity"]["owner"] == "laicai" and receipt["identity"]["owner_oid"] == 10
    assert type(receipt["identity"]["oid"]) is int and receipt["identity"]["oid"] > 0
    assert re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", receipt["identity"]["marker"])
    assert re.fullmatch(r"[0-9]+", receipt["identity"]["system_identifier"])
    begin, end = clock(receipt["started_at"]), clock(receipt["finished_at"])
    assert begin <= end
    before, after = read(output / "database-before.json"), read(output / "database-after.json")
    assert before == after and len(before) == 72
    assert (
        len(before["triggers"]) == 106
        and len(before["sequence_definition"]) == len(before["sequence_state"]) == 13
    )
    assert all(
        re.fullmatch(r"[a-f0-9]{64}", value)
        for key, value in before.items()
        if key not in {"triggers", "sequence_definition", "sequence_state"}
    )
    assets = read(output / "asset-before.json")
    assert assets == read(output / "asset-after.json") == native_browser.asset_manifest()
    manifest = read(output / "browser-manifest.json")
    assert set(manifest) == {
        "contract",
        "schema_revision",
        "api_origin",
        "origin",
        "created_at",
        "release",
        "accounts",
        "backtests",
        "targets",
    }
    assert manifest["contract"] == "release-report-export-live-browser/v1"
    assert manifest["api_origin"] == ORIGIN and manifest["origin"] == FRONTEND
    assert manifest["schema_revision"] == receipt["schema_revision"]
    assert begin <= clock(manifest["created_at"]) <= end
    _link_release_config(manifest["release"])
    targets, release = manifest["targets"], manifest["release"]
    assert isinstance(targets, list) and len(targets) == 2
    for target in targets:
        _link_report(target, release)
    assert targets[0]["report"]["id"] != targets[1]["report"]["id"]
    assert targets[1]["report"]["result"]["manifest"]["input"]["initial_cash"] == "999999999999.99"
    prefix = "/api/v1/strategies/releases/" + release["id"]
    base = {
        "scope": "fixture",
        "instrument_id": release["config"]["instrument_ids"][0],
        "limit": "20",
    }
    expected = [
        (prefix, {}, 200, release),
        (prefix + "/accounts", {**base, "include_archived": "true"}, 200, manifest["accounts"]),
        (prefix + "/backtests", base, 200, manifest["backtests"]),
    ]
    for target in targets:
        rid = target["report"]["id"]
        expected.extend(
            [
                (
                    prefix + "/backtests/" + target["target"]["runId"],
                    {"scope": "fixture", "instrument_id": base["instrument_id"], "report_id": rid},
                    200,
                    target["reference"],
                ),
                ("/api/v1/backtests/reports/" + rid, {}, 200, target["report"]),
            ]
        )
    for target in targets:
        expected.extend(
            (
                "/api/v1/backtests/reports/" + target["report"]["id"] + "/export",
                {"format": format},
                200,
                target["report"],
            )
            for format in ("json", "csv")
        )
    expected.extend(
        [
            (
                "/api/v1/backtests/reports/" + "0" * 64 + "/export",
                {"format": "json"},
                404,
                "REPORT_NOT_FOUND",
            ),
            (
                "/api/v1/backtests/reports/" + targets[0]["report"]["id"] + "/export",
                {"format": "xml"},
                422,
                "BACKTEST_EXPORT_INVALID_QUERY",
            ),
        ]
    )
    originals = read(output / "http-originals.json")
    assert len(originals) == len(expected) == 13
    files = []
    for index, (row, (path, query, status, body_expected)) in enumerate(
        zip(originals, expected, strict=True)
    ):
        assert set(row) == {
            "url",
            "status",
            "file",
            "bytes",
            "sha256",
            "headers",
            "started_at",
            "finished_at",
        }
        url = urlsplit(row["url"])
        assert (url.scheme, url.netloc, url.path, url.fragment) == (
            "http",
            "127.0.0.1:8048",
            path,
            "",
        )
        pairs = parse_qsl(url.query, keep_blank_values=True)
        assert len(pairs) == len(query) and dict(pairs) == query
        assert row["file"] == f"http-{index:03d}.bin" and row["status"] == status
        assert read(output / f"http-{index:03d}-receipt.json") == row
        body = leaf(output, row["file"]).read_bytes()
        assert 0 < len(body) == row["bytes"] <= 8 * 1024 * 1024
        assert hashlib.sha256(body).hexdigest() == row["sha256"]
        headers = row["headers"]
        assert isinstance(headers, list) and all(
            isinstance(h, list) and len(h) == 2 and all(type(s) is str for s in h) for h in headers
        )
        values = {k.lower(): v for k, v in headers}
        assert values["cache-control"] == "no-store"
        assert begin <= clock(row["started_at"]) <= clock(row["finished_at"]) <= end
        if status != 200:
            assert values["x-content-type-options"] == "nosniff"
            assert values["content-type"].split(";", 1)[0] == "application/json"
            assert _link_json(body) == {"detail": {"code": body_expected, "message": ERROR_MESSAGE}}
            assert "content-disposition" not in values
        elif path.endswith("/export"):
            export_headers(headers, body_expected["id"], query["format"])
            check_export(body, body_expected, query["format"])
        else:
            assert values["content-type"].split(";", 1)[0] == "application/json"
            assert canonical(_link_json(body)) == canonical(body_expected)
            if path.startswith(prefix + "/backtests/"):
                assert (
                    clock(row["started_at"])
                    <= clock(body_expected["checked_at"])
                    <= clock(row["finished_at"])
                )
        files.append(row["file"])
    assert len(files) == len(set(files))
    lifecycle = read(output / "api-lifecycle.json")
    assert lifecycle == receipt["api"] and lifecycle["port"] == 8048
    assert all(
        lifecycle[k] is True
        for k in (
            "normal_create_app",
            "same_process_thread",
            "thread_exit_confirmed",
            "socket_closed",
            "lifespan_shutdown_confirmed",
            "engine_dispose_confirmed",
            "sessions_returned",
        )
    )
    assert begin <= clock(lifecycle["started_at"]) <= clock(manifest["created_at"])
    assert clock(originals[-1]["finished_at"]) <= clock(manifest["created_at"])
    execution = read(output / "browser-execution.json")
    assert (
        type(execution["exit_code"]) is int
        and execution["exit_code"] == 0
        and execution["descendants_confirmed"] is True
    )
    assert (
        clock(manifest["created_at"])
        <= clock(execution["started_at"])
        <= clock(execution["finished_at"])
        <= clock(lifecycle["finished_at"])
        <= end
    )
    assert verify_browser(output / "ui", output / "browser-manifest.json") == receipt["browser"]
    return receipt["identity"]
