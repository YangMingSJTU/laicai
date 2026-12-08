"""Pure guards for the owned normal-source coordinator; no resources or artifacts."""

from copy import deepcopy
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
import test_fund_cash_chain_live_pg as chain

from laicai.market.fund_cash_refresh_contract import RefreshRecord, project_record


def test_nested_unknown_survives_secondary_cleanup_graph():
    original = chain.OutcomeUnconfirmed()
    secondary = RuntimeError("secondary")
    error = ExceptionGroup("closed", [secondary, original])
    assert chain._retained(error)
    assert vars(original)["code"] in chain.RETAIN


def test_second_worker_read_failure_cannot_reuse_first_source_completion():
    outcome = chain.CollectionOutcome()
    outcome.begin()
    outcome.confirm()
    assert outcome.preserve(RuntimeError("closed")) is False
    outcome.begin()  # Second exit0 alone cannot re-confirm its source outcome.
    assert outcome.preserve(RuntimeError("catalog read failed")) is True
    outcome.confirm()
    assert outcome.preserve(RuntimeError("closed")) is False


def test_secondary_cleanup_error_cannot_cancel_unconfirmed_source_retention():
    outcome = chain.CollectionOutcome()
    outcome.begin()
    assert outcome.preserve(RuntimeError("dispose failed")) is True
    outcome.confirm()
    assert outcome.preserve(chain.OutcomeUnconfirmed()) is True


def test_cyclic_exception_context_never_authorizes_database_drop():
    error = RuntimeError("closed")
    error.__context__ = error
    assert chain._retained(error)


@pytest.mark.parametrize("code", [None, {}, [], 1, "unrecognized"])
def test_arbitrary_error_codes_do_not_override_retention_scan(code):
    error = RuntimeError("closed")
    error.code = code
    assert chain._retained(error) is False


def test_unknown_cause_is_preserved_even_with_unhashable_secondary_code():
    error = RuntimeError("closed")
    error.code = {}
    error.__cause__ = chain.OutcomeUnconfirmed()
    assert chain._retained(error)


@pytest.mark.parametrize(
    "value", ["", "postgresql://secret", "postgresql+psycopg://x:y@localhost/x"]
)
def test_invalid_admin_configuration_fails_without_connecting(monkeypatch, value):
    monkeypatch.setenv(chain.ADMIN, value)
    with pytest.raises(pytest.fail.Exception, match="FUND_CASH_CHAIN_ADMIN_INVALID"):
        chain._settings()


