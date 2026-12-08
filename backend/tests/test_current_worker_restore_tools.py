"""Mock-only tool tests: no real Popen, database, credentials or pg_dump/restore."""

import hashlib
import io
import json
import subprocess
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_restore_database as database
import current_worker_restore_tools as tools
import pytest
from process_database_support import ProcessDatabaseLease, RedactedEnvironment
from pydantic import SecretStr

from laicai.platform.config import Settings

PRIVATE = "synthetic-private-tool-password"
SOURCE = "laicai_test_process_" + "a" * 32
TARGET = "laicai_test_restore_" + "b" * 32
ARCHIVE = b"PGDMP" + b"synthetic archive bytes, not a usable real backup"


@pytest.fixture(autouse=True)
def never_resources(monkeypatch):
    monkeypatch.setattr(tools.subprocess, "Popen", Mock(side_effect=AssertionError("real Popen")))
    monkeypatch.setattr(tools.subprocess, "run", Mock(side_effect=AssertionError("real run")))
    monkeypatch.setattr(
        tools.psycopg, "connect", Mock(side_effect=AssertionError("real connection"))
    )
    monkeypatch.setattr(
        database, "check_empty", Mock(side_effect=AssertionError("real empty check"))
    )
    monkeypatch.setattr(
        database, "check_identity", Mock(side_effect=AssertionError("real identity"))
    )
    for flag in tools.FLAGS:
        monkeypatch.setenv(flag, "1")


@pytest.fixture
def files(tmp_path, monkeypatch):
    monkeypatch.setattr(tools, "ROOT", tmp_path)
    directory = tmp_path / "artifacts" / ("current-worker-restore-20261020T150000Z-" + "c" * 32)
    directory.mkdir(parents=True)
    binary = tmp_path / ".tools/postgresql-17.11/pgsql/bin"
    binary.mkdir(parents=True)
    for name in ("pg_dump", "pg_restore"):
        (binary / (name + ".exe")).write_bytes(b"not executable: mock only")
    return SimpleNamespace(root=tmp_path, directory=directory, binary=binary)


def settings(name):
    return Settings(
        database_url=SecretStr(f"postgresql+psycopg://laicai:{PRIVATE}@127.0.0.1:15432/{name}"),
        static_dir=None,
        **dict.fromkeys(tools.SETTING_GATES, False),
    )


@pytest.fixture
def leases():
    source_settings, target_settings = settings(SOURCE), settings(TARGET)
    source = ProcessDatabaseLease(SOURCE, source_settings, RedactedEnvironment())
    target = database.RestoreDatabaseLease(
        TARGET,
        target_settings,
        RedactedEnvironment(),
        2222,
        12,
        database.MARKER_PREFIX + "d" * 32,
    )
    identity = {
        "database": SOURCE,
        "oid": 1111,
        "owner": "laicai",
        "marker": "laicai-process-smoke-owner:" + "e" * 32,
        "schema_revision": "0048_stock_share_evidence",
        "table_count": 72,
        "trigger_count": 112,
        "trigger_hash": "f" * 64,
    }
    return SimpleNamespace(source=source, target=target, identity=identity)


@pytest.fixture
def source_connection(monkeypatch, leases):
    connection = Mock()
    row = (SOURCE, leases.identity["oid"], "laicai", "laicai", leases.identity["marker"])
    connection.execute.return_value.fetchone.return_value = row
    connect = Mock(return_value=connection)
    monkeypatch.setattr(tools.psycopg, "connect", connect)
    return SimpleNamespace(connection=connection, connect=connect)


