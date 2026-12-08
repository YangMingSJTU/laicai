"""Pure Mock process-boundary tests; no real process, DB, credentials or source IO."""

import hashlib
import io
import json
import os
import runpy
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_process_support as support
import pytest
from _pytest._io.saferepr import saferepr
from process_database_support import ProcessDatabaseLease, RedactedEnvironment
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings

SENTINEL = "synthetic-private-worker-value"
NAME = "laicai_test_process_" + "a" * 32


@pytest.fixture(autouse=True)
def never_spawn_or_connect(monkeypatch):
    monkeypatch.setattr(support.subprocess, "Popen", Mock(side_effect=AssertionError("real Popen")))
    monkeypatch.setattr(support.subprocess, "run", Mock(side_effect=AssertionError("real run")))


@pytest.fixture
def manifest(tmp_path):
    path = tmp_path / "manifest.json"
    path.write_text('{"contract":"test-only-descriptor"}', encoding="utf-8")
    return path


@pytest.fixture
def lease():
    settings = Settings(
        database_url=SecretStr(f"postgresql+psycopg://laicai:{SENTINEL}@127.0.0.1:15432/{NAME}"),
        static_dir=None,
        **dict.fromkeys(support.SETTING_GATES, False),
    )
    environment = RedactedEnvironment(
        LAICAI_DATABASE_URL=settings.require_database_url(),
        LAICAI_TEST_DATABASE_URL=settings.require_database_url(),
        **dict.fromkeys(support.GATES, "0"),
    )
    return ProcessDatabaseLease(NAME, settings, environment)


@pytest.fixture
def runtime(monkeypatch, tmp_path):
    root = tmp_path / "backend"
    prefix = root / ".venv"
    packages = prefix / (
        "Lib/site-packages" if support.sys.platform == "win32" else "lib/python3.12/site-packages"
    )
    packages.mkdir(parents=True)
    for leaf in ("src", "tests"):
        (root / leaf).mkdir()
    base_prefix = tmp_path / "base"
    base_prefix.mkdir()
    base = base_prefix / "python.exe"
    base.write_bytes(b"not executable; mocked only")
    launcher = prefix / "python.exe"
    launcher.write_bytes(b"not executable; mocked only")
    monkeypatch.setattr(support, "BACKEND_ROOT", root)
    monkeypatch.setattr(support.sys, "prefix", str(prefix))
    monkeypatch.setattr(support.sys, "base_prefix", str(base_prefix))
    monkeypatch.setattr(support.sys, "executable", str(launcher))
    monkeypatch.setattr(support.sys, "_base_executable", str(base))
    monkeypatch.setattr(support.sysconfig, "get_path", lambda _: str(packages))
    return SimpleNamespace(
        root=root, prefix=prefix, packages=packages, base=base, launcher=launcher
    )


@pytest.fixture
def launch(lease, manifest, runtime):
    environment = support.checked_child_environment(lease, manifest)
    environment.update(dict.fromkeys(support.OPT_INS, "1"))
    environment[support.MANIFEST_HASH] = "b" * 64
    return SimpleNamespace(
        environment=environment,
        command=support.direct_python_command(manifest),
        logfile=manifest.parent / "worker-1.log",
    )


@pytest.fixture
def dividend_launch(lease, manifest, runtime):
    value = {
        "contract": "current-worker-dividend/v1",
        "identity": {},
        "fixture": {
            "contract": "current-worker-dividend-fixture/v1",
            "schema_revision": "0048_stock_share_evidence",
        },
        "financial_environment": {},
        "created_at": "2026-10-20T10:00:00Z",
    }
    manifest.write_text(json.dumps(value), encoding="utf-8")
    environment = support.checked_child_environment(lease, manifest)
    environment.update(dict.fromkeys(support.DIVIDEND_OPT_INS, "1"))
    environment[support.MANIFEST_HASH] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    return SimpleNamespace(
        value=value,
        manifest=manifest,
        environment=environment,
        command=support.direct_python_command(manifest, acceptance="dividend"),
        logfile=manifest.parent / "worker-dividend.log",
    )


@pytest.fixture
def valuation_launch(lease, manifest, runtime):
    value = {
        "contract": "current-worker-valuation/v1",
        "identity": {},
        "fixture": {
            "contract": "current-worker-valuation-fixture/v1",
            "schema_revision": "0048_stock_share_evidence",
            "variant": "priced",
        },
        "financial_environment": {},
        "valuation_environment": {},
        "comparison_environment": {},
        "created_at": "2026-10-20T15:00:00Z",
    }
    manifest.write_text(json.dumps(value), encoding="utf-8")
    environment = support.checked_child_environment(lease, manifest)
    environment.update(dict.fromkeys(support.VALUATION_OPT_INS, "1"))
    environment[support.MANIFEST_HASH] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    return SimpleNamespace(
        value=value,
        manifest=manifest,
        environment=environment,
        command=support.direct_python_command(manifest, acceptance="valuation"),
        logfile=manifest.parent / "worker-valuation.log",
    )


@pytest.fixture
def split_launch(lease, manifest, runtime):
    value = {
        "contract": "current-worker-split/v1",
        "identity": {},
        "fixture": {
            "contract": "current-worker-split-fixture/v1",
            "schema_revision": "0048_stock_share_evidence",
            "variant": "priced",
        },
        "financial_environment": {},
        "valuation_environment": {},
        "comparison_environment": {},
        "created_at": "2026-10-20T16:30:00Z",
    }
    manifest.write_text(json.dumps(value), encoding="utf-8")
    environment = support.checked_child_environment(lease, manifest)
    environment.update(dict.fromkeys(support.SPLIT_OPT_INS, "1"))
    environment[support.MANIFEST_HASH] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    return SimpleNamespace(
        value=value,
        manifest=manifest,
        environment=environment,
        command=support.direct_python_command(manifest, acceptance="split"),
        logfile=manifest.parent / "worker-split.log",
    )


@pytest.fixture
def fake_process(monkeypatch):
    process = SimpleNamespace(pid=24680, returncode=None, stdout=io.BytesIO(b"safe event\n"))
    process.poll = Mock(side_effect=lambda: process.returncode)

    def terminate():
        process.returncode = -15

    process.terminate = Mock(side_effect=terminate)
    process.wait = Mock(side_effect=lambda **_: process.returncode)
    popen = Mock(return_value=process)
    monkeypatch.setattr(support.subprocess, "Popen", popen)
    threads = []

    class Thread:
        def __init__(self, *, target, daemon):
            self.target = target
            self.daemon = daemon
            self.joins = []
            self.alive = False
            self.start_failure = False
            threads.append(self)

        def start(self):
            if self.start_failure:
                raise RuntimeError(SENTINEL)
            if self.target.__name__ == "_read_log":
                self.target()

        def join(self, *, timeout):
            self.joins.append(timeout)

        def is_alive(self):
            return self.alive

    monkeypatch.setattr(support.threading, "Thread", Thread)
    return SimpleNamespace(process=process, popen=popen, threads=threads)


