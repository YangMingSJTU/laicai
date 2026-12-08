"""Pure G boundary mocks: no real subprocess, DB, source or credential reads."""

import hashlib
import io
import json
import runpy
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_process_support as short_support
import current_worker_report_restore_process as support
import current_worker_restore_database as restore_db
import pytest
from process_database_support import ProcessDatabaseLease, RedactedEnvironment
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings

PRIVATE = "synthetic-private-G-process-value"
SOURCE_NAME = "laicai_test_process_" + "a" * 32
TARGET_NAME = "laicai_test_restore_" + "b" * 32


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    monkeypatch.setattr(support.subprocess, "Popen", Mock(side_effect=AssertionError("real Popen")))
    monkeypatch.setattr(support.subprocess, "run", Mock(side_effect=AssertionError("real run")))
    monkeypatch.setattr(restore_db.psycopg, "connect", Mock(side_effect=AssertionError("real DB")))


@pytest.fixture
def manifest(tmp_path):
    value = {
        "contract": support.CONTRACT,
        "source_identity": {
            "database": SOURCE_NAME,
            "oid": 11,
            "owner": "laicai",
            "marker": "laicai-process-smoke-owner:" + "a" * 32,
            "schema_revision": "0048_stock_share_evidence",
            "table_count": 72,
            "trigger_count": 112,
            "trigger_hash": "a" * 64,
        },
        "target_identity": {
            "database": TARGET_NAME,
            "oid": 22,
            "owner": "laicai",
            "owner_oid": 3,
            "marker": restore_db.MARKER_PREFIX + "b" * 32,
        },
        "fixture": {
            "contract": "current-worker-split-fixture/v1",
            "schema_revision": "0048_stock_share_evidence",
            "variant": "priced",
            "database": SOURCE_NAME,
        },
        "source_started_at": "2026-10-20T16:00:00Z",
        "source_financial_hash": "f" * 64,
        "startup_catalog": {},
        "financial_environment": {},
        "valuation_environment": {},
        "comparison_environment": {},
        "created_at": "2026-10-20T16:05:00Z",
    }
    path = tmp_path / "manifest.json"
    path.write_text(json.dumps(value), encoding="utf-8")
    return SimpleNamespace(path=path, value=value)


@pytest.fixture
def lease():
    settings = Settings(
        database_url=SecretStr(
            f"postgresql+psycopg://laicai:{PRIVATE}@127.0.0.1:15432/{TARGET_NAME}"
        ),
        static_dir=None,
        **dict.fromkeys(support.SETTING_GATES, False),
    )
    environment = RedactedEnvironment(
        LAICAI_DATABASE_URL=settings.require_database_url(),
        LAICAI_TEST_DATABASE_URL=settings.require_database_url(),
        **dict.fromkeys(support.GATES, "0"),
    )
    return restore_db.RestoreDatabaseLease(
        TARGET_NAME, settings, environment, 22, 3, restore_db.MARKER_PREFIX + "b" * 32
    )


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
    base.write_bytes(b"mock executable, never launched")
    launcher = prefix / "python.exe"
    launcher.write_bytes(b"mock launcher, never launched")
    monkeypatch.setattr(support, "BACKEND_ROOT", root)
    for name, value in (
        ("prefix", prefix),
        ("base_prefix", base_prefix),
        ("executable", launcher),
        ("_base_executable", base),
    ):
        monkeypatch.setattr(support.sys, name, str(value))
    monkeypatch.setattr(support.sysconfig, "get_path", lambda _: str(packages))
    return SimpleNamespace(
        root=root, prefix=prefix, packages=packages, base=base, launcher=launcher
    )


@pytest.fixture
def launch(lease, manifest, runtime):
    environment = support.checked_child_environment(lease, manifest.path)
    environment.update(dict.fromkeys(support.OPT_INS, "1"))
    environment[support.MANIFEST_HASH] = hashlib.sha256(manifest.path.read_bytes()).hexdigest()
    return SimpleNamespace(
        environment=environment,
        manifest=manifest.path,
        value=manifest.value,
        command=support.direct_python_command(manifest.path),
        logfile=manifest.path.parent / "worker.log",
    )


