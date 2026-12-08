"""Normal TEST report links, native history and reload; no resources on import."""

import hashlib
import json
import os
import re
import struct
import time
from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit
from urllib.request import urlopen

import current_api_monitor_browser as native_browser
from process_database_support import RedactedEnvironment
from release_results_live_api import owned_api
from release_results_live_pg import leaf, now, read, save
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_release_report_target_pg import seed_report_target
from test_release_results_pg import IDENTITY_FIELDS, fingerprint

from laicai.research.backtests import jobs
from laicai.research.backtests.models import BacktestRun

ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://127.0.0.1:8048"
FRONTEND = "http://127.0.0.1:4187"
CONTRACT = "release-report-link-normal-tcp-built/v1"
FLAGS = ("LAICAI_RELEASE_REPORT_LINK_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
CONFIG = ROOT / "frontend/playwright.release-report-link-live.config.ts"


def clock(value):
    assert isinstance(value, str) and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?\+00:00", value
    )
    result = datetime.fromisoformat(value)
    assert result.utcoffset() == timedelta(0)
    return result


def browser_assets(value):
    assert isinstance(value, dict) and value and "index.html" in value
    return {"/" if key == "index.html" else "/" + key: digest for key, digest in value.items()}


def _link_time(value):
    assert type(value) is str and re.fullmatch(
        r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|\+00:00)", value
    )
    result = datetime.fromisoformat(value)
    assert result.utcoffset() == timedelta(0)
    return result


def _link_json(raw):
    def pairs(items):
        result = {}
        for key, value in items:
            assert key not in result
            result[key] = value
        return result

    def constant(_value):
        raise AssertionError("NONFINITE_BROWSER_JSON")

    return json.loads(raw, object_pairs_hook=pairs, parse_constant=constant)


def _link_read(path):
    assert path.is_file() and not path.is_symlink() and 0 < path.stat().st_size <= 8 * 1024 * 1024
    return _link_json(path.read_bytes())


def _link_uuid(value):
    assert type(value) is str and re.fullmatch(
        r"[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}", value
    )
    return value


def _link_number(value):
    import math

    assert type(value) in (int, float) and math.isfinite(value)
    return value


def _link_entry(state):
    assert type(state) is dict
    key = _link_uuid(state["laicaiEntryId"])
    position = state["laicaiEntryPosition"]
    assert type(position) is dict and set(position) == {"scope", "index"}
    _link_uuid(position["scope"])
    assert type(position["index"]) is int and 0 <= position["index"] <= 1_000_000
    return key, position


def _link_geometry(value, viewport, *, button=False, contains=()):
    assert type(value) is dict and set(value) == {
        "text",
        "width",
        "height",
        "left",
        "right",
        "top",
        "bottom",
        "client_width",
        "scroll_width",
        "viewport_height",
        "header_bottom",
        "text_overflow",
        "hit",
        "text_rects",
        "clips",
    }
    for key in (
        "width",
        "height",
        "left",
        "right",
        "top",
        "bottom",
        "client_width",
        "scroll_width",
        "viewport_height",
        "header_bottom",
    ):
        _link_number(value[key])
    assert 0 < value["client_width"] <= viewport[0] and value["viewport_height"] == viewport[1]
    assert value["scroll_width"] <= value["client_width"]
    assert 0 <= value["left"] < value["right"] <= value["client_width"] + 0.5
    assert 0 <= value["header_bottom"] <= value["top"] < value["bottom"] <= viewport[1]
    assert abs(value["right"] - value["left"] - value["width"]) <= 0.5
    assert abs(value["bottom"] - value["top"] - value["height"]) <= 0.5
    assert value["text_overflow"] != "ellipsis" and type(value["hit"]) is bool
    assert isinstance(value["text"], str) and all(text in value["text"] for text in contains)
    assert type(value["text_rects"]) is list and type(value["clips"]) is list
    for rect in value["text_rects"]:
        assert set(rect) == {"left", "right", "top", "bottom"}
        assert all(type(v) in (int, float) for v in rect.values())
        assert 0 <= rect["left"] <= rect["right"] <= value["client_width"] + 0.5
        assert value["header_bottom"] - 0.5 <= rect["top"] <= rect["bottom"] <= viewport[1] + 0.5
        for clip in value["clips"]:
            assert set(clip) == {"left", "right"}
            assert _link_number(clip["left"]) - 0.5 <= rect["left"]
            assert rect["right"] <= _link_number(clip["right"]) + 0.5
    if button:
        assert value["width"] >= 44 and value["height"] >= 44 and value["hit"] is True


def _link_automatic(value):
    assert set(value) == {"top", "header_bottom", "scroll_margin_top", "scroll_y"}
    top, header = _link_number(value["top"]), _link_number(value["header_bottom"])
    assert isinstance(value["scroll_margin_top"], str)
    match = re.match(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)", value["scroll_margin_top"])
    margin = float(match[0]) if match else 0
    assert 0 <= header and header - 0.5 <= top <= max(header, margin) + 2
    assert _link_number(value["scroll_y"]) >= 0