@pytest.fixture
def child(monkeypatch):
    processes, calls, threads = [], [], []
    plan = {
        "output": b"",
        "status": 0,
        "wait_error": None,
        "start_error": False,
        "reader_alive": False,
        "reader_start_error": False,
        "reader_join_error": False,
        "create_archive": ARCHIVE,
        "poll_error": False,
        "thread_constructor_error": False,
        "reader_defer": False,
        "pipe": None,
    }

    def popen(command, **kwargs):
        calls.append((command, kwargs))
        if plan["start_error"]:
            raise RuntimeError(PRIVATE)
        version = command[-1] == "--version"
        output = (
            f"{Path(command[0]).stem} (PostgreSQL) 17.11\r\n".encode()
            if version and plan["output"] == b""
            else plan["output"]
        )
        if "--file=" in " ".join(command) and plan["create_archive"] is not None:
            Path(command[-1].removeprefix("--file=")).write_bytes(plan["create_archive"])
        process = SimpleNamespace(
            pid=12345 + len(processes),
            returncode=plan["status"],
            stdout=plan["pipe"] if plan["pipe"] is not None else io.BytesIO(output),
        )

        def poll():
            if plan["poll_error"]:
                raise RuntimeError(PRIVATE)
            return process.returncode

        def terminate():
            process.returncode = -15

        def wait(**kwargs):
            assert type(kwargs["timeout"]) is float and 0 <= kwargs["timeout"] <= tools.TOOL_SECONDS
            if plan["wait_error"]:
                raise plan["wait_error"]
            return process.returncode

        process.poll, process.terminate, process.wait = (
            Mock(side_effect=poll),
            Mock(side_effect=terminate),
            Mock(side_effect=wait),
        )
        processes.append(process)
        return process

    class Reader:
        def __init__(self, *, target, daemon):
            if plan["thread_constructor_error"]:
                raise RuntimeError(PRIVATE)
            self.target, self.daemon, self.joins = target, daemon, []
            self.started = False
            threads.append(self)

        def start(self):
            if plan["reader_start_error"]:
                raise RuntimeError(PRIVATE)
            self.started = True
            if not plan["reader_defer"]:
                self.target()

        def join(self, *, timeout):
            assert 0 <= timeout <= tools.TOOL_SECONDS
            self.joins.append(timeout)
            if not self.started:
                raise RuntimeError("mock unstarted reader")
            if plan["reader_join_error"]:
                raise RuntimeError(PRIVATE)
            if plan["reader_defer"]:
                self.target()

        def is_alive(self):
            return plan["reader_alive"]

    monkeypatch.setattr(tools.subprocess, "Popen", Mock(side_effect=popen))
    monkeypatch.setattr(tools.threading, "Thread", Reader)
    return SimpleNamespace(plan=plan, processes=processes, calls=calls, threads=threads)


@pytest.fixture
def backup(files):
    path = files.directory / "backup.dump"
    path.write_bytes(ARCHIVE)
    return tools.BackupInfo(path, len(ARCHIVE), hashlib.sha256(ARCHIVE).hexdigest(), SOURCE, 1111)


def test_preflight_is_two_fixed_native_tools_with_no_database(files, child, capsys):
    assert tools.verify_toolchain() == {"pg_dump": "17.11", "pg_restore": "17.11"}
    assert len(child.calls) == 2
    for (command, kwargs), name in zip(child.calls, ("pg_dump", "pg_restore"), strict=True):
        assert command == [str(files.binary / (name + ".exe")), "--version"]
        assert kwargs["stdin"] == subprocess.DEVNULL and kwargs["stdout"] == subprocess.PIPE
        assert kwargs["stderr"] == subprocess.STDOUT
        assert kwargs["creationflags"] == (
            subprocess.CREATE_NO_WINDOW if tools.sys.platform == "win32" else 0
        )
        assert type(kwargs["env"]) is RedactedEnvironment and "PGPASSWORD" not in kwargs["env"]
    assert all(
        process.wait.call_count == 1 and process.terminate.call_count == 0
        for process in child.processes
    )
    assert capsys.readouterr().out + capsys.readouterr().err == ""
    tools.psycopg.connect.assert_not_called()


@pytest.mark.parametrize("flag", tools.FLAGS)
@pytest.mark.parametrize("value", [None, "0", "true"])
def test_no_explicit_two_flags_no_tool_or_connection(files, monkeypatch, flag, value):
    if value is None:
        monkeypatch.delenv(flag, raising=False)
    else:
        monkeypatch.setenv(flag, value)
    with pytest.raises(tools.ToolRejected, match="OPT_IN_REQUIRED"):
        tools.verify_toolchain()
    tools.subprocess.Popen.assert_not_called()
    tools.psycopg.connect.assert_not_called()


