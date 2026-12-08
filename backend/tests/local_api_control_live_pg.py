"""Finite owned TEST process acceptance. Import starts no process, DB or listener."""

import ctypes
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import ProxyHandler, build_opener

from current_worker_partial_process import _birth
from process_database_support import RedactedEnvironment
from pydantic import SecretStr
from sqlalchemy import text
from test_release_results_pg import GATES, IDENTITY_FIELDS, fingerprint

from laicai.platform import local_control as control
from laicai.platform.database import create_database_engine
from laicai.platform.runtime_identity import expected_identity

ROOT = Path(__file__).resolve().parents[2]
CONTRACT = "local-api-control-normal-process/v1"
FLAG = "LAICAI_LOCAL_API_CONTROL_ACCEPTANCE"
PORT = 8049
ORIGIN = f"http://127.0.0.1:{PORT}"
PORT_ENV = "LAICAI_LOCAL_API_CONTROL_TEST_PORT"
CAP = 1024 * 1024
PYTHON = ROOT / "backend/.venv/Scripts/python.exe"
SCENARIOS = ("normal", "database-unready", "changed-source", "request-drain")
CONTROL_FILES = ("launch.json", "ready.json", "STOP", "result.json", "completed.json")


def admitted_port(value):
    assert type(value) is int and 1024 <= value <= 65535
    return value


def test_port():
    value = os.environ.get(PORT_ENV)
    if value is None:
        return PORT
    assert type(value) is str and re.fullmatch(r"[1-9][0-9]{3,4}", value)
    return admitted_port(int(value))


def timeout_diagnostic(body):
    # Python's normal Windows text stream uses CRLF. Admit exactly one closed
    # line in either platform representation, never strip arbitrary whitespace.
    assert body in (b"LOCAL_API_CONTROL_UNCONFIRMED\n", b"LOCAL_API_CONTROL_UNCONFIRMED\r\n")


def now():
    return datetime.now(UTC).isoformat()


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def raw(path):
    path = Path(path)
    assert path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1
    assert 0 <= path.stat().st_size <= CAP
    result = path.read_bytes()
    assert len(result) <= CAP
    return result


def read(path):
    def pairs(items):
        result = {}
        for key, value in items:
            assert key not in result
            result[key] = value
        return result

    def invalid(_value):
        raise AssertionError("NONFINITE_OR_FLOAT_EVIDENCE")

    return json.loads(
        raw(path), object_pairs_hook=pairs, parse_float=invalid, parse_constant=invalid
    )


def save(directory, name, value):
    body = json.dumps(value, ensure_ascii=True, allow_nan=False, sort_keys=True, indent=2).encode()
    assert 0 < len(body) <= CAP
    with (directory / name).open("xb") as stream:
        stream.write(body)


def blob(directory, name, body):
    assert type(body) is bytes and len(body) <= CAP
    with (directory / name).open("xb") as stream:
        stream.write(body)
    return {"file": name, "bytes": len(body), "sha256": sha(body)}


def reopen(directory, value):
    assert set(value) == {"file", "bytes", "sha256"}
    path = directory / value["file"]
    assert path.parent == directory and path.name == value["file"]
    body = raw(path)
    assert type(value["bytes"]) is int and len(body) == value["bytes"]
    assert sha(body) == value["sha256"]
    return body


def environment(settings):
    env = RedactedEnvironment(
        {
            k: v
            for k, v in os.environ.items()
            if k.upper()
            in {
                "SYSTEMROOT",
                "WINDIR",
                "TEMP",
                "TMP",
                "LOCALAPPDATA",
                "APPDATA",
                "USERPROFILE",
                "PATH",
            }
        }
    )
    env["LAICAI_DATABASE_URL"] = settings.require_database_url()
    env["PYTHONIOENCODING"] = "utf-8"
    for gate in GATES:
        env["LAICAI_" + gate.upper()] = "false"
    return env