@pytest.fixture
def fake_process(monkeypatch):
    process = SimpleNamespace(pid=24680, returncode=None, stdout=io.BytesIO(b"safe event\n"))
    process.poll = Mock(side_effect=lambda: process.returncode)
    process.terminate = Mock(side_effect=lambda: setattr(process, "returncode", -15))
    process.wait = Mock(side_effect=lambda **_: process.returncode)
    popen = Mock(return_value=process)
    monkeypatch.setattr(support.subprocess, "Popen", popen)
    threads = []

    class Thread:
        def __init__(self, *, target, daemon):
            self.target, self.daemon = target, daemon
            self.alive, self.start_failure, self.join_failure = False, False, False
            threads.append(self)

        def start(self):
            if self.start_failure:
                raise RuntimeError(PRIVATE)
            if self.target.__name__ == "_read_log":
                self.target()

        def join(self, *, timeout):
            assert 0 <= timeout <= support.STOP_SECONDS
            if self.join_failure:
                raise RuntimeError(PRIVATE)

        def is_alive(self):
            return self.alive

    monkeypatch.setattr(support.threading, "Thread", Thread)
    return SimpleNamespace(process=process, popen=popen, threads=threads)


def test_independent_limits_and_manifest_hash_do_not_change_short_contracts():
    assert support.CONTRACT == "current-worker-report-restore/v2"
    assert support.MAX_SECONDS == 1050 and support.MAX_LOG_BYTES == 4 * 1024 * 1024
    assert support.STOP_SECONDS == 5 and support.MAX_MANIFEST_BYTES == 256 * 1024
    assert short_support.MAX_SECONDS == 120 and short_support.MAX_LOG_BYTES == 1024 * 1024
    assert support.MANIFEST_HASH == "LAICAI_CURRENT_WORKER_REPORT_RESTORE_MANIFEST_SHA256"
    assert support.MANIFEST_HASH != short_support.MANIFEST_HASH
    assert support.OPT_INS == {
        "LAICAI_CURRENT_WORKER_REPORT_RESTORE_ACCEPTANCE",
        "LAICAI_CURRENT_WORKER_RESTORE_ACCEPTANCE",
        "LAICAI_E2E_DATABASE_ISOLATED",
    }


def test_actual_restore_lease_gives_minimal_redacted_environment(lease, manifest):
    lease.environment.update(SYSTEMROOT="C:\\Windows", PATH=PRIVATE, PRIVATE_TOKEN=PRIVATE)
    result = support.checked_child_environment(lease, manifest.path)
    assert type(result) is RedactedEnvironment and PRIVATE not in repr(result)
    assert "PATH" not in result and "PRIVATE_TOKEN" not in result
    assert result["SYSTEMROOT"] == "C:\\Windows"
    assert make_url(result["LAICAI_DATABASE_URL"]).database == TARGET_NAME
    assert result["LAICAI_DATABASE_URL"] == result["LAICAI_TEST_DATABASE_URL"]
    assert all(result[gate] == "0" for gate in support.GATES)
    assert not set(result) & support.OPT_INS
    restore_db.psycopg.connect.assert_not_called()