@pytest.mark.parametrize(
    "output",
    [
        b"17.11",
        b"pg_dump (PostgreSQL) 17.10",
        b"pg_dump (PostgreSQL) 17.11\n" + PRIVATE.encode(),
        b"pg_dump (PostgreSQL) 17.11.1",
    ],
)
def test_toolchain_banner_exact_and_unknown_bytes_never_echoed(files, child, output, capsys):
    child.plan["output"] = output
    with pytest.raises(tools.ToolRejected) as caught:
        tools.verify_toolchain()
    assert PRIVATE not in str(caught.value) + repr(caught.value)
    assert capsys.readouterr().out + capsys.readouterr().err == ""


def test_minimal_environment_has_no_inherited_pg_proxy_python_or_secrets(leases, monkeypatch):
    for name in (
        "PGHOST",
        "PGSERVICE",
        "PGSERVICEFILE",
        "PGOPTIONS",
        "PGPASSFILE",
        "PYTHONPATH",
        "HTTPS_PROXY",
        "PRIVATE_SECRET",
        "PATH",
    ):
        monkeypatch.setenv(name, PRIVATE)
    environment = tools._environment(leases.source.settings)
    assert type(environment) is RedactedEnvironment
    assert set(environment) <= tools._OS_KEYS | {"PGPASSWORD", "PGCONNECT_TIMEOUT"}
    assert environment["PGPASSWORD"] == PRIVATE and environment["PGCONNECT_TIMEOUT"] == "3"
    assert PRIVATE not in repr(environment) + repr(environment.copy())


def test_dump_is_new_bounded_hash_pinned_and_checks_original_source_twice(
    files, leases, source_connection, child, capsys
):
    info = tools.dump_database(leases.source, files.directory, source_identity=leases.identity)
    assert info == tools.BackupInfo(
        files.directory / "backup.dump",
        len(ARCHIVE),
        hashlib.sha256(ARCHIVE).hexdigest(),
        SOURCE,
        1111,
    )
    assert (
        source_connection.connect.call_count == source_connection.connection.close.call_count == 2
    )
    sql = [call.args[0] for call in source_connection.connection.execute.call_args_list]
    assert sql.count("BEGIN TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY") == 2
    assert sql.count("ROLLBACK") == 2
    assert all(statement.startswith(("BEGIN ", "SELECT ", "ROLLBACK")) for statement in sql)
    command, kwargs = child.calls[-1]
    assert command == [
        str(files.binary / "pg_dump.exe"),
        "--host=127.0.0.1",
        "--port=15432",
        "--username=laicai",
        "--dbname=" + SOURCE,
        "--no-password",
        "-Fc",
        "--file=" + str(info.path),
    ]
    assert PRIVATE not in repr(command) + repr(kwargs["env"])
    log = json.loads((files.directory / "dump-tool.log").read_text())
    assert log["child_exit_confirmed"] is True and log["output_bytes"] == 0
    assert PRIVATE not in json.dumps(log)
    assert capsys.readouterr().out + capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "name,value",
    [
        ("oid", True),
        ("owner", "postgres"),
        ("database", TARGET),
        ("marker", "unowned"),
        ("schema_revision", "0033_stock_profiles"),
        ("table_count", True),
        ("table_count", 53),
        ("trigger_count", 0),
        ("trigger_hash", "x"),
        ("extra", "not accepted"),
    ],
)
def test_source_identity_must_be_independently_complete_exact_current(files, leases, name, value):
    identity = {**leases.identity, name: value}
    with pytest.raises(tools.ToolRejected, match="SOURCE_INVALID"):
        tools.dump_database(leases.source, files.directory, source_identity=identity)
    tools.subprocess.Popen.assert_not_called()
    tools.psycopg.connect.assert_not_called()
    assert not (files.directory / "backup.dump").exists()