def spawn(directory, name, arguments, env, *, deadline):
    assert time.monotonic() < deadline
    proof = {
        "contract": "local-api-control-original-child/v1",
        "name": name,
        "arguments": [str(value) for value in arguments],
        "started_at": now(),
        "finished_at": None,
        "exit_code": None,
        "exit_confirmed": False,
    }
    with (
        (directory / (name + ".stdout.bin")).open("xb") as out,
        (directory / (name + ".stderr.bin")).open("xb") as err,
    ):
        child = subprocess.Popen(
            arguments,
            cwd=ROOT,
            env=env,
            stdout=out,
            stderr=err,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    proof.update(pid=child.pid, process_identity=_birth(child))
    return child, proof


def finish_child(directory, child, proof, *, deadline, seconds):
    bound = min(deadline, time.monotonic() + seconds)
    while child.poll() is None and time.monotonic() < bound:
        assert all(
            (directory / (proof["name"] + suffix)).stat().st_size <= CAP
            for suffix in (".stdout.bin", ".stderr.bin")
        )
        time.sleep(0.02)
    try:
        assert child.poll() is not None
        proof["exit_code"] = child.wait(timeout=0)
        assert _birth(child) == proof["process_identity"]
        proof["exit_confirmed"] = True
    finally:
        proof["finished_at"] = now()
        for key in ("stdout", "stderr"):
            path = directory / (proof["name"] + f".{key}.bin")
            body = raw(path)
            proof[key] = {"file": path.name, "bytes": len(body), "sha256": sha(body)}
        save(directory, proof["name"] + ".json", proof)
    return proof


def command(directory, name, arguments, env, *, deadline, seconds):
    child, proof = spawn(directory, name, arguments, env, deadline=deadline)
    return finish_child(directory, child, proof, deadline=deadline, seconds=seconds)


def ps(script, *, port=PORT):
    executable = shutil.which("pwsh")
    assert executable is not None
    return [
        executable,
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(ROOT / "scripts" / script),
        "-Port",
        str(admitted_port(port)),
    ]


def cli(seconds, *, port=PORT):
    return [
        str(PYTHON),
        "-m",
        "laicai.local_control",
        "stop",
        "--port",
        str(admitted_port(port)),
        "--timeout-seconds",
        str(seconds),
    ]


def http(directory, name, path, *, status=200, port=PORT):
    record = {
        "url": f"http://127.0.0.1:{admitted_port(port)}" + path,
        "method": "GET",
        "started_at": now(),
    }
    try:
        response = build_opener(ProxyHandler({})).open(record["url"], timeout=5)
    except HTTPError as error:
        response = error
    with response:
        body = response.read(CAP + 1)
        assert len(body) <= CAP
        record.update(
            status=response.status,
            headers=[list(item) for item in response.headers.items()],
            body=blob(directory, name + ".bin", body),
            finished_at=now(),
        )
    save(directory, name + ".json", record)  # Preserve an unexpected response before admission.
    assert record["status"] == status
    value = control.decode(body)
    assert (
        dict((k.lower(), v) for k, v in record["headers"])["content-type"].split(";")[0]
        == "application/json"
    )
    return value, record


def identity(engine):
    with (
        engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection,
        connection.begin(),
    ):
        connection.execute(text("SET TRANSACTION READ ONLY"))
        row = connection.execute(
            text(
                "SELECT current_database(),d.oid,current_user,d.datdba,"
                "shobj_description(d.oid,'pg_database'),"
                "(pg_control_system()).system_identifier::text FROM pg_database d "
                "WHERE d.datname=current_database()"
            )
        ).one()
        assert connection.execute(
            text("SELECT host(inet_server_addr()),inet_server_port()")
        ).one() == ("127.0.0.1", 15432)
    return dict(zip(IDENTITY_FIELDS, row, strict=True))


def _api_pg_ports(pid):
    """Independent outbound IPv4 connection ownership, not a DB application_name guess."""
    from ctypes import wintypes as w

    function = ctypes.WinDLL("iphlpapi", use_last_error=True).GetExtendedTcpTable
    function.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(w.ULONG),
        w.BOOL,
        w.ULONG,
        w.ULONG,
        w.ULONG,
    ]
    function.restype = w.DWORD
    size = w.ULONG()
    assert function(None, ctypes.byref(size), False, socket.AF_INET, 5, 0) == 122
    assert 4 <= size.value <= CAP
    buffer = ctypes.create_string_buffer(size.value)
    assert function(buffer, ctypes.byref(size), False, socket.AF_INET, 5, 0) == 0
    data = buffer.raw[: size.value]
    count = int.from_bytes(data[:4], "little")
    assert 4 + count * 24 <= len(data)
    result = set()
    for index in range(count):
        row = data[4 + index * 24 : 4 + (index + 1) * 24]

        def port(start, row=row):
            return socket.ntohs(int.from_bytes(row[start : start + 4], "little") & 65535)

        if (
            int.from_bytes(row[20:24], "little") == pid
            and port(16) == 15432
            and int.from_bytes(row[:4], "little") == 5
        ):
            assert socket.inet_ntoa(row[4:8]) == socket.inet_ntoa(row[12:16]) == "127.0.0.1"
            result.add(port(8))
    return result