def _link_run(value, release, checked):
    assert type(value) is dict and set(value) == {
        "id",
        "release_id",
        "dataset_id",
        "kind",
        "data_mode",
        "status",
        "reason_code",
        "attempt",
        "created_at",
        "updated_at",
        "report_id",
        "instrument_id",
        "currency",
        "start_at",
        "end_at",
        "initial_cash",
    }
    assert type(value["id"]) is str and re.fullmatch(
        r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", value["id"]
    )
    assert value["release_id"] == release["id"] and value["kind"] == "historical_backtest"
    assert value["instrument_id"] == release["config"]["instrument_ids"][0]
    assert value["data_mode"] == "fixture" and re.fullmatch(r"[a-f0-9]{64}", value["dataset_id"])
    assert value["status"] in {
        "queued",
        "running",
        "retry_wait",
        "failed",
        "cancelled",
        "succeeded",
    }
    assert type(value["attempt"]) is int and 0 <= value["attempt"] <= 9_007_199_254_740_991
    assert (value["status"] == "succeeded") == (value["report_id"] is not None)
    assert value["report_id"] is None or re.fullmatch(r"[a-f0-9]{64}", value["report_id"])
    assert value["reason_code"] is None or re.fullmatch(
        r"[A-Z][A-Z0-9_]{0,63}", value["reason_code"]
    )
    assert re.fullmatch(r"[A-Z]{3}", value["currency"])
    assert re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.[0-9]{1,2})?", value["initial_cash"])
    assert 0 < Decimal(value["initial_cash"]) <= Decimal("1e12")
    assert _link_time(value["start_at"]) <= _link_time(value["end_at"])
    assert (
        _link_time(release["published_at"])
        <= _link_time(value["created_at"])
        <= _link_time(value["updated_at"])
        <= _link_time(checked)
    )


def _link_report(target, release):
    selected, reference, report = target["target"], target["reference"], target["report"]
    assert set(selected) == {"runId", "reportId"}
    assert set(reference) == {
        "contract",
        "release_id",
        "instrument_id",
        "scope",
        "config_hash",
        "code_hash",
        "checked_at",
        "item",
    }
    assert reference["contract"] == "strategy-release-backtest/v1"
    assert reference["release_id"] == release["id"]
    assert reference["instrument_id"] == release["config"]["instrument_ids"][0]
    assert reference["scope"] == "fixture"
    assert (
        reference["config_hash"] == release["config_hash"]
        and reference["code_hash"] == release["code_hash"]
    )
    run = reference["item"]
    _link_run(run, release, reference["checked_at"])
    assert run["status"] == "succeeded"
    assert selected["runId"] == run["id"] == report["run_id"]
    assert selected["reportId"] == run["report_id"] == report["id"]
    assert report["release_id"] == release["id"] and report["dataset_id"] == run["dataset_id"]
    assert report["kind"] == "historical_backtest" and report["data_mode"] == "fixture"
    assert report["strategy_config"] == release["config"]
    assert report["result"]["report_type"] == "historical_backtest"
    assert report["result"]["data_mode"] == "fixture"
    frozen = report["result"]["manifest"]["input"]
    assert frozen["dataset_id"] == run["dataset_id"] and frozen["data_mode"] == "fixture"
    assert frozen["instrument_id"] == run["instrument_id"] and frozen["currency"] == run["currency"]
    assert frozen["start_at"] == run["start_at"] and frozen["end_at"] == run["end_at"]
    assert Decimal(frozen["initial_cash"]) == Decimal(run["initial_cash"])
    strategy, config = frozen["strategy"], release["config"]
    assert strategy["release_id"] == release["id"] and strategy["code_hash"] == release["code_hash"]
    assert strategy["algorithm_id"] == config["algorithm_id"]
    assert type(strategy["parameters"]) is list and len(strategy["parameters"]) == len(
        config["parameters"]
    )
    assert dict(strategy["parameters"]) == config["parameters"]
    assert strategy["minimum_history"] == config["minimum_history"]
    assert Decimal(strategy["max_position_weight"]) == Decimal(
        config["risk"]["max_position_weight"]
    )
    assert Decimal(strategy["min_cash_weight"]) == Decimal(config["risk"]["min_cash_weight"])
    assert frozen["decision_delay_minutes"] == config["timing"]["delay_minutes"]
    assert not {"bars", "dividends", "splits"} & set(frozen)
    assert "sessions" not in frozen["calendar"]
    assert (
        _link_time(run["created_at"])
        <= _link_time(report["created_at"])
        <= _link_time(reference["checked_at"])
    )


def _link_release_config(release):
    from laicai.research.strategies.service import digest

    # This is the original published-release digest, not the backtest digest.
    assert digest(release["config"]) == release["config_hash"]