@pytest.mark.parametrize(
    "kind",
    [
        "process_lease",
        "duck",
        "source_name",
        "oid_bool",
        "owner_bool",
        "marker",
        "owner_name",
        "environment_dict",
    ],
)
def test_only_real_restore_lease_and_exact_ownership_shape(lease, manifest, kind):
    if kind == "process_lease":
        lease = ProcessDatabaseLease(lease.name, lease.settings, lease.environment)
    elif kind == "duck":
        lease = SimpleNamespace(**vars(lease))
    else:
        changes = {
            "source_name": {"name": SOURCE_NAME},
            "oid_bool": {"oid": True},
            "owner_bool": {"owner": True},
            "marker": {"marker": "foreign"},
            "owner_name": {"owner_name": "postgres"},
            "environment_dict": {"environment": dict(lease.environment)},
        }
        lease = replace(lease, **changes[kind])
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID") as caught:
        support.checked_child_environment(lease, manifest.path)
    assert PRIVATE not in repr(caught.value) and caught.value.__context__ is None
    restore_db.psycopg.connect.assert_not_called()


@pytest.mark.parametrize("gate", support.SETTING_GATES)
def test_all_settings_sources_must_be_false(lease, manifest, gate):
    bad = replace(lease, settings=lease.settings.model_copy(update={gate: True}))
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(bad, manifest.path)


@pytest.mark.parametrize("gate", support.GATES)
@pytest.mark.parametrize("value", [None, "false", "1"])
def test_six_environment_source_gates_are_exact_zero(lease, manifest, gate, value):
    if value is None:
        lease.environment.pop(gate)
    else:
        lease.environment[gate] = value
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(lease, manifest.path)


@pytest.mark.parametrize(
    "key",
    ["PGHOST", "PGSERVICEFILE", "PYTHONPATH", "PYTHONHOME", "https_proxy", "LAICAI_STATIC_DIR"],
)
def test_inherited_connection_import_or_proxy_keys_rejected(lease, manifest, key):
    lease.environment[key] = PRIVATE
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(lease, manifest.path)


def test_command_is_the_single_base_isolated_literal(runtime, launch):
    assert launch.command == [
        str(runtime.base),
        "-I",
        "-S",
        "-X",
        "utf8",
        "-c",
        support.BOOTSTRAP,
        str(runtime.packages),
        str(runtime.root / "src"),
        str(runtime.root / "tests"),
        str(launch.manifest),
    ]
    assert "run_module('current_worker_report_restore_acceptance'" in support.BOOTSTRAP
    for value in (
        "current_worker_split_acceptance",
        "import site",
        "addsitedir",
        "PYTHONPATH",
        "run_module(sys.argv",
    ):
        assert value not in support.BOOTSTRAP
    compile(support.BOOTSTRAP, "<fixed-G-bootstrap>", "exec")


@pytest.mark.parametrize("exit_value", ["success", 0, None, 1, PRIVATE, "exception"])
def test_bootstrap_dispatch_and_static_failure(monkeypatch, runtime, manifest, capsys, exit_value):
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
            str(manifest.path),
        ],
    )

    def dispatch(module, *, run_name):
        assert module == "current_worker_report_restore_acceptance" and run_name == "__main__"
        assert support.sys.argv == [module, "--worker-fixture", str(manifest.path)]
        if exit_value == "exception":
            raise RuntimeError(PRIVATE)
        if exit_value != "success":
            raise SystemExit(exit_value)

    monkeypatch.setattr(runpy, "run_module", dispatch)
    if exit_value == "success":
        exec(support.BOOTSTRAP, {})
    else:
        with pytest.raises(SystemExit) as caught:
            exec(support.BOOTSTRAP, {})
        assert caught.value.code == (
            0 if exit_value is None or type(exit_value) is int and exit_value == 0 else 1
        )
    configured.assert_called_once_with()
    output = capsys.readouterr()
    assert PRIVATE not in output.out + output.err
    assert not output.out
    assert output.err in {"", "CURRENT_WORKER_CHILD_FAILED\n"}


