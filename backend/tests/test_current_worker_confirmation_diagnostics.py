"""Finite, redacted failure evidence; no database, child or network is started."""

import json
from contextlib import contextmanager
from types import SimpleNamespace

import current_worker_confirmation_acceptance as acceptance
import pytest
from current_worker_process_support import WorkerProcessError
from process_database_support import ProcessDatabaseError, isolated_process_database
from test_current_worker_confirmation_acceptance import _pipeline
from test_current_worker_confirmation_acceptance import opted_in as opted_in
from test_process_database_support import boundary as boundary

PRIVATE = "PRIVATE_DATABASE_PASSWORD_SENTINEL"


def evidence(output):
    return json.loads((output / "receipt.json").read_text(encoding="utf-8"))


def failure_in_prepare(*_, **__):
    raise KeyError(f"postgresql://user:{PRIVATE}@private-host/private-db")


def test_preparation_failure_seals_identity_stage_and_confirmed_owned_cleanup(
    monkeypatch, opted_in, tmp_path
):
    output, events = _pipeline(monkeypatch, opted_in, tmp_path)
    monkeypatch.setattr(acceptance, "prepare_submitted", failure_in_prepare)
    with pytest.raises(acceptance.AcceptanceRejected, match="ACCEPTANCE_FAILED"):
        acceptance.run_acceptance(output)
    value = evidence(output)
    assert value["failure_stage"] == "fixture_preparing"
    assert value["failure"]["type"] == "key_error"
    assert value["failure"]["locations"][-1]["function"] == "failure_in_prepare"
    assert value["identity"] == {"schema_revision": acceptance.HEAD}
    assert (output / "identity.json").is_file()
    assert not (output / "manifest.json").exists()
    assert value["worker_started"] is value["worker_start_attempted"] is False
    assert value["owned_database_created"] is value["database_cleanup_confirmed"] is True
    assert value["owned_database_state"] == "removed_confirmed"
    assert "worker-start" not in events
    progress = [json.loads(path.read_text()) for path in sorted(output.glob("progress-*.json"))]
    assert {item["stage"] for item in progress} <= acceptance.STAGES
    assert (
        next(item for item in progress if item["stage"] == "identity_verified")["identity"]
        == (value["identity"])
    )
    combined = "".join(path.read_text(encoding="utf-8") for path in output.iterdir())
    assert PRIVATE not in combined and "postgresql://" not in combined
    assert "args" not in value["failure"] and "locals" not in value["failure"]


def test_pre_yield_database_error_does_not_guess_creation_or_cleanup(
    monkeypatch, opted_in, tmp_path
):
    output, _ = _pipeline(monkeypatch, opted_in, tmp_path)

    @contextmanager
    def denied(*_, **__):
        raise ProcessDatabaseError(PRIVATE)
        yield

    monkeypatch.setattr(acceptance, "isolated_process_database", denied)
    with pytest.raises(acceptance.AcceptanceRejected):
        acceptance.run_acceptance(output)
    value = evidence(output)
    assert value["failure_stage"] == "database_creating"
    assert value["failure"]["type"] == "owned_database_error"
    assert "identity" not in value and not (output / "identity.json").exists()
    assert value["owned_database_created"] is value["database_cleanup_confirmed"] is None
    assert value["owned_database_state"] == "cleanup_not_confirmed"
    assert value["worker_started"] is False
    assert PRIVATE not in json.dumps(value)


def test_cleanup_exception_group_retains_primary_diagnostic_without_claiming_drop(
    monkeypatch, opted_in, tmp_path
):
    output, _ = _pipeline(monkeypatch, opted_in, tmp_path)

    @contextmanager
    def failed_cleanup(*_, **__):
        try:
            yield SimpleNamespace(settings=object())
        except BaseException as error:
            raise BaseExceptionGroup(PRIVATE, [error, ProcessDatabaseError(PRIVATE)]) from None

    monkeypatch.setattr(acceptance, "isolated_process_database", failed_cleanup)
    monkeypatch.setattr(acceptance, "prepare_submitted", failure_in_prepare)
    with pytest.raises(acceptance.AcceptanceRejected):
        acceptance.run_acceptance(output)
    value = evidence(output)
    assert value["failure_stage"] == "fixture_preparing"
    assert value["failure"]["type"] == "key_error"
    assert value["terminal_failure"]["type"] == "exception_group"
    assert [item["type"] for item in value["terminal_failure"]["members"]] == (
        ["key_error", "owned_database_error"]
    )
    assert value["database_cleanup_confirmed"] is None
    assert value["owned_database_state"] == "cleanup_not_confirmed"
    assert PRIVATE not in json.dumps(value)


def test_unconfirmed_owned_child_exit_preserves_database_and_explicit_launch_uncertainty(
    monkeypatch, opted_in, tmp_path
):
    output, events = _pipeline(monkeypatch, opted_in, tmp_path)

    @contextmanager
    def uncertain(*_, **__):
        raise WorkerProcessError("CURRENT_WORKER_CLEANUP_UNCONFIRMED")
        yield

    monkeypatch.setattr(acceptance, "owned_worker", uncertain)
    with pytest.raises(acceptance.AcceptanceRejected):
        acceptance.run_acceptance(output)
    value = evidence(output)
    assert value["failure_stage"] == "worker_1_starting"
    assert value["worker_start_attempted"] is True
    assert value["worker_started"] is value["worker_exit_confirmed"] is None
    assert value["owned_database_state"] == "retained_unconfirmed_exit"
    assert value["database_cleanup_confirmed"] is False
    assert value["database_retention_confirmed"] is True
    assert value["failure_code"] in acceptance.PRESERVE_ERRORS
    assert "worker-start" not in events


