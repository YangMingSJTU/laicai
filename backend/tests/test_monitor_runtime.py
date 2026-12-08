"""Profile and original-run control boundaries; no PG, service or task is started."""

import base64
import hashlib
import os
import sys
from types import SimpleNamespace

import pytest

from laicai.market import monitor_runtime as runtime
from laicai.market import monitor_runtime_host as host
from laicai.platform import local_control as control

SID = "S-1-5-21-100-200-300-1001"
PASSWORD = "TEST_PRIVATE_MONITOR_PASSWORD"


@pytest.fixture
def case(tmp_path, monkeypatch):
    root = tmp_path / ("a" * 32)
    root.mkdir()
    data, binary, static = root / "data", tmp_path / "bin", tmp_path / "site"
    for directory in (data, binary, static / "assets"):
        directory.mkdir(parents=True)
    (data / "pg_tblspc").mkdir()
    for name in runtime.PG_FILES:
        (binary / name).write_bytes(b"TEST isolated executable")
    for name in runtime.CONFIG_FILES:
        (data / name).write_text("# TEST configuration\n", encoding="utf-8")
    (static / "index.html").write_text('<script src="/assets/main.js"></script>')
    (static / "assets/main.js").write_text("document.title='local';")
    bootstrap = {
        "contract": runtime.BOOTSTRAP,
        "profile_id": root.name,
        "owner_sid": SID,
        "repo": str(control.REPO),
        "created_at": control.now(),
        "data_dir": str(data),
        "pg_bin": str(binary),
        "pg_port": 15434,
        "local_port": 8062,
        "public_port": 8060,
        "identity": {
            "database": "laicai_test_monitor_" + "b" * 12,
            "oid": 50000,
            "owner": "laicai_test_monitor_owner",
            "owner_oid": 50001,
            "marker": "laicai-monitor-profile:" + root.name,
            "system_identifier": "7500000000000000001",
        },
        "creation": {
            "initdb_exit_code": 0,
            "migration_exit_code": 0,
            "schema_revision": runtime.REVISION,
        },
    }

    def write(path, value):
        raw = control.encode(value)
        with path.open("xb") as stream:
            stream.write(raw)
        return hashlib.sha256(raw).hexdigest()

    def private(path, *, create=False):
        if create:
            path.mkdir()
        assert path.is_dir()
        return path

    monkeypatch.setattr(control, "_write", write)
    monkeypatch.setattr(control, "_private", private)
    monkeypatch.setattr(runtime.windows, "current_sid", lambda: SID)
    monkeypatch.setattr(
        runtime.windows, "protect", lambda value: b"TEST_DPAPI:" + base64.b64encode(value)
    )
    monkeypatch.setattr(
        runtime.windows,
        "unprotect",
        lambda value: base64.b64decode(value.removeprefix(b"TEST_DPAPI:")),
    )
    from laicai.platform import runtime_identity

    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda: "c" * 64)
    observed = []
    inspect = runtime.inspect_database
    monkeypatch.setattr(runtime, "inspect_database", lambda raw, boot: observed.append((raw, boot)))
    raw = (
        "postgresql+psycopg://laicai_test_monitor_owner:"
        + PASSWORD
        + "@127.0.0.1:15434/"
        + bootstrap["identity"]["database"]
    )
    monkeypatch.setenv("LAICAI_MONITOR_DATABASE_URL", raw)
    write(root / "bootstrap.json", bootstrap)
    return SimpleNamespace(
        root=root,
        data=data,
        binary=binary,
        static=static,
        bootstrap=bootstrap,
        raw=raw,
        observed=observed,
        inspect=inspect,
        write=write,
        private=private,
    )


def replace_json(path, value):
    path.write_bytes(control.encode(value))


def test_init_binds_exact_new_target_and_persists_only_protected_credentials(case):
    original = (case.root / "bootstrap.json").read_bytes()
    document = runtime.initialize(case.root, case.static)
    assert case.observed == [(case.raw, case.bootstrap)]
    assert (case.root / "bootstrap.json").read_bytes() == original
    for name in ("bootstrap.json", "profile.json", "secret.json"):
        assert PASSWORD not in (case.root / name).read_text()
    assert runtime.load_secret(case.root, case.bootstrap) == case.raw
    assert runtime.load_profile(case.root)[1] == document
    with pytest.raises(runtime.RuntimeRejected):
        runtime.initialize(case.root, case.static)


@pytest.mark.parametrize("changed", ["marker", "data", "schema", "sid", "port", "boolean_exit"])
def test_bootstrap_never_adopts_other_targets_or_unknown_creation(case, changed):
    value = case.bootstrap
    if changed == "marker":
        value["identity"]["marker"] = "other-owned-database"
    elif changed == "data":
        value["data_dir"] = str(case.root.parent / "retained")
    elif changed == "schema":
        value["creation"]["schema_revision"] = "0047_calendar_receipts"
    elif changed == "sid":
        value["owner_sid"] = SID + "1"
    elif changed == "port":
        value["public_port"] = value["local_port"]
    else:
        value["creation"]["initdb_exit_code"] = False
    replace_json(case.root / "bootstrap.json", value)
    with pytest.raises((runtime.RuntimeRejected, control.ControlError)):
        runtime.initialize(case.root, case.static)
    assert not case.observed and not (case.root / "secret.json").exists()


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://other:x@127.0.0.1:15434/laicai_test_monitor_bbbbbbbbbbbb",
        "postgresql+psycopg://laicai_test_monitor_owner:x@localhost:15434/laicai_test_monitor_bbbbbbbbbbbb",
        "postgresql+psycopg://laicai_test_monitor_owner:x@127.0.0.1:15433/laicai_test_monitor_bbbbbbbbbbbb",
        "postgresql+psycopg://laicai_test_monitor_owner:x@127.0.0.1:15434/postgres",
        "postgresql+psycopg://laicai_test_monitor_owner:x@127.0.0.1:15434/laicai_test_monitor_bbbbbbbbbbbb?hostaddr=127.0.0.1",
    ],
)
def test_init_rejects_retargeting_without_sql_or_dpapi(case, monkeypatch, url):
    monkeypatch.setenv("LAICAI_MONITOR_DATABASE_URL", url)
    with pytest.raises(runtime.RuntimeRejected):
        runtime.initialize(case.root, case.static)
    assert not case.observed and not (case.root / "secret.json").exists()


@pytest.mark.parametrize("change", ["static", "source", "pg_config", "bootstrap"])
def test_current_startup_seals_reject_changed_inputs(case, monkeypatch, change):
    runtime.initialize(case.root, case.static)
    if change == "static":
        (case.static / "assets/main.js").write_text("changed")
    elif change == "source":
        from laicai.platform import runtime_identity

        monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda: "d" * 64)
    elif change == "pg_config":
        (case.data / "postgresql.conf").write_text("include='retained.conf'\n")
    else:
        case.bootstrap["identity"]["oid"] += 1
        replace_json(case.root / "bootstrap.json", case.bootstrap)
    with pytest.raises(runtime.RuntimeRejected):
        runtime.load_profile(case.root)