@pytest.mark.parametrize("timeout", [1, 120, 1020, 1050])
def test_valid_g_owned_handle_with_bounded_stop_and_minimal_launch(launch, fake_process, timeout):
    with support.owned_worker(launch.command, launch.environment, launch.logfile, timeout) as child:
        assert child.pid == 24680
        child.check()
    fake_process.popen.assert_called_once_with(
        launch.command,
        cwd=support.BACKEND_ROOT,
        env=launch.environment.copy(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW if support.sys.platform == "win32" else 0,
    )
    fake_process.process.terminate.assert_called_once_with()
    fake_process.process.wait.assert_called_once_with(timeout=support.STOP_SECONDS)
    assert launch.logfile.read_bytes() == b"safe event\n" and fake_process.process.stdout.closed


@pytest.mark.parametrize(
    "timeout", [None, True, "1050", 0, -1, 1050.001, float("inf"), float("nan")]
)
def test_other_timeouts_refuse_before_any_file_or_spawn(launch, fake_process, timeout):
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, timeout):
            pytest.fail("entered")
    assert not launch.logfile.exists()
    fake_process.popen.assert_not_called()


@pytest.mark.parametrize(
    "kind",
    [
        "extra_arg",
        "bootstrap",
        "stdlib",
        "fixture",
        "no_isolation",
        "import_path",
        "different_file",
        "private_environment",
        "old_hash",
    ],
)
def test_fixed_command_and_environment_cannot_expand(launch, fake_process, kind):
    if kind == "extra_arg":
        launch.command.append("--once")
    elif kind == "bootstrap":
        launch.command[6] += "\nprint('unsafe')"
    elif kind in {"stdlib", "fixture"}:
        launch.command[6] = support.BOOTSTRAP.replace(
            "current_worker_report_restore_acceptance",
            "http.server" if kind == "stdlib" else "current_worker_split_fixture",
        )
    elif kind == "no_isolation":
        launch.command[1] = "-i"
    elif kind == "import_path":
        launch.command[9] = str(launch.manifest.parent)
    elif kind == "different_file":
        launch.command[-1] = str(launch.manifest.with_name("arbitrary.py"))
    elif kind == "old_hash":
        launch.environment[short_support.MANIFEST_HASH] = launch.environment.pop(
            support.MANIFEST_HASH
        )
    else:
        launch.environment["PRIVATE_TOKEN"] = PRIVATE
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 1050):
            pytest.fail("entered")
    assert not launch.logfile.exists()
    fake_process.popen.assert_not_called()


@pytest.mark.parametrize("flag", support.OPT_INS)
@pytest.mark.parametrize("value", [None, "true", "0"])
def test_each_required_g_infrastructure_isolation_flag_is_exact(launch, fake_process, flag, value):
    if value is None:
        launch.environment.pop(flag)
    else:
        launch.environment[flag] = value
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(launch.command, launch.environment, 1050)
    fake_process.popen.assert_not_called()


@pytest.mark.parametrize("entry", ["CONFIRMATION", "DIVIDEND", "VALUATION", "SPLIT"])
@pytest.mark.parametrize("replace_g", [False, True])
def test_old_acceptance_flags_cannot_grant_or_expand_g(launch, fake_process, entry, replace_g):
    if replace_g:
        launch.environment.pop("LAICAI_CURRENT_WORKER_REPORT_RESTORE_ACCEPTANCE")
    launch.environment[f"LAICAI_CURRENT_WORKER_{entry}_ACCEPTANCE"] = "1"
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(launch.command, launch.environment, 1050)
    fake_process.popen.assert_not_called()


