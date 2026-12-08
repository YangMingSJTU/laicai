"""Pure/native-boundary doubles only: no PostgreSQL or subprocess is started."""

import hashlib
import io
import json
import os
import runpy
import sys
from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_partial_process as process
import pytest
from pydantic import SecretStr

from laicai.platform.config import Settings

SOURCE = {
    "database": "laicai_test_process_" + "a" * 32,
    "oid": 20000,
    "owner": "laicai",
    "owner_oid": 10,
    "marker": "laicai-process-smoke-owner:" + "b" * 32,
    "system_identifier": "12345678901234567890",
}
TARGET = {
    **SOURCE,
    "database": "laicai_test_restore_" + "c" * 32,
    "oid": 20001,
    "marker": "laicai-local-backup-restore:" + "c" * 32,
}
BIRTH = {
    "pid": 1234,
    "created_at_ticks": "133000000000000000",
    "witness": "original_windows_process_handle",
}
NOW = "2026-10-23T00:00:00+00:00"


def manifest(target=False):
    return {
        "contract": process.MANIFEST_CONTRACT,
        "source_identity": deepcopy(SOURCE),
        "target_identity": deepcopy(TARGET) if target else None,
        "fixture": {
            "contract": "current-worker-partial-fixture/v1",
            "schema_revision": process.HEAD,
            "database": SOURCE["database"],
            "frozen_original": "not_relabelled",
        },
        "financial_environment": {"code": "a" * 64},
        "valuation_environment": {"code": "b" * 64},
        "comparison_environment": {"code": "c" * 64},
        "created_at": NOW,
    }


def save(path, value):
    raw = json.dumps(value).encode()
    path.write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def settings(target=False):
    return Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:PRIVATE_PASSWORD@127.0.0.1:15493/"
            + (TARGET if target else SOURCE)["database"]
        ),
        static_dir=None,
        db_connect_timeout=3,
        **dict.fromkeys(process.SETTING_GATES, False),
    )


@pytest.fixture
def declared(tmp_path):
    path = tmp_path / "manifest.json"
    value = manifest()
    digest = save(path, value)
    return SimpleNamespace(path=path, value=value, digest=digest, settings=settings())


@pytest.mark.parametrize("target", [False, True])
def test_closed_manifest_keeps_original_source_for_source_and_product_target(tmp_path, target):
    value = manifest(target)
    path = tmp_path / "manifest.json"
    digest = save(path, value)
    assert process.load_manifest(path, expected_hash=digest) == value
    assert value["fixture"]["database"] == SOURCE["database"]


@pytest.mark.parametrize(
    "mutate",
    [
        lambda v: v.update(contract="foreign"),
        lambda v: v.update(private="PRIVATE"),
        lambda v: v.update(created_at="2999-01-01T00:00:00+00:00"),
        lambda v: v.update(created_at="2026-10-24T00:00:00Z"),
        lambda v: v["source_identity"].update(oid=True),
        lambda v: v["source_identity"].update(owner_oid=0),
        lambda v: v["source_identity"].update(system_identifier=123),
        lambda v: v["source_identity"].update(system_identifier=str(2**64)),
        lambda v: v["source_identity"].update(marker="laicai-local-backup-restore:" + "a" * 32),
        lambda v: v["source_identity"].update(database="laicai_local_20261020"),
        lambda v: v["target_identity"].update(oid=SOURCE["oid"]),
        lambda v: v["target_identity"].update(system_identifier="1"),
        lambda v: v["target_identity"].update(owner_oid=11),
        lambda v: v["target_identity"].update(
            marker="laicai-current-worker-restore-owner:" + "c" * 32
        ),
        lambda v: v["target_identity"].update(marker="laicai-local-backup-restore:" + "d" * 32),
        lambda v: v["fixture"].update(database=TARGET["database"]),
        lambda v: v["fixture"].update(schema_revision="0043_security_audit"),
        lambda v: v.update(financial_environment={}),
    ],
)
def test_bad_binding_rejects_without_io_beyond_owned_manifest(tmp_path, mutate):
    value = manifest(True)
    mutate(value)
    path = tmp_path / "manifest.json"
    digest = save(path, value)
    with pytest.raises(process.WorkerProcessError, match="MANIFEST_INVALID"):
        process.load_manifest(path, expected_hash=digest)