@pytest.mark.parametrize(
    "kind", ["oid", "owner", "marker", "name", "short_row", "connect_error", "close_error"]
)
def test_source_actual_identity_and_close_are_not_assumed(leases, source_connection, kind):
    if kind in {"oid", "owner", "marker", "name", "short_row"}:
        row = list(source_connection.connection.execute.return_value.fetchone.return_value)
        if kind == "short_row":
            row = []
        else:
            index = {"name": 0, "oid": 1, "owner": 2, "marker": 4}[kind]
            row[index] = 2222 if kind == "oid" else PRIVATE
        source_connection.connection.execute.return_value.fetchone.return_value = tuple(row)
    elif kind == "connect_error":
        source_connection.connect.side_effect = RuntimeError(PRIVATE)
    else:
        source_connection.connection.close.side_effect = RuntimeError(PRIVATE)
    code = "DATABASE_CLEANUP_UNCONFIRMED" if kind == "close_error" else "SOURCE_INVALID"
    with pytest.raises(tools.ToolRejected, match=code) as caught:
        tools._check_source(leases.source, leases.identity)
    assert PRIVATE not in str(caught.value) and caught.value.__context__ is None


@pytest.mark.parametrize(
    "kind",
    ["existing_dump", "existing_log", "outside", "relative", "wrong_prefix", "symlink", "junction"],
)
def test_dump_artifacts_never_overwrite_or_follow_other_paths(
    files, leases, source_connection, monkeypatch, kind
):
    directory = files.directory
    if kind in {"existing_dump", "existing_log"}:
        (directory / ("backup.dump" if kind == "existing_dump" else "dump-tool.log")).write_bytes(
            b"existing evidence"
        )
    elif kind == "outside":
        directory = files.root
    elif kind == "relative":
        directory = Path("artifacts") / directory.name
    elif kind == "wrong_prefix":
        directory = files.root / "artifacts" / "different"
        directory.mkdir()
    else:
        attribute = "is_symlink" if kind == "symlink" else "is_junction"
        original = getattr(Path, attribute)
        monkeypatch.setattr(Path, attribute, lambda path: path == directory or original(path))
    with pytest.raises(tools.ToolRejected, match="PATH_INVALID"):
        tools.dump_database(leases.source, directory, source_identity=leases.identity)
    tools.subprocess.Popen.assert_not_called()


def test_restore_calls_only_exact_new_empty_target_then_rechecks_identity(
    files, leases, backup, child, monkeypatch
):
    events = []
    monkeypatch.setattr(database, "check_empty", lambda lease: events.append(("empty", lease.name)))
    monkeypatch.setattr(
        database, "check_identity", lambda lease: events.append(("identity", lease.name))
    )
    tools.restore_database(leases.target, backup)
    assert events == [("empty", TARGET), ("identity", TARGET)]
    command, kwargs = child.calls[-1]
    assert command == [
        str(files.binary / "pg_restore.exe"),
        "--host=127.0.0.1",
        "--port=15432",
        "--username=laicai",
        "--dbname=" + TARGET,
        "--no-password",
        "--no-owner",
        "--single-transaction",
        "--exit-on-error",
        str(backup.path),
    ]
    assert not any(
        option in " ".join(command) for option in ("--create", "--clean", "--disable-triggers")
    )
    assert PRIVATE not in repr(command) + repr(kwargs["env"])
    assert (
        json.loads((files.directory / "restore-tool.log").read_text())["child_exit_confirmed"]
        is True
    )