@pytest.mark.parametrize(
    "kind",
    [
        "outer",
        "legacy_g",
        "missing",
        "extra",
        "source_database",
        "source_oid_bool",
        "source_extra",
        "target_database",
        "target_oid_bool",
        "target_owner_oid_bool",
        "target_marker",
        "target_extra",
        "same_oid",
        "fixture_contract",
        "fixture_variant",
        "fixture_database",
        "old_head",
        "source_hash",
        "catalog_list",
        "missing_valenv",
        "missing_compenv",
        "malformed",
        "duplicate",
        "nonfinite",
        "utf8",
        "too_large",
        "hash_mismatch",
    ],
)
def test_manifest_envelope_hash_source_and_target_are_closed(launch, fake_process, kind):
    value = launch.value
    if kind == "outer":
        value["contract"] = "current-worker-restore/v1"
    elif kind == "legacy_g":
        value["contract"] = "current-worker-report-restore/v1"
    elif kind == "missing":
        value.pop("source_started_at")
    elif kind == "extra":
        value["module"] = "os"
    elif kind == "source_database":
        value["source_identity"]["database"] = TARGET_NAME
    elif kind == "source_oid_bool":
        value["source_identity"]["oid"] = True
    elif kind == "source_extra":
        value["source_identity"]["extra"] = "unknown"
    elif kind == "target_database":
        value["target_identity"]["database"] = SOURCE_NAME
    elif kind == "target_oid_bool":
        value["target_identity"]["oid"] = True
    elif kind == "target_owner_oid_bool":
        value["target_identity"]["owner_oid"] = True
    elif kind == "target_marker":
        value["target_identity"]["marker"] = "foreign"
    elif kind == "target_extra":
        value["target_identity"]["extra"] = "unknown"
    elif kind == "same_oid":
        value["target_identity"]["oid"] = value["source_identity"]["oid"]
    elif kind == "fixture_contract":
        value["fixture"]["contract"] = "current-worker-valuation-fixture/v1"
    elif kind == "fixture_variant":
        value["fixture"]["variant"] = "missing"
    elif kind == "fixture_database":
        value["fixture"]["database"] = TARGET_NAME
    elif kind == "old_head":
        value["fixture"]["schema_revision"] = "0033_stock_profiles"
    elif kind == "source_hash":
        value["source_financial_hash"] = "invalid"
    elif kind == "catalog_list":
        value["startup_catalog"] = []
    elif kind == "missing_valenv":
        value.pop("valuation_environment")
    elif kind == "missing_compenv":
        value.pop("comparison_environment")
    raw = json.dumps(value).encode()
    if kind == "malformed":
        raw = b'{"contract":'
    elif kind == "duplicate":
        raw = raw.replace(b'{"contract":', b'{"contract":"ignored","contract":', 1)
    elif kind == "nonfinite":
        raw = raw.replace(b'"startup_catalog": {}', b'"startup_catalog":{"x":NaN}')
    elif kind == "utf8":
        raw += b"\xff"
    elif kind == "too_large":
        raw += b" " * support.MAX_MANIFEST_BYTES
    launch.manifest.write_bytes(raw)
    launch.environment[support.MANIFEST_HASH] = (
        "c" * 64 if kind == "hash_mismatch" else hashlib.sha256(raw).hexdigest()
    )
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(launch.command, launch.environment, 1050)
    fake_process.popen.assert_not_called()


def test_manifest_child_hash_not_parent_environment_and_growth_read_cap(launch, monkeypatch):
    monkeypatch.setenv(support.MANIFEST_HASH, PRIVATE)
    support._checked_launch(launch.command, launch.environment, 1050)
    source = io.BytesIO(b" " * (support.MAX_MANIFEST_BYTES + 50))
    read = Mock(wraps=source.read)
    source.read = read
    monkeypatch.setattr(Path, "open", lambda *_a, **_kw: source)
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(launch.command, launch.environment, 1050)
    read.assert_called_once_with(support.MAX_MANIFEST_BYTES + 1)


@pytest.mark.parametrize(
    "kind", ["existing_log", "manifest_log", "relative", "wrong_leaf", "symlink", "junction"]
)
def test_paths_never_reuse_evidence_or_follow_links(launch, monkeypatch, fake_process, kind):
    command, logfile = launch.command, launch.logfile
    if kind == "existing_log":
        logfile.write_bytes(b"retained evidence")
    elif kind == "manifest_log":
        logfile = launch.manifest
    elif kind == "relative":
        command[-1] = "manifest.json"
    elif kind == "wrong_leaf":
        command[-1] = str(launch.manifest.with_name("other.json"))
    else:
        method = "is_symlink" if kind == "symlink" else "is_junction"
        original = getattr(Path, method)
        monkeypatch.setattr(Path, method, lambda p: p == launch.manifest.parent or original(p))
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID|PATH_INVALID"):
        with support.owned_worker(command, launch.environment, logfile, 1050):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    if kind == "existing_log":
        assert logfile.read_bytes() == b"retained evidence"