def test_public_build_and_hardlinked_assets_are_not_local_profile_inputs(case):
    (case.static / "public-monitor-config.json").write_text("{}")
    with pytest.raises(runtime.RuntimeRejected):
        runtime.static_sha(case.static)
    (case.static / "public-monitor-config.json").unlink()
    original = case.static / "assets/main.js"
    os.link(original, case.root / "private-link")
    with pytest.raises(runtime.RuntimeRejected):
        runtime.static_sha(case.static)


def test_public_reader_never_inherits_private_database_source_or_other_gates(case, monkeypatch):
    monkeypatch.setenv("LAICAI_DATABASE_URL", case.raw)
    monkeypatch.setenv("LAICAI_INTRADAY_SOURCE_URL", "http://127.0.0.1:8765/quotes")
    monkeypatch.setenv("LAICAI_MARKET_COLLECTION_ENABLED", "true")
    local, public = host.safe_settings(
        case.raw,
        case.bootstrap,
        {"static_dir": str(case.static), "public_origin": runtime.PAGES_ORIGIN},
    )
    assert local.database_url.get_secret_value() == case.raw
    assert local.intraday_monitor_enabled is True and local.intraday_source_url is None
    assert all(
        value is False
        for name, value in vars(local).items()
        if name.endswith("_enabled") and name != "intraday_monitor_enabled"
    )
    assert public.database_url is None and public.intraday_source_url is None
    assert public.intraday_monitor_enabled is False and public.enabled is True


@pytest.mark.parametrize(
    "key", ["PGHOSTADDR", "PGSERVICE", "LAICAI_DATABASE_URL", "LAICAI_INTRADAY_SOURCE_URL"]
)
def test_dedicated_host_rejects_ambient_database_and_application_overrides(monkeypatch, key):
    monkeypatch.setenv(key, "TEST private override")
    with pytest.raises(runtime.RuntimeRejected):
        host.admit_environment()
    assert not any(name.upper().startswith(("PG", "LAICAI_")) for name in host.child_environment())


def test_task_target_is_exact_current_user_without_hard_stop_or_time_limit(case):
    runtime.initialize(case.root, case.static)
    xml = runtime.task_xml(case.root)
    assert "InteractiveToken" in xml and "LeastPrivilege" in xml and "PT0S" in xml
    assert "<AllowHardTerminate>false</AllowHardTerminate>" in xml
    assert "<Hidden>true</Hidden>" in xml and "LogonTrigger" in xml
    assert "laicai.market.monitor_runtime run --root" in xml and PASSWORD not in xml
    assert runtime.matching_task(xml, xml)
    for old, new in (
        ("LeastPrivilege", "HighestAvailable"),
        ("PT0S", "PT72H"),
        ("<Hidden>true", "<Hidden>false"),
        (SID, SID + "1"),
        ("monitor_runtime run", "monitor_runtime stop"),
    ):
        assert not runtime.matching_task(xml.replace(old, new), xml)


def make_run(case, *, launcher=False):
    directory = case.root / "runs" / ("e" * 32)
    directory.mkdir(parents=True)
    (case.root / "running.lock").mkdir()
    machine = {
        "pid": 100,
        "created_at_ticks": 1234567,
        "image": str(case.root / "python.exe"),
        "parent_pid": 99,
    }
    postgres = machine | {
        "pid": 101,
        "created_at_ticks": 1234568,
        "image": str(case.binary / "postgres.exe"),
        "parent_pid": 100,
    }
    launch = {
        "contract": host.LAUNCH,
        "run_id": directory.name,
        "root": str(case.root),
        "owner_sid": SID,
        "profile_sha256": "c" * 64,
        "created_at": control.now(),
        "nonce": "f" * 64,
        "host": machine,
        "launcher": machine | {"pid": 99, "parent_pid": 98} if launcher else None,
        "ports": [8062, 8060, 15434],
    }
    launch_hash = case.write(directory / "launch.json", launch)
    ready = {
        "contract": host.READY,
        "run_id": directory.name,
        "launch_sha256": launch_hash,
        "host": machine,
        "postgres": postgres,
    }
    ready_hash = case.write(directory / "ready.json", ready)
    case.write(
        case.root / "active.json",
        {"contract": host.ACTIVE, "run_id": directory.name, "launch_sha256": launch_hash},
    )
    return directory, launch, launch_hash, ready, ready_hash


@pytest.mark.parametrize("launcher", [False, True])
def test_stop_uses_original_tickets_after_source_profile_and_database_become_unavailable(
    case, monkeypatch, launcher
):
    directory, launch, launch_hash, ready, ready_hash = make_run(case, launcher=launcher)
    closed = []

    class Native:
        def __init__(self, pid):
            self.identity = {100: launch["host"], 101: ready["postgres"], 99: launch["launcher"]}[
                pid
            ]
            self.cleanup_confirmed = False

        def exit_code(self):
            return 259

        def wait(self, deadline):
            request, stop_hash = control._read(directory / "STOP")
            if not (directory / "result.json").exists():
                case.write(
                    directory / "result.json",
                    {
                        "contract": host.RESULT,
                        "status": "stopped",
                        "run_id": directory.name,
                        "launch_sha256": launch_hash,
                        "ready_sha256": ready_hash,
                        "stop_sha256": stop_hash,
                        "host": launch["host"],
                        "launcher": launch["launcher"],
                        "postgres": ready["postgres"],
                        "postgres_exit_code": 0,
                        "apps_drained": True,
                        "recorded_at": control.now(),
                    },
                )
            return 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.cleanup_confirmed = True
            closed.append(self.identity["pid"])

    def listeners(port):
        if (directory / "result.json").exists():
            return set()
        return {101 if port == 15434 else 100}

    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(control, "_listeners", listeners)
    monkeypatch.setattr(
        runtime, "load_profile", lambda *a, **k: pytest.fail("Stop cannot read current profile")
    )
    monkeypatch.setattr(
        runtime, "inspect_database", lambda *a, **k: pytest.fail("Stop cannot query SQL")
    )
    monkeypatch.setattr(
        runtime, "load_secret", lambda *a, **k: pytest.fail("Stop cannot decrypt credentials")
    )
    completed = host.stop(case.root)
    assert completed["handles_closed"] is True and closed == (
        [99, 101, 100] if launcher else [101, 100]
    )
    assert completed["launcher_exit_code"] == (0 if launcher else None)
    assert not (case.root / "active.json").exists()
    assert not (case.root / "running.lock").exists()
    assert (directory / "completed.json").is_file()


@pytest.mark.parametrize("wrong", ["nonce", "host", "postgres", "ready_sha256", "extra"])
def test_wrong_stop_never_acquires_shutdown_authority(case, wrong):
    directory, launch, launch_hash, ready, ready_hash = make_run(case)
    value = host._stop_request(directory, launch, launch_hash, ready, ready_hash)
    value[wrong] = "other"
    with pytest.raises((runtime.RuntimeRejected, control.ControlError)):
        host.admit_stop(value, directory, launch, launch_hash, ready, ready_hash)