@pytest.mark.parametrize(
    "kind",
    [
        "plain",
        "size",
        "size_bool",
        "hash",
        "source",
        "oid",
        "path_string",
        "same_target",
        "archive_changed",
        "magic",
        "symlink",
    ],
)
def test_backup_info_and_actual_archive_cannot_be_forged_or_reused_for_other_targets(
    files, leases, backup, monkeypatch, kind
):
    info = backup
    if kind == "plain":
        info = SimpleNamespace(**vars(backup))
    elif kind == "size":
        info = replace(backup, size=backup.size + 1)
    elif kind == "size_bool":
        info = replace(backup, size=True)
    elif kind == "hash":
        info = replace(backup, sha256="f" * 64)
    elif kind == "source":
        info = replace(backup, source_database="laicai_local_20261020")
    elif kind == "oid":
        info = replace(backup, source_oid=True)
    elif kind == "path_string":
        info = replace(backup, path=str(backup.path))
    elif kind == "same_target":
        info = replace(backup, source_database=TARGET)
    elif kind == "archive_changed":
        backup.path.write_bytes(ARCHIVE + b"changed")
    elif kind == "magic":
        backup.path.write_bytes(b"not a custom dump")
    else:
        original = Path.is_symlink
        monkeypatch.setattr(Path, "is_symlink", lambda path: path == backup.path or original(path))
    with pytest.raises(tools.ToolRejected):
        tools.restore_database(leases.target, info)
    tools.subprocess.Popen.assert_not_called()
    database.check_empty.assert_not_called()


def process_dump(files, leases):
    archive = files.directory / "backup.dump"
    archive.write_bytes(b"")
    command = [
        "--host=127.0.0.1",
        "--port=15432",
        "--username=laicai",
        "--dbname=" + SOURCE,
        "--no-password",
        "-Fc",
        "--file=" + str(archive),
    ]
    return (
        tools._executable("pg_dump"),
        command,
        tools._environment(leases.source.settings),
        archive,
    )


@pytest.mark.parametrize(
    "kind",
    [
        "executable",
        "extra_arg",
        "host",
        "role",
        "source_name",
        "format",
        "plain_env",
        "pgoptions",
        "proxy",
        "pythonpath",
    ],
)
def test_even_private_runner_rejects_arbitrary_tool_argv_or_environment(files, leases, kind):
    executable, command, environment, archive = process_dump(files, leases)
    if kind == "executable":
        executable = files.root / "arbitrary.exe"
    elif kind == "extra_arg":
        command.append("--clean")
    elif kind == "host":
        command[0] = "--host=example.invalid"
    elif kind == "role":
        command[2] = "--username=postgres"
    elif kind == "source_name":
        command[3] = "--dbname=laicai_local_20261020"
    elif kind == "format":
        command[5] = "--format=plain"
    elif kind == "plain_env":
        environment = dict(environment)
    else:
        environment[
            {"pgoptions": "PGOPTIONS", "proxy": "HTTP_PROXY", "pythonpath": "PYTHONPATH"}[kind]
        ] = PRIVATE
    with pytest.raises(tools.ToolRejected, match="START_FAILED"):
        tools._run_process(executable, command, environment, dump_path=archive)
    tools.subprocess.Popen.assert_not_called()


