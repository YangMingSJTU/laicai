"""Synthetic saved-file oracle controls; no browser, HTTP, process or database.

The tiny HTML/assets/PNGs below are test inputs, never screenshots or transport
evidence from an application run. Financial DTOs use the current pure fixture.
"""

import hashlib
import json
import struct
import zlib
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4
from xml.etree import ElementTree

import pytest
import stock_financial_metrics_browser as browser
from test_stock_profile_contract import NOW
from test_stock_profile_read_contract import read_value


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=True, allow_nan=False), encoding="utf-8")


def digest(body):
    return hashlib.sha256(body).hexdigest()


def png(width, height):
    def chunk(kind, body):
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    pixels = (b"\0" + bytes((width + 7) // 8)) * height
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 1, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(pixels))
        + chunk(b"IEND", b"")
    )


@pytest.fixture
def saved(tmp_path):
    output = tmp_path / "case"
    ui = output / "ui"
    ui.mkdir(parents=True)
    clock = NOW + timedelta(days=1)

    def stamp(seconds):
        return (clock + timedelta(seconds=seconds)).isoformat()

    assets = {
        "index.html": b"<!doctype html><title>SYNTHETIC ORACLE INPUT</title>",
        "assets/test.js": b"/* synthetic script, never an application build */",
        "assets/test.css": b"/* synthetic stylesheet */",
    }
    profile = read_value()
    manifest = {
        "contract": "stock-financial-metrics-browser/v1",
        "schema_revision": "0046_forward_simulation",
        "origin": browser.ORIGIN,
        "created_at": stamp(0),
        "identity": {
            "database": "laicai_test_process_" + "1" * 32,
            "oid": 16384,
            "owner": "laicai",
            "owner_oid": 10,
            "marker": "laicai-process-smoke-owner:" + "2" * 32,
            "system_identifier": "7700496648866530768",
        },
        "profile": profile,
        "assets": {name: digest(body) for name, body in assets.items()},
    }
    manifest_path = output / "browser-manifest.json"
    dump(manifest_path, manifest)
    page = (
        browser.ORIGIN
        + "/?"
        + "&".join(f"{key}={value}" for key, value in browser.PAGE_QUERY.items())
    )
    proofs = {}
    for index, (project, (width, height)) in enumerate(browser.PROJECTS.items()):
        directory = ui / project
        directory.mkdir()
        requests = []
        for sequence, (name, body) in enumerate(
            [*assets.items(), ("profile", json.dumps(profile).encode())], 1
        ):
            relative = f"{project}/http-{sequence:04}.bin"
            (ui / relative).write_bytes(body)
            is_profile = name == "profile"
            requests.append(
                {
                    "id": sequence,
                    "method": "GET",
                    "url": browser.ORIGIN + browser.PROFILE
                    if is_profile
                    else page
                    if name == "index.html"
                    else browser.ORIGIN + "/" + name,
                    "resource_type": "fetch"
                    if is_profile
                    else {
                        "index.html": "document",
                        "assets/test.js": "script",
                        "assets/test.css": "stylesheet",
                    }[name],
                    "started_at": stamp(2 + index / 10 + sequence / 10),
                    "finished_at": stamp(2.05 + index / 10 + sequence / 10),
                    "status": 200,
                    "headers": {"cache-control": "no-store", "content-type": "application/json"}
                    if is_profile
                    else {},
                    "capture": "actual_bytes",
                    "body_file": relative,
                    "body_bytes": len(body),
                    "body_sha256": digest(body),
                }
            )
        screenshots = []
        for kind, shot_height in (("cards", height), ("expanded", height + 10)):
            relative = f"{project}/{kind}.png"
            body = png(width, shot_height)
            (ui / relative).write_bytes(body)
            screenshots.append(
                {
                    "file": relative,
                    "bytes": len(body),
                    "sha256": digest(body),
                    "width": width,
                    "height": shot_height,
                    "kind": kind,
                }
            )
        doc = str(uuid4())
        proofs[project] = {
            "contract": "stock-financial-metrics-browser-proof/v1",
            "project": project,
            "viewport": {"width": width, "height": height},
            "manifest_sha256": digest(manifest_path.read_bytes()),
            "started_at": stamp(1 + index / 10),
            "finished_at": stamp(10 + index / 10),
            "completed": True,
            "context_closed": True,
            "url": page + "#stock-financials",
            "requests": requests,
            "screenshots": screenshots,
            "geometry": {
                "client_width": width,
                "scroll_width": width,
                "controls": [{"tag": "summary", "height": 44, "left": 10, "right": width - 10}],
                "text": [{"left": 10, "right": width - 10}],
            },
            "anchor": {
                "from": page,
                "to": page + "#stock-financials",
                "document_id_before": doc,
                "document_id_after": doc,
                "header_bottom": 80,
                "heading_top": 88,
                "company_top": 88 if width >= 1024 else -500,
                "financial_top": 88,
                "current_section": "stock-company" if width >= 1024 else "stock-financials",
            },
            "profile_reads": 1,
            "financials": deepcopy(profile["profile"]["financials"]),
            "errors": [],
            "rejected": [],
        }
    execution = {
        "started_at": stamp(1),
        "finished_at": stamp(30),
        "exit_code": 0,
        "descendants_confirmed": True,
        "log": {"file": "browser.log", "bytes": 7, "sha256": digest(b"closed\n")},
    }
    (output / "browser.log").write_bytes(b"closed\n")
    results = {
        "errors": [],
        "stats": {"expected": 4, "unexpected": 0, "flaky": 0, "skipped": 0},
        "suites": [
            {
                "specs": [
                    {
                        "ok": True,
                        "title": browser.CASE,
                        "tests": [
                            {
                                "status": "expected",
                                "projectName": project,
                                "results": [{"status": "passed", "errors": []}],
                            }
                            for project in browser.PROJECTS
                        ],
                    }
                ]
            }
        ],
    }
    xml = ElementTree.Element("testsuites", tests="4", failures="0", errors="0", skipped="0")
    for project in browser.PROJECTS:
        suite = ElementTree.SubElement(
            xml,
            "testsuite",
            hostname=project,
            name=browser.SPEC,
            tests="1",
            failures="0",
            errors="0",
            skipped="0",
        )
        ElementTree.SubElement(suite, "testcase", name=browser.CASE, classname=browser.SPEC)

    def persist():
        dump(output / "browser-execution.json", execution)
        dump(ui / "results.json", results)
        (ui / "junit.xml").write_bytes(ElementTree.tostring(xml))
        for project, proof in proofs.items():
            dump(ui / project / "proof.json", proof)

    def body(project, value):
        row = proofs[project]["requests"][-1]
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        (ui / row["body_file"]).write_bytes(raw)
        row.update(body_bytes=len(raw), body_sha256=digest(raw))

    persist()
    return SimpleNamespace(
        output=output,
        ui=ui,
        manifest_path=manifest_path,
        manifest=manifest,
        proofs=proofs,
        execution=execution,
        results=results,
        xml=xml,
        persist=persist,
        body=body,
    )