def verify_browser(output, manifest_path):
    output = Path(output).resolve(strict=True)
    manifest_path = Path(manifest_path)
    manifest = _link_read(manifest_path)
    digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assets = browser_assets(_link_read(output.parent / "asset-before.json"))
    assert "/" in assets and all(
        (name == "/" or re.fullmatch(r"/assets/[A-Za-z0-9_-][A-Za-z0-9._-]*", name))
        and re.fullmatch(r"[a-f0-9]{64}", value)
        for name, value in assets.items()
    )
    execution = _link_read(output.parent / "browser-execution.json")
    assert type(execution["exit_code"]) is int and execution["exit_code"] == 0
    assert execution["descendants_confirmed"] is True
    # Only cross-runtime clock comparison uses the existing TEST quantization bound.
    quantum = timedelta(microseconds=31_250)
    execution_start, execution_end = map(
        _link_time, (execution["started_at"], execution["finished_at"])
    )
    assert execution_start <= execution_end
    result = _link_read(output / "results.json")
    assert all(
        type(result["stats"][key]) is int for key in ("expected", "unexpected", "flaky", "skipped")
    )
    assert result["stats"]["expected"] == 16 and result["errors"] == []
    assert all(result["stats"][key] == 0 for key in ("unexpected", "flaky", "skipped"))
    terminal = {}

    def results(suites):
        for suite in suites:
            for spec in suite.get("specs", []):
                assert spec["ok"] is True
                for test in spec["tests"]:
                    assert test["status"] == "expected" and test["expectedStatus"] == "passed"
                    assert len(test["results"]) == 1
                    original = test["results"][0]
                    assert (
                        original["status"] == "passed"
                        and type(original["retry"]) is int
                        and original["retry"] == 0
                    )
                    assert original["errors"] == []
                    key = (spec["id"], test["projectName"])
                    assert key not in terminal
                    terminal[key] = spec["title"]
            results(suite.get("suites", []))

    results(result["suites"])
    assert len(terminal) == 16
    release = manifest["release"]
    assert manifest["contract"] == "release-report-link-live-browser/v1"
    assert manifest["schema_revision"] == "0046_forward_simulation"
    assert manifest["origin"] == FRONTEND and manifest["api_origin"] == ORIGIN
    assert release["archived"] is True
    _link_release_config(release)
    assert _link_time(manifest["created_at"]) <= execution_start
    instrument = release["config"]["instrument_ids"][0]
    prefix = f"/api/v1/strategies/releases/{release['id']}"
    assert len(manifest["targets"]) == 2
    for target in manifest["targets"]:
        assert set(target) == {"target", "reference", "report"}
        _link_report(target, release)
    targets = {item["target"]["runId"]: item for item in manifest["targets"]}
    assert len(targets) == 2
    a, b = [item["target"] for item in manifest["targets"]]
    report_paths = {
        f"/api/v1/backtests/reports/{item['target']['reportId']}": item for item in targets.values()
    }
    assert len(report_paths) == 2
    base_query = {
        "page": "strategies",
        "simulation_scope": "fixture",
        "account": manifest["accounts"]["items"][0]["account_id"],
        "include_archived": "1",
        "accounts_context": manifest["accounts"]["context"],
        "strategy_from": "simulation",
        "release": release["id"],
        "release_scope": "fixture",
        "release_instrument": instrument,
    }

    def address(value, selected, fragment=""):
        url = urlsplit(value)
        assert (
            f"{url.scheme}://{url.netloc}" == FRONTEND
            and url.path == "/"
            and url.fragment == fragment
        )
        pairs = parse_qsl(url.query, keep_blank_values=True, strict_parsing=True)
        assert len(pairs) == len(dict(pairs))
        expected = {
            **base_query,
            **(
                {"release_run": selected["runId"], "release_report": selected["reportId"]}
                if selected
                else {}
            ),
        }
        assert dict(pairs) == expected

    projects = {
        "desktop": (1440, 900),
        "tablet": (1024, 768),
        "mobile": (390, 844),
        "narrow-320": (320, 844),
    }
    shots = {
        "cold": {"cold-a-target.png", "cold-a-complete-canvas.png"},
        "history": {"history-b-full-cash.png"},
        "reload": {
            "before-reload-a-deep-field.png",
            "after-reload-a-deep-field.png",
            "cold-reopened-a-target.png",
        },
        "collapse": {"back-restored-a-target.png"},
    }
    expected_documents = {
        "cold": [("cold-a", "main", 1, a)],
        "history": [
            ("history-a", "main", 1, a),
            ("selected-b", "main", 1, b),
            ("native-back-a", "main", 1, a),
            ("native-forward-b", "main", 1, b),
        ],
        "reload": [
            ("before-reload-a", "main", 1, a),
            ("after-reload-a", "main", 2, a),
            ("cold-reopened-a", "reopened", 1, a),
        ],
        "collapse": [
            ("before-close-a", "main", 1, a),
            ("closed", "main", 1, None),
            ("back-restored-a", "main", 1, a),
        ],
    }
    expected_reads = {
        "cold": [("main", 1, "initial", a)],
        "history": [
            ("main", 1, "initial", a),
            ("main", 1, "select-b", b),
            ("main", 1, "native-back-a", a),
            ("main", 1, "native-forward-b", b),
        ],
        "reload": [
            ("main", 1, "initial", a),
            ("main", 2, "native-reload-a", a),
            ("reopened", 1, "cold-reopened-a", a),
        ],
        "collapse": [("main", 1, "initial", a), ("main", 1, "native-back-a", a)],
    }
    proof_paths = sorted(output.glob("browser/**/release-report-link-live-proof.json"))
    assert len(proof_paths) == 16
    pairs, bodies, images, documents, all_files = set(), 0, [], set(), set()
    for path in proof_paths:
        proof = _link_read(path)
        assert set(proof) == {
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
            "documents",
            "references",
            "reports",
            "observations",
            "target_counts",
            "rejected",
            "page_errors",
            "body_assertions_completed",
            "runner_status_at_seal",
            "runner_errors_at_seal",
            "original_body_error",
            "owned_contexts_closed",
            "context_cleanup_errors",
            "scope",
        }
        assert proof["contract"] == "release-report-link-live-browser-proof/v1"
        assert proof["manifest_sha256"] == digest and proof["assets"] == assets
        assert (
            proof["body_assertions_completed"] is True
            and proof["runner_status_at_seal"] == "passed"
        )
        assert all(
            proof[key] == []
            for key in (
                "rejected",
                "page_errors",
                "runner_errors_at_seal",
                "context_cleanup_errors",
            )
        )
        assert proof["original_body_error"] is None and proof["owned_contexts_closed"] is True
        assert proof["scope"] == (
            "normal-owned-test-api-built-ui_exact-report-selection_"
            "no-worker_no-source-no-real-permission"
        )
        scenario, project = proof["scenario"], proof["project"]
        assert project in projects and scenario in shots and (project, scenario) not in pairs
        pairs.add((project, scenario))
        assert terminal.pop((proof["test_id"], project)) == proof["title"]
        assert proof["origin"] == FRONTEND and proof["api_origin"] == ORIGIN
        viewport = projects[project]
        assert proof["viewport"] == dict(zip(("width", "height"), viewport, strict=True))
        started, finished = map(_link_time, (proof["started_at"], proof["finished_at"]))
        assert execution_start - quantum <= started <= finished <= execution_end + quantum

        def file_bytes(relative, parent=path.parent):
            assert type(relative) is str and Path(relative).as_posix() == relative
            assert ".." not in Path(relative).parts and relative not in all_files
            raw_path = leaf(output, relative)
            assert raw_path.parent == parent and raw_path.stat().st_nlink == 1
            assert not any(
                p.is_symlink() or p.is_junction()
                for p in (output / relative, *(output / relative).parents)
            )
            all_files.add(relative)
            return raw_path.read_bytes()

        groups, actual_refs, actual_reports = {}, [], []
        requests = proof["received_http"]
        assert isinstance(requests, list) and requests
        assert all(type(item["id"]) is int for item in requests)
        assert [item["id"] for item in requests] == list(range(1, len(requests) + 1))
        for item in requests:
            assert set(item) == {
                "id",
                "page",
                "document_epoch",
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
            }
            assert item["method"] == "GET" and type(item["status"]) is int and item["status"] == 200
            assert item["capture"] == "actual_bytes" and item["failure"] is None
            assert type(item["document_epoch"]) is int and item["document_epoch"] > 0
            assert type(item["body_bytes"]) is int and 0 < item["body_bytes"] <= 8 * 1024 * 1024
            assert Path(item["body_file"]).name == f"http-{item['id']:04d}.bin"
            raw = file_bytes(item["body_file"])
            assert (
                len(raw) == item["body_bytes"]
                and hashlib.sha256(raw).hexdigest() == item["body_sha256"]
            )
            bodies += 1
            requested, received, ended = map(
                _link_time, (item["requested_at"], item["received_at"], item["finished_at"])
            )
            assert started <= requested <= received <= ended <= finished
            group = (item["page"], item["document_epoch"])
            groups.setdefault(group, []).append(item)
            parsed = urlsplit(item["url"])
            assert f"{parsed.scheme}://{parsed.netloc}" == FRONTEND and not parsed.fragment
            query_pairs = parse_qsl(parsed.query, keep_blank_values=True, strict_parsing=True)
            query = dict(query_pairs)
            assert len(query) == len(query_pairs)
            pathname = unquote(parsed.path)
            headers = item["headers"]
            assert type(headers) is list and all(
                type(h) is dict
                and set(h) == {"name", "value"}
                and type(h["name"]) is str
                and type(h["value"]) is str
                for h in headers
            )
            if not pathname.startswith("/api/"):
                assert parsed.path in assets and item["body_sha256"] == assets[parsed.path]
                if parsed.path == "/":
                    assert item["resource_type"] == "document"
                    address(item["url"], a)
                else:
                    assert query == {} and item["resource_type"] != "document"
                    if parsed.path.endswith(".js"):
                        assert item["resource_type"] == "script"
                    elif parsed.path.endswith(".css"):
                        assert item["resource_type"] == "stylesheet"
                continue
            assert item["resource_type"] in {"fetch", "xhr"}
            assert [h["value"] for h in headers if h["name"].lower() == "cache-control"] == [
                "no-store"
            ]
            types = [h["value"] for h in headers if h["name"].lower() == "content-type"]
            assert len(types) == 1 and re.match(r"^application/json(?:\s*;|$)", types[0], re.I)
            value = _link_json(raw)
            if pathname == prefix:
                assert query == {} and value == release
            elif pathname == prefix + "/runtime":
                assert (
                    query == {}
                    and value["release_id"] == release["id"]
                    and value["latest_observation"] is None
                )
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
                _link_time(value["as_of"])
                if prediction:
                    assert (
                        value["scope"] == "formal"
                        and value["target"] == release["config"]["prediction_target"]
                        and value["reason_code"] == "NO_PREDICTIONS"
                    )
                else:
                    assert (
                        value["config_hash"] == release["config_hash"]
                        and value["code_hash"] == release["code_hash"]
                    )
            elif pathname in {prefix + "/accounts", prefix + "/backtests"}:
                kind = pathname.rsplit("/", 1)[1]
                expected = {"scope": "fixture", "instrument_id": instrument, "limit": "20"}
                if kind == "accounts":
                    expected["include_archived"] = "true"
                assert query == expected
                original = manifest[kind]
                fields = {
                    "contract",
                    "release_id",
                    "instrument_id",
                    "scope",
                    "config_hash",
                    "code_hash",
                    "checked_at",
                    "context",
                    "total_count",
                    "next_cursor",
                    "items",
                }
                if kind == "accounts":
                    fields |= {"include_archived", "simulation_enabled"}
                    assert (
                        value["include_archived"] is True and value["simulation_enabled"] is False
                    )
                assert set(value) == set(original) == fields
                assert value["contract"] == f"strategy-release-{kind}/v1"
                assert value["release_id"] == release["id"] and value["instrument_id"] == instrument
                assert (
                    value["scope"] == "fixture"
                    and value["config_hash"] == release["config_hash"]
                    and value["code_hash"] == release["code_hash"]
                )
                assert type(value["total_count"]) is int and value["total_count"] == (
                    21 if kind == "accounts" else 111
                )
                assert type(value["items"]) is list and len(value["items"]) == 20
                assert {k: v for k, v in value.items() if k != "checked_at"} == {
                    k: v for k, v in original.items() if k != "checked_at"
                }
                assert requested - quantum <= _link_time(value["checked_at"]) <= ended + quantum
                if kind == "backtests":
                    for run in value["items"]:
                        _link_run(run, release, value["checked_at"])
                else:
                    for account in value["items"]:
                        assert set(account) == {
                            "account_id",
                            "name",
                            "instrument_id",
                            "scope",
                            "currency",
                            "created_at",
                            "archived",
                            "release_archived",
                            "release",
                        }
                        _link_uuid(account["account_id"])
                        assert (
                            account["instrument_id"] == instrument and account["scope"] == "fixture"
                        )
                        assert (
                            type(account["archived"]) is bool
                            and account["release_archived"] is True
                        )
                        assert (
                            _link_time(release["published_at"])
                            <= _link_time(account["created_at"])
                            <= _link_time(value["checked_at"])
                        )
                        frozen_release = dict(account["release"])
                        published = frozen_release.pop("published_at")
                        assert _link_time(published) == _link_time(release["published_at"])
                        assert frozen_release == {
                            "id": release["id"],
                            "version": release["version"],
                            "algorithm_id": release["config"]["algorithm_id"],
                            "config_hash": release["config_hash"],
                            "code_hash": release["code_hash"],
                        }
            elif pathname.startswith(prefix + "/backtests/"):
                original = targets[pathname.rsplit("/", 1)[1]]
                target = original["target"]
                assert query == {
                    "scope": "fixture",
                    "instrument_id": instrument,
                    "report_id": target["reportId"],
                }
                assert set(value) == {
                    "contract",
                    "release_id",
                    "instrument_id",
                    "scope",
                    "config_hash",
                    "code_hash",
                    "checked_at",
                    "item",
                }
                assert {k: v for k, v in value.items() if k != "checked_at"} == {
                    k: v for k, v in original["reference"].items() if k != "checked_at"
                }
                _link_run(value["item"], release, value["checked_at"])
                assert (
                    value["item"]["id"] == target["runId"]
                    and value["item"]["report_id"] == target["reportId"]
                    and value["item"]["status"] == "succeeded"
                )
                assert requested - quantum <= _link_time(value["checked_at"]) <= ended + quantum
                actual_refs.append(
                    {
                        "id": item["id"],
                        "page": item["page"],
                        "epoch": item["document_epoch"],
                        "target": target,
                        "checked_at": value["checked_at"],
                    }
                )
            elif pathname in report_paths:
                original = report_paths[pathname]
                assert query == {} and value == original["report"]
                actual_reports.append(
                    {
                        "id": item["id"],
                        "page": item["page"],
                        "epoch": item["document_epoch"],
                        "target": original["target"],
                        "created_at": value["created_at"],
                    }
                )
            elif pathname in {
                "/api/v1/auth/session",
                "/api/v1/runtime",
                "/api/v1/market-categories",
                "/api/v1/instruments",
                "/api/v1/watchlist",
            }:
                assert query == {}
            else:
                platform_scope = "fixture" if scenario == "cold" else "real"
                if pathname in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
                    assert query == {"scope": platform_scope}
                else:
                    assert pathname == "/api/v1/system/alerts" and query == {
                        "scope": platform_scope,
                        "status": "active",
                        "limit": "20",
                    }
        wanted_reads = expected_reads[scenario]
        for collection, name in ((actual_refs, "references"), (actual_reports, "reports")):
            assert proof[name] == collection
            assert [
                (r["page"], r["epoch"], requests[r["id"] - 1]["phase"], r["target"])
                for r in collection
            ] == wanted_reads
        for report in actual_reports:
            prior = [
                r
                for r in actual_refs
                if r["id"] < report["id"]
                and r["page"] == report["page"]
                and r["epoch"] == report["epoch"]
                and r["target"] == report["target"]
            ]
            assert prior and _link_time(report["created_at"]) <= _link_time(prior[-1]["checked_at"])
        counts = [
            {
                "target": target,
                "references": sum(r["target"] == target for r in actual_refs),
                "reports": sum(r["target"] == target for r in actual_reports),
            }
            for target in (a, b)
        ]
        assert isinstance(proof["target_counts"], list) and len(proof["target_counts"]) == 2
        assert all(
            type(item["references"]) is int and type(item["reports"]) is int
            for item in proof["target_counts"]
        )
        assert proof["target_counts"] == counts
        expected_groups = {
            (page, epoch) for _phase, page, epoch, _target in expected_documents[scenario]
        }
        assert set(groups) == expected_groups
        for rows in groups.values():
            assert sum(r["resource_type"] == "document" for r in rows) == 1
            assert any(urlsplit(r["url"]).path.endswith(".js") for r in rows)
            assert any(urlsplit(r["url"]).path.endswith(".css") for r in rows)
            for kind in ("accounts", "backtests"):
                assert (
                    sum(unquote(urlsplit(r["url"]).path) == prefix + "/" + kind for r in rows) == 1
                )
        docs = proof["documents"]
        assert len(docs) == len(expected_documents[scenario])
        entries = []
        for doc, (phase, page, epoch, selected) in zip(
            docs, expected_documents[scenario], strict=True
        ):
            assert set(doc) == {
                "phase",
                "page",
                "document_epoch",
                "id",
                "url",
                "state",
                "scroll_y",
                "client_width",
            }
            assert (doc["phase"], doc["page"], doc["document_epoch"]) == (phase, page, epoch)
            assert type(doc["document_epoch"]) is int and type(doc["client_width"]) is int
            _link_uuid(doc["id"])
            assert (
                0 < _link_number(doc["client_width"]) <= viewport[0]
                and _link_number(doc["scroll_y"]) >= 0
            )
            address(
                doc["url"],
                selected,
                "release-backtests" if scenario == "reload" and page == "main" else "",
            )
            entries.append(_link_entry(doc["state"]))
        unique_ids = {doc["id"] for doc in docs}
        assert len(unique_ids) == (3 if scenario == "reload" else 1)
        assert documents.isdisjoint(unique_ids)
        documents.update(unique_ids)
        observations = proof["observations"]
        if scenario == "cold":
            assert set(observations) == {
                "automatic_cold_position",
                "selected_identity",
                "selected_id_geometry",
                "canvas_geometry",
                "canvas_blue_pixels",
            }
            _link_automatic(observations["automatic_cold_position"])
            assert observations["selected_identity"] == {
                k: docs[0][k] for k in ("id", "url", "state", "scroll_y", "client_width")
            }
            _link_geometry(observations["selected_id_geometry"], viewport, contains=(a["runId"],))
            _link_geometry(observations["canvas_geometry"], viewport)
            assert (
                type(observations["canvas_blue_pixels"]) is int
                and observations["canvas_blue_pixels"] > 20
            )
        elif scenario == "history":
            assert set(observations) == {
                "select_control_geometry",
                "automatic_selected_position",
                "full_cash_geometry",
            }
            _link_geometry(observations["select_control_geometry"], viewport, button=True)
            _link_automatic(observations["automatic_selected_position"])
            _link_geometry(
                observations["full_cash_geometry"],
                viewport,
                contains=("初始资金", "999,999,999,999.99 CNY"),
            )
            assert (
                entries[0][0] != entries[1][0] and entries[0][1]["scope"] == entries[1][1]["scope"]
            )
            assert entries[1][1]["index"] == entries[0][1]["index"] + 1
            assert entries[2] == entries[0] and entries[3] == entries[1]
            assert docs[2]["url"] == docs[0]["url"] and docs[3]["url"] == docs[1]["url"]
        elif scenario == "reload":
            assert set(observations) == {
                "before_reload_field",
                "saved_position",
                "after_reload_field",
                "automatic_reopened_position",
                "cold_target_geometry",
                "native_report_anchor",
            }
            anchor = observations["native_report_anchor"]
            assert set(anchor) == {"from", "to", "document_id", "requests_before", "requests_after"}
            address(anchor["from"], a)
            address(anchor["to"], a, "release-backtests")
            assert (
                anchor["to"]
                == anchor["from"] + "#release-backtests"
                == docs[0]["url"]
                == docs[1]["url"]
            )
            assert anchor["from"] == docs[2]["url"]
            assert anchor["document_id"] == docs[0]["id"]
            assert type(anchor["requests_before"]) is int and type(anchor["requests_after"]) is int
            assert anchor["requests_before"] == anchor["requests_after"] == len(groups[("main", 1)])
            assert not any(row["phase"] == "native-report-anchor" for row in requests)
            before, after = observations["before_reload_field"], observations["after_reload_field"]
            cash = (
                f"{Decimal(manifest['targets'][0]['reference']['item']['initial_cash']):,.2f} "
                + manifest["targets"][0]["reference"]["item"]["currency"]
            )
            _link_geometry(before, viewport, contains=("初始资金", cash))
            _link_geometry(after, viewport, contains=("初始资金", cash))
            assert abs(after["top"] - before["top"]) <= 2
            saved = observations["saved_position"]
            assert set(saved) == {"top", "key", "state"}
            assert _link_entry(saved["state"]) == entries[0] == entries[1]
            assert saved["key"] == entries[0][0] == saved["state"]["laicaiEntryScrollKey"]
            assert _link_number(saved["top"]) > 0
            assert abs(saved["state"]["laicaiEntryScroll"] - saved["top"]) <= 1
            assert abs(docs[1]["scroll_y"] - saved["top"]) <= 2
            assert (
                entries[2][0] != saved["key"] and entries[2][1]["scope"] != entries[0][1]["scope"]
            )
            assert entries[2][1]["index"] == 0
            _link_automatic(observations["automatic_reopened_position"])
            _link_geometry(observations["cold_target_geometry"], viewport, contains=(a["runId"],))
        else:
            assert set(observations) == {
                "close_control_geometry",
                "automatic_collapsed_position",
                "restored_target_geometry",
            }
            _link_geometry(observations["close_control_geometry"], viewport, button=True)
            _link_automatic(observations["automatic_collapsed_position"])
            _link_geometry(
                observations["restored_target_geometry"], viewport, contains=(a["runId"],)
            )
            assert (
                entries[0][0] != entries[1][0] and entries[0][1]["scope"] == entries[1][1]["scope"]
            )
            assert entries[1][1]["index"] == entries[0][1]["index"] + 1
            assert entries[2] == entries[0] and docs[2]["url"] == docs[0]["url"]
        assert len(proof["screenshots"]) == len(shots[scenario])
        assert {Path(shot["file"]).name for shot in proof["screenshots"]} == shots[scenario]
        for shot in proof["screenshots"]:
            assert set(shot) == {"file", "sha256", "width", "height"}
            assert type(shot["width"]) is int and type(shot["height"]) is int
            raw = file_bytes(shot["file"])
            assert raw[:8] == b"\x89PNG\r\n\x1a\n" and len(raw) >= 24
            assert struct.unpack(">II", raw[16:24]) == (shot["width"], shot["height"]) == viewport
            assert hashlib.sha256(raw).hexdigest() == shot["sha256"]
            images.append(shot["file"])
    assert pairs == {(project, scenario) for project in projects for scenario in shots}
    assert not terminal and len(images) == 28 and len(documents) == 24
    return {
        "cases": 16,
        "captured_bodies": bodies,
        "screenshots": images,
        "documents": len(documents),
        "assets": assets,
    }