def test_lifecycle_proof_requires_both_complete_drains():
    lifecycle = SimpleNamespace(startup_failed=False, shutdown_failed=False, error_occurred=False)
    server = SimpleNamespace(
        started=True,
        force_exit=False,
        lifespan=lifecycle,
        server_state=SimpleNamespace(connections=set(), tasks=set()),
        servers=[],
    )
    application = SimpleNamespace(
        state=SimpleNamespace(
            local_shutdown_state={"monitor_drained": True, "engine_cleanup_confirmed": True},
            public_engine_cleanup_confirmed=True,
        )
    )
    assert host.lifecycle_clean(server, application, public=False)
    assert host.lifecycle_clean(server, application, public=True)
    application.state.local_shutdown_state["monitor_drained"] = False
    assert not host.lifecycle_clean(server, application, public=False)
    application.state.public_engine_cleanup_confirmed = False
    assert not host.lifecycle_clean(server, application, public=True)


@pytest.mark.parametrize(
    "bad", [None, "system", "role", "directory", "address", "mask_text", "port", "schema"]
)
def test_actual_database_admission_rechecks_complete_original_identity_in_readonly_transaction(
    case, monkeypatch, bad
):
    import psycopg

    identity = case.bootstrap["identity"]
    row = [
        identity[key]
        for key in ("database", "oid", "owner", "owner_oid", "marker", "system_identifier")
    ]
    row += [identity["owner"], identity["owner_oid"], str(case.data), "127.0.0.1", 15434]
    if bad == "system":
        row[5] = "7500000000000000002"
    elif bad == "role":
        row[7] += 1
    elif bad == "directory":
        row[8] = str(case.root.parent / "retained")
    elif bad == "address":
        row[9] = "192.0.2.1"
    elif bad == "mask_text":
        row[9] = "127.0.0.1/32"
    elif bad == "port":
        row[10] = 15433
    calls = []

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            calls.append("transaction_and_connection_exit")

        def execute(self, query):
            calls.append(query)
            observed = row.copy()
            # PostgreSQL's explicit inet->text cast always includes the mask;
            # host(inet) returns the host only. A bare-string mock hid this bug.
            if "inet_server_addr()::text" in query:
                observed[9] = observed[9].split("/", 1)[0] + "/32"
            return SimpleNamespace(
                fetchone=lambda: tuple(observed),
                fetchall=lambda: [
                    (runtime.REVISION if bad != "schema" else "0047_calendar_receipts",)
                ],
            )

    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: Connection())
    if bad is None:
        assert case.inspect(case.raw, case.bootstrap) == identity
    else:
        with pytest.raises(runtime.RuntimeRejected):
            case.inspect(case.raw, case.bootstrap)
    assert calls[0] == "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"
    assert calls[-1] == "transaction_and_connection_exit"
    assert all(item.startswith(("SET TRANSACTION", "SELECT", "transaction_")) for item in calls)


@pytest.mark.parametrize("failure", ["wrong_birth", "timeout", "close_unknown"])
def test_unknown_stop_never_kills_or_publishes_completion_or_releases_ownership(
    case, monkeypatch, failure
):
    directory, launch, launch_hash, ready, ready_hash = make_run(case)

    class Native:
        def __init__(self, pid):
            self.identity = (launch["host"] if pid == 100 else ready["postgres"]).copy()
            if failure == "wrong_birth":
                self.identity["created_at_ticks"] += 1
            self.cleanup_confirmed = False

        def exit_code(self):
            return 259

        def wait(self, deadline):
            if failure == "timeout":
                raise control.ControlError()
            request, stop_hash = control._read(directory / "STOP")
            if not (directory / "result.json").exists():
                case.write(
                    directory / "result.json",
                    {
                        "contract": host.RESULT,
                        "status": "stopped",
                        "run_id": directory.name,
                        "launch_sha256": launch_hash,
                        "ready_sha256": ready_hash,
                        "stop_sha256": stop_hash,
                        "host": launch["host"],
                        "launcher": None,
                        "postgres": ready["postgres"],
                        "postgres_exit_code": 0,
                        "apps_drained": True,
                        "recorded_at": control.now(),
                    },
                )
            return 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            if failure == "close_unknown":
                raise control.ControlError()
            self.cleanup_confirmed = True

    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(
        control,
        "_listeners",
        lambda port: (
            set() if (directory / "result.json").exists() else {101 if port == 15434 else 100}
        ),
    )
    monkeypatch.setattr(
        host.subprocess, "Popen", lambda *a, **k: pytest.fail("Stop cannot spawn or kill")
    )
    with pytest.raises((runtime.RuntimeRejected, control.ControlError)):
        host.stop(case.root)
    assert (case.root / "active.json").exists() and (case.root / "running.lock").exists()
    assert not (directory / "completed.json").exists()
    assert (directory / "STOP").exists() is (failure != "wrong_birth")


@pytest.mark.parametrize("option", ["--public-port", "--pg-port", "--static-dir", "--database-url"])
def test_original_run_and_stop_do_not_accept_current_target_overrides(case, option):
    for operation in ("run", "stop"):
        with pytest.raises(runtime.RuntimeRejected):
            runtime.arguments(
                [operation, "--root", str(case.root), option, "TEST_PRIVATE_OVERRIDE"]
            )


@pytest.mark.parametrize(
    "setting",
    [
        "data_directory",
        "config_file",
        "hba_file",
        "ident_file",
        "external_pid_file",
        "log_directory",
        "archive_library",
        "unix_socket_directories",
        "include",
        "include_dir",
        "include_if_exists",
        "shared_preload_libraries",
        "ssl_passphrase_command",
        "unknown_future_setting",
    ],
)
def test_active_pg_paths_code_hooks_and_unknown_settings_are_rejected_before_start(case, setting):
    (case.data / "postgresql.conf").write_text(setting + "='retained'\n")
    with pytest.raises(runtime.RuntimeRejected):
        runtime.pg_files(case.bootstrap)


def test_postgres_17_11_windows_initdb_active_defaults_are_supported(case):
    # Fixed active lines observed in the first original Windows 17.11 initdb
    # output. No live target, path redirection or server startup is needed.
    defaults = """max_connections = 100 # (change requires restart)
shared_buffers = 128MB # min 128kB
dynamic_shared_memory_type = windows
max_wal_size = 1GB
min_wal_size = 80MB
log_file_mode = 0640 # creation mode for log files
log_timezone = 'Asia/Shanghai'
datestyle = 'iso, mdy'
timezone = 'Asia/Shanghai'
lc_messages = C
lc_monetary = C
lc_numeric = C
lc_time = C
default_text_search_config = 'pg_catalog.english'
"""
    config = case.data / "postgresql.conf"
    config.write_text(defaults, encoding="utf-8")
    sealed = runtime.pg_files(case.bootstrap)
    assert sealed["data/postgresql.conf"] == hashlib.sha256(config.read_bytes()).hexdigest()