def test_sources_context_closes_all_five_and_removes_overrides_then_restores(monkeypatch):
    original = RedactedEnvironment(os.environ)
    for key in support.GATES:
        monkeypatch.setenv(key, "1")
    unsafe = ("PGHOST", "PGSERVICEFILE", "PYTHONPATH", "https_proxy", "LAICAI_STATIC_DIR")
    for key in unsafe:
        monkeypatch.setenv(key, SENTINEL)
    with pytest.raises(RuntimeError, match="body"):
        with support.external_sources_disabled():
            assert all(os.environ[key] == "0" for key in support.GATES)
            assert not any(support._unsafe_key(key) for key in os.environ)
            settings = Settings()
            assert settings.static_dir is None
            assert all(getattr(settings, key) is False for key in support.SETTING_GATES)
            raise RuntimeError("body")
    assert all(os.environ[key] == "1" for key in support.GATES)
    assert all(os.environ[key] == SENTINEL for key in unsafe)
    assert original is not os.environ


def test_checked_environment_is_minimal_redacted_copy(lease, manifest):
    lease.environment.update(SYSTEMROOT="C:\\Windows", PRIVATE_TOKEN=SENTINEL, PATH=SENTINEL)
    environment = support.checked_child_environment(lease, manifest)
    assert type(environment) is RedactedEnvironment
    assert type(environment.copy()) is RedactedEnvironment
    assert SENTINEL not in repr(environment) + str(environment) + saferepr(environment.copy())
    assert environment["SYSTEMROOT"] == "C:\\Windows"
    assert "PRIVATE_TOKEN" not in environment and "PATH" not in environment
    assert all(environment[key] == "0" for key in support.GATES)
    assert "PRIVATE_TOKEN" in lease.environment
    assert make_url(environment["LAICAI_DATABASE_URL"]).database == NAME


@pytest.mark.parametrize("gate", support.SETTING_GATES)
def test_each_settings_gate_must_be_explicitly_off(lease, manifest, gate):
    lease = replace(lease, settings=lease.settings.model_copy(update={gate: True}))
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(lease, manifest)


@pytest.mark.parametrize("gate", support.GATES)
@pytest.mark.parametrize("value", [None, "false", "1"])
def test_child_source_flags_require_exact_zero(lease, manifest, gate, value):
    if value is None:
        lease.environment.pop(gate)
    else:
        lease.environment[gate] = value
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(lease, manifest)


@pytest.mark.parametrize(
    "change",
    [
        {"host": "localhost"},
        {"host": "::1"},
        {"port": 5432},
        {"username": "postgres"},
        {"drivername": "postgresql"},
        {"database": "laicai_local_20261020"},
        {"query": {"options": "-c search_path=other"}},
    ],
)
def test_exact_local_test_target_not_merely_test_substring(lease, manifest, change):
    url = make_url(lease.settings.require_database_url()).set(**change)
    settings = lease.settings.model_copy(
        update={"database_url": SecretStr(url.render_as_string(hide_password=False))}
    )
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(replace(lease, settings=settings), manifest)


@pytest.mark.parametrize("kind", ["name", "static", "plain_dict", "mismatched_url", "missing_url"])
def test_lease_shape_static_path_and_both_urls_are_validated(lease, manifest, kind):
    if kind == "name":
        lease = replace(lease, name="laicai_test_process_not_random")
    elif kind == "static":
        lease = replace(lease, settings=lease.settings.model_copy(update={"static_dir": Path("x")}))
    elif kind == "plain_dict":
        lease = replace(lease, environment=dict(lease.environment))
    elif kind == "mismatched_url":
        lease.environment["LAICAI_TEST_DATABASE_URL"] += "other"
    else:
        lease.environment.pop("LAICAI_TEST_DATABASE_URL")
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(lease, manifest)


@pytest.mark.parametrize(
    "key",
    [
        "PGHOST",
        "pgoptions",
        "PGPASSFILE",
        "PYTHONPATH",
        "PYTHONHOME",
        "ALL_PROXY",
        "no_proxy",
        "LAICAI_STATIC_DIR",
    ],
)
def test_checked_environment_refuses_inherited_overrides(lease, manifest, key):
    lease.environment[key] = SENTINEL
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID") as caught:
        support.checked_child_environment(lease, manifest)
    assert SENTINEL not in str(caught.value) + repr(caught.value)
    assert caught.value.__context__ is None


@pytest.mark.parametrize(
    "kind",
    ["relative", "missing", "directory", "empty", "too_large", "wrong_leaf", "unc", "parent"],
)
def test_manifest_path_is_existing_bounded_local_regular_descriptor(manifest, kind):
    if kind == "relative":
        path = Path("manifest.json")
    elif kind == "missing":
        path = manifest.parent / "missing" / "manifest.json"
    elif kind == "directory":
        path = manifest.parent
    elif kind == "empty":
        manifest.write_bytes(b"")
        path = manifest
    elif kind == "too_large":
        manifest.write_bytes(b"x" * (support.MAX_MANIFEST_BYTES + 1))
        path = manifest
    elif kind == "wrong_leaf":
        path = manifest.with_name("password.json")
        path.write_bytes(b"{}")
    elif kind == "unc":
        path = Path("//server/share/manifest.json")
    else:
        path = manifest.parent / ".." / manifest.parent.name / "manifest.json"
    with pytest.raises(support.WorkerProcessError, match="PATH_INVALID"):
        support.direct_python_command(path)


def test_descriptor_or_parent_symlink_is_rejected_without_following(monkeypatch, manifest):
    original = Path.is_symlink
    monkeypatch.setattr(Path, "is_symlink", lambda path: path == manifest.parent or original(path))
    with pytest.raises(support.WorkerProcessError, match="PATH_INVALID"):
        support.direct_python_command(manifest)


def test_direct_command_is_base_isolated_pinned_paths_only(runtime, manifest):
    command = support.direct_python_command(manifest)
    assert command[:7] == [str(runtime.base), "-I", "-S", "-X", "utf8", "-c", support.BOOTSTRAP]
    assert command[7:] == [
        str(runtime.packages),
        str(runtime.root / "src"),
        str(runtime.root / "tests"),
        str(manifest),
    ]
    assert str(runtime.launcher) not in command
    assert SENTINEL not in repr(command)
    assert "--worker-fixture" in support.BOOTSTRAP
    assert "run_module('current_worker_confirmation_acceptance'" in support.BOOTSTRAP
    assert "PYTHONPATH" not in support.BOOTSTRAP
    assert "addsitedir" not in support.BOOTSTRAP
    assert "import site" not in support.BOOTSTRAP
    compile(support.BOOTSTRAP, "<closed-worker-bootstrap>", "exec")