def run_browser(output, manifest, deadline):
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
        LAICAI_RELEASE_REPORT_LINK_BROWSER_MANIFEST=str(manifest),
        LAICAI_RELEASE_REPORT_LINK_BROWSER_OUTPUT=str(output),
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
    resources = seed_report_target(owned)
    jobs.execute(owned.engine, *resources.tickets[-1])
    with Session(owned.engine) as session:
        ordered = list(
            session.scalars(
                select(BacktestRun.id)
                .where(BacktestRun.release_id == resources.release["id"])
                .order_by(BacktestRun.created_at.desc(), BacktestRun.id.desc())
            )
        )
        other = session.get(BacktestRun, resources.tickets[-1][0])
        assert len(ordered) == 111 and resources.target_ordinal > 100
        assert other.status == "succeeded" and other.report_id and other.id in ordered[:20]
        pairs = [
            (resources.target_run["id"], resources.target_run["report_id"]),
            (other.id, other.report_id),
        ]
    receipt.update(identity=owned.identity, schema_revision="0046_forward_simulation")
    save(
        output,
        "seed-evidence.json",
        {
            "old_ordinal": resources.target_ordinal,
            "old_run_id": pairs[0][0],
            "new_run_id": pairs[1][0],
            "new_ordinal": ordered.index(pairs[1][0]) + 1,
            "ordered_run_ids": ordered,
        },
    )
    assets, before = native_browser.asset_manifest(), fingerprint(owned.engine)
    save(output, "asset-before.json", assets)
    save(output, "database-before.json", before)
    originals = []

    def get(path):
        started = now()
        with urlopen(ORIGIN + path, timeout=5) as response:
            body = response.read(8 * 1024 * 1024 + 1)
            assert response.status == 200 and response.headers.get("Cache-Control") == "no-store"
            assert 0 < len(body) <= 8 * 1024 * 1024
            name = f"http-{len(originals):03d}.json"
            with (output / name).open("xb") as stream:
                stream.write(body)
            originals.append(
                {
                    "url": ORIGIN + path,
                    "status": 200,
                    "file": name,
                    "bytes": len(body),
                    "sha256": hashlib.sha256(body).hexdigest(),
                    "headers": list(response.headers.items()),
                    "started_at": started,
                    "finished_at": now(),
                }
            )
            return json.loads(body)

    prefix = f"/api/v1/strategies/releases/{resources.release['id']}"
    with owned_api(owned.settings, output, deadline, receipt):
        release = get(prefix)
        assert release == resources.release
        directories = {}
        for kind in ("accounts", "backtests"):
            query = {"scope": "fixture", "instrument_id": resources.instrument_id, "limit": "20"}
            if kind == "accounts":
                query["include_archived"] = "true"
            directories[kind] = get(prefix + "/" + kind + "?" + urlencode(query))
        targets = []
        for run_id, report_id in pairs:
            query = urlencode(
                {
                    "scope": "fixture",
                    "instrument_id": resources.instrument_id,
                    "report_id": report_id,
                }
            )
            reference = get(prefix + "/backtests/" + run_id + "?" + query)
            report = get("/api/v1/backtests/reports/" + report_id)
            assert reference["item"]["id"] == report["run_id"] == run_id
            assert reference["item"]["report_id"] == report["id"] == report_id
            targets.append(
                {
                    "target": {"runId": run_id, "reportId": report_id},
                    "reference": reference,
                    "report": report,
                }
            )
        save(output, "http-originals.json", originals)
        save(
            output,
            "browser-manifest.json",
            {
                "contract": "release-report-link-live-browser/v1",
                "schema_revision": receipt["schema_revision"],
                "api_origin": ORIGIN,
                "origin": FRONTEND,
                "created_at": now(),
                "release": release,
                "newer_draft_name": resources.newer_draft_name,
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
    output = Path(output).resolve(strict=True)
    assert output.is_relative_to((ROOT / "artifacts").resolve()) and receipt_name in {
        "receipt.json",
        "receipt-candidate.json",
    }
    receipt = read(output / receipt_name)
    assert receipt["contract"] == CONTRACT and receipt["status"] == "passed"
    assert set(receipt["identity"]) == set(IDENTITY_FIELDS)
    assert receipt["database_unchanged"] is True and receipt["assets_unchanged"] is True
    assert read(output / "database-before.json") == read(output / "database-after.json")
    assert read(output / "asset-before.json") == read(output / "asset-after.json")
    originals = read(output / "http-originals.json")
    assert len(originals) == 7
    manifest = read(output / "browser-manifest.json")
    assert set(manifest) == {
        "contract",
        "schema_revision",
        "api_origin",
        "origin",
        "created_at",
        "release",
        "newer_draft_name",
        "accounts",
        "backtests",
        "targets",
    }
    assert manifest["contract"] == "release-report-link-live-browser/v1"
    assert manifest["schema_revision"] == "0046_forward_simulation"
    assert manifest["api_origin"] == ORIGIN and manifest["origin"] == FRONTEND
    release = manifest["release"]
    assert release["archived"] is True and release["config"]["name"] != manifest["newer_draft_name"]
    instrument = release["config"]["instrument_ids"][0]
    assert instrument.startswith("TEST:")
    prefix = f"/api/v1/strategies/releases/{release['id']}"
    expected_urls = [ORIGIN + prefix]
    for kind in ("accounts", "backtests"):
        query = {"scope": "fixture", "instrument_id": instrument, "limit": "20"}
        if kind == "accounts":
            query["include_archived"] = "true"
        expected_urls.append(ORIGIN + prefix + "/" + kind + "?" + urlencode(query))
    assert isinstance(manifest["targets"], list) and len(manifest["targets"]) == 2
    for target in manifest["targets"]:
        assert set(target) == {"target", "reference", "report"}
        selected = target["target"]
        assert set(selected) == {"runId", "reportId"}
        assert re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", selected["runId"])
        assert re.fullmatch(r"[a-f0-9]{64}", selected["reportId"])
        query = urlencode(
            {"scope": "fixture", "instrument_id": instrument, "report_id": selected["reportId"]}
        )
        expected_urls.extend(
            [
                ORIGIN + prefix + "/backtests/" + selected["runId"] + "?" + query,
                ORIGIN + "/api/v1/backtests/reports/" + selected["reportId"],
            ]
        )
    assert len({item["target"]["runId"] for item in manifest["targets"]}) == 2
    assert len({item["target"]["reportId"] for item in manifest["targets"]}) == 2
    parsed = []
    for index, item in enumerate(originals):
        assert item["file"] == f"http-{index:03d}.json" and item["url"] == expected_urls[index]
        raw = leaf(output, item["file"]).read_bytes()
        assert (
            item["status"] == 200
            and len(raw) == item["bytes"]
            and hashlib.sha256(raw).hexdigest() == item["sha256"]
        )
        headers = item["headers"]
        assert isinstance(headers, list) and all(
            isinstance(h, list) and len(h) == 2 for h in headers
        )
        assert [v for k, v in headers if k.lower() == "cache-control"] == ["no-store"]
        assert (
            len(
                [
                    v
                    for k, v in headers
                    if k.lower() == "content-type" and v.startswith("application/json")
                ]
            )
            == 1
        )
        assert (
            clock(item["started_at"]) <= clock(item["finished_at"]) <= clock(manifest["created_at"])
        )
        parsed.append(json.loads(raw))
    assert (
        parsed[0] == manifest["release"]
        and parsed[1] == manifest["accounts"]
        and parsed[2] == manifest["backtests"]
    )
    for index, target in enumerate(manifest["targets"]):
        assert (
            parsed[3 + index * 2] == target["reference"]
            and parsed[4 + index * 2] == target["report"]
        )
        reference, report = target["reference"], target["report"]
        assert set(reference) == {
            "contract",
            "release_id",
            "instrument_id",
            "scope",
            "config_hash",
            "code_hash",
            "checked_at",
            "item",
        }
        assert reference["contract"] == "strategy-release-backtest/v1"
        assert reference["release_id"] == report["release_id"] == release["id"]
        assert reference["instrument_id"] == instrument and reference["scope"] == "fixture"
        assert (
            reference["config_hash"] == release["config_hash"]
            and reference["code_hash"] == release["code_hash"]
        )
        run = reference["item"]
        assert set(run) == {
            "id",
            "release_id",
            "dataset_id",
            "kind",
            "data_mode",
            "status",
            "reason_code",
            "attempt",
            "created_at",
            "updated_at",
            "report_id",
            "instrument_id",
            "currency",
            "start_at",
            "end_at",
            "initial_cash",
        }
        assert run["id"] == target["target"]["runId"] == report["run_id"]
        assert run["report_id"] == target["target"]["reportId"] == report["id"]
        assert (
            run["status"] == "succeeded" and run["kind"] == report["kind"] == "historical_backtest"
        )
        assert run["release_id"] == release["id"] and run["dataset_id"] == report["dataset_id"]
        assert (
            run["data_mode"] == report["data_mode"] == "fixture"
            and run["instrument_id"] == instrument
        )
        frozen = report["result"]["manifest"]["input"]
        assert report["strategy_config"] == release["config"]
        assert frozen["instrument_id"] == instrument and frozen["currency"] == run["currency"]
        assert frozen["start_at"] == run["start_at"] and frozen["end_at"] == run["end_at"]
        assert Decimal(frozen["initial_cash"]) == Decimal(run["initial_cash"])
        strategy = frozen["strategy"]
        config = release["config"]
        assert (
            strategy["release_id"] == release["id"]
            and strategy["code_hash"] == release["code_hash"]
        )
        assert strategy["algorithm_id"] == config["algorithm_id"]
        assert isinstance(strategy["parameters"], list)
        assert len(strategy["parameters"]) == len(config["parameters"])
        assert all(
            isinstance(item, list) and len(item) == 2 and isinstance(item[0], str)
            for item in strategy["parameters"]
        )
        assert len({item[0] for item in strategy["parameters"]}) == len(strategy["parameters"])
        assert dict(strategy["parameters"]) == config["parameters"]
        assert strategy["minimum_history"] == config["minimum_history"]
        assert Decimal(strategy["max_position_weight"]) == Decimal(
            config["risk"]["max_position_weight"]
        )
        assert Decimal(strategy["min_cash_weight"]) == Decimal(config["risk"]["min_cash_weight"])
        assert frozen["decision_delay_minutes"] == config["timing"]["delay_minutes"]
        assert (
            clock(originals[3 + index * 2]["started_at"])
            <= clock(reference["checked_at"])
            <= clock(originals[3 + index * 2]["finished_at"])
        )
        assert clock(report["created_at"]) <= clock(reference["checked_at"])
        assert (
            clock(release["published_at"])
            <= clock(run["created_at"])
            <= clock(run["updated_at"])
            <= clock(reference["checked_at"])
        )
    seed = read(output / "seed-evidence.json")
    ordered = seed["ordered_run_ids"]
    assert isinstance(ordered, list) and len(ordered) == len(set(ordered)) == 111
    assert all(
        isinstance(item, str) and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", item)
        for item in ordered
    )
    assert seed["old_ordinal"] == ordered.index(seed["old_run_id"]) + 1
    assert seed["new_ordinal"] == ordered.index(seed["new_run_id"]) + 1
    assert [item["id"] for item in manifest["backtests"]["items"]] == ordered[:20]
    assert seed["old_ordinal"] > 100 and seed["new_ordinal"] <= 20
    assert manifest["targets"][0]["target"]["runId"] == seed["old_run_id"]
    assert manifest["targets"][1]["target"]["runId"] == seed["new_run_id"]
    lifecycle = read(output / "api-lifecycle.json")
    assert lifecycle["port"] == 8048 and clock(lifecycle["started_at"]) <= clock(
        lifecycle["finished_at"]
    )
    assert lifecycle == receipt["api"] and all(
        lifecycle[key] is True
        for key in (
            "normal_create_app",
            "same_process_thread",
            "thread_exit_confirmed",
            "socket_closed",
            "lifespan_shutdown_confirmed",
            "engine_dispose_confirmed",
            "sessions_returned",
        )
    )
    execution = read(output / "browser-execution.json")
    assert (
        type(execution["exit_code"]) is int
        and execution["exit_code"] == 0
        and execution["descendants_confirmed"] is True
    )
    assert (
        clock(receipt["started_at"])
        <= clock(lifecycle["started_at"])
        <= clock(manifest["created_at"])
    )
    assert (
        clock(manifest["created_at"])
        <= clock(execution["started_at"])
        <= clock(execution["finished_at"])
        <= clock(lifecycle["finished_at"])
        <= clock(receipt["finished_at"])
    )
    assert verify_browser(output / "ui", output / "browser-manifest.json") == receipt["browser"]
    return receipt["identity"]