def reject(saved):
    saved.persist()
    with pytest.raises((AssertionError, ValueError, KeyError)):
        browser.verify(saved.output, saved.manifest_path)


def test_complete_synthetic_original_tree_reopens_all_bodies_and_png_headers(saved):
    result = browser.verify(saved.output, saved.manifest_path)
    assert result["cases"] == 4 and result["captured_bodies"] == 16
    assert result["screenshots"] == 8


@pytest.mark.parametrize("exit_code", [1, None, False])
def test_original_runner_exit_is_authoritative_even_with_passing_proofs(saved, exit_code):
    saved.execution["exit_code"] = exit_code
    reject(saved)


def test_descendants_must_be_confirmed(saved):
    saved.execution["descendants_confirmed"] = False
    reject(saved)


def test_four_skips_are_not_a_live_pass(saved):
    saved.results["stats"]["skipped"] = 4
    reject(saved)


def test_junit_skipped_cannot_be_overruled_by_json_results(saved):
    ElementTree.SubElement(saved.xml.find("testsuite/testcase"), "skipped")
    reject(saved)


def test_actual_body_bad_hash_is_rejected(saved):
    row = saved.proofs["desktop"]["requests"][-1]
    (saved.ui / row["body_file"]).write_bytes(b"not the recorded response")
    reject(saved)


