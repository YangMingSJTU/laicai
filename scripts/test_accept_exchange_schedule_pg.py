"""Pure finite-runner admission checks; never allocate a cluster or use a socket."""

import base64
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from xml.etree import ElementTree

import accept_exchange_schedule_pg as runner
import pytest


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "ARTIFACTS", tmp_path)
    verified = []
    monkeypatch.setattr(
        runner, "verify_live_evidence", lambda directory: verified.append(directory)
    )
    report = ElementTree.Element("testsuite")
    resources = []
    for index, (name, classname) in enumerate(sorted(runner.CASES.items()), 1):
        prefix = "exchange-schedule-live-pg-" if "live_pg" in classname else "exchange-schedule-pg-"
        directory = tmp_path / (prefix + f"{index:032x}")
        directory.mkdir()
        value = {
            "database": "laicai_test_process_" + f"{index:032x}",
            "oid": index + 100,
            "owner": 10,
            "marker": "laicai-process-smoke-owner:" + f"{index:032x}",
            "schema_revision": runner.SCHEMA,
            "table_count": 69,
            "protection_count": 106,
            "sequence_count": 13,
        }
        runner.support.write(directory / "resource.json", value)
        runner.support.write(
            directory / "cleanup.json", {**value, "owned_database_cleanup_confirmed": True}
        )
        resources.append({"directory": str(directory), **value})
        case = ElementTree.SubElement(report, "testcase", name=name, classname=classname)
        properties = ElementTree.SubElement(case, "properties")
        ElementTree.SubElement(
            properties, "property", name="artifact_directory", value=str(directory)
        )
    path = tmp_path / "junit.xml"
    ElementTree.ElementTree(report).write(path)
    return SimpleNamespace(path=path, report=report, resources=resources, verified=verified)


def test_help_and_missing_optin_never_start_run(monkeypatch, capsys):
    monkeypatch.setattr(runner, "run", lambda: pytest.fail("No allocation without --run"))
    assert runner.main(["--help"]) == 0
    assert "--run" in capsys.readouterr().out
    for args in ([], ["--RUN"], ["--run", "private"], ["--help", "--run"]):
        assert runner.main(args) == 2
        body = capsys.readouterr().out
        assert "private" not in body and json.loads(body)["status"] == "rejected"


def test_exact_seven_cases_and_real_body_verification_are_required(evidence):
    assert len(runner.CASES) == 7
    assert runner.resources_from_xml(evidence.path, set()) == evidence.resources
    assert len(evidence.verified) == 1
    assert "live-pg-" in evidence.verified[0].name
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.path, {Path(evidence.resources[0]["directory"]).name})


@pytest.mark.parametrize("kind", ["failure", "error", "skipped"])
def test_terminal_case_failure_rejects_even_when_cleanup_passed(evidence, kind):
    ElementTree.SubElement(list(evidence.report)[0], kind)
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.path, set())


@pytest.mark.parametrize(
    "mutation",
    [
        {"oid": True},
        {"owner": 0},
        {"owner": True},
        {"oid": 2**32},
        {"database": "laicai_local_20261020"},
        {"schema_revision": "0043_security_audit"},
        {"table_count": 66},
        {"protection_count": 100},
        {"sequence_count": 14},
        {"table_count": True},
        {"marker": "unknown"},
        {"unexpected": "private"},
    ],
)
def test_invalid_descriptor_never_becomes_current_success(evidence, mutation):
    directory = Path(evidence.resources[0]["directory"])
    value = runner.support.read(directory / "resource.json") | mutation
    for filename, body in (
        ("resource.json", value),
        ("cleanup.json", {**value, "owned_database_cleanup_confirmed": True}),
    ):
        (directory / filename).unlink()
        runner.support.write(directory / filename, body)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.path, set())


@pytest.mark.parametrize("kind", ["missing", "wrong_class", "duplicate", "extra"])
def test_original_case_names_and_classes_must_match(evidence, kind):
    first = list(evidence.report)[0]
    if kind == "missing":
        evidence.report.remove(first)
    elif kind == "wrong_class":
        first.set("classname", "tests.unrelated")
    elif kind == "duplicate":
        list(evidence.report)[1].set("name", first.get("name"))
    else:
        ElementTree.SubElement(evidence.report, "testcase", name="extra")
    ElementTree.ElementTree(evidence.report).write(evidence.path)
    with pytest.raises(runner.support.Rejected):
        runner.resources_from_xml(evidence.path, set())


def test_unknown_runner_never_echoes_original_exception(monkeypatch, capsys):
    def fail():
        raise RuntimeError("private://credential")

    monkeypatch.setattr(runner, "run", fail)
    assert runner.main(["--run"]) == 3
    output = capsys.readouterr().out
    assert "private" not in output
    assert json.loads(output) == {"status": "unknown", "reason_code": runner.UNKNOWN}


