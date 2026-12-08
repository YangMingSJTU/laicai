"""Artifact-only transport oracles; no production approvals, DB or browser doubles."""

import json

import dataset_preparation_browser as oracle
import pytest


@pytest.fixture
def artifact(tmp_path, monkeypatch):
    monkeypatch.setattr(oracle, "ARTIFACTS", tmp_path)
    output = tmp_path / "owned-synthetic-case" / "ui"
    output.mkdir(parents=True)
    body = b'{"actual_body_fixture":true}'
    (output / "body.bin").write_bytes(body)
    item = {
        "capture": "actual_bytes",
        "failure": None,
        "body_file": "body.bin",
        "body_bytes": len(body),
        "body_sha256": oracle.sha(body),
        "body_representation": "protocol_body",
    }
    return output, item, body


def test_collected_body_positive_uses_saved_bytes_and_original_hash(artifact):
    output, item, body = artifact
    assert oracle.body(output, item) == body


@pytest.mark.parametrize(
    "change",
    [
        {"capture": "failed"},
        {"capture": "pending"},
        {"failure": "body_read_failed"},
        {"body_sha256": "f" * 64},
        {"body_bytes": True},
        {"body_file": "../body.bin"},
    ],
)
def test_failed_body_or_substituted_receipt_cannot_become_a_capture(artifact, change):
    output, item, _body = artifact
    with pytest.raises(AssertionError):
        oracle.body(output, {**item, **change})


def test_tampered_actual_body_is_not_replaced_with_the_planned_hash(artifact):
    output, item, _body = artifact
    (output / "body.bin").write_bytes(b'{"different_actual_body":true}')
    with pytest.raises(AssertionError):
        oracle.body(output, item)


@pytest.fixture
def terminal(tmp_path):
    output = tmp_path / "ui"
    output.mkdir()
    execution = {
        "exit_code": 0,
        "descendants_confirmed": True,
        "started_at": "2026-10-24T00:00:00+00:00",
        "finished_at": "2026-10-24T00:00:10+00:00",
    }
    reporter = {
        "errors": [],
        "stats": {"expected": 4, "unexpected": 0, "flaky": 0, "skipped": 0},
        "suites": [
            {
                "specs": [
                    {
                        "ok": True,
                        "tests": [
                            {
                                "projectName": project,
                                "status": "expected",
                                "expectedStatus": "passed",
                                "results": [{"status": "passed", "errors": [], "retry": 0}],
                            }
                        ],
                    }
                    for project in oracle.PROJECTS
                ]
            }
        ],
    }
    (output.parent / "browser-execution.json").write_text(json.dumps(execution), encoding="utf-8")
    (output / "results.json").write_text(json.dumps(reporter), encoding="utf-8")
    suites = "".join(
        f'<testsuite name="{project}" tests="1">'
        '<testcase name="synthetic-artifact-oracle"/></testsuite>'
        for project in oracle.PROJECTS
    )
    (output / "junit.xml").write_text(
        '<testsuites tests="4" failures="0" errors="0" skipped="0">' + suites + "</testsuites>",
        encoding="utf-8",
    )
    return output, execution, reporter


def test_original_zero_terminal_and_four_reporter_results_positive(terminal):
    output, _execution, _reporter = terminal
    begin, end = oracle.runner(output)
    assert (end - begin).total_seconds() == 10


@pytest.mark.parametrize(
    "change",
    [
        {"exit_code": None},
        {"exit_code": 1},
        {"exit_code": False},
        {"descendants_confirmed": False},
    ],
)
def test_original_unknown_failure_or_live_descendants_cannot_be_overruled_by_reporter(
    terminal, change
):
    output, execution, _reporter = terminal
    (output.parent / "browser-execution.json").write_text(
        json.dumps({**execution, **change}), encoding="utf-8"
    )
    with pytest.raises(AssertionError):
        oracle.runner(output)


@pytest.mark.parametrize("field", ["unexpected", "flaky", "skipped"])
def test_runner_zero_does_not_bless_incomplete_or_failed_test_results(terminal, field):
    output, _execution, reporter = terminal
    reporter["stats"][field] = 1
    (output / "results.json").write_text(json.dumps(reporter), encoding="utf-8")
    with pytest.raises(AssertionError):
        oracle.runner(output)