def test_pg_hardlinks_tablespaces_and_recovery_inputs_cannot_escape_new_profile(case):
    linked = case.data / "foreign-data"
    os.link(case.data / "pg_hba.conf", linked)
    with pytest.raises(runtime.RuntimeRejected):
        runtime.admit_data_paths(case.data)
    linked.unlink()
    (case.data / "pg_tblspc/foreign").mkdir()
    with pytest.raises(runtime.RuntimeRejected):
        runtime.admit_data_paths(case.data)
    (case.data / "pg_tblspc/foreign").rmdir()
    (case.data / "standby.signal").write_bytes(b"")
    with pytest.raises(runtime.RuntimeRejected):
        runtime.admit_data_paths(case.data)


@pytest.mark.parametrize(
    "line",
    [
        "include_dir 'retained'",
        "include_if_exists 'retained'",
        "host all @retained 127.0.0.1/32 scram-sha-256",
    ],
)
def test_hba_include_files_cannot_read_unbound_authentication_inputs(case, line):
    (case.data / "pg_hba.conf").write_text(line + "\n")
    with pytest.raises(runtime.RuntimeRejected):
        runtime.pg_files(case.bootstrap)


def test_unreadable_pg_subtree_is_not_silently_admitted(case, monkeypatch):
    def denied(*args, onerror, **kwargs):
        onerror(PermissionError("TEST_PRIVATE_PATH"))
        return iter(())

    monkeypatch.setattr(runtime.os, "walk", denied)
    with pytest.raises(runtime.RuntimeRejected):
        runtime.admit_data_paths(case.data)


@pytest.mark.parametrize("drained", [False, True])
def test_startup_failure_retains_unknown_ticket_and_only_stops_pg_after_confirmed_drain(
    case, monkeypatch, drained
):
    runtime.initialize(case.root, case.static)
    monkeypatch.setattr(host, "admit_environment", lambda: None)
    monkeypatch.setattr(host, "verify_offline", lambda _: None)
    monkeypatch.setattr(host, "_RETAINED", [])
    sockets = []
    spawned = []

    class Listener:
        def __init__(self):
            self.closed = False

        def close(self):
            self.closed = True

    def bind(port):
        listener = Listener()
        sockets.append(listener)
        return listener

    monkeypatch.setattr(host, "bind_socket", bind)

    class Native:
        def __init__(self, pid):
            self.identity = {
                "pid": pid,
                "created_at_ticks": 1234567,
                "image": str(case.binary / "postgres.exe") if pid == 501 else sys.executable,
                "parent_pid": os.getpid() if pid == 501 else 99,
            }
            self.handle = object()
            self.cleanup_confirmed = False

        def exit_code(self):
            return 259

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.cleanup_confirmed = True

        def close(self):
            self.handle = None
            self.cleanup_confirmed = True

    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(
        control, "_listeners", lambda port: {501} if spawned and port == 15434 else set()
    )

    def popen(*args, **kwargs):
        child = SimpleNamespace(pid=501, poll=lambda: None, wait=lambda: 0)
        spawned.append(child)
        return child

    monkeypatch.setattr(host.subprocess, "Popen", popen)

    async def fail(*args):
        args[-1]["confirmed"] = drained
        raise runtime.RuntimeRejected()

    monkeypatch.setattr(host, "serve_apps", fail)
    stopped = []
    monkeypatch.setattr(host, "smart_stop", lambda *a: stopped.append(True))
    with pytest.raises(runtime.RuntimeRejected):
        host.run(case.root)
    assert len(spawned) == 1 and len(host._RETAINED) == (0 if drained else 1)
    assert stopped == ([True] if drained else [])
    cleanup = list(case.root.rglob("exception-cleanup.json"))
    assert len(cleanup) == (1 if drained else 0)
    if cleanup:
        assert control._read(cleanup[0])[0]["original_run_outcome"] == "unconfirmed"
    assert all(listener.closed for listener in sockets)
    assert (case.root / "active.json").is_file() and (case.root / "running.lock").is_dir()
    assert not list(case.root.rglob("result.json")) and not list(case.root.rglob("completed.json"))


def relay_case(case, monkeypatch):
    repo = case.root.parent / "repo"
    script = repo / "scripts/efinance_monitor_relay.py"
    script.parent.mkdir(parents=True)
    script.write_text("# TEST owned relay\n", encoding="utf-8")
    monkeypatch.setattr(control, "REPO", repo)
    case.bootstrap["repo"] = str(repo)
    replace_json(case.root / "bootstrap.json", case.bootstrap)
    environment = case.root.parent / "sdk-environment"
    (environment / "Scripts").mkdir(parents=True)
    (environment / "Lib/site-packages").mkdir(parents=True)
    for name in ("pyvenv.cfg", "Scripts/python.exe", "Lib/site-packages/sdk.py"):
        (environment / name).write_bytes(b"TEST fixed installed file")
    base = case.root.parent / "base/python.exe"
    base.parent.mkdir()
    base.write_bytes(b"TEST fixed base interpreter")
    manifest = case.root / "relay-environment.json"
    case.write(
        manifest,
        {
            "contract": runtime.RELAY_ENVIRONMENT,
            "python": str(environment / "Scripts/python.exe"),
            "base_python": str(base),
            "base_python_sha256": runtime.file_sha(base),
            "files": {
                path.relative_to(environment).as_posix(): runtime.file_sha(path)
                for path in environment.rglob("*")
                if path.is_file()
            },
        },
    )
    relay = {
        "contract": runtime.RELAY_CONFIG,
        "port": 8063,
        "python": str(environment / "Scripts/python.exe"),
        "script": str(script),
        "script_sha256": runtime.file_sha(script),
        "environment_manifest": str(manifest),
        "environment_manifest_sha256": runtime.file_sha(manifest),
        "symbols": ["1.600519", "1.510300"],
        "outbound_proxy": None,
    }
    return SimpleNamespace(
        config=relay, environment=environment, base=base, manifest=manifest, script=script
    )


def test_v2_is_new_sealed_configuration_and_only_local_collector_uses_relay(case, monkeypatch):
    relay = relay_case(case, monkeypatch)
    before = (case.root / "bootstrap.json").read_bytes()
    document = runtime.initialize(case.root, case.static, relay=relay.config)
    assert document["contract"] == runtime.PROFILE_V2
    assert runtime.load_profile(case.root)[1] == document
    assert (case.root / "bootstrap.json").read_bytes() == before
    local, public = host.safe_settings(case.raw, case.bootstrap, document)
    assert local.intraday_source_url.get_secret_value() == "http://127.0.0.1:8063/api/v1/quotes"
    assert local.intraday_monitor_enabled is True
    assert public.database_url is public.intraday_source_url is None
    assert public.intraday_monitor_enabled is False
    assert all(
        not value
        for key, value in vars(local).items()
        if key.endswith("_enabled") and key != "intraday_monitor_enabled"
    )
    with pytest.raises(runtime.RuntimeRejected):
        runtime.initialize(case.root, case.static, relay=relay.config | {"port": 8064})
    assert runtime.load_profile(case.root)[1] == document


