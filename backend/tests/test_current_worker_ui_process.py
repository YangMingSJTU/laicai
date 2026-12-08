"""Pure mocked fixed API launcher checks; no sockets, Popen, DB or Worker IO."""

import hashlib
import io
import json
import runpy
import subprocess
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import current_worker_process_support as worker_support
import current_worker_ui_process as support
import pytest
from process_database_support import ProcessDatabaseLease, RedactedEnvironment
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform.config import Settings

SENTINEL = "synthetic-private-api-sentinel"
NAME = "laicai_test_process_" + "a" * 32
STRATEGY_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"
BENCHMARK_ID = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"


@pytest.fixture(autouse=True)
def no_real_resources(monkeypatch):
    monkeypatch.setattr(support.subprocess, "Popen", Mock(side_effect=AssertionError("real Popen")))
    monkeypatch.setattr(support.socket, "socket", Mock(side_effect=AssertionError("real socket")))


@pytest.fixture
def opted_in(monkeypatch):
    for key in support.FLAGS:
        monkeypatch.setenv(key, "1")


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
def manifest(tmp_path):
    now = datetime.now(UTC)
    value = {
        "contract": "current-worker-ui/v1",
        "schema_revision": "0048_stock_share_evidence",
        "created_at": now.isoformat(),
        "api_origin": "http://127.0.0.1:8043",
        "identity": {
            "database": NAME,
            "oid": 123,
            "owner": "laicai",
            "marker": "laicai-process-smoke-owner:" + "b" * 32,
            "schema_revision": "0048_stock_share_evidence",
            "table_count": 72,
            "trigger_count": 1,
            "trigger_hash": "c" * 64,
        },
        "fixture": {
            "contract": "current-worker-valuation-fixture/v1",
            "schema_revision": "0048_stock_share_evidence",
            "database": NAME,
            "dividend": {
                "strategy_account_id": STRATEGY_ID,
                "benchmark_account_id": BENCHMARK_ID,
                "pair_id": "5" * 64,
            },
            "variant": "priced",
            "context_hash": "d" * 64,
            "valuation": {
                "supplied": {},
                "registry": [],
                "price_publication": dict.fromkeys(
                    ("snapshot_id", "bar_id", "observation_id"), "e" * 64
                ),
            },
        },
        "worker_started_after": (now - timedelta(seconds=2)).isoformat(),
        "final_snapshot_hash": "f" * 64,
        "assets": {"index.html": "1" * 64, "assets/index-fixture.js": "2" * 64},
        "expected": {
            "strategy_account_id": STRATEGY_ID,
            "benchmark_account_id": BENCHMARK_ID,
            "pair_id": "5" * 64,
            "current": {
                "valuation_report_ids": {"strategy": "6" * 64, "benchmark": "7" * 64},
                "comparison_report_id": "8" * 64,
                "watermarks": {"strategy": 3, "benchmark": 4},
            },
            "export_hashes": {
                name: {"json": "9" * 64, "csv": "a" * 64} for name in ("strategy", "comparison")
            },
        },
        "financial_environment": {"hash": "financial"},
        "valuation_environment": {"hash": "valuation"},
        "comparison_environment": {"hash": "comparison"},
    }
    path = tmp_path / "ui-manifest.json"

    def save(raw=None):
        path.write_bytes(json.dumps(value).encode() if raw is None else raw)
        return hashlib.sha256(path.read_bytes()).hexdigest()

    save()
    return SimpleNamespace(path=path, value=value, save=save, logfile=tmp_path / "ui-api.log")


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
    base.write_bytes(b"not executable; mock-only")
    launcher = prefix / "python.exe"
    launcher.write_bytes(b"not executable; mock-only")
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
def fake_process(monkeypatch, opted_in):
    process = SimpleNamespace(pid=24680, returncode=None, stdout=io.BytesIO(b"safe event\n"))
    process.poll = Mock(side_effect=lambda: process.returncode)

    def terminate():
        process.returncode = -15

    process.terminate = Mock(side_effect=terminate)
    process.wait = Mock(side_effect=lambda **_: process.returncode)
    popen = Mock(return_value=process)
    monkeypatch.setattr(support.subprocess, "Popen", popen)
    probe = MagicMock()
    probe.__enter__.return_value = probe
    monkeypatch.setattr(support.socket, "socket", Mock(return_value=probe))
    threads = []

    class Thread:
        def __init__(self, *, target, daemon):
            self.target, self.daemon = target, daemon
            self.alive, self.start_failure = False, False
            self.joins = []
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

    monkeypatch.setattr(worker_support.threading, "Thread", Thread)
    return SimpleNamespace(process=process, popen=popen, probe=probe, threads=threads)