@pytest.mark.parametrize("extra", [0, 1])
def test_log_exact_4mib_or_sticky_limit_and_never_unbounded(launch, fake_process, extra):
    fake_process.process.stdout = io.BytesIO(b"x" * (support.MAX_LOG_BYTES + extra))
    if extra:
        with pytest.raises(support.WorkerProcessError, match="LOG_LIMIT"):
            with support.owned_worker(launch.command, launch.environment, launch.logfile, 1050):
                pytest.fail("entered")
    else:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 1050):
            pass
    assert launch.logfile.stat().st_size == support.MAX_LOG_BYTES
    fake_process.process.wait.assert_called_once_with(timeout=support.STOP_SECONDS)


@pytest.mark.parametrize("kind", ["wait", "terminate", "thread_alive", "join"])
def test_unknown_exit_or_reader_cleanup_is_preserved_not_retried(launch, fake_process, kind):
    if kind == "wait":
        fake_process.process.wait.side_effect = subprocess.TimeoutExpired(PRIVATE, 5)
    elif kind == "terminate":
        fake_process.process.terminate.side_effect = RuntimeError(PRIVATE)
    with pytest.raises(support.WorkerProcessError, match="CLEANUP_UNCONFIRMED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 1050):
            if kind == "thread_alive":
                fake_process.threads[0].alive = True
            if kind == "join":
                fake_process.threads[0].join_failure = True
    assert PRIVATE not in str(caught.value) + repr(caught.value)
    assert caught.value.__context__ is None
    fake_process.process.terminate.assert_called_once()
    assert fake_process.process.wait.call_count <= 1


@pytest.mark.parametrize(
    "error",
    [RuntimeError(PRIVATE), KeyboardInterrupt(PRIVATE), support.WorkerProcessError(PRIVATE)],
)
def test_body_exception_cancellation_and_foreign_codes_are_redacted(launch, fake_process, error):
    with pytest.raises(support.WorkerProcessError, match="BODY_FAILED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 1050):
            raise error
    assert PRIVATE not in str(caught.value) and caught.value.__context__ is None
    fake_process.process.wait.assert_called_once()


def test_g_watchdog_has_its_own_absolute_deadline(launch, fake_process, monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(support, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    with pytest.raises(support.WorkerProcessError, match="TIMEOUT"):
        with support.owned_worker(
            launch.command, launch.environment, launch.logfile, 1050
        ) as child:
            assert child._deadline == 1150
            clock[0] = 1149.999
            child.check()
            clock[0] = 1150
            child.check()
    fake_process.process.wait.assert_called_once()


@pytest.mark.parametrize("failure", ["popen", "constructor", "reader_start", "watchdog_start"])
def test_startup_failures_remain_bounded_redacted_and_close_resources(
    launch, fake_process, monkeypatch, failure
):
    if failure == "popen":
        fake_process.popen.side_effect = RuntimeError(PRIVATE)
    elif failure == "constructor":
        monkeypatch.setattr(support, "OwnedWorker", Mock(side_effect=RuntimeError(PRIVATE)))
    else:
        original = support.OwnedWorker.start

        def fail_start(child):
            fake_process.threads[0 if failure == "reader_start" else 1].start_failure = True
            return original(child)

        monkeypatch.setattr(support.OwnedWorker, "start", fail_start)
    with pytest.raises(support.WorkerProcessError, match="START_FAILED|BODY_FAILED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 1050):
            pytest.fail("entered")
    assert PRIVATE not in str(caught.value) and caught.value.__context__ is None
    if failure != "popen":
        fake_process.process.wait.assert_called_once_with(timeout=support.STOP_SECONDS)
        assert fake_process.process.stdout.closed


@pytest.mark.parametrize(
    "change",
    [
        {"drivername": "postgresql"},
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"database": SOURCE_NAME},
        {"database": "laicai_local_20261020"},
        {"query": {"service": "foreign"}},
        {"password": ""},
    ],
)
def test_restore_endpoint_cannot_be_relabelled_or_redirected(lease, manifest, change):
    endpoint = make_url(lease.settings.require_database_url()).set(**change)
    settings = lease.settings.model_copy(
        update={"database_url": SecretStr(endpoint.render_as_string(hide_password=False))}
    )
    environment = lease.environment.copy()
    environment["LAICAI_DATABASE_URL"] = environment["LAICAI_TEST_DATABASE_URL"] = (
        settings.require_database_url()
    )
    with pytest.raises(support.WorkerProcessError, match="ENVIRONMENT_INVALID"):
        support.checked_child_environment(
            replace(lease, settings=settings, environment=environment), manifest.path
        )
    restore_db.psycopg.connect.assert_not_called()


@pytest.mark.parametrize(
    "field,value",
    [
        ("owner", "postgres"),
        ("marker", "foreign"),
        ("schema_revision", "0033_stock_profiles"),
        ("table_count", True),
        ("trigger_count", False),
        ("trigger_hash", "invalid"),
    ],
)
def test_source_identity_has_its_own_closed_shape(launch, fake_process, field, value):
    launch.value["source_identity"][field] = value
    raw = json.dumps(launch.value).encode()
    launch.manifest.write_bytes(raw)
    launch.environment[support.MANIFEST_HASH] = hashlib.sha256(raw).hexdigest()
    with pytest.raises(support.WorkerProcessError, match="LAUNCH_INVALID"):
        support._checked_launch(launch.command, launch.environment, 1050)
    fake_process.popen.assert_not_called()


@pytest.mark.parametrize("kind", ["read", "oversized_block", "nonbytes", "write"])
def test_reader_failures_never_escape_foreign_errors(launch, fake_process, monkeypatch, kind):
    if kind == "read":
        fake_process.process.stdout.read1 = Mock(side_effect=RuntimeError(PRIVATE))
    elif kind in {"oversized_block", "nonbytes"}:
        fake_process.process.stdout.read1 = Mock(
            return_value=b"x" * (support.READ_BYTES + 1) if kind == "oversized_block" else PRIVATE
        )
    else:
        original = support.OwnedWorker._read_log

        def read_log(child):
            child._logfile.write = Mock(side_effect=RuntimeError(PRIVATE))
            original(child)

        # Preserve the Thread mock's synchronous reader dispatch name.
        read_log.__name__ = "_read_log"
        monkeypatch.setattr(support.OwnedWorker, "_read_log", read_log)
    with pytest.raises(support.WorkerProcessError, match="LOG_FAILED") as caught:
        with support.owned_worker(launch.command, launch.environment, launch.logfile, 1050):
            pytest.fail("entered")
    assert PRIVATE not in str(caught.value) and caught.value.__context__ is None
    assert fake_process.process.stdout.closed
    fake_process.process.wait.assert_called_once()


def test_repeated_unknown_stop_cannot_clear_or_retry_failure(launch, fake_process):
    fake_process.process.wait.side_effect = subprocess.TimeoutExpired(PRIVATE, 5)
    with pytest.raises(support.WorkerProcessError, match="CLEANUP_UNCONFIRMED"):
        with support.owned_worker(
            launch.command, launch.environment, launch.logfile, 1050
        ) as child:
            for _ in range(2):
                with pytest.raises(support.WorkerProcessError, match="CLEANUP_UNCONFIRMED"):
                    child.stop()
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()