@pytest.mark.parametrize(
    "kind",
    [
        "start",
        "constructor",
        "reader_start",
        "wait_timeout",
        "reader_alive",
        "reader_join",
        "output_limit",
        "version_limit",
        "poll",
        "nonzero",
        "timeout",
    ],
)
def test_finite_failure_reaps_only_its_direct_child_with_closed_diagnostics(
    files, leases, child, monkeypatch, kind, capsys
):
    executable, command, environment, archive = process_dump(files, leases)
    if kind == "start":
        child.plan["start_error"] = True
    elif kind == "constructor":
        child.plan["thread_constructor_error"] = True
    elif kind == "reader_start":
        child.plan["reader_start_error"] = True
    elif kind == "wait_timeout":
        child.plan["wait_error"] = subprocess.TimeoutExpired(PRIVATE, 1)
    elif kind == "reader_alive":
        child.plan["reader_alive"] = True
    elif kind == "reader_join":
        child.plan["reader_join_error"] = True
    elif kind in {"output_limit", "version_limit"}:
        child.plan["output"] = b"x" * (
            (tools.MAX_OUTPUT_BYTES if kind == "output_limit" else tools.MAX_VERSION_BYTES) + 1
        )
    elif kind == "poll":
        child.plan["poll_error"] = True
    elif kind == "nonzero":
        child.plan["status"] = 1
    else:
        child.plan["status"] = None
        tick = iter([0.0, 50.0, 50.0, 50.0])
        monkeypatch.setattr(tools.time, "monotonic", lambda: next(tick))
    expected = {
        "start": "CURRENT_RESTORE_TOOL_START_FAILED",
        "constructor": "CURRENT_RESTORE_TOOL_FAILED",
        "reader_start": "CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED",
        "wait_timeout": "CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED",
        "reader_alive": "CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED",
        "reader_join": "CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED",
        "output_limit": "CURRENT_RESTORE_TOOL_OUTPUT_LIMIT",
        "version_limit": "CURRENT_RESTORE_TOOL_OUTPUT_LIMIT",
        "poll": "CURRENT_RESTORE_TOOL_FAILED",
        "nonzero": "CURRENT_RESTORE_TOOL_FAILED",
        "timeout": "CURRENT_RESTORE_TOOL_TIMEOUT",
    }[kind]
    with pytest.raises(tools.ToolRejected, match=expected) as caught:
        if kind == "version_limit":
            tools._run_process(
                tools._executable("pg_dump"), ["--version"], tools._environment(), version=True
            )
        else:
            tools._run_process(executable, command, environment, dump_path=archive)
    assert caught.value.__context__ is None and PRIVATE not in str(caught.value) + repr(
        caught.value
    )
    assert capsys.readouterr().out + capsys.readouterr().err == ""
    assert len(child.calls) == 1
    for process in child.processes:
        assert process.wait.call_count == 1
        assert process.terminate.call_count <= 1
        assert not hasattr(process, "kill")


def test_native_dump_growth_limit_is_rejection_never_truncation(files, leases, child, monkeypatch):
    executable, command, environment, archive = process_dump(files, leases)
    monkeypatch.setattr(tools, "MAX_DUMP_BYTES", 8)
    with pytest.raises(tools.ToolRejected, match="DUMP_LIMIT"):
        tools._run_process(executable, command, environment, dump_path=archive)
    assert archive.read_bytes() == ARCHIVE


@pytest.mark.parametrize("kind", ["nonzero", "unknown_wait", "post_identity", "log_failure"])
def test_restore_unknown_commit_and_unreaped_tool_preserve_owned_databases(
    files, leases, backup, child, monkeypatch, kind
):
    monkeypatch.setattr(tools, "verify_toolchain", lambda: None)
    monkeypatch.setattr(database, "check_empty", lambda _: None)
    monkeypatch.setattr(database, "check_identity", lambda _: None)
    if kind == "nonzero":
        child.plan["status"] = 1
    elif kind == "unknown_wait":
        child.plan["wait_error"] = subprocess.TimeoutExpired(PRIVATE, 1)
    elif kind == "post_identity":
        monkeypatch.setattr(database, "check_identity", Mock(side_effect=RuntimeError(PRIVATE)))
    else:
        original = Path.open
        monkeypatch.setattr(
            Path,
            "open",
            lambda path, *args, **kwargs: (
                (_ for _ in ()).throw(OSError(PRIVATE))
                if path.name == "restore-tool.log"
                else original(path, *args, **kwargs)
            ),
        )
    code = (
        "CURRENT_RESTORE_TOOL_EXIT_UNCONFIRMED"
        if kind == "unknown_wait"
        else "CURRENT_RESTORE_COMMIT_UNCONFIRMED"
    )
    with pytest.raises(tools.ToolRejected) as caught:
        tools.restore_database(leases.target, backup)
    assert caught.value.code == code and code in tools.PRESERVE_ERRORS
    assert PRIVATE not in str(caught.value) and caught.value.__context__ is None


def test_unknown_error_codes_and_private_output_never_become_diagnostics(
    files, leases, child, capsys
):
    executable, command, environment, archive = process_dump(files, leases)
    child.plan["output"] = PRIVATE.encode()
    result = tools._run_process(executable, command, environment, dump_path=archive)
    tools._log(files.directory, "dump", result=result)
    log = (files.directory / "dump-tool.log").read_text()
    assert PRIVATE not in log and str(tools.ToolRejected(PRIVATE)) == "CURRENT_RESTORE_TOOL_FAILED"
    assert json.loads(log)["output_sha256"] == hashlib.sha256(PRIVATE.encode()).hexdigest()
    assert capsys.readouterr().out + capsys.readouterr().err == ""