@pytest.mark.parametrize(
    "bad",
    [
        "port",
        "bool_port",
        "symbols",
        "symbol",
        "extra",
        "script",
        "proxy_remote",
        "proxy_path",
        "proxy_credentials",
    ],
)
def test_v2_rejects_unbound_relay_authority_before_sql(case, monkeypatch, bad):
    value = relay_case(case, monkeypatch).config
    if bad == "port":
        value["port"] = case.bootstrap["pg_port"]
    elif bad == "bool_port":
        value["port"] = True
    elif bad == "symbols":
        value["symbols"] *= 2
    elif bad == "symbol":
        value["symbols"] = ["600519"]
    elif bad == "extra":
        value["argv"] = ["--other-source"]
    elif bad == "script":
        value["script"] = str(case.root / "other.py")
    else:
        value["outbound_proxy"] = {
            "proxy_remote": "http://192.0.2.1:7890",
            "proxy_path": "http://127.0.0.1:7890/",
            "proxy_credentials": "http://u:p@127.0.0.1:7890",
        }[bad]
    with pytest.raises((runtime.RuntimeRejected, control.ControlError)):
        runtime.initialize(case.root, case.static, relay=value)
    assert not case.observed and not (case.root / "profile.json").exists()


@pytest.mark.parametrize(
    "changed",
    ["script", "base", "installed", "added", "removed", "manifest", "hardlink", "sourceless"],
)
def test_v2_revalidates_actual_external_environment_and_adapter(case, monkeypatch, changed):
    relay = relay_case(case, monkeypatch)
    runtime.initialize(case.root, case.static, relay=relay.config)
    if changed == "script":
        relay.script.write_text("# changed adapter")
    elif changed == "base":
        relay.base.write_bytes(b"changed interpreter")
    elif changed == "installed":
        (relay.environment / "Lib/site-packages/sdk.py").write_text("changed SDK")
    elif changed == "added":
        (relay.environment / "Lib/site-packages/new.py").write_text("extra import")
    elif changed == "removed":
        (relay.environment / "Lib/site-packages/sdk.py").unlink()
    elif changed == "manifest":
        relay.manifest.write_bytes(relay.manifest.read_bytes() + b" ")
    elif changed == "hardlink":
        os.link(relay.environment / "Lib/site-packages/sdk.py", case.root / "sdk-link")
    else:
        (relay.environment / "Lib/site-packages/unsigned.pyc").write_bytes(b"orphan bytecode")
    with pytest.raises((runtime.RuntimeRejected, control.ControlError)):
        runtime.load_profile(case.root)
    # Historical profile inspection need not re-admit current external code.
    assert runtime.load_profile(case.root, current=False)[1]["contract"] == runtime.PROFILE_V2


def make_relay_run(case, relay):
    directory, launch, _, ready, _ = make_run(case)
    launch.update(
        contract=host.LAUNCH_V2,
        ports=launch["ports"] + [relay.config["port"]],
        relay_config_sha256=runtime.digest(relay.config),
    )
    replace_json(directory / "launch.json", launch)
    launch_hash = runtime.file_sha(directory / "launch.json")
    private = directory / "relay"
    private.mkdir()
    case.write(
        private / "config.json",
        {
            "contract": host.RELAY_LAUNCH,
            "run_id": directory.name,
            "nonce": launch["nonce"],
            "host": launch["host"],
            "relay": relay.config,
            "config_sha256": launch["relay_config_sha256"],
        },
    )
    child_ready = {
        "contract": host.RELAY_READY,
        "run_id": directory.name,
        "nonce": launch["nonce"],
        "config_sha256": launch["relay_config_sha256"],
        "pid": 302,
    }
    child_hash = case.write(private / "ready.json", child_ready)
    native = launch["host"]
    ticket = {
        "port": relay.config["port"],
        "config_sha256": launch["relay_config_sha256"],
        "ready_sha256": child_hash,
        "server": native
        | {
            "pid": 302,
            "parent_pid": 301,
            "image": str(relay.base),
            "created_at_ticks": native["created_at_ticks"] + 2,
        },
        "launcher": native
        | {
            "pid": 301,
            "parent_pid": native["pid"],
            "image": relay.config["python"],
            "created_at_ticks": native["created_at_ticks"] + 1,
        },
    }
    ready.update(contract=host.READY_V2, launch_sha256=launch_hash, relay=ticket)
    replace_json(directory / "ready.json", ready)
    ready_hash = runtime.file_sha(directory / "ready.json")
    replace_json(
        case.root / "active.json",
        {
            "contract": host.ACTIVE,
            "run_id": directory.name,
            "launch_sha256": launch_hash,
        },
    )
    return directory, launch, launch_hash, ready, ready_hash


@pytest.mark.parametrize(
    "failure",
    [None, "wrong_birth", "timeout", "close_unknown", "drain", "result_bool", "foreign_listener"],
)
def test_v2_stop_uses_original_relay_handles_and_requires_closed_drain(case, monkeypatch, failure):
    relay = relay_case(case, monkeypatch)
    directory, launch, launch_hash, ready, ready_hash = make_relay_run(case, relay)
    ticket = ready["relay"]
    closed = []

    class Native:
        def __init__(self, pid):
            self.identity = {
                100: launch["host"],
                101: ready["postgres"],
                301: ticket["launcher"],
                302: ticket["server"],
            }[pid].copy()
            if failure == "wrong_birth" and pid == 302:
                self.identity["created_at_ticks"] += 1
            self.cleanup_confirmed = False

        def exit_code(self):
            return 259

        def wait(self, deadline):
            if failure == "timeout" and self.identity["pid"] == 302:
                raise control.ControlError()
            if not (directory / "result.json").exists():
                child_stop = host._relay_stop_request(directory, launch, ticket)
                case.write(directory / "relay/STOP", child_stop)
                case.write(
                    directory / "relay/result.json",
                    child_stop
                    | {
                        "contract": host.RELAY_RESULT,
                        "status": "stopped",
                        "inflight_drained": failure != "drain",
                    },
                )
                _, stop_hash = control._read(directory / "STOP")
                summary = ticket | {
                    "result_sha256": runtime.file_sha(directory / "relay/result.json"),
                    "server_exit_code": False if failure == "result_bool" else 0,
                    "launcher_exit_code": 0,
                    "inflight_drained": True,
                    "handles_closed": True,
                }
                case.write(
                    directory / "result.json",
                    {
                        "contract": host.RESULT_V2,
                        "status": "stopped",
                        "run_id": directory.name,
                        "launch_sha256": launch_hash,
                        "ready_sha256": ready_hash,
                        "stop_sha256": stop_hash,
                        "host": launch["host"],
                        "launcher": None,
                        "postgres": ready["postgres"],
                        "postgres_exit_code": 0,
                        "apps_drained": True,
                        "recorded_at": control.now(),
                        "relay": summary,
                    },
                )
            return 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            if failure == "close_unknown" and self.identity["pid"] == 302:
                raise control.ControlError()
            self.cleanup_confirmed = True
            closed.append(self.identity["pid"])

    def listeners(port):
        if (directory / "result.json").exists():
            return set()
        return (
            {999 if failure == "foreign_listener" else 302}
            if port == 8063
            else {
                101 if port == 15434 else 100,
            }
        )

    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(control, "_listeners", listeners)
    monkeypatch.setattr(runtime, "load_profile", lambda *a, **k: pytest.fail("No current profile"))
    monkeypatch.setattr(runtime, "relay_manifest", lambda *a: pytest.fail("No current environment"))
    if failure is None:
        completed = host.stop(case.root)
        assert completed["contract"] == host.COMPLETED_V2
        assert completed["relay_server_exit_code"] == completed["relay_launcher_exit_code"] == 0
        assert closed == [301, 302, 101, 100]
        assert not (case.root / "active.json").exists()
    else:
        with pytest.raises((runtime.RuntimeRejected, control.ControlError)):
            host.stop(case.root)
        assert (case.root / "active.json").exists()
        assert (case.root / "running.lock").exists()
        assert not (directory / "completed.json").exists()