def test_old_source_contract_cannot_be_read_as_current_v3(saved):
    value = deepcopy(saved.manifest["profile"])
    value["current_source_contract"] = "stock-profile/v2"
    saved.body("desktop", value)
    reject(saved)


def test_missing_actual_headers_are_rejected(saved):
    saved.proofs["desktop"]["requests"][-1]["headers"] = {}
    reject(saved)


def test_project_cannot_borrow_another_project_body_file(saved):
    saved.proofs["desktop"]["requests"][-1]["body_file"] = "tablet/http-0004.bin"
    reject(saved)


def test_anchor_requires_one_original_document(saved):
    saved.proofs["desktop"]["anchor"]["document_id_after"] = str(uuid4())
    reject(saved)


def test_same_url_reload_is_not_a_native_anchor_navigation(saved):
    rows = saved.proofs["desktop"]["requests"]
    row = deepcopy(rows[0])
    row["id"] = len(rows) + 1
    rows.append(row)
    reject(saved)


def test_native_anchor_cannot_add_unknown_query_parameter(saved):
    proof = saved.proofs["desktop"]
    proof["anchor"]["from"] += "&unknown=1"
    reject(saved)


def test_request_clock_is_bound_to_its_own_document_proof(saved):
    row = saved.proofs["desktop"]["requests"][-1]
    row["started_at"] = (NOW + timedelta(days=1, seconds=20)).isoformat()
    row["finished_at"] = (NOW + timedelta(days=1, seconds=21)).isoformat()
    reject(saved)


def test_success_requires_actual_javascript_and_css_bodies(saved):
    rows = saved.proofs["desktop"]["requests"]
    rows[:] = [rows[0], rows[-1]]
    rows[-1]["id"] = 2
    reject(saved)


def test_fresh_project_contexts_cannot_share_one_document_id(saved):
    document = saved.proofs["desktop"]["anchor"]["document_id_before"]
    for proof in saved.proofs.values():
        proof["anchor"].update(document_id_before=document, document_id_after=document)
    reject(saved)


def test_duplicate_response_json_key_cannot_hide_a_bad_source_generation(saved):
    raw = json.dumps(saved.manifest["profile"]).encode()
    saved.body("desktop", b'{"current_source_contract":"stock-profile/v2",' + raw[1:])
    reject(saved)


def test_successful_profile_must_not_be_marked_headers_only(saved):
    saved.proofs["desktop"]["requests"][-1]["capture"] = "headers_only"
    reject(saved)


def test_small_control_or_hidden_header_overlap_is_not_readable(saved):
    proof = saved.proofs["desktop"]
    proof["geometry"]["controls"][0]["height"] = 43
    proof["anchor"]["heading_top"] = 79
    reject(saved)


@pytest.mark.parametrize(
    ("difference", "section"), [(1, "stock-company"), (1.01, "stock-financials")]
)
def test_same_top_threshold_preserves_original_first_column_navigation(saved, difference, section):
    anchor = saved.proofs["desktop"]["anchor"]
    anchor.update(company_top=88 + difference, financial_top=88, current_section=section)
    saved.persist()
    assert browser.verify(saved.output, saved.manifest_path)["cases"] == 4


@pytest.mark.parametrize(
    ("difference", "wrong"), [(1, "stock-financials"), (1.01, "stock-company")]
)
def test_wrong_current_section_rejects_both_tied_and_separate_columns(saved, difference, wrong):
    anchor = saved.proofs["desktop"]["anchor"]
    anchor.update(company_top=88 + difference, financial_top=88, current_section=wrong)
    reject(saved)