@pytest.mark.parametrize("cleanup_failure", ["dispose", "checkpoint"])
@pytest.mark.parametrize(
    "primary_code",
    ["CURRENT_WORKER_CLEANUP_UNCONFIRMED", "CURRENT_WORKER_CONNECTIONS_NOT_CLOSED"],
)
def test_unknown_exit_survives_secondary_cleanup_and_reaches_owned_database_retention(
    monkeypatch, opted_in, tmp_path, boundary, cleanup_failure, primary_code
):
    output, _ = _pipeline(monkeypatch, opted_in, tmp_path)
    crossed = []

    @contextmanager
    def observed_database(source, *, preserve_on_error_codes):
        with isolated_process_database(
            source, preserve_on_error_codes=preserve_on_error_codes
        ) as lease:
            try:
                yield lease
            except BaseException as error:
                crossed.append(error)
                raise

    monkeypatch.setattr(acceptance, "isolated_process_database", observed_database)
    if primary_code == "CURRENT_WORKER_CLEANUP_UNCONFIRMED":
        primary = WorkerProcessError(primary_code)

        @contextmanager
        def uncertain(*_args, **_kwargs):
            raise primary
            yield

        monkeypatch.setattr(acceptance, "owned_worker", uncertain)
    else:
        primary = acceptance.AcceptanceRejected(primary_code)

        def connections_unknown(_engine):
            raise primary

        monkeypatch.setattr(acceptance, "wait_stopped", connections_unknown)

    def secondary(*_args, **_kwargs):
        raise RuntimeError(PRIVATE)

    if cleanup_failure == "dispose":
        engine = acceptance.create_database_engine(None)
        engine.dispose = secondary
        monkeypatch.setattr(acceptance, "create_database_engine", lambda _settings: engine)
    else:
        checkpoint = acceptance._checkpoint

        def failing_checkpoint(output, receipt, stage):
            if stage == "database_cleanup":
                secondary()
            return checkpoint(output, receipt, stage)

        monkeypatch.setattr(acceptance, "_checkpoint", failing_checkpoint)

    with pytest.raises(acceptance.AcceptanceRejected, match="ACCEPTANCE_FAILED"):
        acceptance.run_acceptance(output)

    assert crossed == [primary]
    assert vars(crossed[0])["code"] == primary_code
    assert boundary.created is True and boundary.drops == []
    value = evidence(output)
    assert value["failure_code"] == primary_code
    assert value["terminal_failure"]["code"] == primary_code
    assert value["owned_database_state"] == "retained_unconfirmed_exit"
    assert value["database_cleanup_confirmed"] is False
    assert value["database_retention_confirmed"] is True
    assert PRIVATE not in json.dumps(value)


def test_worker_body_exception_is_captured_before_process_helper_replaces_it(
    monkeypatch, opted_in, tmp_path
):
    output, _ = _pipeline(monkeypatch, opted_in, tmp_path)

    @contextmanager
    def redact_body(*_, **__):
        try:
            yield SimpleNamespace(pid=321, check=lambda: None)
        except BaseException:
            raise WorkerProcessError("CURRENT_WORKER_BODY_FAILED") from None

    monkeypatch.setattr(acceptance, "owned_worker", redact_body)
    monkeypatch.setattr(acceptance, "process_snapshot", failure_in_prepare)
    with pytest.raises(acceptance.AcceptanceRejected):
        acceptance.run_acceptance(output)
    value = evidence(output)
    assert value["failure"]["type"] == "key_error"
    assert value["failure_stage"] == "worker_1_running"
    assert value["terminal_failure"]["code"] == "CURRENT_WORKER_BODY_FAILED"
    assert value["worker_started"] is value["worker_exit_confirmed"] is True
    assert PRIVATE not in json.dumps(value)


@pytest.mark.parametrize(
    "error", [RuntimeError(PRIVATE), Exception(PRIVATE), acceptance.AcceptanceRejected(PRIVATE)]
)
def test_exception_values_custom_codes_causes_and_context_are_not_diagnostic_fields(error):
    error.__cause__ = ValueError(PRIVATE)
    value = acceptance.safe_failure(error)
    assert PRIVATE not in json.dumps(value)
    assert set(value) == {"type", "locations"}


def test_external_traceback_filename_and_function_are_never_copied():
    try:
        exec(compile(f"raise RuntimeError('{PRIVATE}')", f"C:/private/{PRIVATE}.py", "exec"))
    except RuntimeError as error:
        result = acceptance.safe_failure(error)
    assert PRIVATE not in json.dumps(result)
    assert all(item["file"].startswith("backend/") for item in result["locations"])
    assert len(result["locations"]) <= 8


def test_checkpoint_stage_is_closed_and_rejects_arbitrary_text_before_writing(tmp_path):
    with pytest.raises(acceptance.AcceptanceRejected, match="DIAGNOSTIC_STAGE_INVALID"):
        acceptance._checkpoint(tmp_path, {"stages": []}, PRIVATE)
    assert list(tmp_path.iterdir()) == []