def admin(owned):
    url = owned.engine.url.set(database="postgres").render_as_string(hide_password=False)
    settings = owned.settings.model_copy(update={"database_url": SecretStr(url)})
    return create_database_engine(settings)


def catalog(connection, expected):
    row = connection.execute(
        text(
            "SELECT d.datname,d.oid,current_user,d.datdba,shobj_description(d.oid,'pg_database'),"
            "(pg_control_system()).system_identifier::text,d.datallowconn "
            "FROM pg_database d WHERE d.datname=:name"
        ),
        {"name": expected["database"]},
    ).one()
    assert dict(zip(IDENTITY_FIELDS, row[:6], strict=True)) == expected
    return row[6]


def database_available(owned, ready, *, enabled):
    engine = admin(owned)
    witness = {"enabled": enabled, "started_at": now(), "identity": owned.identity}
    try:
        with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
            assert catalog(connection, owned.identity) is not enabled
            quoted = connection.dialect.identifier_preparer.quote(owned.identity["database"])
            connection.execute(
                text(f"ALTER DATABASE {quoted} ALLOW_CONNECTIONS {'true' if enabled else 'false'}")
            )
            assert catalog(connection, owned.identity) is enabled
            if not enabled:
                ports = _api_pg_ports(ready["server"]["pid"])
                assert ports
                rows = connection.execute(
                    text(
                        "SELECT pid,backend_start,client_port,state,usename,"
                        "host(client_addr),backend_type "
                        "FROM pg_stat_activity WHERE datname=:name ORDER BY pid"
                    ),
                    {"name": owned.identity["database"]},
                ).all()
                assert rows and all(
                    row[2] in ports
                    and tuple(row[3:]) == ("idle", "laicai", "127.0.0.1", "client backend")
                    for row in rows
                )
                witness["terminated_owned_idle"] = []
                for row in rows:
                    assert (
                        connection.scalar(
                            text(
                                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                                "WHERE pid=:pid "
                                "AND backend_start=:born AND datname=:name AND client_port=:port "
                                "AND state='idle' AND usename='laicai' "
                                "AND backend_type='client backend'"
                            ),
                            {
                                "pid": row[0],
                                "born": row[1],
                                "name": owned.identity["database"],
                                "port": row[2],
                            },
                        )
                        is True
                    )
                    witness["terminated_owned_idle"].append(
                        {"pid": row[0], "backend_start": row[1].isoformat(), "client_port": row[2]}
                    )
    finally:
        control.dispose_checked(engine)
    witness["finished_at"] = now()
    return witness


def stopped_files(directory, ready, *, port=PORT):
    private, launch, digest = control._launch(ready["control_directory"], indexed=False)
    assert launch["port"] == admitted_port(port)
    original, ready_hash = control._ready(private, launch, digest)
    assert original == ready
    _, result_hash = control._result(private, launch, digest, ready, ready_hash)
    completed, _ = control._read(private / "completed.json")
    assert completed == control._completed(private, launch, result_hash, 0, 0)
    summaries = {
        name: {"bytes": len(raw(private / name)), "sha256": sha(raw(private / name))}
        for name in CONTROL_FILES
    }
    return {"directory": str(private), "files": summaries, "result_sha256": result_hash}


def _logs(directory, label, *, port=PORT):
    result = {}
    for kind in ("stdout", "stderr"):
        body = raw(ROOT / f"artifacts/backend-{port}.{kind}.log")
        result[kind] = blob(directory, label + f".api-{kind}.bin", body)
    assert reopen(directory, result["stdout"]) == b""
    events = [control.decode(line) for line in reopen(directory, result["stderr"]).splitlines()]
    assert sum(row["event"] == "server_started" for row in events) == 1
    assert sum(row["event"] == "server_stopped" for row in events) == 1
    assert not any(row["event"] == "server_failed" for row in events)
    return result