@pytest.mark.parametrize("raw", [b"{}", b'{"a":1,"a":2}', b'{"a":NaN}', b"\xff", b"[1]"])
def test_invalid_json_never_exposes_raw_error(declared, raw):
    declared.path.write_bytes(raw)
    with pytest.raises(process.WorkerProcessError) as caught:
        process.load_manifest(declared.path, expected_hash=hashlib.sha256(raw).hexdigest())
    assert str(caught.value) == "CURRENT_PARTIAL_WORKER_MANIFEST_INVALID"
    assert caught.value.retain_required is True


def test_changed_hash_and_oversized_file_reject(declared, monkeypatch):
    with pytest.raises(process.WorkerProcessError):
        process.load_manifest(declared.path, expected_hash="0" * 64)
    monkeypatch.setattr(process, "MAX_MANIFEST_BYTES", 20)
    with pytest.raises(process.WorkerProcessError):
        process.load_manifest(declared.path, expected_hash=declared.digest)


@pytest.mark.parametrize("target", [False, True])
def test_environment_is_a_fresh_closed_mapping_with_dynamic_local_port(
    tmp_path, monkeypatch, target
):
    path = tmp_path / "manifest.json"
    save(path, manifest(target))
    monkeypatch.setenv("PGHOST", "foreign")
    monkeypatch.setenv("HTTPS_PROXY", "PRIVATE")
    monkeypatch.setenv("LAICAI_API_TOKEN", "PRIVATE")
    monkeypatch.setenv("PYTHONPATH", "foreign")
    result = process.checked_child_environment(settings(target), path)
    assert type(result) is process.RedactedEnvironment
    assert all(result[key] == "0" for key in process.GATES)
    assert all(result[key] == "1" for key in process.FLAGS)
    assert result["LAICAI_DATABASE_URL"] == result["LAICAI_TEST_DATABASE_URL"]
    assert ":15493/" in result["LAICAI_DATABASE_URL"]
    assert not any(key.startswith("PG") or key.endswith("PROXY") for key in result)
    assert "LAICAI_API_TOKEN" not in result and "PYTHONPATH" not in result
    assert "PRIVATE" not in repr(result)


@pytest.mark.parametrize("gate", process.SETTING_GATES)
def test_every_source_gate_is_disabled(declared, gate):
    changed = declared.settings.model_copy(update={gate: True})
    with pytest.raises(process.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        process.checked_child_environment(changed, declared.path)


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://laicai:p@localhost:15493/" + SOURCE["database"],
        "postgresql+psycopg://laicai:p@127.0.0.1/" + SOURCE["database"],
        "postgresql+psycopg://laicai:p@127.0.0.1:15493/" + SOURCE["database"] + "?options=private",
        "postgresql+psycopg://laicai:p@127.0.0.1:15493/laicai_local_20261020",
        "postgresql+psycopg://postgres:p@127.0.0.1:15493/" + SOURCE["database"],
    ],
)
def test_bad_target_never_starts_child(declared, url):
    bad = declared.settings.model_copy(update={"database_url": SecretStr(url)})
    with pytest.raises(process.WorkerProcessError):
        process.checked_child_environment(bad, declared.path)


def test_command_uses_base_interpreter_isolated_no_site_without_spawning(declared):
    command = process.direct_python_command(declared.path)
    assert command[1:6] == ["-I", "-S", "-X", "utf8", "-c"]
    assert command[6] == process.BOOTSTRAP
    assert command[-1] == str(declared.path)
    assert command[0] != sys.executable
    assert "current_worker_partial_process" in process.BOOTSTRAP


@pytest.mark.parametrize("timeout", [True, 0, -1, 90.0001, float("nan"), float("inf"), "1"])
def test_invalid_budget_is_rejected_before_popen(declared, monkeypatch, timeout):
    monkeypatch.setattr(
        process.subprocess, "Popen", Mock(side_effect=AssertionError("spawn forbidden"))
    )
    with pytest.raises(process.WorkerProcessError):
        process.run_once(
            declared.settings,
            declared.path,
            logfile=declared.path.with_suffix(".log"),
            timeout=timeout,
        )
    process.subprocess.Popen.assert_not_called()


def logs(*names):
    return b"".join(
        json.dumps({"time": NOW, "level": "INFO", "event": name}, separators=(",", ":")).encode()
        + b"\n"
        for name in names
    )