@pytest.mark.parametrize("acceptance", ["confirmation", "dividend", "valuation", "split"])
@pytest.mark.parametrize("exit_value", ["success", 0, None, 1, SENTINEL, "exception"])
def test_bootstrap_only_dispatches_closed_fixture_and_never_emits_private_error(
    monkeypatch, runtime, manifest, capsys, exit_value, acceptance
):
    module_name = f"current_worker_{acceptance}_acceptance"
    bootstrap = {
        "confirmation": support.BOOTSTRAP,
        "dividend": support.DIVIDEND_BOOTSTRAP,
        "valuation": support.VALUATION_BOOTSTRAP,
        "split": support.SPLIT_BOOTSTRAP,
    }[acceptance]
    configured = Mock()
    monkeypatch.setitem(
        support.sys.modules,
        "laicai.platform.safe_logging",
        SimpleNamespace(configure_safe_logging=configured),
    )
    monkeypatch.setattr(support.sys, "path", list(support.sys.path))
    monkeypatch.setattr(
        support.sys,
        "argv",
        [
            "-c",
            str(runtime.packages),
            str(runtime.root / "src"),
            str(runtime.root / "tests"),
            str(manifest),
        ],
    )

    def dispatch(module, *, run_name):
        assert module == module_name and run_name == "__main__"
        assert support.sys.argv == [module, "--worker-fixture", str(manifest)]
        assert support.sys.path[:3] == [
            str(runtime.root / "src"),
            str(runtime.root / "tests"),
            str(runtime.packages),
        ]
        if exit_value == "exception":
            raise RuntimeError(SENTINEL)
        if exit_value != "success":
            raise SystemExit(exit_value)

    dispatched = Mock(side_effect=dispatch)
    monkeypatch.setattr(runpy, "run_module", dispatched)
    if exit_value == "success":
        exec(bootstrap, {})
    else:
        with pytest.raises(SystemExit) as caught:
            exec(bootstrap, {})
        assert caught.value.code == (0 if exit_value is None or exit_value == 0 else 1)
    configured.assert_called_once_with()
    dispatched.assert_called_once()
    captured = capsys.readouterr()
    assert SENTINEL not in captured.out + captured.err
    assert captured.out == ""
    assert captured.err == (
        "" if exit_value in ("success", 0, None) else "CURRENT_WORKER_CHILD_FAILED\n"
    )


@pytest.mark.parametrize("kind", ["prefix", "base_prefix", "launcher", "packages"])
def test_normal_venv_parent_required_no_pythonpath_fallback(monkeypatch, runtime, manifest, kind):
    if kind == "prefix":
        monkeypatch.setattr(support.sys, "prefix", str(runtime.base.parent))
    elif kind == "base_prefix":
        monkeypatch.setattr(support.sys, "base_prefix", str(runtime.prefix))
    elif kind == "launcher":
        monkeypatch.setattr(support.sys, "_base_executable", str(runtime.launcher))
    else:
        monkeypatch.setattr(support.sysconfig, "get_path", lambda _: str(runtime.root / "src"))
    with pytest.raises(support.WorkerProcessError, match="INTERPRETER_INVALID"):
        support.direct_python_command(manifest)


def test_owns_only_direct_handle_logs_and_reaps_with_finite_waits(launch, fake_process):
    with support.owned_worker(
        launch.command, launch.environment, launch.logfile, timeout=90
    ) as child:
        assert child.pid == 24680 and child.returncode is None
        child.check()
    assert child.returncode == -15
    fake_process.process.terminate.assert_called_once_with()
    fake_process.process.wait.assert_called_once_with(timeout=support.STOP_SECONDS)
    args, kwargs = fake_process.popen.call_args
    assert args == (launch.command,)
    assert kwargs["cwd"] == support.BACKEND_ROOT
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["stdout"] == subprocess.PIPE and kwargs["stderr"] == subprocess.STDOUT
    assert kwargs["creationflags"] == (
        subprocess.CREATE_NO_WINDOW if support.sys.platform == "win32" else 0
    )
    assert type(kwargs["env"]) is RedactedEnvironment
    assert kwargs["env"] is not launch.environment
    assert launch.logfile.read_bytes() == b"safe event\n"
    assert all(thread.daemon for thread in fake_process.threads)
    assert all(
        0 <= timeout <= support.STOP_SECONDS
        for thread in fake_process.threads
        for timeout in thread.joins
    )
    assert fake_process.process.stdout.closed
    child.stop()
    fake_process.process.terminate.assert_called_once()


@pytest.mark.parametrize(
    "kind",
    ["argv", "source", "extra_env", "plain_env", "hash", "opt_in", "url", "timeout", "nan", "bool"],
)
def test_rechecks_closed_command_and_environment_before_popen(launch, fake_process, kind):
    timeout = 90
    if kind == "argv":
        launch.command[6] += "\nprint('tampered')"
    elif kind == "source":
        launch.environment[support.GATES[0]] = "1"
    elif kind == "extra_env":
        launch.environment["PGHOST"] = SENTINEL
    elif kind == "plain_env":
        launch.environment = dict(launch.environment)
    elif kind == "hash":
        launch.environment[support.MANIFEST_HASH] = SENTINEL
    elif kind == "opt_in":
        launch.environment.pop(next(iter(support.OPT_INS)))
    elif kind == "url":
        launch.environment["LAICAI_DATABASE_URL"] += "other"
    elif kind == "timeout":
        timeout = 121
    elif kind == "nan":
        timeout = float("nan")
    else:
        timeout = True
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, timeout):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    assert not launch.logfile.exists()