@pytest.mark.parametrize("failure", [None, "parent", "ready", "drain", "close"])
def test_owned_relay_start_and_cooperative_stop_never_invent_success(case, monkeypatch, failure):
    relay = relay_case(case, monkeypatch)
    directory, launch, _, _, _ = make_run(case)
    launch.update(
        contract=host.LAUNCH_V2,
        ports=launch["ports"] + [8063],
        relay_config_sha256=runtime.digest(relay.config),
    )
    private = directory / "relay"
    calls = []

    class Native:
        def __init__(self, pid):
            self.identity = launch["host"] | {
                "pid": pid,
                "parent_pid": 100 if pid == 301 else 301,
                "image": relay.config["python"] if pid == 301 else str(relay.base),
                "created_at_ticks": launch["host"]["created_at_ticks"] + pid,
            }
            if failure == "parent" and pid == 302:
                self.identity["parent_pid"] = 999
            self.cleanup_confirmed = False
            self.handle = object()

        def exit_code(self):
            if not (private / "STOP").exists():
                return 259
            if not (private / "result.json").exists():
                stop, _ = control._read(private / "STOP")
                case.write(
                    private / "result.json",
                    stop
                    | {
                        "contract": host.RELAY_RESULT,
                        "status": "stopped",
                        "inflight_drained": failure != "drain",
                    },
                )
            return 0

        def close(self):
            calls.append(("close", self.identity["pid"]))
            if failure == "close" and self.identity["pid"] == 302:
                raise control.ControlError()
            self.cleanup_confirmed, self.handle = True, None

    def popen(argv, **kwargs):
        calls.append(("spawn", argv))
        assert argv[:4] == [relay.config["python"], "-I", "-B", "-X"]
        assert argv[4] == f"pycache_prefix={private / 'bytecode'}"
        assert argv[5:] == [
            relay.config["script"],
            "--control-dir",
            str(private),
            "--config",
            str(private / "config.json"),
        ]
        assert not any(
            key.upper().startswith(("LAICAI_", "PG", "HTTP", "PYTHON")) for key in kwargs["env"]
        )
        config, _ = control._read(private / "config.json")
        assert config["relay"] == relay.config
        assert not list((private / "bytecode").iterdir())
        case.write(
            private / "ready.json",
            {
                "contract": host.RELAY_READY,
                "run_id": directory.name,
                "nonce": "0" * 64 if failure == "ready" else launch["nonce"],
                "config_sha256": runtime.digest(relay.config),
                "pid": 302,
            },
        )
        return SimpleNamespace(
            pid=301, poll=lambda: None, wait=lambda: calls.append(("wait", 301)) or 0
        )

    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9999")
    monkeypatch.setattr(host.subprocess, "Popen", popen)
    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(
        control,
        "_listeners",
        lambda _: {302} if calls and not (private / "STOP").exists() else set(),
    )
    owned = host.RelayProcess(directory, launch, {"relay": relay.config})
    if failure in {"parent", "ready"}:
        with pytest.raises((runtime.RuntimeRejected, control.ControlError)):
            owned.start()
        assert owned.ticket is owned.summary is None
        assert not (private / "STOP").exists()
        assert not [call for call in calls if call[0] == "close"]
        return
    ticket = owned.start()
    assert ticket["server"]["pid"] == 302 and ticket["launcher"]["pid"] == 301
    assert not (private / "STOP").exists()
    if failure is None:
        summary = owned.stop()
        assert summary["inflight_drained"] is summary["handles_closed"] is True
        assert calls[-3:] == [("wait", 301), ("close", 302), ("close", 301)]
        assert owned.summary == summary
    else:
        with pytest.raises((runtime.RuntimeRejected, control.ControlError)):
            owned.stop()
        assert owned.summary is None
        assert (private / "STOP").is_file()
    with pytest.raises(runtime.RuntimeRejected):
        owned.stop()


def test_relay_manifest_rejects_duplicate_keys_and_never_reads_ambient_proxy(case, monkeypatch):
    relay = relay_case(case, monkeypatch)
    relay.config["outbound_proxy"] = "http://127.0.0.1:7890"
    runtime.admit_relay(relay.config, case.bootstrap)
    relay.manifest.write_bytes(b'{"contract":"monitor-relay-environment/v1","contract":"x"}')
    with pytest.raises(runtime.RuntimeRejected):
        runtime.relay_manifest(relay.manifest)


def test_original_task_xml_only_reconstructs_owned_profile_without_current_source(
    case, monkeypatch
):
    from laicai.platform import runtime_identity

    runtime.initialize(case.root, case.static)
    original = runtime.task_xml(case.root)
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda: "0" * 64)
    with pytest.raises(runtime.RuntimeRejected):
        runtime.task_xml(case.root)
    assert runtime.task_xml(case.root, current=False) == original
    parsed = runtime.arguments(["task-xml", "--root", str(case.root), "--original-profile"])
    assert parsed.original_profile is True
    for operation in ("run", "stop", "init"):
        with pytest.raises(runtime.RuntimeRejected):
            runtime.arguments([operation, "--root", str(case.root), "--original-profile"])


def test_environment_catalog_is_complete_and_checks_ancestors_at_root_only(case, monkeypatch):
    relay = relay_case(case, monkeypatch)
    expected, _ = runtime.relay_manifest(relay.manifest)
    original = control._unlinked
    calls = []

    def unlinked(path):
        calls.append(path)
        return original(path)

    monkeypatch.setattr(control, "_unlinked", unlinked)
    assert runtime.environment_catalog(relay.environment) == expected["files"]
    assert calls == [relay.environment, relay.environment]