class NativeDouble:
    def __init__(self, *, stdout=b"", stderr=None, code=0, alive=False):
        self.pid, self.code, self.alive = BIRTH["pid"], code, alive
        self.stdout = io.BytesIO(stdout)
        self.stderr = io.BytesIO(
            stderr if stderr is not None else logs("worker_started", "worker_stopped")
        )
        self.terminated = False
        self.wait_error = False

    def poll(self):
        return None if self.alive else self.code

    def terminate(self):
        self.terminated, self.alive = True, False

    def wait(self, timeout):
        if self.wait_error:
            raise TimeoutError("PRIVATE")
        return self.code


@pytest.fixture
def native(declared, monkeypatch):
    child = NativeDouble()
    launch = Mock(return_value=child)
    monkeypatch.setattr(process.subprocess, "Popen", launch)
    monkeypatch.setattr(process, "_birth", lambda _: dict(BIRTH))
    return SimpleNamespace(
        child=child, launch=launch, declared=declared, logfile=declared.path.with_suffix(".log")
    )


def run(native, **kwargs):
    return process.run_once(
        native.declared.settings, native.declared.path, logfile=native.logfile, **kwargs
    )


def test_actual_zero_stdout_original_log_bytes_and_retained_handle_birth(native):
    result = run(native)
    assert result["status"] == "drained" and result["graceful"] is True
    assert result["exit_code"] == 0 and result["process_identity"] == BIRTH
    assert result["stdout"] == {"bytes": 0, "sha256": hashlib.sha256(b"").hexdigest()}
    raw = native.logfile.read_bytes()
    assert raw == logs("worker_started", "worker_stopped")
    assert result["stderr"]["bytes"] == len(raw)
    assert result["stderr"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert native.child.terminated is False
    assert native.launch.call_args.kwargs["stderr"] is process.subprocess.PIPE


@pytest.mark.parametrize(
    "raw",
    [
        b"PRIVATE_PASSWORD\n",
        b"{}\n",
        b"[]\n",
        b'{"event":NaN}\n',
        b"x" * 2049,
        logs("worker_stopped", "worker_started"),
        logs("worker_started"),
        logs("worker_started", "worker_stopped", "worker_stopped"),
    ],
)
def test_failed_native_logs_remain_unconfirmed_and_do_not_save_arbitrary_text(native, raw):
    native.child.stderr = io.BytesIO(raw)
    with pytest.raises(process.WorkerProcessError) as caught:
        run(native)
    assert caught.value.retain_required is True
    assert "PRIVATE" not in str(caught.value)
    assert b"PRIVATE_PASSWORD" not in native.logfile.read_bytes()


@pytest.mark.parametrize("stdout", [b"PRIVATE_PASSWORD\n", b"{}\n", b"\n"])
def test_nonempty_native_stdout_is_never_accepted_or_persisted(native, stdout):
    native.child.stdout = io.BytesIO(stdout)
    with pytest.raises(process.WorkerProcessError) as caught:
        run(native)
    assert caught.value.retain_required is True
    assert caught.value.native_output["stdout"]["bytes"] == len(stdout)
    assert caught.value.native_output["stdout"]["sha256"] == hashlib.sha256(stdout).hexdigest()
    assert caught.value.native_output["stdout"]["capture_complete"] is False
    assert b"PRIVATE_PASSWORD" not in native.logfile.read_bytes()


def test_timeout_exact_termination_remains_failed_even_when_wait_confirms_exit(native, monkeypatch):
    native.child.alive = True
    ticks = iter([0.0, 2.0])
    monkeypatch.setattr(process.time, "monotonic", lambda: next(ticks))
    with pytest.raises(process.WorkerProcessError, match="TIMEOUT_UNCONFIRMED") as caught:
        run(native, timeout=1)
    assert native.child.terminated is True
    assert caught.value.child_exit_confirmed is True
    assert caught.value.retain_required is True


def test_unknown_wait_preserves_original_timeout_and_retention(native, monkeypatch):
    native.child.alive = True
    native.child.wait_error = True
    ticks = iter([0.0, 2.0])
    monkeypatch.setattr(process.time, "monotonic", lambda: next(ticks))
    with pytest.raises(process.WorkerProcessError, match="TIMEOUT_UNCONFIRMED") as caught:
        run(native, timeout=1)
    assert caught.value.child_exit_confirmed is False
    assert caught.value.retain_required is True
    assert caught.value.process is native.child


def test_exit_zero_without_same_original_creation_identity_is_not_success(native, monkeypatch):
    values = iter([dict(BIRTH), {**BIRTH, "created_at_ticks": "133000000000000001"}])
    monkeypatch.setattr(process, "_birth", lambda _: next(values))
    with pytest.raises(process.WorkerProcessError, match="EXIT_UNCONFIRMED"):
        run(native)


@pytest.mark.parametrize("code", [1, 130, -15, True])
def test_nonzero_or_bool_exit_is_not_graceful(native, code):
    native.child.code = code
    with pytest.raises(process.WorkerProcessError) as caught:
        run(native)
    assert caught.value.retain_required is True


def test_spawn_exception_is_unconfirmed_without_echo_or_false_exit(native):
    native.launch.side_effect = OSError("PRIVATE_PASSWORD")
    with pytest.raises(process.WorkerProcessError) as caught:
        run(native)
    assert caught.value.child_exit_confirmed is False
    assert caught.value.process_identity is None
    assert "PRIVATE" not in repr(caught.value)


def test_native_birth_failure_still_reaps_only_exact_owned_process(native, monkeypatch):
    native.child.alive = True
    monkeypatch.setattr(
        process,
        "_birth",
        Mock(side_effect=process.WorkerProcessError("CURRENT_PARTIAL_WORKER_BIRTH_UNCONFIRMED")),
    )
    with pytest.raises(process.WorkerProcessError) as caught:
        run(native)
    assert native.child.terminated is True
    assert caught.value.child_exit_confirmed is True
    assert native.child.stdout.closed and native.child.stderr.closed


def test_log_limit_and_closed_parser_does_not_keep_truncated_success(native, monkeypatch):
    monkeypatch.setattr(process, "MAX_LOG_BYTES", 10)
    with pytest.raises(process.WorkerProcessError):
        run(native)
    assert native.logfile.read_bytes() == b""


def test_existing_log_is_never_overwritten(native):
    native.logfile.write_bytes(b"original")
    with pytest.raises(process.WorkerProcessError, match="PATH_INVALID"):
        run(native)
    assert native.logfile.read_bytes() == b"original"
    native.launch.assert_not_called()


def test_help_and_argument_failure_have_no_native_resources(monkeypatch, capsys):
    monkeypatch.setattr(
        process, "worker_fixture", Mock(side_effect=AssertionError("resource forbidden"))
    )
    assert process.main(["--help"]) == 0
    assert "owned TEST" in capsys.readouterr().out
    assert process.main(["--force"]) == 2
    process.worker_fixture.assert_not_called()


def test_child_refuses_inherited_unknown_environment_before_imports(monkeypatch):
    env = {
        **dict.fromkeys(process.FLAGS, "1"),
        **dict.fromkeys(process.GATES, "0"),
        "PGHOST": "foreign",
    }
    monkeypatch.setattr(os, "environ", env)
    with pytest.raises(process.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        process.worker_fixture("not-read.json")


@pytest.mark.parametrize("code,expected", [(0, 0), (None, 0), (1, 1), (True, 1), ("PRIVATE", 1)])
def test_isolated_bootstrap_preserves_only_a_real_zero_exit(monkeypatch, code, expected):
    monkeypatch.setattr(sys, "argv", ["bootstrap", "packages", "source", "tests", "manifest"])
    monkeypatch.setattr(sys, "path", list(sys.path))
    monkeypatch.setitem(
        sys.modules, "laicai.platform.safe_logging", SimpleNamespace(configure_safe_logging=Mock())
    )

    def exited(*args, **kwargs):
        raise SystemExit(code)

    monkeypatch.setattr(runpy, "run_module", exited)
    with pytest.raises(SystemExit) as caught:
        exec(process.BOOTSTRAP, {})
    assert type(caught.value.code) is int and caught.value.code == expected


@pytest.mark.parametrize("target", [False, True])
def test_child_binds_actual_database_then_detaches_original_inputs_before_normal_once(
    tmp_path, monkeypatch, capsys, target
):
    import sqlalchemy.orm

    from laicai import worker
    from laicai.execution import accounts, comparison_service, valuation_service
    from laicai.platform import database, worker_guard

    value = manifest(target)
    value.update(
        financial_environment=accounts.environment_manifest(),
        valuation_environment=valuation_service.manifest(),
        comparison_environment=comparison_service.manifest(),
    )
    path = tmp_path / "manifest.json"
    save(path, value)
    env = process.checked_child_environment(settings(target), path)
    monkeypatch.setattr(os, "environ", env)
    steps = []
    engine = SimpleNamespace(dispose=lambda: steps.append("disposed"))
    monkeypatch.setattr(database, "create_database_engine", lambda _: engine)
    monkeypatch.setattr(worker_guard, "assert_worker_safe", lambda e: steps.append("guard"))

    class Session:
        def __init__(self, actual):
            assert actual is engine

        def __enter__(self):
            steps.append("session-open")
            return self

        def __exit__(self, *args):
            steps.append("session-closed")

        @contextmanager
        def begin(self):
            steps.append("transaction")
            yield

        def execute(self, statement):
            assert str(statement) == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
            steps.append("rr-readonly")

    monkeypatch.setattr(sqlalchemy.orm, "Session", Session)

    def actual(session, expected):
        assert expected == (TARGET if target else SOURCE)
        steps.append("actual-identity")

    monkeypatch.setattr(process, "_actual", actual)

    @contextmanager
    def inputs(session, descriptor, now, *, target_identity):
        assert descriptor == value["fixture"]
        assert descriptor["database"] == SOURCE["database"]
        assert target_identity == (TARGET if target else None)
        assert "actual-identity" in steps
        steps.append("provider-enter")
        try:
            yield
        finally:
            steps.append("provider-exit")

    detached = SimpleNamespace(validate_descriptor=Mock(), provide_inputs=inputs)
    monkeypatch.setitem(sys.modules, "current_worker_partial_fixture", detached)

    def once():
        assert sys.argv == ["laicai.worker", "--once"]
        assert steps[-1] == "session-closed"
        steps.append("normal-once")
        print("PRIVATE_LIBRARY_STDOUT")

    monkeypatch.setattr(worker, "main", once)
    monkeypatch.setattr(sys, "argv", list(sys.argv))
    process.worker_fixture(path)
    assert steps == [
        "guard",
        "session-open",
        "transaction",
        "rr-readonly",
        "actual-identity",
        "provider-enter",
        "session-closed",
        "normal-once",
        "provider-exit",
        "disposed",
    ]
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize(
    "mutate",
    [
        lambda e: e.update(PGHOST="foreign"),
        lambda e: e.update(PYTHONPATH="foreign"),
        lambda e: e.update({next(iter(process.FLAGS)): "0"}),
        lambda e: e.update({next(iter(process.GATES)): "1"}),
        lambda e: e.update({process.MANIFEST_HASH: "0" * 64}),
        lambda e: e.update(LAICAI_DB_CONNECT_TIMEOUT="03"),
        lambda e: e.update(LAICAI_TEST_DATABASE_URL="foreign"),
    ],
)
def test_launch_rechecks_the_closed_command_manifest_and_environment(declared, mutate):
    env = process.checked_child_environment(declared.settings, declared.path)
    command = process.direct_python_command(declared.path)
    mutate(env)
    with pytest.raises(process.WorkerProcessError, match="LAUNCH_INVALID"):
        process._launch(command, env, 30)


def test_crlf_native_log_hash_is_the_actual_received_body(native):
    raw = logs("worker_started", "worker_stopped").replace(b"\n", b"\r\n")
    native.child.stderr = io.BytesIO(raw)
    result = run(native)
    assert native.logfile.read_bytes() == raw
    assert result["stderr"]["sha256"] == hashlib.sha256(raw).hexdigest()


def test_reader_start_failure_closes_unstarted_pipe_and_owned_log(native, monkeypatch):
    monkeypatch.setattr(process.threading.Thread, "start", Mock(side_effect=OSError("PRIVATE")))
    native.child.alive = True
    with pytest.raises(process.WorkerProcessError) as caught:
        run(native)
    assert native.child.terminated is True
    assert caught.value.retain_required is True
    assert native.child.stdout.closed and native.child.stderr.closed
    assert "PRIVATE" not in str(caught.value)