@pytest.mark.parametrize("flag", support.FLAGS)
def test_all_three_explicit_flags_before_socket_or_process(
    monkeypatch, lease, manifest, opted_in, flag
):
    monkeypatch.delenv(flag)
    with pytest.raises(support.ApiProcessError, match="OPT_IN_REQUIRED"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    support.socket.socket.assert_not_called()
    support.subprocess.Popen.assert_not_called()
    assert not manifest.logfile.exists()


@pytest.mark.parametrize("timeout", [True, 0, -1, 900.1, float("nan"), float("inf"), "900", None])
def test_only_finite_api_lifetime_at_most_900(lease, manifest, opted_in, timeout):
    with pytest.raises(support.ApiProcessError, match="TIMEOUT_INVALID"):
        with support.owned_api(lease, manifest.path, timeout=timeout):
            pytest.fail("entered")
    support.socket.socket.assert_not_called()
    support.subprocess.Popen.assert_not_called()


def test_api_has_its_own_lifetime_not_worker_maximum(lease, manifest, runtime, fake_process):
    assert worker_support.MAX_SECONDS == 120
    with support.owned_api(lease, manifest.path) as child:
        child.check()
        assert child.pid == 24680
        assert SENTINEL not in repr(child)
    fake_process.process.terminate.assert_called_once_with()
    fake_process.process.wait.assert_called_once_with(timeout=worker_support.STOP_SECONDS)
    assert manifest.logfile.read_bytes() == b"safe event\n"
    assert all(0 <= value <= 5 for thread in fake_process.threads for value in thread.joins)
    assert worker_support.MAX_SECONDS == 120


def test_spawn_is_direct_fixed_api_no_argv_credentials_or_module_selector(
    lease, manifest, runtime, fake_process
):
    with support.owned_api(lease, manifest.path):
        pass
    args, kwargs = fake_process.popen.call_args
    command = args[0]
    assert command == support.direct_python_command(manifest.path)
    assert command[:7] == [str(runtime.base), "-I", "-S", "-X", "utf8", "-c", support.BOOTSTRAP]
    assert command[7:] == [
        str(runtime.packages),
        str(runtime.root / "src"),
        str(runtime.root / "tests"),
        str(manifest.path),
    ]
    assert "--ui-manifest" in support.BOOTSTRAP and "--worker-fixture" not in support.BOOTSTRAP
    assert "current_worker_ui_preview" in support.BOOTSTRAP
    assert "addsitedir" not in support.BOOTSTRAP and "import site" not in support.BOOTSTRAP
    assert SENTINEL not in repr(command)
    assert kwargs["cwd"] == runtime.root
    assert kwargs["stdin"] == subprocess.DEVNULL
    assert kwargs["stdout"] == subprocess.PIPE and kwargs["stderr"] == subprocess.STDOUT
    assert kwargs["creationflags"] == (
        subprocess.CREATE_NO_WINDOW if support.sys.platform == "win32" else 0
    )
    assert type(kwargs["env"]) is RedactedEnvironment
    assert SENTINEL not in repr(kwargs["env"])
    assert all(kwargs["env"][key] == "1" for key in support.FLAGS)
    assert kwargs["env"][support.UI_MANIFEST_SHA] == manifest.save()


def test_environment_is_minimal_and_ignores_unrelated_parent_secrets(lease, manifest):
    lease.environment.update(PRIVATE_TOKEN=SENTINEL, PATH=SENTINEL, SYSTEMROOT="C:\\Windows")
    lease.environment[support.QUERY_GATE] = "1"
    value = support._environment(lease, manifest.save())
    assert type(value) is RedactedEnvironment
    assert SENTINEL not in repr(value) + str(value) + repr(value.copy())
    assert "PRIVATE_TOKEN" not in value and "PATH" not in value
    assert value["SYSTEMROOT"] == "C:\\Windows"
    assert all(value[key] == "0" for key in support.GATES)
    assert value[support.QUERY_GATE] == "0"
    assert value["LAICAI_DATABASE_URL"] == value["LAICAI_TEST_DATABASE_URL"]
    assert "PRIVATE_TOKEN" in lease.environment


@pytest.mark.parametrize(
    "key",
    [
        "PGHOST",
        "PGPASSWORD",
        "PGSERVICEFILE",
        "https_proxy",
        "ALL_PROXY",
        "PYTHONPATH",
        "PYTHONHOME",
        "PYTHONSTARTUP",
        "LAICAI_STATIC_DIR",
    ],
)
def test_override_environment_cannot_reach_child(lease, manifest, key):
    lease.environment[key] = SENTINEL
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID") as caught:
        support._environment(lease, manifest.save())
    assert caught.value.__context__ is None


@pytest.mark.parametrize("gate", support.SETTING_GATES)
def test_every_source_setting_must_be_explicitly_false(lease, manifest, gate):
    lease = replace(lease, settings=lease.settings.model_copy(update={gate: True}))
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID"):
        support._environment(lease, manifest.save())


@pytest.mark.parametrize("gate", support.GATES)
@pytest.mark.parametrize("value", [None, "1", "false"])
def test_every_source_env_gate_must_be_exact_zero(lease, manifest, gate, value):
    if value is None:
        lease.environment.pop(gate)
    else:
        lease.environment[gate] = value
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID"):
        support._environment(lease, manifest.save())


@pytest.mark.parametrize(
    "change",
    [
        {"host": "localhost"},
        {"host": "192.0.2.1"},
        {"port": 5432},
        {"username": "postgres"},
        {"database": "laicai_local_20261020"},
        {"query": {"service": "foreign"}},
        {"password": ""},
    ],
)
def test_exact_loopback_owned_test_role_required(lease, manifest, change):
    url = make_url(lease.settings.require_database_url()).set(**change)
    lease = replace(
        lease,
        settings=lease.settings.model_copy(
            update={"database_url": SecretStr(url.render_as_string(hide_password=False))}
        ),
    )
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID"):
        support._environment(lease, manifest.save())


@pytest.mark.parametrize("fault", ["static", "plain_environment", "wrong_url", "wrong_name"])
def test_lease_shape_and_both_urls_are_bound(lease, manifest, fault):
    if fault == "static":
        lease = replace(
            lease, settings=lease.settings.model_copy(update={"static_dir": "untrusted"})
        )
    elif fault == "plain_environment":
        lease = replace(lease, environment=dict(lease.environment))
    elif fault == "wrong_name":
        lease = replace(lease, name="laicai_test_restore_" + "b" * 32)
    else:
        lease.environment["LAICAI_TEST_DATABASE_URL"] += "foreign"
    with pytest.raises(support.ApiProcessError, match="ENVIRONMENT_INVALID"):
        support._environment(lease, manifest.save())


@pytest.mark.parametrize("fault", ["prefix", "base_prefix", "launcher", "packages"])
def test_no_pythonpath_or_venv_launcher_fallback(monkeypatch, manifest, runtime, fault):
    if fault == "prefix":
        monkeypatch.setattr(support.sys, "prefix", str(runtime.base.parent))
    elif fault == "base_prefix":
        monkeypatch.setattr(support.sys, "base_prefix", str(runtime.prefix))
    elif fault == "launcher":
        monkeypatch.setattr(support.sys, "_base_executable", str(runtime.launcher))
    else:
        monkeypatch.setattr(support.sysconfig, "get_path", lambda _: str(runtime.root / "src"))
    with pytest.raises(support.ApiProcessError, match="INTERPRETER_INVALID"):
        support.direct_python_command(manifest.path)


@pytest.mark.parametrize(
    "fault",
    ["relative", "old_leaf", "absent", "empty", "oversize", "unc", "parent", "symlink", "junction"],
)
def test_only_new_bounded_regular_ui_manifest_path(monkeypatch, manifest, fault):
    path = manifest.path
    if fault == "relative":
        path = Path("ui-manifest.json")
    elif fault == "old_leaf":
        path = path.with_name("manifest.json")
        path.write_bytes(b"{}")
    elif fault == "absent":
        path = path.parent / "absent" / path.name
    elif fault == "empty":
        path.write_bytes(b"")
    elif fault == "oversize":
        path.write_bytes(b"x" * (support.MAX_MANIFEST_BYTES + 1))
    elif fault == "unc":
        path = Path("//server/share/ui-manifest.json")
    elif fault == "parent":
        path = path.parent / ".." / path.parent.name / path.name
    else:
        method = "is_symlink" if fault == "symlink" else "is_junction"
        original = getattr(Path, method)
        monkeypatch.setattr(Path, method, lambda item: item == path.parent or original(item))
    with pytest.raises(support.ApiProcessError, match="PATH_INVALID"):
        support.direct_python_command(path)


@pytest.mark.parametrize(
    "fault",
    [
        "old_contract",
        "extra",
        "missing",
        "port",
        "head",
        "missing_variant",
        "foreign_database",
        "bool_oid",
        "bool_count",
        "bool_mark",
        "mark_zero",
        "unknown_current",
        "exports",
        "assets_path",
        "asset_hash",
        "naive",
        "future",
        "publication",
        "fixture_contract",
    ],
)
def test_strict_ui_manifest_is_not_old_worker_or_arbitrary_entry(
    lease, manifest, runtime, fake_process, fault
):
    value = manifest.value
    if fault == "old_contract":
        value["contract"] = "current-worker-valuation/v1"
    elif fault == "extra":
        value["module"] = "http.server"
    elif fault == "missing":
        value.pop("assets")
    elif fault == "port":
        value["api_origin"] = "http://127.0.0.1:8000"
    elif fault == "head":
        value["schema_revision"] = "0033_stock_profiles"
    elif fault == "missing_variant":
        value["fixture"]["variant"] = "missing"
    elif fault == "foreign_database":
        value["identity"]["database"] = "laicai_local_20261020"
    elif fault == "bool_oid":
        value["identity"]["oid"] = True
    elif fault == "bool_count":
        value["identity"]["trigger_count"] = True
    elif fault == "bool_mark":
        value["expected"]["current"]["watermarks"]["strategy"] = True
    elif fault == "mark_zero":
        value["expected"]["current"]["watermarks"]["strategy"] = 0
    elif fault == "unknown_current":
        value["expected"]["current"]["revision"] = 42
    elif fault == "exports":
        value["expected"]["export_hashes"]["strategy"]["xlsx"] = "a" * 64
    elif fault == "assets_path":
        value["assets"] = {"../arbitrary.js": "a" * 64}
    elif fault == "asset_hash":
        value["assets"]["index.html"] = "not-a-hash"
    elif fault == "naive":
        value["created_at"] = "2026-10-20T00:00:00"
    elif fault == "future":
        value["created_at"] = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    elif fault == "fixture_contract":
        value["fixture"]["contract"] = "current-worker-dividend-fixture/v1"
    else:
        value["fixture"]["valuation"]["price_publication"] = None
    manifest.save()
    with pytest.raises(support.ApiProcessError, match="MANIFEST_INVALID"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    assert not manifest.logfile.exists()


@pytest.mark.parametrize(
    "fault",
    [
        "account-hash",
        "uppercase-uuid",
        "compact-uuid",
        "foreign-strategy",
        "foreign-benchmark",
        "foreign-pair",
        "fixture-strategy",
        "fixture-benchmark",
        "fixture-pair",
        "same-account",
        "missing-original-id",
        "pair-uuid",
    ],
)
def test_original_canonical_account_uuids_and_pair_hash_are_exactly_bound(
    lease, manifest, runtime, fake_process, fault
):
    expected, original = manifest.value["expected"], manifest.value["fixture"]["dividend"]
    if fault == "account-hash":
        expected["strategy_account_id"] = original["strategy_account_id"] = "3" * 64
    elif fault == "uppercase-uuid":
        expected["strategy_account_id"] = original["strategy_account_id"] = STRATEGY_ID.upper()
    elif fault == "compact-uuid":
        expected["strategy_account_id"] = original["strategy_account_id"] = STRATEGY_ID.replace(
            "-", ""
        )
    elif fault.startswith("foreign-"):
        key = {
            "foreign-strategy": "strategy_account_id",
            "foreign-benchmark": "benchmark_account_id",
            "foreign-pair": "pair_id",
        }[fault]
        expected[key] = "c" * 64 if key == "pair_id" else "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    elif fault.startswith("fixture-"):
        key = {
            "fixture-strategy": "strategy_account_id",
            "fixture-benchmark": "benchmark_account_id",
            "fixture-pair": "pair_id",
        }[fault]
        original[key] = "c" * 64 if key == "pair_id" else "cccccccc-cccc-4ccc-8ccc-cccccccccccc"
    elif fault == "same-account":
        expected["benchmark_account_id"] = original["benchmark_account_id"] = STRATEGY_ID
    elif fault == "missing-original-id":
        original.pop("strategy_account_id")
    else:
        expected["pair_id"] = original["pair_id"] = STRATEGY_ID
    manifest.save()
    with pytest.raises(support.ApiProcessError, match="MANIFEST_INVALID"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    assert not manifest.logfile.exists()


@pytest.mark.parametrize(
    "raw",
    [b'{"contract":1,"contract":2}', b'{"a":NaN}', b"\xff", b"not-json"],
    ids=["duplicate", "nonfinite", "utf8", "malformed"],
)
def test_bad_json_is_closed_before_socket_or_process(lease, manifest, opted_in, raw):
    manifest.save(raw)
    with pytest.raises(support.ApiProcessError, match="MANIFEST_INVALID"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    support.socket.socket.assert_not_called()
    support.subprocess.Popen.assert_not_called()


def test_port_is_only_fixed_bind_probe_and_occupant_is_untouched(
    lease, manifest, runtime, fake_process
):
    fake_process.probe.bind.side_effect = OSError(SENTINEL)
    with pytest.raises(support.ApiProcessError, match="PORT_NOT_FREE"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.probe.bind.assert_called_once_with(("127.0.0.1", 8043))
    fake_process.probe.__exit__.assert_called_once()
    fake_process.popen.assert_not_called()
    assert not manifest.logfile.exists()


def test_existing_log_not_overwritten(lease, manifest, runtime, fake_process):
    manifest.logfile.write_bytes(b"previous evidence")
    with pytest.raises(support.ApiProcessError, match="PATH_INVALID"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    assert manifest.logfile.read_bytes() == b"previous evidence"
    fake_process.popen.assert_not_called()


def test_spawn_failure_is_static_and_log_closed(lease, manifest, runtime, fake_process):
    fake_process.popen.side_effect = RuntimeError(SENTINEL)
    with pytest.raises(support.ApiProcessError, match="START_FAILED") as caught:
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    assert SENTINEL not in str(caught.value) and caught.value.__context__ is None
    manifest.logfile.rename(manifest.logfile.with_suffix(".closed"))


def test_log_open_failure_never_starts_child(lease, manifest, runtime, fake_process, monkeypatch):
    original = Path.open

    def opening(path, *args, **kwargs):
        if path == manifest.logfile:
            raise OSError(SENTINEL)
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", opening)
    with pytest.raises(support.ApiProcessError, match="LOG_OPEN_FAILED") as caught:
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.popen.assert_not_called()
    assert caught.value.__context__ is None and SENTINEL not in str(caught.value)


@pytest.mark.parametrize("failed_cleanup", [False, True])
@pytest.mark.parametrize("constructor", ["OwnedWorker", "ApiChild"])
def test_all_post_spawn_construction_is_inside_owned_cleanup_boundary(
    lease, manifest, runtime, fake_process, monkeypatch, constructor, failed_cleanup
):
    monkeypatch.setattr(support, constructor, Mock(side_effect=RuntimeError(SENTINEL)))
    if failed_cleanup:
        fake_process.process.wait.side_effect = subprocess.TimeoutExpired("synthetic", 5)
    with pytest.raises(
        support.ApiProcessError, match="EXIT_UNCONFIRMED" if failed_cleanup else "START_FAILED"
    ) as caught:
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.process.terminate.assert_called_once_with()
    fake_process.process.wait.assert_called_once_with(timeout=5)
    assert fake_process.process.stdout.closed
    assert caught.value.__context__ is None and SENTINEL not in str(caught.value)


@pytest.mark.parametrize("which", ["reader", "watchdog"])
def test_thread_start_failure_still_reaps_direct_api(
    lease, manifest, runtime, fake_process, monkeypatch, which
):
    original = support.OwnedWorker.start

    def start(owned):
        (owned._reader if which == "reader" else owned._watchdog).start_failure = True
        original(owned)

    monkeypatch.setattr(support.OwnedWorker, "start", start)
    with pytest.raises(support.ApiProcessError, match="START_FAILED"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.process.wait.assert_called_once()
    assert fake_process.process.stdout.closed


@pytest.mark.parametrize("extra", [0, 1, 65536])
def test_reused_reader_keeps_original_one_mib_output_cap(
    lease, manifest, runtime, fake_process, extra
):
    fake_process.process.stdout = io.BytesIO(b"a" * (worker_support.MAX_LOG_BYTES + extra))
    if extra:
        with pytest.raises(support.ApiProcessError, match="LOG_LIMIT"):
            with support.owned_api(lease, manifest.path):
                pytest.fail("entered")
    else:
        with support.owned_api(lease, manifest.path):
            pass
    assert manifest.logfile.stat().st_size == 1024 * 1024
    fake_process.process.wait.assert_called_once()


def test_reader_failure_stops_and_redacts(lease, manifest, runtime, fake_process):
    fake_process.process.stdout = Mock(read1=Mock(side_effect=RuntimeError(SENTINEL)))
    with pytest.raises(support.ApiProcessError, match="LOG_FAILED") as caught:
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.process.wait.assert_called_once()
    assert caught.value.__context__ is None and SENTINEL not in str(caught.value)


@pytest.mark.parametrize("fault", ["write", "short_write", "flush"])
def test_log_sink_failure_is_closed_and_reaps(
    lease, manifest, runtime, fake_process, monkeypatch, fault
):
    original = Path.open
    sink = Mock()
    sink.write.side_effect = OSError(SENTINEL) if fault == "write" else None
    sink.write.return_value = 0 if fault == "short_write" else len(b"safe event\n")
    if fault == "flush":
        sink.flush.side_effect = OSError(SENTINEL)
    monkeypatch.setattr(
        Path,
        "open",
        lambda path, *args, **kwargs: (
            sink if path == manifest.logfile else original(path, *args, **kwargs)
        ),
    )
    with pytest.raises(support.ApiProcessError, match="LOG_FAILED"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.process.wait.assert_called_once()
    sink.close.assert_called_once()


@pytest.mark.parametrize("pid", [True, 0, -1, 2**32, "24680"])
def test_invalid_pid_is_not_exposed_as_owned_identity(lease, manifest, runtime, fake_process, pid):
    fake_process.process.pid = pid
    with pytest.raises(support.ApiProcessError, match="EXIT_UNCONFIRMED"):
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    fake_process.process.wait.assert_called_once()


def test_unexpected_api_exit_even_zero_is_failure_but_reaped(
    lease, manifest, runtime, fake_process
):
    fake_process.process.returncode = 0
    with pytest.raises(support.ApiProcessError, match="API_EXITED") as caught:
        with support.owned_api(lease, manifest.path):
            pytest.fail("entered")
    assert caught.value.code not in support.PRESERVE_ERRORS
    fake_process.process.terminate.assert_not_called()
    fake_process.process.wait.assert_called_once()


def test_poll_unknown_is_preserved_when_reap_cannot_confirm(lease, manifest, runtime, fake_process):
    with pytest.raises(support.ApiProcessError, match="EXIT_UNCONFIRMED"):
        with support.owned_api(lease, manifest.path) as child:
            fake_process.process.poll.side_effect = RuntimeError(SENTINEL)
            with pytest.raises(support.ApiProcessError, match="PROCESS_CHECK_FAILED") as caught:
                child.check()
            assert caught.value.__context__ is None


@pytest.mark.parametrize(
    "error",
    [RuntimeError(SENTINEL), worker_support.WorkerProcessError("CURRENT_WORKER_BODY_FAILED")],
    ids=["unknown", "invalid-stop-code"],
)
def test_unknown_stop_never_masquerades_as_confirmed_body_failure(
    lease, manifest, runtime, fake_process, monkeypatch, error
):
    original = support.OwnedWorker.stop

    def stopped(owned):
        original(owned)
        raise error

    monkeypatch.setattr(support.OwnedWorker, "stop", stopped)
    with pytest.raises(support.ApiProcessError, match="EXIT_UNCONFIRMED") as caught:
        with support.owned_api(lease, manifest.path):
            raise RuntimeError(SENTINEL)
    assert caught.value.code in support.PRESERVE_ERRORS and caught.value.__context__ is None
    fake_process.process.wait.assert_called_once()


@pytest.mark.parametrize("fault", ["terminate", "wait", "wait_timeout", "reader_alive", "join"])
def test_unknown_cleanup_retains_code_and_never_kills_other_processes(
    lease, manifest, runtime, fake_process, fault
):
    if fault == "terminate":
        fake_process.process.terminate.side_effect = RuntimeError(SENTINEL)
    elif fault == "wait":
        fake_process.process.wait.side_effect = RuntimeError(SENTINEL)
    elif fault == "wait_timeout":
        fake_process.process.wait.side_effect = subprocess.TimeoutExpired("synthetic", 5)
    with pytest.raises(support.ApiProcessError, match="EXIT_UNCONFIRMED") as caught:
        with support.owned_api(lease, manifest.path):
            if fault == "reader_alive":
                fake_process.threads[0].alive = True
            elif fault == "join":
                fake_process.threads[0].join = Mock(side_effect=RuntimeError(SENTINEL))
    assert caught.value.code in support.PRESERVE_ERRORS
    assert caught.value.__context__ is None and SENTINEL not in str(caught.value)
    assert not hasattr(fake_process.process, "kill")
    assert fake_process.popen.call_count == 1


def test_stop_is_idempotent_and_failed_reap_not_retried(lease, manifest, runtime, fake_process):
    fake_process.process.wait.side_effect = subprocess.TimeoutExpired("synthetic", 5)
    with pytest.raises(support.ApiProcessError, match="EXIT_UNCONFIRMED"):
        with support.owned_api(lease, manifest.path) as child:
            for _ in range(2):
                with pytest.raises(support.ApiProcessError, match="EXIT_UNCONFIRMED"):
                    child.stop()
    fake_process.process.terminate.assert_called_once()
    fake_process.process.wait.assert_called_once()


def test_successful_stop_is_not_repeated_by_context_exit(lease, manifest, runtime, fake_process):
    with support.owned_api(lease, manifest.path) as child:
        child.stop()
        child.stop()
    fake_process.process.wait.assert_called_once()
    fake_process.process.terminate.assert_called_once()


def test_public_port_preflight_uses_no_child(lease, manifest, runtime, fake_process):
    assert support.require_port_free() is None
    fake_process.probe.bind.assert_called_once_with(("127.0.0.1", 8043))
    fake_process.popen.assert_not_called()
    assert not manifest.logfile.exists()


def test_900_deadline_watchdog_retains_fault_without_parent_poll(
    lease, manifest, runtime, fake_process, monkeypatch
):
    now = [10.0]
    monkeypatch.setattr(worker_support.time, "monotonic", lambda: now[0])
    with pytest.raises(support.ApiProcessError, match="TIMEOUT"):
        with support.owned_api(lease, manifest.path) as child:
            owned = child._owned
            assert owned._deadline == 910.0
            now[0] = 910.0
            owned._wake = Mock(wait=Mock(return_value=False))
            owned._watch()
    fake_process.process.wait.assert_called_once()


def test_caller_error_is_redacted_after_confirmed_owned_cleanup(
    lease, manifest, runtime, fake_process
):
    with pytest.raises(support.ApiProcessError, match="BODY_FAILED") as caught:
        with support.owned_api(lease, manifest.path):
            raise RuntimeError(SENTINEL)
    assert caught.value.__context__ is None and SENTINEL not in str(caught.value)
    fake_process.process.wait.assert_called_once()


@pytest.mark.parametrize("exit_value", ["normal", 0, None, 1, SENTINEL, "exception"])
def test_bootstrap_only_fixed_ui_module_and_static_failure(
    monkeypatch, runtime, manifest, capsys, exit_value
):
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
        assert module == "current_worker_ui_preview" and run_name == "__main__"
        assert support.sys.argv == [module, "--ui-manifest", str(manifest.path)]
        assert support.sys.path[:3] == [
            str(runtime.root / "src"),
            str(runtime.root / "tests"),
            str(runtime.packages),
        ]
        if exit_value == "exception":
            raise RuntimeError(SENTINEL)
        if exit_value != "normal":
            raise SystemExit(exit_value)

    dispatched = Mock(side_effect=dispatch)
    monkeypatch.setattr(runpy, "run_module", dispatched)
    if exit_value == "normal":
        exec(support.BOOTSTRAP, {})
    else:
        with pytest.raises(SystemExit) as caught:
            exec(support.BOOTSTRAP, {})
        assert caught.value.code == (0 if exit_value in (0, None) else 1)
    configured.assert_called_once_with()
    dispatched.assert_called_once()
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err == (
        "" if exit_value in ("normal", 0, None) else "CURRENT_UI_API_CHILD_FAILED\n"
    )
    assert SENTINEL not in captured.out + captured.err