@pytest.mark.parametrize("change", ["entry", "file", "hardlink", "opened_identity", "reparse"])
def test_environment_catalog_rejects_mutations_during_complete_read(case, monkeypatch, change):
    from pathlib import Path

    relay = relay_case(case, monkeypatch)
    target = relay.environment / "Lib/site-packages/sdk.py"
    parent = target.parent
    before_directory = parent.stat()
    original_open = Path.open
    original_stat = Path.lstat
    original_fstat = os.fstat
    mutated = []

    class Reading:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, *args):
            raw = self.stream.read(*args)
            mutated.append(True)
            if change == "entry":
                (parent / "unwitnessed.py").write_bytes(b"new import")
                # Entry admission still applies if the directory clock is restored.
                os.utime(parent, ns=(before_directory.st_atime_ns, before_directory.st_mtime_ns))
            elif change == "file":
                with original_open(target, "wb") as writer:
                    writer.write(b"changed while descriptor held")
            elif change == "hardlink":
                os.link(target, case.root / "new-hardlink")
            return raw

    def opened(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        if path == target and args and args[0] == "rb":
            return Reading(stream)
        return stream

    def observed(info, **overrides):
        keys = (
            "st_dev",
            "st_ino",
            "st_size",
            "st_mtime_ns",
            "st_mode",
            "st_nlink",
            "st_file_attributes",
        )
        return SimpleNamespace(**({key: getattr(info, key, 0) for key in keys} | overrides))

    def fstat(descriptor):
        info = original_fstat(descriptor)
        return observed(info, st_ino=info.st_ino + 1) if change == "opened_identity" else info

    def lstat(path, *args, **kwargs):
        info = original_stat(path, *args, **kwargs)
        if change == "reparse" and path == parent and mutated:
            return observed(info, st_file_attributes=getattr(info, "st_file_attributes", 0) | 0x400)
        return info

    monkeypatch.setattr(Path, "open", opened)
    monkeypatch.setattr(Path, "lstat", lstat)
    monkeypatch.setattr(os, "fstat", fstat)
    with pytest.raises(runtime.RuntimeRejected):
        runtime.environment_catalog(relay.environment)


def test_environment_catalog_preserves_cache_exclusion_but_rejects_missing_subtree(
    case, monkeypatch
):
    relay = relay_case(case, monkeypatch)
    cache = relay.environment / "Lib/site-packages/__pycache__"
    cache.mkdir()
    (cache / "sdk.cpython-test.pyc").write_bytes(b"excluded normal cache")
    (cache.parent / "sdk.pyc").write_bytes(b"excluded legacy cache with bound source")
    expected, _ = runtime.relay_manifest(relay.manifest)
    assert runtime.environment_catalog(relay.environment) == expected["files"]
    original = os.scandir

    def scandir(path):
        if path == cache.parent:
            raise PermissionError("TEST unreadable subtree")
        return original(path)

    monkeypatch.setattr(os, "scandir", scandir)
    with pytest.raises(PermissionError):
        runtime.environment_catalog(relay.environment)


def test_environment_catalog_sizes_each_read_to_witnessed_file_and_checks_growth(case, monkeypatch):
    from pathlib import Path

    relay = relay_case(case, monkeypatch)
    expected, _ = runtime.relay_manifest(relay.manifest)
    original = Path.open
    requested = []

    class Reading:
        def __init__(self, path, stream):
            self.path, self.stream = path, stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, size):
            requested.append(size)
            assert size == self.path.stat().st_size + 1
            return self.stream.read(size)

    def opened(path, *args, **kwargs):
        return Reading(path, original(path, *args, **kwargs))

    monkeypatch.setattr(Path, "open", opened)
    assert runtime.environment_catalog(relay.environment) == expected["files"]
    assert len(requested) == len(expected["files"])
    assert max(requested) < 64


def test_environment_catalog_accepts_windows_opened_permission_bit_difference(case, monkeypatch):
    relay = relay_case(case, monkeypatch)
    expected, _ = runtime.relay_manifest(relay.manifest)
    original = os.fstat

    def fstat(descriptor):
        info = original(descriptor)
        keys = ("st_dev", "st_ino", "st_size", "st_mtime_ns", "st_nlink", "st_file_attributes")
        return SimpleNamespace(
            **{key: getattr(info, key, 0) for key in keys}, st_mode=info.st_mode ^ 0o111
        )

    monkeypatch.setattr(os, "fstat", fstat)
    assert runtime.environment_catalog(relay.environment) == expected["files"]


def bind_diagnostic_run(case, *, relay=None):
    runtime.initialize(case.root, case.static, relay=relay.config if relay else None)
    values = make_relay_run(case, relay) if relay else make_run(case)
    directory, launch, _, ready, _ = values
    launch["profile_sha256"] = runtime.file_sha(case.root / "profile.json")
    replace_json(directory / "launch.json", launch)
    launch_hash = runtime.file_sha(directory / "launch.json")
    ready["launch_sha256"] = launch_hash
    replace_json(directory / "ready.json", ready)
    replace_json(
        case.root / "active.json",
        {
            "contract": host.ACTIVE,
            "run_id": directory.name,
            "launch_sha256": launch_hash,
        },
    )
    return directory, launch, ready


def installed_task_documents(case):
    expected = runtime.task_xml(case.root, current=False)
    (case.root / "task-expected.xml").write_text(expected, encoding="utf-8")
    (case.root / "task-registered.xml").write_text(expected, encoding="utf-8")
    case.write(
        case.root / "task-install-intent.json",
        {
            "contract": "monitor-task-install/v1",
            "task": "\\LaicaiMonitor_" + case.root.name,
            "root": str(case.root),
            "sid": SID,
            "expected_xml_sha256": runtime.file_sha(case.root / "task-expected.xml").upper(),
            "status": "outcome_unconfirmed",
            "recorded_at_utc": "2026-12-03T10:00:00.0000000Z",
        },
    )


@pytest.mark.parametrize("provider", ["efinance", "tencent"])
def test_explicit_provider_v2_still_uses_isolated_environment_without_fallback(
    case, monkeypatch, provider
):
    relay = relay_case(case, monkeypatch)
    relay.config.update(contract=runtime.RELAY_CONFIG_V2, provider=provider)
    document = runtime.initialize(case.root, case.static, relay=relay.config)
    assert document["contract"] == runtime.PROFILE_V2
    assert runtime.load_profile(case.root)[1]["relay"]["provider"] == provider
    assert runtime.relay_config_keys(relay.config) == runtime.RELAY_KEYS | {"provider"}


@pytest.mark.parametrize("provider", ["ef", "auto", "", None, ["efinance", "tencent"]])
def test_new_provider_contract_never_implies_automatic_source_switch(case, monkeypatch, provider):
    relay = relay_case(case, monkeypatch)
    relay.config.update(contract=runtime.RELAY_CONFIG_V2, provider=provider)
    with pytest.raises(runtime.RuntimeRejected):
        runtime.admit_relay(relay.config, case.bootstrap)