@pytest.fixture
def originals(tmp_path, monkeypatch):
    def save(name, raw):
        (tmp_path / name).write_bytes(raw)
        return {
            "filename": name,
            "byte_length": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }

    documents, files, sources = [], [], []
    for kind in ("rule_notice", "rules", "deferred", "holidays"):
        raw = ("synthetic " + kind).encode()
        source = (kind, hashlib.sha256(raw).hexdigest(), len(raw))
        sources.append(source)
        files.append(save(kind + (".docx" if kind in {"rules", "deferred"} else ".html"), raw))
        documents.append(
            {
                "kind": kind,
                "sha256": source[1],
                "byte_length": source[2],
                "body_base64": base64.b64encode(raw).decode(),
            }
        )
    monkeypatch.setattr(runner, "LIVE_SOURCES", tuple(sources))
    payload = {"contract": "sse-regular-session-source/v1", "documents": documents}
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    identity = hashlib.sha256(raw).hexdigest()
    payload_file = save("payload.json", raw)
    responses = []
    for index, name in enumerate(
        (
            "public-response.json",
            "stock-public-response.json",
            "readiness-response.json",
            "inventory-response.json",
        )
    ):
        body = (
            {
                "reference": {
                    "evidence_id": identity,
                    "simulation_enabled": False,
                    "exception_coverage": "unverified",
                }
            }
            if index < 2
            else {"simulation_enabled": False, "formal_data_ready": False}
        )
        responses.append(
            {**save(name, json.dumps(body).encode()), "status": 200, "cache_control": "no-store"}
        )
    receipt = {
        "contract": "exchange-schedule-live-pg/v1",
        "status": "passed",
        "source_collection_calls": 1,
        "all_reads_preserved_published_fingerprint": True,
        "source_and_financial_approvals_unchanged": True,
        "evidence_id": identity,
        "original_files": files,
        "payload_file": payload_file,
        "responses": responses,
        "scope": {
            "real_sources": True,
            "postgresql": True,
            "normal_asgi_get": True,
            "tcp_api": False,
            "browser": False,
            "worker": False,
            "actual_opening": False,
            "financial_permission": False,
        },
    }
    runner.support.write(tmp_path / "receipt.json", receipt)
    initial = {f"unchanged_{index}": {"count": 0} for index in range(66)}
    initial.update(
        {
            "stock_cash_evidence_snapshots": {"count": 0},
            "stock_cash_evidence_receipts": {"count": 0},
        }
    )
    initial.update(schema={"sha256": "fixed"}, market_exchange_schedule_receipts={"count": 0})
    published = initial | {"market_exchange_schedule_receipts": {"count": 1}}
    for name, value in (("initial", initial), ("published", published), ("final", published)):
        runner.support.write(tmp_path / f"fingerprint-{name}.json", value)
    policies = {
        "source_research": {"synthetic": "a" * 64},
        "source_calendar": {"synthetic-calendar": "b" * 64},
        "formal_predictions": {},
        "derived_exports": [],
        "backtest_execution": {"synthetic-review": False},
        "valuation_approvals": 0,
        "corporate_finalization_approvals": 0,
        "financial_provider_counts": {
            "readiness": 0,
            "resume": 0,
            "benchmark": 0,
            "corporate": 0,
            "valuation": 0,
        },
        "financial_registry_approvals": {
            "readiness": 0,
            "resume": 0,
            "benchmark": 0,
            "corporate": 0,
        },
        "financial_registry_known_cases": {
            "readiness": 0,
            "resume": 0,
            "benchmark": 0,
            "corporate": 0,
        },
    }
    for phase in ("initial", "final"):
        runner.support.write(tmp_path / f"policies-{phase}.json", policies)
    return SimpleNamespace(directory=tmp_path, receipt=receipt, identity=identity)


def test_reopened_real_body_files_and_full_fingerprint_are_required(originals):
    assert runner.verify_live_evidence(originals.directory) == originals.identity


@pytest.mark.parametrize("filename", ["rules.docx", "payload.json", "public-response.json"])
def test_changed_original_bytes_reject_without_self_reported_success(originals, filename):
    path = originals.directory / filename
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises((runner.support.Rejected, ValueError)):
        runner.verify_live_evidence(originals.directory)


@pytest.mark.parametrize("changed", [True, 0, 2, "1"])
def test_source_read_count_is_exact_not_truthy(originals, changed):
    path = originals.directory / "receipt.json"
    value = runner.support.read(path)
    value["source_collection_calls"] = changed
    path.unlink()
    runner.support.write(path, value)
    with pytest.raises(runner.support.Rejected):
        runner.verify_live_evidence(originals.directory)


def test_unrelated_table_change_during_get_rejects(originals):
    path = originals.directory / "fingerprint-final.json"
    value = runner.support.read(path)
    value["unchanged_1"] = {"count": 1}
    path.unlink()
    runner.support.write(path, value)
    with pytest.raises(runner.support.Rejected):
        runner.verify_live_evidence(originals.directory)


def test_financial_policy_change_rejects_even_when_data_fingerprint_matches(originals):
    path = originals.directory / "policies-final.json"
    value = runner.support.read(path)
    value["formal_predictions"] = {"synthetic": "a" * 64}
    path.unlink()
    runner.support.write(path, value)
    with pytest.raises(runner.support.Rejected):
        runner.verify_live_evidence(originals.directory)


def test_source_manifest_includes_fingerprint_implementation_and_detects_source_changes(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(runner, "ROOT", tmp_path)
    for relative in (
        "backend/src/a.py",
        "backend/migrations/a.py",
        "backend/tests/a.py",
        "scripts/accept_exchange_schedule_pg.py",
        "scripts/test_accept_exchange_schedule_pg.py",
        "scripts/accept_fund_cash_recovery_pg.py",
        "scripts/verify_restore.py",
    ):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"# synthetic source\n")
    initial = runner.source_manifest()
    assert len(initial) == 7 and "scripts/verify_restore.py" in initial
    (tmp_path / "scripts/verify_restore.py").write_bytes(b"# changed source\n")
    assert runner.source_manifest() != initial
    before_add = runner.source_manifest()
    (tmp_path / "backend/src/b.py").write_bytes(b"# new source\n")
    assert runner.source_manifest() != before_add
    final = runner.source_manifest()
    (tmp_path / "artifacts").mkdir()
    (tmp_path / "artifacts/not-source.py").write_bytes(b"# ignored artifact\n")
    assert runner.source_manifest() == final