def test_existing_log_never_overwritten(launch, fake_process):
    launch.logfile.write_text("previous evidence", encoding="utf-8")
    with pytest.raises(support.WorkerProcessError, match="PATH_INVALID"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            pytest.fail("entered")
    assert launch.logfile.read_text(encoding="utf-8") == "previous evidence"
    fake_process.popen.assert_not_called()


def test_log_open_error_is_static_and_never_starts_child(launch, fake_process, monkeypatch):
    monkeypatch.setattr(Path, "open", Mock(side_effect=OSError(SENTINEL)))
    with pytest.raises(support.WorkerProcessError, match="LOG_OPEN_FAILED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            pytest.fail("entered")
    assert SENTINEL not in str(caught.value)
    assert caught.value.__suppress_context__
    fake_process.popen.assert_not_called()


def test_start_failure_is_static_and_closes_owned_log(launch, fake_process):
    fake_process.popen.side_effect = RuntimeError(SENTINEL)
    with pytest.raises(support.WorkerProcessError, match="START_FAILED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            pytest.fail("entered")
    assert SENTINEL not in str(caught.value) + repr(caught.value)
    assert caught.value.__context__ is None
    launch.logfile.rename(launch.logfile.with_suffix(".closed"))


@pytest.mark.parametrize("cleanup_failed", [False, True])
def test_post_spawn_constructor_failure_still_reaps_or_reports_retention(
    launch, fake_process, monkeypatch, cleanup_failed
):
    monkeypatch.setattr(support, "OwnedWorker", Mock(side_effect=RuntimeError(SENTINEL)))
    if cleanup_failed:
        fake_process.process.wait.side_effect = subprocess.TimeoutExpired("not-real", 5)
    expected = "CLEANUP_UNCONFIRMED" if cleanup_failed else "START_FAILED"
    with pytest.raises(support.WorkerProcessError, match=expected) as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            pytest.fail("entered")
    fake_process.process.terminate.assert_called_once_with()
    fake_process.process.wait.assert_called_once_with(timeout=support.STOP_SECONDS)
    assert fake_process.process.stdout.closed
    assert SENTINEL not in str(caught.value) + repr(caught.value)
    assert caught.value.__context__ is None
    launch.logfile.rename(launch.logfile.with_suffix(".closed"))


def test_unknown_body_exception_is_redacted_after_reaping(launch, fake_process):
    with pytest.raises(support.WorkerProcessError, match="BODY_FAILED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            raise RuntimeError(SENTINEL)
    assert caught.value.__context__ is None
    assert SENTINEL not in str(caught.value) + repr(caught.value)
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()


@pytest.mark.parametrize("extra", [0, 1, 65536])
def test_fixed_reads_enforce_hard_total_file_limit(launch, fake_process, extra):
    fake_process.process.stdout = io.BytesIO(b"a" * (support.MAX_LOG_BYTES + extra))
    if extra:
        with pytest.raises(support.WorkerProcessError, match="LOG_LIMIT"):
            with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
                pytest.fail("entered after log overflow")
    else:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            pass
    assert launch.logfile.stat().st_size == support.MAX_LOG_BYTES
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()


@pytest.mark.parametrize(
    "kind", ["read_error", "text", "oversized_read", "write_error", "short_write"]
)
def test_reader_and_writer_failures_are_closed_and_stop_child(
    launch, fake_process, monkeypatch, kind
):
    if kind == "read_error":
        fake_process.process.stdout = Mock(read1=Mock(side_effect=RuntimeError(SENTINEL)))
    elif kind == "text":
        fake_process.process.stdout = Mock(read1=Mock(return_value=SENTINEL))
    elif kind == "oversized_read":
        fake_process.process.stdout = Mock(read1=Mock(return_value=b"x" * (support.READ_BYTES + 1)))
    else:
        fake_file = Mock()
        if kind == "write_error":
            fake_file.write.side_effect = OSError(SENTINEL)
        else:
            fake_file.write.return_value = 0
        monkeypatch.setattr(Path, "open", lambda *_args, **_kwargs: fake_file)
    with pytest.raises(support.WorkerProcessError, match="LOG_FAILED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            pytest.fail("entered after reader failure")
    assert SENTINEL not in str(caught.value)
    fake_process.process.wait.assert_called_once()


def test_check_detects_timeout_and_context_reaps(launch, fake_process, monkeypatch):
    now = [100.0]
    monkeypatch.setattr(support.time, "monotonic", lambda: now[0])
    with pytest.raises(support.WorkerProcessError, match="TIMEOUT"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90) as child:
            now[0] = 190.0
            child.check()
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()


def test_check_error_does_not_expose_private_poll_error(launch, fake_process):
    with pytest.raises(support.WorkerProcessError, match="CLEANUP_UNCONFIRMED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90) as child:
            fake_process.process.poll.side_effect = RuntimeError(SENTINEL)
            with pytest.raises(support.WorkerProcessError, match="PROCESS_CHECK_FAILED"):
                child.check()
    assert SENTINEL not in str(caught.value) + repr(caught.value)


def test_watchdog_stops_owned_process_on_deadline_without_parent_poll(
    launch, fake_process, monkeypatch
):
    with pytest.raises(support.WorkerProcessError, match="TIMEOUT"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90) as child:
            child._wake = Mock(wait=Mock(return_value=False))
            child._deadline = 0
            child._watch()
            assert child.returncode == -15
            # No parent check: context exit must still retain the timeout fault.
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()


def test_unexpected_early_exit_is_failure_even_zero_status(launch, fake_process):
    fake_process.process.returncode = 0
    with pytest.raises(support.WorkerProcessError, match="EXITED"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            pytest.fail("entered")
    fake_process.process.terminate.assert_not_called()
    fake_process.process.wait.assert_called_once()


@pytest.mark.parametrize(
    "kind", ["terminate", "wait", "wait_timeout", "reader_alive", "join_error"]
)
def test_unconfirmed_cleanup_never_claims_success_or_kills_other_processes(
    launch, fake_process, kind
):
    if kind == "terminate":
        fake_process.process.terminate.side_effect = RuntimeError(SENTINEL)
    elif kind == "wait":
        fake_process.process.wait.side_effect = RuntimeError(SENTINEL)
    elif kind == "wait_timeout":
        fake_process.process.wait.side_effect = subprocess.TimeoutExpired(
            "private-command", 5, output=SENTINEL
        )
    with pytest.raises(support.WorkerProcessError, match="CLEANUP_UNCONFIRMED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            if kind == "reader_alive":
                fake_process.threads[0].alive = True
            elif kind == "join_error":
                fake_process.threads[0].join = Mock(side_effect=RuntimeError(SENTINEL))
            raise RuntimeError(SENTINEL)
    assert SENTINEL not in str(caught.value) + repr(caught.value)
    assert caught.value.__context__ is None
    assert fake_process.popen.call_count == 1
    assert not hasattr(fake_process.process, "kill")
    assert all(thread.joins for thread in fake_process.threads if kind != "join_error")


def test_stopped_process_has_no_second_terminate_on_repeated_stop(launch, fake_process):
    with support.owned_worker(launch.command, launch.environment, launch.logfile, 90) as child:
        child.stop()
        child.stop()
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()


@pytest.mark.parametrize("which", ["reader", "watchdog"])
def test_thread_start_failure_still_reaps_direct_child(launch, fake_process, monkeypatch, which):
    original_start = support.OwnedWorker.start

    def fail_start(child):
        target = child._reader if which == "reader" else child._watchdog
        target.start_failure = True
        original_start(child)

    monkeypatch.setattr(support.OwnedWorker, "start", fail_start)
    with pytest.raises(support.WorkerProcessError, match="BODY_FAILED"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            pytest.fail("entered")
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()
    assert fake_process.process.stdout.closed


def test_untrusted_error_codes_never_become_output(launch, fake_process):
    with pytest.raises(support.WorkerProcessError, match="BODY_FAILED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90):
            raise support.WorkerProcessError(SENTINEL)
    assert SENTINEL not in repr(caught.value) + str(caught.value)
    assert caught.value.__context__ is None


def test_failed_cleanup_does_not_retry_stop_or_clear_the_fault(launch, fake_process):
    fake_process.process.wait.side_effect = subprocess.TimeoutExpired("not-real", 5)
    with pytest.raises(support.WorkerProcessError, match="CLEANUP_UNCONFIRMED"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 90) as child:
            with pytest.raises(support.WorkerProcessError, match="CLEANUP_UNCONFIRMED"):
                child.stop()
            with pytest.raises(support.WorkerProcessError, match="CLEANUP_UNCONFIRMED"):
                child.stop()
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()


def test_schema_and_descriptor_contents_are_not_migrated_or_interpreted_here(lease, manifest):
    # The coordinator checks SHA256, current head, OID, marker and actual schema.
    # This helper checks the physical file boundary only, and never opens a DB.
    manifest.write_text('{"schema":"not-a-valid-schema"}', encoding="utf-8")
    assert support.checked_child_environment(lease, manifest)[support.GATES[0]] == "0"


def test_dividend_command_is_the_second_fixed_entry_not_a_fixture_or_module_option(
    runtime, dividend_launch
):
    command = dividend_launch.command
    assert command[:7] == [
        str(runtime.base),
        "-I",
        "-S",
        "-X",
        "utf8",
        "-c",
        support.DIVIDEND_BOOTSTRAP,
    ]
    assert command[7:] == [
        str(runtime.packages),
        str(runtime.root / "src"),
        str(runtime.root / "tests"),
        str(dividend_launch.manifest),
    ]
    assert "run_module('current_worker_dividend_acceptance'" in support.DIVIDEND_BOOTSTRAP
    assert "current_worker_confirmation_acceptance" not in support.DIVIDEND_BOOTSTRAP
    assert "current_worker_dividend_fixture" not in support.DIVIDEND_BOOTSTRAP
    assert "addsitedir" not in support.DIVIDEND_BOOTSTRAP
    assert "PYTHONPATH" not in support.DIVIDEND_BOOTSTRAP
    assert "import site" not in support.DIVIDEND_BOOTSTRAP
    compile(support.DIVIDEND_BOOTSTRAP, "<closed-dividend-bootstrap>", "exec")


@pytest.mark.parametrize(
    "acceptance",
    [None, True, 1, "", "os", "runpy", "current_worker_dividend_fixture", "../arbitrary.py"],
)
def test_no_arbitrary_acceptance_selector_even_before_environment_validation(manifest, acceptance):
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support.direct_python_command(manifest, acceptance=acceptance)


def test_dividend_launch_reuses_the_same_bounded_owned_process_resources(
    dividend_launch, fake_process
):
    with support.owned_worker(
        dividend_launch.command, dividend_launch.environment, dividend_launch.logfile, 90
    ) as child:
        assert child.pid == fake_process.process.pid
        child.check()
    fake_process.process.terminate.assert_called_once_with()
    fake_process.process.wait.assert_called_once_with(timeout=support.STOP_SECONDS)
    assert fake_process.process.stdout.closed
    assert dividend_launch.logfile.read_bytes() == b"safe event\n"


@pytest.mark.parametrize(
    "kind",
    [
        "confirmation_optin",
        "both_optins",
        "missing_optin",
        "not_exact_optin",
        "missing_isolation",
        "bootstrap",
        "fixture_entry",
        "stdlib_entry",
        "extra_arg",
        "no_isolation",
        "import_path",
        "different_file",
    ],
)
def test_dividend_command_and_optin_sets_cannot_cross_or_expand(
    dividend_launch, fake_process, kind
):
    command, environment = dividend_launch.command, dividend_launch.environment
    gate = "LAICAI_CURRENT_WORKER_DIVIDEND_ACCEPTANCE"
    if kind == "confirmation_optin":
        environment.pop(gate)
        environment["LAICAI_CURRENT_WORKER_CONFIRMATION_ACCEPTANCE"] = "1"
    elif kind == "both_optins":
        environment["LAICAI_CURRENT_WORKER_CONFIRMATION_ACCEPTANCE"] = "1"
    elif kind == "missing_optin":
        environment.pop(gate)
    elif kind == "not_exact_optin":
        environment[gate] = "true"
    elif kind == "missing_isolation":
        environment.pop("LAICAI_E2E_DATABASE_ISOLATED")
    elif kind == "bootstrap":
        command[6] += "\nprint('not allowed')"
    elif kind == "fixture_entry":
        command[6] = command[6].replace(
            "current_worker_dividend_acceptance", "current_worker_dividend_fixture"
        )
    elif kind == "stdlib_entry":
        command[6] = command[6].replace("current_worker_dividend_acceptance", "http.server")
    elif kind == "extra_arg":
        command.append("--once")
    elif kind == "no_isolation":
        command[1] = "-i"
    elif kind == "import_path":
        command[9] = str(dividend_launch.manifest.parent)
    else:
        command[-1] = str(dividend_launch.manifest.with_name("arbitrary.py"))
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        with support.owned_worker(command, environment, dividend_launch.logfile, 90):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    assert not dividend_launch.logfile.exists()


@pytest.mark.parametrize(
    "kind",
    [
        "outer_contract",
        "fixture_contract",
        "old_head",
        "fixture_list",
        "missing_key",
        "extra_key",
        "list",
        "malformed",
        "duplicate_outer",
        "duplicate_fixture",
        "nonfinite",
        "invalid_utf8",
        "too_large",
        "hash_mismatch",
    ],
)
def test_dividend_descriptor_must_be_bounded_strict_json_current_and_hash_pinned(
    dividend_launch, fake_process, kind
):
    value = dividend_launch.value
    if kind == "outer_contract":
        value["contract"] = "current-worker-confirmation/v1"
    elif kind == "fixture_contract":
        value["fixture"]["contract"] = "current-worker-confirmation-fixture/v1"
    elif kind == "old_head":
        value["fixture"]["schema_revision"] = "0033_stock_profiles"
    elif kind == "fixture_list":
        value["fixture"] = []
    elif kind == "missing_key":
        value.pop("created_at")
    elif kind == "extra_key":
        value["module"] = "os"
    elif kind == "list":
        value = [value]
    raw = json.dumps(value).encode()
    if kind == "malformed":
        raw = b'{"contract":'
    elif kind == "duplicate_outer":
        raw = raw.replace(b'{"contract":', b'{"contract":"ignored","contract":', 1)
    elif kind == "duplicate_fixture":
        raw = raw.replace(
            b'{"contract": "current-worker-dividend-fixture/v1"',
            b'{"contract":"ignored","contract":"current-worker-dividend-fixture/v1"',
        )
    elif kind == "nonfinite":
        raw = raw.replace(b'"identity": {}', b'"identity": {"invalid": NaN}')
    elif kind == "invalid_utf8":
        raw += b"\xff"
    elif kind == "too_large":
        raw += b" " * support.MAX_MANIFEST_BYTES
    dividend_launch.manifest.write_bytes(raw)
    dividend_launch.environment[support.MANIFEST_HASH] = (
        "b" * 64 if kind == "hash_mismatch" else hashlib.sha256(raw).hexdigest()
    )
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID") as caught:
        with support.owned_worker(
            dividend_launch.command, dividend_launch.environment, dividend_launch.logfile, 90
        ):
            pytest.fail("entered")
    assert SENTINEL not in str(caught.value) and caught.value.__context__ is None
    fake_process.popen.assert_not_called()
    assert not dividend_launch.logfile.exists()


def test_dividend_hash_uses_only_child_environment_not_parent_environment(
    dividend_launch, monkeypatch, fake_process
):
    monkeypatch.setenv(support.MANIFEST_HASH, SENTINEL)
    support._checked_launch(dividend_launch.command, dividend_launch.environment, 90)
    dividend_launch.environment[support.MANIFEST_HASH] = "c" * 64
    monkeypatch.setenv(
        support.MANIFEST_HASH, hashlib.sha256(dividend_launch.manifest.read_bytes()).hexdigest()
    )
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(dividend_launch.command, dividend_launch.environment, 90)
    fake_process.popen.assert_not_called()


def test_dividend_read_remains_bounded_if_manifest_grows_after_stat(
    dividend_launch, monkeypatch, fake_process
):
    source = io.BytesIO(b" " * (support.MAX_MANIFEST_BYTES + 20))
    reads = []
    original_read = source.read

    def bounded_read(size):
        reads.append(size)
        return original_read(size)

    source.read = bounded_read
    monkeypatch.setattr(Path, "open", lambda *_a, **_k: source)
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(dividend_launch.command, dividend_launch.environment, 90)
    assert reads == [support.MAX_MANIFEST_BYTES + 1]
    fake_process.popen.assert_not_called()


@pytest.mark.parametrize("kind", ["cross_optin", "bootstrap_swap"])
def test_confirmation_cannot_adopt_dividend_permissions_or_descriptor(launch, fake_process, kind):
    if kind == "cross_optin":
        launch.environment["LAICAI_CURRENT_WORKER_DIVIDEND_ACCEPTANCE"] = "1"
    else:
        launch.command[6] = support.DIVIDEND_BOOTSTRAP
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(launch.command, launch.environment, 90)
    fake_process.popen.assert_not_called()


def test_valuation_is_a_third_pinned_entry_not_an_arbitrary_module(runtime, valuation_launch):
    assert valuation_launch.command == [
        str(runtime.base),
        "-I",
        "-S",
        "-X",
        "utf8",
        "-c",
        support.VALUATION_BOOTSTRAP,
        str(runtime.packages),
        str(runtime.root / "src"),
        str(runtime.root / "tests"),
        str(valuation_launch.manifest),
    ]
    assert "run_module('current_worker_valuation_acceptance'" in support.VALUATION_BOOTSTRAP
    for forbidden in (
        "current_worker_valuation_fixture",
        "import site",
        "addsitedir",
        "PYTHONPATH",
    ):
        assert forbidden not in support.VALUATION_BOOTSTRAP


@pytest.mark.parametrize("variant", ["missing", "priced"])
def test_both_valuation_scenarios_use_the_same_bounded_owned_handle(
    valuation_launch, fake_process, variant
):
    valuation_launch.value["fixture"]["variant"] = variant
    raw = json.dumps(valuation_launch.value).encode()
    valuation_launch.manifest.write_bytes(raw)
    valuation_launch.environment[support.MANIFEST_HASH] = hashlib.sha256(raw).hexdigest()
    with support.owned_worker(
        valuation_launch.command, valuation_launch.environment, valuation_launch.logfile, 90
    ) as child:
        assert child.pid == fake_process.process.pid
        child.check()
    fake_process.process.terminate.assert_called_once_with()
    fake_process.process.wait.assert_called_once_with(timeout=support.STOP_SECONDS)
    assert valuation_launch.logfile.read_bytes() == b"safe event\n"


@pytest.mark.parametrize(
    "kind",
    [
        "missing_optin",
        "wrong_optin",
        "missing_isolation",
        "confirmation_optin",
        "dividend_optin",
        "both_optins",
        "bootstrap_edit",
        "fixture_entry",
        "stdlib_entry",
        "extra_arg",
        "import_path",
        "different_file",
        "no_isolation",
    ],
)
def test_valuation_permissions_and_command_are_closed(valuation_launch, fake_process, kind):
    command, environment = valuation_launch.command, valuation_launch.environment
    gate = "LAICAI_CURRENT_WORKER_VALUATION_ACCEPTANCE"
    if kind == "missing_optin":
        environment.pop(gate)
    elif kind == "wrong_optin":
        environment[gate] = "true"
    elif kind == "missing_isolation":
        environment.pop("LAICAI_E2E_DATABASE_ISOLATED")
    elif kind in {"confirmation_optin", "dividend_optin"}:
        environment.pop(gate)
        environment[f"LAICAI_CURRENT_WORKER_{kind.removesuffix('_optin').upper()}_ACCEPTANCE"] = "1"
    elif kind == "both_optins":
        environment["LAICAI_CURRENT_WORKER_DIVIDEND_ACCEPTANCE"] = "1"
    elif kind == "bootstrap_edit":
        command[6] += "\nprint('not allowed')"
    elif kind in {"fixture_entry", "stdlib_entry"}:
        command[6] = command[6].replace(
            "current_worker_valuation_acceptance",
            "current_worker_valuation_fixture" if kind == "fixture_entry" else "http.server",
        )
    elif kind == "extra_arg":
        command.append("--once")
    elif kind == "import_path":
        command[9] = str(valuation_launch.manifest.parent)
    elif kind == "different_file":
        command[-1] = str(valuation_launch.manifest.with_name("arbitrary.py"))
    else:
        command[1] = "-i"
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        with support.owned_worker(command, environment, valuation_launch.logfile, 90):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    assert not valuation_launch.logfile.exists()


@pytest.mark.parametrize(
    "kind",
    [
        "outer_contract",
        "fixture_contract",
        "old_head",
        "fixture_list",
        "missing_key",
        "extra_key",
        "list",
        "malformed",
        "duplicate_outer",
        "duplicate_fixture",
        "nonfinite",
        "invalid_utf8",
        "too_large",
        "hash_mismatch",
        "variant",
        "missing_variant",
        "missing_valuation_environment",
        "missing_comparison_environment",
    ],
)
def test_valuation_manifest_is_strict_current_hashed_bounded_json(
    valuation_launch, fake_process, kind
):
    value = valuation_launch.value
    if kind == "outer_contract":
        value["contract"] = "current-worker-dividend/v1"
    elif kind == "fixture_contract":
        value["fixture"]["contract"] = "current-worker-dividend-fixture/v1"
    elif kind == "old_head":
        value["fixture"]["schema_revision"] = "0033_stock_profiles"
    elif kind == "fixture_list":
        value["fixture"] = []
    elif kind == "missing_key":
        value.pop("created_at")
    elif kind == "extra_key":
        value["module"] = "os"
    elif kind == "list":
        value = [value]
    elif kind == "variant":
        value["fixture"]["variant"] = "live"
    elif kind == "missing_variant":
        value["fixture"].pop("variant")
    elif kind.startswith("missing_"):
        value.pop(kind.removeprefix("missing_"))
    raw = json.dumps(value).encode()
    if kind == "malformed":
        raw = b'{"contract":'
    elif kind == "duplicate_outer":
        raw = raw.replace(b'{"contract":', b'{"contract":"ignored","contract":', 1)
    elif kind == "duplicate_fixture":
        raw = raw.replace(
            b'{"contract": "current-worker-valuation-fixture/v1"',
            b'{"contract":"ignored","contract":"current-worker-valuation-fixture/v1"',
        )
    elif kind == "nonfinite":
        raw = raw.replace(b'"identity": {}', b'"identity": {"invalid": NaN}')
    elif kind == "invalid_utf8":
        raw += b"\xff"
    elif kind == "too_large":
        raw += b" " * support.MAX_MANIFEST_BYTES
    valuation_launch.manifest.write_bytes(raw)
    valuation_launch.environment[support.MANIFEST_HASH] = (
        "b" * 64 if kind == "hash_mismatch" else hashlib.sha256(raw).hexdigest()
    )
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        with support.owned_worker(
            valuation_launch.command, valuation_launch.environment, valuation_launch.logfile, 90
        ):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    assert not valuation_launch.logfile.exists()


@pytest.mark.parametrize("entry", ["confirmation", "dividend"])
@pytest.mark.parametrize("kind", ["cross_optin", "bootstrap_swap"])
def test_other_entries_cannot_adopt_valuation_permissions(request, fake_process, entry, kind):
    original = request.getfixturevalue("launch" if entry == "confirmation" else "dividend_launch")
    if kind == "cross_optin":
        original.environment["LAICAI_CURRENT_WORKER_VALUATION_ACCEPTANCE"] = "1"
    else:
        original.command[6] = support.VALUATION_BOOTSTRAP
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(original.command, original.environment, 90)
    fake_process.popen.assert_not_called()


def test_valuation_manifest_hash_comes_only_from_child_environment(
    valuation_launch, monkeypatch, fake_process
):
    monkeypatch.setenv(support.MANIFEST_HASH, SENTINEL)
    support._checked_launch(valuation_launch.command, valuation_launch.environment, 90)
    valuation_launch.environment[support.MANIFEST_HASH] = "b" * 64
    monkeypatch.setenv(
        support.MANIFEST_HASH, hashlib.sha256(valuation_launch.manifest.read_bytes()).hexdigest()
    )
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(valuation_launch.command, valuation_launch.environment, 90)
    fake_process.popen.assert_not_called()


def test_valuation_read_stays_bounded_if_manifest_grows_after_stat(
    valuation_launch, monkeypatch, fake_process
):
    source = io.BytesIO(b" " * (support.MAX_MANIFEST_BYTES + 20))
    reads = []
    original_read = source.read

    def bounded_read(size):
        reads.append(size)
        return original_read(size)

    source.read = bounded_read
    monkeypatch.setattr(Path, "open", lambda *_a, **_k: source)
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(valuation_launch.command, valuation_launch.environment, 90)
    assert reads == [support.MAX_MANIFEST_BYTES + 1]
    fake_process.popen.assert_not_called()


def test_split_is_a_fourth_closed_literal_entry(runtime, split_launch):
    assert split_launch.command == [
        str(runtime.base),
        "-I",
        "-S",
        "-X",
        "utf8",
        "-c",
        support.SPLIT_BOOTSTRAP,
        str(runtime.packages),
        str(runtime.root / "src"),
        str(runtime.root / "tests"),
        str(split_launch.manifest),
    ]
    assert support.SPLIT_OPT_INS == {
        "LAICAI_CURRENT_WORKER_SPLIT_ACCEPTANCE",
        "LAICAI_E2E_DATABASE_ISOLATED",
    }
    assert "run_module('current_worker_split_acceptance'" in support.SPLIT_BOOTSTRAP
    assert "sys.argv[:] = ['current_worker_split_acceptance', '--worker-fixture'" in (
        support.SPLIT_BOOTSTRAP
    )
    for forbidden in (
        "current_worker_split_fixture",
        "current_worker_valuation_acceptance",
        "current_worker_dividend_acceptance",
        "import site",
        "addsitedir",
        "PYTHONPATH",
        "run_module(sys.argv",
    ):
        assert forbidden not in support.SPLIT_BOOTSTRAP
    compile(support.SPLIT_BOOTSTRAP, "<closed-split-bootstrap>", "exec")


def test_split_uses_existing_minimal_environment_and_bounded_process(split_launch, fake_process):
    support._checked_launch(split_launch.command, split_launch.environment, 90)
    assert support._split_manifest_valid(
        split_launch.manifest, split_launch.environment[support.MANIFEST_HASH]
    )
    with support.owned_worker(
        split_launch.command, split_launch.environment, split_launch.logfile, 90
    ) as child:
        assert child.pid == fake_process.process.pid
        child.check()
    fake_process.popen.assert_called_once_with(
        split_launch.command,
        cwd=support.BACKEND_ROOT,
        env=split_launch.environment.copy(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if support.sys.platform == "win32" else 0,
    )
    fake_process.process.terminate.assert_called_once_with()
    fake_process.process.wait.assert_called_once_with(timeout=support.STOP_SECONDS)
    assert fake_process.process.stdout.closed
    assert split_launch.logfile.read_bytes() == b"safe event\n"


@pytest.mark.parametrize(
    "kind",
    [
        "missing_optin",
        "wrong_optin",
        "missing_isolation",
        "confirmation_optin",
        "dividend_optin",
        "valuation_optin",
        "extra_confirmation",
        "extra_dividend",
        "extra_valuation",
        "bootstrap_edit",
        "fixture_entry",
        "stdlib_entry",
        "extra_arg",
        "import_path",
        "different_file",
        "no_isolation",
        "private_environment",
    ],
)
def test_split_permissions_and_exact_command_cannot_cross_or_expand(
    split_launch, fake_process, kind
):
    command, environment = split_launch.command, split_launch.environment
    gate = "LAICAI_CURRENT_WORKER_SPLIT_ACCEPTANCE"
    if kind == "missing_optin":
        environment.pop(gate)
    elif kind == "wrong_optin":
        environment[gate] = "true"
    elif kind == "missing_isolation":
        environment.pop("LAICAI_E2E_DATABASE_ISOLATED")
    elif kind.endswith("_optin"):
        environment.pop(gate)
        environment[f"LAICAI_CURRENT_WORKER_{kind.removesuffix('_optin').upper()}_ACCEPTANCE"] = "1"
    elif kind.startswith("extra_") and kind != "extra_arg":
        environment[f"LAICAI_CURRENT_WORKER_{kind.removeprefix('extra_').upper()}_ACCEPTANCE"] = "1"
    elif kind == "bootstrap_edit":
        command[6] += "\nprint('not allowed')"
    elif kind in {"fixture_entry", "stdlib_entry"}:
        command[6] = command[6].replace(
            "current_worker_split_acceptance",
            "current_worker_split_fixture" if kind == "fixture_entry" else "http.server",
        )
    elif kind == "extra_arg":
        command.append("--once")
    elif kind == "import_path":
        command[9] = str(split_launch.manifest.parent)
    elif kind == "different_file":
        command[-1] = str(split_launch.manifest.with_name("arbitrary.py"))
    elif kind == "private_environment":
        environment["PRIVATE_TOKEN"] = SENTINEL
    else:
        command[1] = "-i"
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID") as caught:
        with support.owned_worker(command, environment, split_launch.logfile, 90):
            pytest.fail("entered")
    assert SENTINEL not in str(caught.value) and caught.value.__context__ is None
    fake_process.popen.assert_not_called()
    assert not split_launch.logfile.exists()


@pytest.mark.parametrize(
    "kind",
    [
        "outer_contract",
        "fixture_contract",
        "old_head",
        "fixture_list",
        "missing_key",
        "extra_key",
        "list",
        "malformed",
        "duplicate_outer",
        "duplicate_fixture",
        "nonfinite",
        "invalid_utf8",
        "too_large",
        "hash_mismatch",
        "variant_missing",
        "variant_live",
        "variant_null",
        "variant_bool",
        "variant_list",
        "absent_variant",
        "missing_valuation_environment",
        "missing_comparison_environment",
    ],
)
def test_split_manifest_is_strict_hashed_bounded_and_only_priced(split_launch, fake_process, kind):
    value = split_launch.value
    if kind == "outer_contract":
        value["contract"] = "current-worker-valuation/v1"
    elif kind == "fixture_contract":
        value["fixture"]["contract"] = "current-worker-valuation-fixture/v1"
    elif kind == "old_head":
        value["fixture"]["schema_revision"] = "0033_stock_profiles"
    elif kind == "fixture_list":
        value["fixture"] = []
    elif kind == "missing_key":
        value.pop("created_at")
    elif kind == "extra_key":
        value["module"] = "os"
    elif kind == "list":
        value = [value]
    elif kind == "absent_variant":
        value["fixture"].pop("variant")
    elif kind.startswith("variant_"):
        value["fixture"]["variant"] = {
            "variant_missing": "missing",
            "variant_live": "live",
            "variant_null": None,
            "variant_bool": True,
            "variant_list": ["priced"],
        }[kind]
    elif kind.startswith("missing_"):
        value.pop(kind.removeprefix("missing_"))
    raw = json.dumps(value).encode()
    if kind == "malformed":
        raw = b'{"contract":'
    elif kind == "duplicate_outer":
        raw = raw.replace(b'{"contract":', b'{"contract":"ignored","contract":', 1)
    elif kind == "duplicate_fixture":
        raw = raw.replace(
            b'{"contract": "current-worker-split-fixture/v1"',
            b'{"contract":"ignored","contract":"current-worker-split-fixture/v1"',
        )
    elif kind == "nonfinite":
        raw = raw.replace(b'"identity": {}', b'"identity": {"invalid": NaN}')
    elif kind == "invalid_utf8":
        raw += b"\xff"
    elif kind == "too_large":
        raw += b" " * support.MAX_MANIFEST_BYTES
    split_launch.manifest.write_bytes(raw)
    split_launch.environment[support.MANIFEST_HASH] = (
        "b" * 64 if kind == "hash_mismatch" else hashlib.sha256(raw).hexdigest()
    )
    assert not support._split_manifest_valid(
        split_launch.manifest, split_launch.environment[support.MANIFEST_HASH]
    )
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        with support.owned_worker(
            split_launch.command, split_launch.environment, split_launch.logfile, 90
        ):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    assert not split_launch.logfile.exists()


@pytest.mark.parametrize("entry", ["confirmation", "dividend", "valuation"])
@pytest.mark.parametrize("kind", ["cross_optin", "replace_optin", "bootstrap_swap"])
def test_prior_entries_cannot_adopt_split_permissions(request, fake_process, entry, kind):
    original = request.getfixturevalue("launch" if entry == "confirmation" else f"{entry}_launch")
    if kind in {"cross_optin", "replace_optin"}:
        if kind == "replace_optin":
            original.environment.pop(f"LAICAI_CURRENT_WORKER_{entry.upper()}_ACCEPTANCE")
        original.environment["LAICAI_CURRENT_WORKER_SPLIT_ACCEPTANCE"] = "1"
    else:
        original.command[6] = support.SPLIT_BOOTSTRAP
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(original.command, original.environment, 90)
    fake_process.popen.assert_not_called()


def test_split_manifest_hash_is_only_from_the_child_environment(
    split_launch, monkeypatch, fake_process
):
    monkeypatch.setenv(support.MANIFEST_HASH, SENTINEL)
    support._checked_launch(split_launch.command, split_launch.environment, 90)
    split_launch.environment[support.MANIFEST_HASH] = "b" * 64
    monkeypatch.setenv(
        support.MANIFEST_HASH, hashlib.sha256(split_launch.manifest.read_bytes()).hexdigest()
    )
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(split_launch.command, split_launch.environment, 90)
    fake_process.popen.assert_not_called()


def test_split_read_is_bounded_when_manifest_grows_after_stat(
    split_launch, monkeypatch, fake_process
):
    source = io.BytesIO(b" " * (support.MAX_MANIFEST_BYTES + 20))
    reads = []
    original_read = source.read

    def bounded_read(size):
        reads.append(size)
        return original_read(size)

    source.read = bounded_read
    monkeypatch.setattr(Path, "open", lambda *_a, **_k: source)
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(split_launch.command, split_launch.environment, 90)
    assert reads == [support.MAX_MANIFEST_BYTES + 1]
    fake_process.popen.assert_not_called()


@pytest.mark.parametrize("kind", ["existing_log", "manifest_as_log", "manifest_link"])
def test_split_paths_reject_reuse_or_link_before_spawn(
    split_launch, fake_process, monkeypatch, kind
):
    logfile = split_launch.logfile
    if kind == "existing_log":
        logfile.write_bytes(b"previous immutable evidence")
    elif kind == "manifest_as_log":
        logfile = split_launch.manifest
    else:
        original = Path.is_symlink
        monkeypatch.setattr(
            Path, "is_symlink", lambda path: path == split_launch.manifest or original(path)
        )
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID|PATH_INVALID"):
        with support.owned_worker(split_launch.command, split_launch.environment, logfile, 90):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    if kind == "existing_log":
        assert logfile.read_bytes() == b"previous immutable evidence"