def _normal_start(owned, directory, label, env, deadline, *, port=PORT):
    assert not control._listeners(port)
    started = command(
        directory,
        label + "-start",
        ps("start-backend.ps1", port=port),
        env,
        deadline=deadline,
        seconds=31,
    )
    assert started["exit_code"] == 0
    index, _ = control._read(control._index(port))
    ready = control.ready(index["control_directory"])
    assert ready["launcher"]["parent_pid"] == started["pid"]
    server, launcher = (
        control.NativeProcess(ready["server"]["pid"]),
        control.NativeProcess(ready["launcher"]["pid"]),
    )
    try:
        assert server.identity == ready["server"] and launcher.identity == ready["launcher"]
        assert server.exit_code() == launcher.exit_code() == 259
        runtime, runtime_http = http(directory, label + "-runtime", "/api/v1/runtime", port=port)
        assert runtime == ready["runtime"]
        healthy, healthy_http = http(directory, label + "-ready", "/api/v1/ready", port=port)
        assert healthy["database"]["status"] == "ready"
        watchlist, watchlist_http = http(
            directory, label + "-watchlist", "/api/v1/watchlist", port=port
        )
        assert watchlist == {"items": [], "total": 0}
        phase = {
            "name": label,
            "started_at": started["started_at"],
            "ready": ready,
            "children": [started],
            "http": [runtime_http, healthy_http, watchlist_http],
            "database_before": fingerprint(owned.engine),
        }
        save(directory, label + "-ready-original.json", ready)
        return phase, server, launcher
    except BaseException:
        server.close()
        launcher.close()
        raise


def _end(owned, directory, phase, server, launcher, deadline, *, port=PORT):
    assert server.wait(min(deadline, time.monotonic() + 10)) == 0
    assert launcher.wait(min(deadline, time.monotonic() + 10)) == 0
    assert not control._listeners(port)
    assert identity(owned.engine) == owned.identity
    phase["native_exit"] = {
        "server": server.identity,
        "launcher": launcher.identity,
        "server_exit_code": 0,
        "launcher_exit_code": 0,
        "witness": "independently_held_windows_native_handles",
        "checked_at": now(),
    }
    phase["controls"] = stopped_files(directory, phase["ready"], port=port)
    phase["api_logs"] = _logs(directory, phase["name"], port=port)
    phase["database_after"] = fingerprint(owned.engine)
    assert phase["database_before"] == phase["database_after"]
    phase["finished_at"] = now()
    save(directory, phase["name"] + ".json", phase)


def _blocked(owned, server_pid, blocker_pid, deadline):
    with owned.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        while time.monotonic() < deadline:
            rows = connection.execute(
                text(
                    "SELECT pid,client_port,pg_blocking_pids(pid) FROM pg_stat_activity "
                    "WHERE datname=current_database() AND state='active' "
                    "AND wait_event_type='Lock' "
                    "AND query LIKE '%watchlist_items%'"
                )
            ).all()
            ports = _api_pg_ports(server_pid)
            matches = [row for row in rows if row[1] in ports and blocker_pid in row[2]]
            if matches:
                assert len(matches) == 1
                return {
                    "api_backend_pid": matches[0][0],
                    "client_port": matches[0][1],
                    "blocking_backend_pid": blocker_pid,
                    "observed_at": now(),
                }
            time.sleep(0.02)
    raise AssertionError("OWNED_HTTP_LOCK_NOT_OBSERVED")