@pytest.mark.parametrize(
    "kind", ["read_error", "not_bytes", "oversized_block", "close_error", "late_limit"]
)
def test_exit_zero_waits_for_reader_and_cannot_hide_late_output_failure(files, leases, child, kind):
    executable, command, environment, archive = process_dump(files, leases)
    child.plan["reader_defer"] = True
    if kind == "read_error":
        child.plan["pipe"] = Mock(read1=Mock(side_effect=RuntimeError(PRIVATE)))
    elif kind == "not_bytes":
        child.plan["pipe"] = Mock(read1=Mock(return_value=PRIVATE))
    elif kind == "oversized_block":
        child.plan["pipe"] = Mock(read1=Mock(return_value=b"x" * (tools.READ_BYTES + 1)))
    elif kind == "close_error":
        child.plan["pipe"] = Mock(
            read1=Mock(return_value=b""), close=Mock(side_effect=RuntimeError(PRIVATE))
        )
    else:
        child.plan["output"] = b"x" * (tools.MAX_OUTPUT_BYTES + 1)
    code = "OUTPUT_LIMIT" if kind == "late_limit" else "OUTPUT_FAILED"
    with pytest.raises(tools.ToolRejected, match=code):
        tools._run_process(executable, command, environment, dump_path=archive)
    child.processes[0].wait.assert_called_once()
    assert len(child.threads[0].joins) == 1


def test_version_deadline_includes_its_direct_wait_and_reader_join(files, child, monkeypatch):
    child.plan["status"] = None
    tick = iter([0.0, 4.0, 4.0, 4.0])
    monkeypatch.setattr(tools.time, "monotonic", lambda: next(tick))
    with pytest.raises(tools.ToolRejected, match="TIMEOUT"):
        tools._run_process(
            tools._executable("pg_dump"), ["--version"], tools._environment(), version=True
        )
    assert child.processes[0].wait.call_args.kwargs["timeout"] <= 1.0
    assert child.threads[0].joins[0] <= 1.0


def test_restore_refuses_matching_source_and_target_oids_before_any_resource(files, leases, backup):
    with pytest.raises(tools.ToolRejected, match="TARGET_INVALID"):
        tools.restore_database(replace(leases.target, oid=backup.source_oid), backup)
    tools.subprocess.Popen.assert_not_called()
    database.check_empty.assert_not_called()


def test_dump_final_size_is_rechecked_after_wait_and_eof(files, leases, child, monkeypatch):
    executable, command, environment, archive = process_dump(files, leases)
    original_popen = tools.subprocess.Popen.side_effect
    monkeypatch.setattr(tools, "MAX_DUMP_BYTES", len(ARCHIVE))

    def popen(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        original_wait = process.wait.side_effect

        def wait(**kwargs):
            archive.write_bytes(ARCHIVE + b"last buffered bytes")
            return original_wait(**kwargs)

        process.wait.side_effect = wait
        return process

    tools.subprocess.Popen.side_effect = popen
    with pytest.raises(tools.ToolRejected, match="DUMP_LIMIT"):
        tools._run_process(executable, command, environment, dump_path=archive)
    assert archive.read_bytes() == ARCHIVE + b"last buffered bytes"


@pytest.mark.parametrize("pid", [1234, None, True, 0, -1, 2**32, PRIVATE])
def test_tool_log_pid_is_bounded_and_never_private(files, pid):
    result = tools._Result(0, hashlib.sha256(b"").hexdigest(), pid, b"")
    tools._log(files.directory, "dump", result=result)
    value = json.loads((files.directory / "dump-tool.log").read_text())
    assert value["child_pid"] == (1234 if type(pid) is int and pid == 1234 else None)
    assert PRIVATE not in json.dumps(value)