def test_worker_rejects_wrong_gate_before_spawn(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("A process must not be created")

    monkeypatch.setattr(chain.process_tree, "_execute", forbidden)
    with pytest.raises(AssertionError):
        chain._run_worker(tmp_path, {}, {}, label="first", timeout=65)
    assert list(tmp_path.iterdir()) == []


def test_failed_actual_http_is_sealed_before_semantic_rejection(tmp_path, monkeypatch):
    response = Mock(status=503)
    response.read.return_value = b'{"detail":{"code":"UNAVAILABLE"}}'
    response.getheader.return_value = "no-store"
    connection = Mock()
    connection.getresponse.return_value = response
    monkeypatch.setattr(chain.http.client, "HTTPConnection", Mock(return_value=connection))
    with pytest.raises(AssertionError):
        chain._http(tmp_path, "failed.json", chain.BASE + "/fund-cash-refresh")
    evidence = chain.files.strict_json((tmp_path / "failed.json.http.json").read_bytes())
    assert evidence["status"] == 503 and evidence["capture"] == "actual_body_hashed"
    assert evidence["sha256"] == chain.files.digest_bytes((tmp_path / "failed.json").read_bytes())
    connection.close.assert_called_once()


@pytest.mark.parametrize("label,timeout", [("first", 66), ("not-due-restart", 26), ("first", 5)])
def test_worker_does_not_expand_its_fixed_deadline(tmp_path, label, timeout):
    with pytest.raises(AssertionError):
        chain._run_worker(tmp_path, {}, {}, label=label, timeout=timeout)
    assert list(tmp_path.iterdir()) == []


def test_http_refresh_accepts_only_new_check_clock_and_original_operation_fields():
    success = datetime(2026, 10, 23, 10, tzinfo=UTC)
    record = RefreshRecord(
        success - timedelta(seconds=12),
        success,
        success,
        success.replace(hour=16, minute=5),
        0,
        "published",
        "FUND_CASH_REFRESH_PUBLISHED",
        "a" * 64,
        "b" * 64,
    )
    original = {
        **project_record(record, checked_at=success + timedelta(seconds=1), enabled=True),
        "contract": "fund-cash-refresh/v2",
        "current_attempt_id": "c" * 32,
        "recovery": None,
    }
    checked = success + timedelta(seconds=3)
    value = {
        **project_record(record, checked_at=checked, enabled=True),
        "contract": "fund-cash-refresh/v2",
        "current_attempt_id": "c" * 32,
        "recovery": None,
    }
    evidence = {
        "started_at": checked.isoformat(),
        "finished_at": (checked + timedelta(seconds=1)).isoformat(),
    }
    original = chain.RefreshStatusV2.model_validate(original).model_dump(mode="json")
    value = chain.RefreshStatusV2.model_validate(value).model_dump(mode="json")
    chain._refresh(value, original, evidence)
    for key, changed in (
        ("snapshot_id", "c" * 64),
        ("collection_enabled", False),
        ("current_attempt_id", "d" * 32),
        ("current_attempt_id", None),
    ):
        invalid = deepcopy(value)
        invalid[key] = changed
        with pytest.raises((AssertionError, ValueError)):
            chain._refresh(invalid, original, evidence)
    legacy = {
        key: item for key, item in value.items() if key not in {"current_attempt_id", "recovery"}
    }
    legacy["contract"] = "fund-cash-refresh/v1"
    with pytest.raises(ValueError):
        chain._refresh(legacy, original, evidence)


@pytest.mark.parametrize("strict", [False, True])
def test_separate_entrypoints_preserve_their_explicit_acceptance_scope(monkeypatch, strict):
    run = Mock()
    monkeypatch.setattr(chain, "_run_chain", run)
    entry = (
        chain.test_ready_cash_worker_restart_and_current_tcp_to_four_width_page
        if strict
        else chain.test_normal_cash_worker_restart_and_current_tcp_to_four_width_page
    )
    record = Mock()
    entry(monkeypatch, record)
    run.assert_called_once_with(monkeypatch, record, require_ready=strict)


@pytest.mark.parametrize("value", [None, "", "0", "true"])
def test_required_ready_profile_needs_its_own_opt_in_before_any_resource(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(chain.READY_FLAG, raising=False)
    else:
        monkeypatch.setenv(chain.READY_FLAG, value)
    forbidden = Mock(side_effect=AssertionError("resource must not start"))
    monkeypatch.setattr(chain, "_powershell", forbidden)
    with pytest.raises(AssertionError):
        chain._run_chain(monkeypatch, Mock(), require_ready=True)
    forbidden.assert_not_called()


@pytest.mark.parametrize(
    "strict,mutation", [(False, None), (True, None), (True, "missing"), (True, "wrong")]
)
def test_browser_required_ready_manifest_and_proof_are_bound(
    tmp_path, monkeypatch, strict, mutation
):
    expected = {"contract": "closed-synthetic-only"} if strict else None
    projects = ("desktop", "tablet", "mobile", "engineering-305")

    def execute(command, env, log, timeout):
        assert timeout == 165 and "--global-timeout=150000" in command
        manifest = chain.files.strict_json((tmp_path / "browser-manifest.json").read_bytes())
        if strict:
            assert manifest["acceptance_profile"] == "cash-yield-ready"
            assert manifest["ready_expected"] == expected
        else:
            assert "acceptance_profile" not in manifest and "ready_expected" not in manifest
        chain.files.write_new(
            tmp_path / "ui/results.json",
            {
                "stats": {"expected": 4, "unexpected": 0, "flaky": 0, "skipped": 0},
                "errors": [],
            },
            cap=1024 * 1024,
        )
        for project in projects:
            directory = tmp_path / "ui/browser" / project
            directory.mkdir(parents=True)
            proof = {
                "completed": True,
                "manifest_sha256": env["LAICAI_FUND_CASH_CHAIN_BROWSER_MANIFEST_SHA256"],
                "project": project,
                "errors": [],
                "rejected": [],
            }
            if strict and mutation != "missing":
                proof.update(
                    acceptance_profile="cash-yield-ready",
                    ready_expected=({"contract": "wrong"} if mutation == "wrong" else expected),
                )
            chain.files.write_new(directory / "fund-cash-chain-proof.json", proof, cap=1024 * 1024)
        return 0

    monkeypatch.setattr(chain.process_tree, "_execute", execute)
    if mutation:
        with pytest.raises((AssertionError, KeyError)):
            chain._browser(tmp_path, {}, {}, {}, {}, {}, ready_expected=expected)
    else:
        result = chain._browser(tmp_path, {}, {}, {}, {}, {}, ready_expected=expected)
        assert result["status"] == "passed" and set(result["proof_hashes"]) == set(projects)