def exercise(owned, directory, receipt, deadline):
    port = test_port()
    assert os.environ.get(FLAG) == "1" and all(
        getattr(owned.settings, key) is False for key in GATES
    )
    assert identity(owned.engine) == owned.identity
    assert not control._listeners(port)
    assert not any(
        (ROOT / f"artifacts/backend-{port}.{kind}.log").exists() for kind in ("stdout", "stderr")
    )
    env = environment(owned.settings)
    receipt.update(
        identity=owned.identity,
        schema_revision="0046_forward_simulation",
        monitor_enabled=False,
        worker=False,
        api_port=port,
        phases=[],
    )
    for label in SCENARIOS:
        assert deadline - time.monotonic() > 20
        phase, server, launcher = _normal_start(owned, directory, label, env, deadline, port=port)
        try:
            if label == "normal":
                phase["children"].append(
                    command(
                        directory,
                        label + "-stop",
                        ps("stop-backend.ps1", port=port),
                        env,
                        deadline=deadline,
                        seconds=31,
                    )
                )
            elif label == "database-unready":
                owned.engine.dispose()
                disabled = False
                try:
                    # Restore even if admission/termination fails after ALTER.
                    disabled = True
                    phase["database_disabled"] = database_available(
                        owned, phase["ready"], enabled=False
                    )
                    value, original = http(
                        directory, label + "-unready", "/api/v1/ready", status=503, port=port
                    )
                    assert value["database"]["status"] == "unreachable"
                    phase["http"].append(original)
                    phase["children"].append(
                        command(
                            directory,
                            label + "-stop",
                            ps("stop-backend.ps1", port=port),
                            env,
                            deadline=deadline,
                            seconds=31,
                        )
                    )
                    assert phase["children"][-1]["exit_code"] == 0
                finally:
                    if disabled:
                        phase["database_restored"] = database_available(
                            owned, phase["ready"], enabled=True
                        )
            elif label == "changed-source":
                probe = (
                    ROOT
                    / "backend/src/laicai"
                    / ("_local_control_probe_" + directory.name.rsplit("-", 1)[-1] + ".py")
                )
                payload = (
                    b'"""Owned local API source identity probe, never imported."""\nVALUE = 1\n'
                )
                before = expected_identity(owned.settings).model_dump(mode="json")
                original_expected = command(
                    directory,
                    label + "-expected-before",
                    [str(PYTHON), "-m", "laicai.platform.runtime_identity", "--expected"],
                    env,
                    deadline=deadline,
                    seconds=15,
                )
                assert (
                    original_expected["exit_code"] == 0
                    and control.decode(reopen(directory, original_expected["stdout"])) == before
                )
                phase["children"].append(original_expected)
                with probe.open("xb") as stream:
                    stream.write(payload)
                try:
                    after = expected_identity(owned.settings).model_dump(mode="json")
                    changed_expected = command(
                        directory,
                        label + "-expected-after",
                        [str(PYTHON), "-m", "laicai.platform.runtime_identity", "--expected"],
                        env,
                        deadline=deadline,
                        seconds=15,
                    )
                    assert (
                        changed_expected["exit_code"] == 0
                        and control.decode(reopen(directory, changed_expected["stdout"])) == after
                    )
                    phase["children"].append(changed_expected)
                    assert before["source_fingerprint"] != after["source_fingerprint"]
                    assert (
                        before["source_fingerprint"]
                        == phase["ready"]["runtime"]["source_fingerprint"]
                    )
                    phase["probe"] = {
                        "file": probe.relative_to(ROOT).as_posix(),
                        "bytes": len(payload),
                        "sha256": sha(payload),
                        "before": before,
                        "after": after,
                        "removed": False,
                    }
                    phase["probe"]["original"] = blob(directory, "changed-source-probe.py", payload)
                    phase["children"].append(
                        command(
                            directory,
                            label + "-refused-start",
                            ps("start-backend.ps1", port=port),
                            env,
                            deadline=deadline,
                            seconds=15,
                        )
                    )
                    assert phase["children"][-1]["exit_code"] != 0
                    assert not (Path(phase["ready"]["control_directory"]) / "STOP").exists()
                    runtime, original = http(
                        directory, label + "-original-runtime", "/api/v1/runtime", port=port
                    )
                    assert runtime == phase["ready"]["runtime"]
                    phase["http"].append(original)
                    changed = RedactedEnvironment(env)
                    changed.update(
                        LAICAI_DATABASE_URL="postgresql+psycopg://dummy:dummy@127.0.0.1:1/dummy",
                        PGHOST="127.0.0.1",
                    )
                    phase["children"].append(
                        command(
                            directory,
                            label + "-stop",
                            ps("stop-backend.ps1", port=port),
                            changed,
                            deadline=deadline,
                            seconds=31,
                        )
                    )
                finally:
                    assert raw(probe) == payload
                    probe.unlink()
                    phase["probe"]["removed"] = True
            else:
                with owned.engine.connect() as lock:
                    transaction = lock.begin()
                    result, failure = [], []
                    request = None
                    try:
                        blocker = lock.scalar(text("SELECT pg_backend_pid()"))
                        lock.execute(text("LOCK TABLE watchlist_items IN ACCESS EXCLUSIVE MODE"))

                        def read_request(result=result, label=label, failure=failure):
                            try:
                                result.append(
                                    http(
                                        directory,
                                        label + "-blocked-get",
                                        "/api/v1/watchlist",
                                        port=port,
                                    )
                                )
                            except BaseException as error:
                                failure.append(error)

                        request = threading.Thread(
                            target=read_request, name="owned-control-http", daemon=True
                        )
                        request.start()
                        phase["blocked"] = _blocked(
                            owned,
                            server.identity["pid"],
                            blocker,
                            min(deadline, time.monotonic() + 1),
                        )
                        timed = command(
                            directory,
                            label + "-timeout",
                            cli(0.25, port=port),
                            env,
                            deadline=deadline,
                            seconds=5,
                        )
                        assert timed["exit_code"] != 0
                        assert reopen(directory, timed["stdout"]) == b""
                        timeout_diagnostic(reopen(directory, timed["stderr"]))
                        private = Path(phase["ready"]["control_directory"])
                        phase["timeout"] = {
                            "receipt_sha256": sha(raw(directory / (label + "-timeout.json"))),
                            "server_active": server.exit_code() == 259,
                            "launcher_active": launcher.exit_code() == 259,
                            "completed_absent": not (private / "completed.json").exists(),
                            "stop_sha256": sha(raw(private / "STOP")),
                            "checked_at": now(),
                        }
                        assert all(
                            phase["timeout"][key] is True
                            for key in ("server_active", "launcher_active", "completed_absent")
                        )
                        phase["children"].append(timed)
                        child, proof = spawn(
                            directory, label + "-stop", cli(10, port=port), env, deadline=deadline
                        )
                        time.sleep(0.3)
                        phase["lock_released_at"] = now()
                        transaction.rollback()
                        phase["children"].append(
                            finish_child(directory, child, proof, deadline=deadline, seconds=11)
                        )
                    finally:
                        if transaction.is_active:
                            transaction.rollback()
                        if request is not None:
                            request.join(max(0, min(5, deadline - time.monotonic())))
                            assert not request.is_alive()
                    assert (
                        not failure
                        and len(result) == 1
                        and result[0][0] == {"items": [], "total": 0}
                    )
                    phase["http"].append(result[0][1])
                assert sha(raw(private / "STOP")) == phase["timeout"]["stop_sha256"]
            assert phase["children"][-1]["exit_code"] == 0
            _end(owned, directory, phase, server, launcher, deadline, port=port)
            receipt["phases"].append(phase)
        finally:
            server.close()
            launcher.close()