def test_diagnosis_is_readonly_and_offline_never_means_source_failure(case, monkeypatch):
    runtime.initialize(case.root, case.static)
    before = {p.name: p.read_bytes() for p in case.root.iterdir() if p.is_file()}
    monkeypatch.setattr(control, "_listeners", lambda port: set())
    monkeypatch.setattr(runtime, "load_secret", lambda *a: pytest.fail("No credentials"))
    monkeypatch.setattr(runtime, "inspect_database", lambda *a: pytest.fail("No SQL"))
    monkeypatch.setattr(host, "_process_ids", lambda: pytest.fail("No active original process"))
    result = host.diagnose(case.root)
    assert result["state"] == "offline" and result["reason"] == "NO_ACTIVE_RUNTIME"
    assert result["source_status"] == "not_checked"
    assert before == {p.name: p.read_bytes() for p in case.root.iterdir() if p.is_file()}


def test_orphaned_v2_diagnosis_requires_every_original_native_and_port(case, monkeypatch):
    relay = relay_case(case, monkeypatch)
    directory, _, _ = bind_diagnostic_run(case, relay=relay)
    monkeypatch.setattr(host, "_process_ids", lambda: set())
    monkeypatch.setattr(control, "_listeners", lambda port: set())
    monkeypatch.setattr(
        control, "NativeProcess", lambda *a: pytest.fail("Absent is proven by snapshot")
    )
    monkeypatch.setattr(runtime, "load_secret", lambda *a: pytest.fail("No credentials"))
    result = host.diagnose(case.root)
    assert result["state"] == "orphaned"
    assert result["original_run_outcome"] == "unknown"
    assert all(
        value["state"] == "absent"
        for name, value in result["processes"].items()
        if name != "host_launcher"
    )
    assert result["processes"]["host_launcher"]["state"] == "not_applicable"
    assert len(result["listeners"]) == 4
    assert (case.root / "active.json").exists() and (case.root / "running.lock").exists()
    assert not (directory / "completed.json").exists()


@pytest.mark.parametrize(
    "failure",
    ["access_denied", "snapshot", "reappeared", "port", "control", "stop", "profile_hash"],
)
def test_unknown_diagnosis_never_becomes_retirement_authority(case, monkeypatch, failure):
    directory, launch, _ = bind_diagnostic_run(case)
    ids = [{launch["host"]["pid"]}] * 2 if failure == "access_denied" else [set(), set()]
    if failure == "reappeared":
        ids[1] = {launch["host"]["pid"]}

    def snapshot():
        if failure == "snapshot":
            raise PermissionError("TEST process enumeration denied")
        return ids.pop(0)

    monkeypatch.setattr(host, "_process_ids", snapshot)
    monkeypatch.setattr(control, "_listeners", lambda port: {999} if failure == "port" else set())
    monkeypatch.setattr(
        control, "NativeProcess", lambda *a: (_ for _ in ()).throw(PermissionError())
    )
    if failure == "control":
        (directory / "ready.json").unlink()
    elif failure == "stop":
        case.write(directory / "STOP", {"status": "unknown original stop"})
    elif failure == "profile_hash":
        value, _ = control._read(case.root / "profile.json")
        value["created_at"] = control.now()
        replace_json(case.root / "profile.json", value)
    result = host.diagnose(case.root)
    assert result["state"] == "unconfirmed"
    assert result["source_status"] == "not_checked"
    assert (case.root / "active.json").exists() and (case.root / "running.lock").exists()


@pytest.mark.parametrize(
    "changed_birth,exit_code,state",
    [(True, 259, "reused"), (False, 259, "original_running"), (False, 0, "original_exited")],
)
def test_native_diagnosis_distinguishes_birth_reuse_from_original_exit(
    case, monkeypatch, changed_birth, exit_code, state
):
    _, launch, _ = bind_diagnostic_run(case)
    expected = launch["host"]

    class Native:
        def __init__(self, pid):
            self.identity = expected | {
                "created_at_ticks": expected["created_at_ticks"] + int(changed_birth)
            }
            self.cleanup_confirmed = False

        def exit_code(self):
            return exit_code

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self.cleanup_confirmed = True

    monkeypatch.setattr(control, "NativeProcess", Native)
    assert host._observe_native(expected, {expected["pid"]})["state"] == state


def test_retirement_admission_preserves_original_unknown_and_requires_install_evidence(
    case, monkeypatch
):
    bind_diagnostic_run(case)
    installed_task_documents(case)
    monkeypatch.setattr(host, "_process_ids", lambda: set())
    monkeypatch.setattr(control, "_listeners", lambda port: set())
    before = {p.name: p.read_bytes() for p in case.root.iterdir() if p.is_file()}
    first = host.retire_admission(case.root)
    second = host.retire_admission(case.root)
    assert host.same_retire_admission(first, second)
    assert first["diagnosis"]["original_run_outcome"] == "unknown"
    assert before == {p.name: p.read_bytes() for p in case.root.iterdir() if p.is_file()}
    (case.root / "task-registered.xml").write_text("<untrusted/>")
    with pytest.raises(runtime.RuntimeRejected):
        host.retire_admission(case.root)


@pytest.mark.parametrize("changed", ["hash", "process", "port", "extra", "expected", "state"])
def test_retirement_rechecks_complete_closed_original_bindings(case, monkeypatch, changed):
    import copy

    bind_diagnostic_run(case)
    installed_task_documents(case)
    monkeypatch.setattr(host, "_process_ids", lambda: set())
    monkeypatch.setattr(control, "_listeners", lambda port: set())
    original = host.retire_admission(case.root)
    later = copy.deepcopy(original)
    value = later["diagnosis"]
    if changed == "hash":
        value["active_sha256"] = "0" * 64
    elif changed == "process":
        value["processes"]["host"]["state"] = "unconfirmed"
    elif changed == "port":
        value["listeners"]["8062"] = [999]
    elif changed == "extra":
        value["extra"] = True
    elif changed == "expected":
        value["processes"]["host"]["expected"]["created_at_ticks"] += 1
    else:
        value["state"] = "running"
    assert not host.same_retire_admission(original, later)


def test_only_enabled_can_change_when_retiring_task_xml(case):
    runtime.initialize(case.root, case.static)
    before = runtime.task_xml(case.root)
    disabled = runtime.disabled_task_xml(before)
    assert runtime.only_task_disabled(disabled, before)
    assert not runtime.only_task_disabled(before, before)
    assert not runtime.only_task_disabled(disabled.replace("PT0S", "PT72H"), before)
    assert not runtime.only_task_disabled(
        disabled.replace("LeastPrivilege", "HighestAvailable"), before
    )
    assert not runtime.only_task_disabled(
        disabled.replace("monitor_runtime run", "monitor_runtime stop"), before
    )
