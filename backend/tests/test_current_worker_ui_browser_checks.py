"""Only temporary JSON doubles are written; no browser, process or database."""

import json
from copy import deepcopy
from datetime import UTC, datetime

import current_worker_ui_browser_checks as checks
import pytest

READY = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
def evidence(tmp_path):
    exports = {
        kind: {fmt: "b" * 64 for fmt in ("json", "csv")} for kind in ("strategy", "comparison")
    }
    manifest = {
        "expected": {
            "strategy_account_id": "test-account",
            "current": {"comparison_report_id": "c" * 64},
            "export_hashes": exports,
        }
    }
    report = {
        "errors": [],
        "stats": {
            "expected": 4,
            "unexpected": 0,
            "flaky": 0,
            "skipped": 0,
            "startTime": "2026-01-02T00:00:00Z",
        },
        "suites": [
            {
                "specs": [
                    {
                        "ok": True,
                        "tests": [
                            {
                                "projectName": name,
                                "expectedStatus": "passed",
                                "status": "expected",
                                "results": [{"status": "passed", "errors": []}],
                            }
                            for name in checks.PROJECTS
                        ],
                    }
                ]
            }
        ],
    }
    proofs = {}
    for name, width in checks.PROJECTS.items():
        proofs[name] = {
            "contract": checks.CONTRACT,
            "project": name,
            "manifest_sha256": "a" * 64,
            "account_id": "test-account",
            "comparison_report_id": "c" * 64,
            "export_hashes": deepcopy(exports),
            "client_width": width,
            "layout_checked": True,
        }

    def save():
        (tmp_path / "playwright-results.json").write_text(json.dumps(report), encoding="utf-8")
        for name, proof in proofs.items():
            directory = tmp_path / "browser" / name
            directory.mkdir(parents=True, exist_ok=True)
            (directory / "ui-proof.json").write_text(json.dumps(proof), encoding="utf-8")

    save()
    return tmp_path, manifest, report, proofs, save


def verify(evidence):
    output, manifest, *_ = evidence
    return checks.verify(output, manifest, "a" * 64, api_ready_at=READY)


def test_all_real_projects_and_download_proofs_required(evidence):
    result = verify(evidence)
    assert result["status"] == "passed"
    assert result["projects"] == sorted(checks.PROJECTS)
    assert len(result["proofs"]) == 4


@pytest.mark.parametrize(
    "field,value",
    [
        ("expected", 3),
        ("expected", True),
        ("unexpected", 1),
        ("flaky", 1),
        ("skipped", 1),
        ("startTime", "2025-01-01T00:00:00Z"),
        ("startTime", "2100-01-01T00:00:00Z"),
        ("startTime", "2026-01-02"),
    ],
)
def test_skips_retries_or_old_evidence_cannot_pass(evidence, field, value):
    _, _, report, _, save = evidence
    report["stats"][field] = value
    save()
    with pytest.raises(checks.BrowserChecksRejected):
        verify(evidence)


@pytest.mark.parametrize(
    "kind",
    [
        "project",
        "duplicate",
        "skipped",
        "unexpected",
        "retry",
        "errors",
        "spec",
        "top_errors",
        "extra_test",
    ],
)
def test_json_report_requires_four_unique_once_passed_tests(evidence, kind):
    _, _, report, _, save = evidence
    spec = report["suites"][0]["specs"][0]
    tests = spec["tests"]
    if kind == "project":
        tests[0]["projectName"] = "not-selected"
    elif kind == "duplicate":
        tests[0]["projectName"] = tests[1]["projectName"]
    elif kind == "skipped":
        tests[0]["results"][0]["status"] = "skipped"
    elif kind == "unexpected":
        tests[0]["expectedStatus"] = "failed"
    elif kind == "retry":
        tests[0]["results"].append(deepcopy(tests[0]["results"][0]))
    elif kind == "errors":
        tests[0]["results"][0]["errors"] = [{"message": "private-sentinel"}]
    elif kind == "spec":
        spec["ok"] = False
    elif kind == "top_errors":
        report["errors"] = [{"message": "private-sentinel"}]
    else:
        tests.append(deepcopy(tests[0]))
    save()
    with pytest.raises(checks.BrowserChecksRejected) as caught:
        verify(evidence)
    assert "private-sentinel" not in str(caught.value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("contract", "old"),
        ("project", "tablet"),
        ("manifest_sha256", "d" * 64),
        ("account_id", "other"),
        ("comparison_report_id", "e" * 64),
        ("export_hashes", {}),
        ("client_width", True),
        ("client_width", 1),
        ("client_width", 1441),
        ("layout_checked", False),
    ],
)
def test_wrong_source_download_or_geometry_is_rejected(evidence, field, value):
    _, _, _, proofs, save = evidence
    proofs["desktop"][field] = value
    save()
    with pytest.raises(checks.BrowserChecksRejected):
        verify(evidence)


def test_missing_proof_does_not_become_success(evidence):
    output, *_ = evidence
    (output / "browser/desktop/ui-proof.json").unlink()
    with pytest.raises(checks.BrowserChecksRejected, match="PROOF_COUNT_INVALID"):
        verify(evidence)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"errors":[],"errors":[]}',
        b'{"value":NaN}',
        b"[]",
        b"\xff",
        b"x" * (checks.MAX_RESULTS_BYTES + 1),
    ],
    ids=["duplicate", "nonfinite", "array", "utf8", "oversize"],
)
def test_invalid_or_unbounded_json_is_not_printed(evidence, raw):
    output, *_ = evidence
    (output / "playwright-results.json").write_bytes(raw)
    with pytest.raises(checks.BrowserChecksRejected):
        verify(evidence)


def test_symlink_ancestry_is_refused_before_read(evidence, monkeypatch):
    output, *_ = evidence
    original = checks.Path.is_symlink
    monkeypatch.setattr(
        checks.Path, "is_symlink", lambda path: path == output / "browser" or original(path)
    )
    with pytest.raises(checks.BrowserChecksRejected, match="PATH_INVALID"):
        verify(evidence)


def test_nested_report_walk_is_finite(evidence):
    _, _, report, _, save = evidence
    report["suites"] = [{"suites": [{} for _ in range(70)]}]
    save()
    with pytest.raises(checks.BrowserChecksRejected, match="RESULTS_INVALID"):
        verify(evidence)