def revalidate(output, *, receipt_name="receipt.json"):
    output = Path(output)
    receipt = read(output / receipt_name)
    assert set(receipt) == {
        "contract",
        "status",
        "started_at",
        "finished_at",
        "identity",
        "schema_revision",
        "monitor_enabled",
        "worker",
        "api_port",
        "phases",
    }
    assert receipt["contract"] == CONTRACT and receipt["status"] == "passed"
    assert receipt["schema_revision"] == "0046_forward_simulation"
    assert set(receipt["identity"]) == set(IDENTITY_FIELDS)
    assert receipt["identity"]["owner"] == "laicai" and receipt["identity"]["owner_oid"] == 10
    assert type(receipt["identity"]["oid"]) is int and receipt["identity"]["oid"] > 0
    port = admitted_port(receipt["api_port"])
    origin = f"http://127.0.0.1:{port}"
    assert receipt["monitor_enabled"] is False and receipt["worker"] is False
    assert [phase["name"] for phase in receipt["phases"]] == list(SCENARIOS)
    begin, end = control.clock(receipt["started_at"]), control.clock(receipt["finished_at"])
    all_children, documents = [], []
    all_instances = set()
    for phase in receipt["phases"]:
        assert control.clock(phase["started_at"]) >= begin
        assert control.clock(phase["finished_at"]) <= end
        assert phase["database_before"] == phase["database_after"]
        db = phase["database_before"]
        assert (
            len(db) == 72
            and len(db["triggers"]) == 106
            and len(db["sequence_state"]) == len(db["sequence_definition"]) == 13
        )
        assert read(output / (phase["name"] + ".json")) == phase
        ready = phase["ready"]
        instance = ready["runtime"]["api_instance_id"]
        assert instance not in all_instances
        all_instances.add(instance)
        assert read(output / (phase["name"] + "-ready-original.json")) == ready
        assert (
            phase["native_exit"]["server"] == ready["server"]
            and phase["native_exit"]["launcher"] == ready["launcher"]
        )
        assert (
            phase["native_exit"]["server_exit_code"]
            == phase["native_exit"]["launcher_exit_code"]
            == 0
        )
        assert phase["native_exit"]["witness"] == "independently_held_windows_native_handles"
        assert (
            control.clock(phase["started_at"])
            <= control.clock(phase["native_exit"]["checked_at"])
            <= control.clock(phase["finished_at"])
        )
        assert phase["controls"] == stopped_files(output, ready, port=port)
        expected_children = [phase["name"] + "-start"]
        if phase["name"] == "changed-source":
            expected_children += [
                phase["name"] + suffix
                for suffix in ("-expected-before", "-expected-after", "-refused-start")
            ]
        elif phase["name"] == "request-drain":
            expected_children.append(phase["name"] + "-timeout")
        expected_children.append(phase["name"] + "-stop")
        assert [child["name"] for child in phase["children"]] == expected_children
        for child in phase["children"]:
            assert read(output / (child["name"] + ".json")) == child
            assert child["exit_confirmed"] is True and type(child["exit_code"]) is int
            assert control.clock(child["started_at"]) <= control.clock(child["finished_at"]) <= end
            assert set(child["process_identity"]) == {"pid", "created_at_ticks", "witness"}
            assert child["process_identity"]["pid"] == child["pid"]
            assert child["process_identity"]["witness"] == "original_windows_process_handle"
            assert int(child["process_identity"]["created_at_ticks"]) > 0
            reopen(output, child["stdout"])
            reopen(output, child["stderr"])
            expected_failure = child["name"].endswith(("-timeout", "-refused-start"))
            assert (child["exit_code"] != 0) is expected_failure
            arguments = child["arguments"]
            if child["name"].endswith(("-expected-before", "-expected-after")):
                assert arguments[1:] == ["-m", "laicai.platform.runtime_identity", "--expected"]
            elif phase["name"] == "request-drain" and not child["name"].endswith("-start"):
                seconds = "0.25" if child["name"].endswith("-timeout") else "10"
                assert arguments[1:] == [
                    "-m",
                    "laicai.local_control",
                    "stop",
                    "--port",
                    str(port),
                    "--timeout-seconds",
                    seconds,
                ]
            else:
                script = (
                    "start-backend.ps1" if child["name"].endswith("-start") else "stop-backend.ps1"
                )
                assert arguments[1:] == [
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(ROOT / "scripts" / script),
                    "-Port",
                    str(port),
                ]
            all_children.append(child)
        start = phase["children"][0]
        assert ready["launcher"]["parent_pid"] == start["pid"]
        assert (
            int(start["process_identity"]["created_at_ticks"])
            <= ready["launcher"]["created_at_ticks"]
            <= ready["server"]["created_at_ticks"]
        )
        assert (
            control.clock(start["started_at"])
            <= control.clock(ready["runtime"]["started_at"])
            <= control.clock(start["finished_at"])
        )
        expected_http = [
            (origin + path, 200)
            for path in ("/api/v1/runtime", "/api/v1/ready", "/api/v1/watchlist")
        ]
        if phase["name"] != "normal":
            path = {
                "database-unready": "/api/v1/ready",
                "changed-source": "/api/v1/runtime",
                "request-drain": "/api/v1/watchlist",
            }[phase["name"]]
            expected_http.append(
                (origin + path, 503 if phase["name"] == "database-unready" else 200)
            )
        assert [(item["url"], item["status"]) for item in phase["http"]] == expected_http
        for item in phase["http"]:
            assert set(item) == {
                "url",
                "method",
                "started_at",
                "status",
                "headers",
                "body",
                "finished_at",
            }
            body = reopen(output, item["body"])
            assert read(output / (Path(item["body"]["file"]).stem + ".json")) == item
            assert type(item["headers"]) is list and all(
                type(pair) is list and len(pair) == 2 and all(type(v) is str for v in pair)
                for pair in item["headers"]
            )
            headers = {key.lower(): value for key, value in item["headers"]}
            assert len(headers) == len(item["headers"])
            assert headers["content-type"].split(";")[0] == "application/json"
            if item["url"].endswith(("/runtime", "/watchlist")):
                assert headers["cache-control"] == "no-store"
            assert item["method"] == "GET" and item["url"] in {
                origin + path for path in ("/api/v1/runtime", "/api/v1/ready", "/api/v1/watchlist")
            }
            assert control.clock(item["started_at"]) <= control.clock(item["finished_at"]) <= end
            data = control.decode(body)
            if item["url"].endswith("/runtime"):
                assert data == ready["runtime"] and item["status"] == 200
            elif item["url"].endswith("/watchlist"):
                assert data == {"items": [], "total": 0} and item["status"] == 200
            else:
                assert item["status"] in (200, 503) and data["database"]["status"] == (
                    "ready" if item["status"] == 200 else "unreachable"
                )
            documents.append(item)
        for value in phase["api_logs"].values():
            reopen(output, value)
        assert reopen(output, phase["api_logs"]["stdout"]) == b""
        logs = [
            control.decode(line)
            for line in reopen(output, phase["api_logs"]["stderr"]).splitlines()
        ]
        assert (
            sum(row["event"] == "server_started" for row in logs)
            == sum(row["event"] == "server_stopped" for row in logs)
            == 1
        )
        assert not any(row["event"] == "server_failed" for row in logs)
    assert (
        len(all_children) == 12
        and len({c["process_identity"]["created_at_ticks"] for c in all_children}) == 12
    )
    changed, drain = receipt["phases"][2:]
    unready = receipt["phases"][1]
    assert (
        unready["database_disabled"]["enabled"] is False
        and unready["database_restored"]["enabled"] is True
    )
    assert (
        unready["database_disabled"]["identity"]
        == unready["database_restored"]["identity"]
        == receipt["identity"]
    )
    assert unready["database_disabled"]["terminated_owned_idle"]
    assert all(
        phase["database_before"] == receipt["phases"][0]["database_before"]
        for phase in receipt["phases"]
    )
    assert changed["probe"]["removed"] is True and not (ROOT / changed["probe"]["file"]).exists()
    probe_bytes = reopen(output, changed["probe"]["original"])
    assert (
        len(probe_bytes) == changed["probe"]["bytes"]
        and sha(probe_bytes) == changed["probe"]["sha256"]
    )
    for suffix in ("before", "after"):
        child = next(c for c in changed["children"] if c["name"].endswith("-expected-" + suffix))
        assert control.decode(reopen(output, child["stdout"])) == changed["probe"][suffix]
    assert (
        changed["probe"]["before"]["source_fingerprint"]
        != changed["probe"]["after"]["source_fingerprint"]
    )
    assert (
        changed["probe"]["before"]["source_fingerprint"]
        == changed["ready"]["runtime"]["source_fingerprint"]
    )
    assert sha(raw(output / "request-drain-timeout.json")) == drain["timeout"]["receipt_sha256"]
    timed = next(child for child in drain["children"] if child["name"].endswith("-timeout"))
    assert reopen(output, timed["stdout"]) == b""
    timeout_diagnostic(reopen(output, timed["stderr"]))
    assert all(
        drain["timeout"][key] is True
        for key in ("server_active", "launcher_active", "completed_absent")
    )
    assert drain["controls"]["files"]["STOP"]["sha256"] == drain["timeout"]["stop_sha256"]
    assert (
        control.clock(drain["blocked"]["observed_at"])
        <= control.clock(drain["timeout"]["checked_at"])
        <= control.clock(drain["lock_released_at"])
    )
    assert len(documents) == 15
    return receipt["identity"].copy()
