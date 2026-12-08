"""One current-user host, two loopback apps, and one original owned PostgreSQL.

STOP is a private original-run capability. Timeouts retain unknown outcomes;
there is deliberately no terminate/kill, port adoption, SQL stop or migration.
"""

import asyncio
import contextlib
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

from laicai.market import monitor_runtime as profile
from laicai.platform import local_control as control

ACTIVE = "monitor-runtime-active/v1"
LAUNCH = "monitor-runtime-launch/v1"
READY = "monitor-runtime-ready/v1"
STOP = "monitor-runtime-stop/v1"
RESULT = "monitor-runtime-result/v1"
COMPLETED = "monitor-runtime-completed/v1"
LAUNCH_V2 = "monitor-runtime-launch/v2"
LAUNCH_V3 = "monitor-runtime-launch/v3"
READY_V2 = "monitor-runtime-ready/v2"
STOP_V2 = "monitor-runtime-stop/v2"
RESULT_V2 = "monitor-runtime-result/v2"
COMPLETED_V2 = "monitor-runtime-completed/v2"
RELAY_LAUNCH = "monitor-relay-launch/v1"
RELAY_READY = "monitor-relay-ready/v1"
RELAY_STOP = "monitor-relay-stop/v1"
RELAY_RESULT = "monitor-relay-result/v1"
RELAY_TICKET_KEYS = {"port", "config_sha256", "ready_sha256", "server", "launcher"}
_RETAINED = []


def child_environment():
    wanted = {
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "COMSPEC",
        "PATH",
        "PATHEXT",
        "TEMP",
        "TMP",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
    }
    return {key: value for key, value in os.environ.items() if key.upper() in wanted} | {
        "LANG": "C",
        "LC_ALL": "C",
    }


def admit_environment():
    profile.require(not any(key.upper().startswith(("PG", "LAICAI_")) for key in os.environ))


def safe_settings(raw, bootstrap, document):
    from pydantic import SecretStr

    from laicai.market.intraday_public import PublicMonitorSettings
    from laicai.platform.config import Settings

    # Explicit values defeat BaseSettings fallback, including future default-off gates.
    local = {
        key: field.get_default(call_default_factory=True)
        for key, field in Settings.model_fields.items()
    }
    local.update(
        database_url=SecretStr(raw),
        static_dir=Path(document["static_dir"]),
        intraday_monitor_enabled=True,
        intraday_source_url=(
            SecretStr(f"http://127.0.0.1:{document['relay']['port']}/api/v1/quotes")
            if document.get("contract") == profile.PROFILE_V2
            else None
        ),
    )
    if document.get("opportunities") is not None:
        from laicai.market.opportunities_runtime import load_configuration

        opportunity = control.closed(document["opportunities"], {"root", "config_sha256"})
        load_configuration(opportunity["root"], opportunity["config_sha256"])
        local.update(
            opportunities_root=Path(opportunity["root"]),
            opportunities_runtime_sha256=opportunity["config_sha256"],
            # This controlled source revision explicitly enables the bounded daily
            # chart projection. The frozen binding and current source-use review
            # remain mandatory; this setting does not establish provider rights.
            opportunities_charts_public=True,
        )
    public = {
        key: field.get_default(call_default_factory=True)
        for key, field in PublicMonitorSettings.model_fields.items()
    }
    public.update(
        enabled=True,
        allowed_origin=document["public_origin"],
        database_url=None,
        intraday_monitor_enabled=False,
        intraday_source_url=None,
    )
    return Settings(**local), PublicMonitorSettings(**public)


def bind_socket(port):
    profile.require(not control._listeners(port))
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", port))
        listener.listen(128)
        listener.setblocking(False)
        return listener
    except BaseException:
        listener.close()
        raise


def pg_command(bootstrap, operation):
    data, binary = Path(bootstrap["data_dir"]), Path(bootstrap["pg_bin"])
    if operation == "inspect":
        return [str(binary / "pg_controldata.exe"), "-D", str(data)]
    if operation == "start":
        return [
            str(binary / "postgres.exe"),
            "-D",
            str(data),
            "-h",
            "127.0.0.1",
            "-p",
            str(bootstrap["pg_port"]),
            "-c",
            "max_connections=20",
            "-c",
            "shared_buffers=32MB",
        ]
    profile.require(operation == "stop")
    return [str(binary / "pg_ctl.exe"), "stop", "-D", str(data), "-m", "smart", "-W"]


def verify_offline(bootstrap):
    profile.require(not (Path(bootstrap["data_dir"]) / "postmaster.pid").exists())
    child = subprocess.Popen(
        pg_command(bootstrap, "inspect"),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_environment(),
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        stdout, stderr = child.communicate(timeout=15)
        profile.require(child.returncode == 0 and not stderr and len(stdout) <= 32768)
        import re

        matches = re.findall(rb"^Database system identifier:\s*([0-9]+)\s*$", stdout, re.M)
        profile.require(matches == [bootstrap["identity"]["system_identifier"].encode("ascii")])
    except BaseException:
        if child.poll() is None:
            _RETAINED.append(child)
        raise


def _stop_request(directory, launch, launch_hash, ready, ready_hash):
    value = {
        "contract": STOP,
        "run_id": directory.name,
        "launch_sha256": launch_hash,
        "ready_sha256": ready_hash,
        "nonce": launch["nonce"],
        "host": launch["host"],
        "postgres": ready["postgres"],
        "requested_at": control.now(),
    }
    if launch["contract"] in {LAUNCH_V2, LAUNCH_V3}:
        value.update(contract=STOP_V2, relay=ready["relay"])
    return value


def _admit_relay_ticket(value, launch):
    control.closed(value, RELAY_TICKET_KEYS)
    profile.require(value["port"] == launch["ports"][3])
    profile.require(value["config_sha256"] == launch["relay_config_sha256"])
    profile.require(
        type(value["ready_sha256"]) is str and control.HASH.fullmatch(value["ready_sha256"])
    )
    server = control._native(value["server"])
    launcher = value["launcher"]
    if launcher is not None:
        control._native(launcher)
        profile.require(launcher["parent_pid"] == launch["host"]["pid"])
        profile.require(
            server["parent_pid"] == launcher["pid"] and server["pid"] != launcher["pid"]
        )
        profile.require(server["created_at_ticks"] >= launcher["created_at_ticks"])
    else:
        profile.require(server["parent_pid"] == launch["host"]["pid"])
    profile.require(server["created_at_ticks"] >= launch["host"]["created_at_ticks"])
    return value


def _relay_documents(directory, launch, ticket):
    """Reopen only original controls; never read current profile/environment to stop."""
    _admit_relay_ticket(ticket, launch)
    config, _ = control._read(directory / "relay/config.json")
    control.closed(config, {"contract", "run_id", "nonce", "host", "relay", "config_sha256"})
    control.closed(config["relay"], profile.relay_config_keys(config["relay"]))
    expected = {
        "contract": RELAY_LAUNCH,
        "run_id": directory.name,
        "nonce": launch["nonce"],
        "host": launch["host"],
        "relay": config["relay"],
        "config_sha256": ticket["config_sha256"],
    }
    profile.require(control.encode(config) == control.encode(expected))
    profile.require(profile.digest(config["relay"]) == ticket["config_sha256"])
    profile.require(config["relay"]["port"] == ticket["port"])
    ready, ready_hash = control._read(directory / "relay/ready.json")
    profile.require(ready_hash == ticket["ready_sha256"])
    profile.require(type(ready) is dict and type(ready.get("pid")) is int)
    profile.require(
        ready
        == {
            "contract": RELAY_READY,
            "run_id": directory.name,
            "nonce": launch["nonce"],
            "config_sha256": ticket["config_sha256"],
            "pid": ticket["server"]["pid"],
        }
    )
    return config


def _relay_stop_request(directory, launch, ticket):
    return {
        "contract": RELAY_STOP,
        "run_id": directory.name,
        "nonce": launch["nonce"],
        "config_sha256": ticket["config_sha256"],
        "ready_sha256": ticket["ready_sha256"],
    }


def _relay_stopped(directory, launch, ticket):
    _relay_documents(directory, launch, ticket)
    stop, _ = control._read(directory / "relay/STOP")
    profile.require(stop == _relay_stop_request(directory, launch, ticket))
    result, result_hash = control._read(directory / "relay/result.json")
    profile.require(
        result
        == _relay_stop_request(directory, launch, ticket)
        | {
            "contract": RELAY_RESULT,
            "status": "stopped",
            "inflight_drained": True,
        }
    )
    # JSON bool must never stand in for an exit/drain integer or vice versa.
    profile.require(type(result["inflight_drained"]) is bool)
    return ticket | {
        "result_sha256": result_hash,
        "server_exit_code": 0,
        "launcher_exit_code": 0 if ticket["launcher"] is not None else None,
        "inflight_drained": True,
        "handles_closed": True,
    }


class RelayProcess:
    """Owned SDK child. No DB, collector, arbitrary command or kill capability."""

    def __init__(self, directory, launch, document, *, cadence_dir=None):
        self.directory, self.launch, self.document = directory, launch, document
        self.cadence_dir = cadence_dir
        self.child = self.server = self.launcher = self.ticket = None
        self.stop_attempted = False
        self.summary = None

    def start(self):
        relay = self.document["relay"]
        profile.require(not control._listeners(relay["port"]))
        private = control._private(self.directory / "relay", create=True)
        cache = control._private(private / "bytecode", create=True)
        config = {
            "contract": RELAY_LAUNCH,
            "run_id": self.directory.name,
            "nonce": self.launch["nonce"],
            "host": self.launch["host"],
            "relay": relay,
            "config_sha256": profile.digest(relay),
        }
        control._write(private / "config.json", config)
        manifest, _ = profile.relay_manifest(relay["environment_manifest"])
        with (private / "relay.log").open("xb") as stream:
            arguments = [
                relay["python"],
                "-I",
                "-B",
                "-X",
                f"pycache_prefix={cache}",
                relay["script"],
                "--control-dir",
                str(private),
                "--config",
                str(private / "config.json"),
            ]
            if self.cadence_dir is not None:
                arguments.extend(["--cadence-dir", str(self.cadence_dir)])
            self.child = subprocess.Popen(
                arguments,
                stdin=subprocess.DEVNULL,
                stdout=stream,
                stderr=subprocess.STDOUT,
                env=child_environment(),
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        self.launcher = control.NativeProcess(self.child.pid)
        profile.require(self.launcher.identity["parent_pid"] == self.launch["host"]["pid"])
        profile.require(control._same_path(self.launcher.identity["image"], relay["python"]))
        deadline = time.monotonic() + 30
        while True:
            profile.require(self.child.poll() is None and self.launcher.exit_code() == 259)
            profile.require(time.monotonic() < deadline)
            try:
                ready, ready_hash = control._read(private / "ready.json")
                break
            except control.NotReady:
                time.sleep(0.1)
        control.closed(ready, {"contract", "run_id", "nonce", "config_sha256", "pid"})
        profile.require(type(ready["pid"]) is int and 0 < ready["pid"] < 2**32)
        profile.require(
            ready
            == {
                "contract": RELAY_READY,
                "run_id": self.directory.name,
                "nonce": self.launch["nonce"],
                "config_sha256": config["config_sha256"],
                "pid": ready["pid"],
            }
        )
        if ready["pid"] == self.child.pid:
            self.server = self.launcher
        else:
            self.server = control.NativeProcess(ready["pid"])
            profile.require(
                control._same_path(self.server.identity["image"], manifest["base_python"])
            )
        ticket = {
            "port": relay["port"],
            "config_sha256": config["config_sha256"],
            "ready_sha256": ready_hash,
            "server": self.server.identity,
            "launcher": self.launcher.identity if self.launcher is not self.server else None,
        }
        _admit_relay_ticket(ticket, self.launch)
        self.ensure_alive()
        profile.require(control._listeners(relay["port"]) == {self.server.identity["pid"]})
        self.ticket = ticket
        return ticket

    def ensure_alive(self):
        profile.require(self.server is not None and self.server.exit_code() == 259)
        profile.require(self.launcher.exit_code() == 259 and self.child.poll() is None)

    def stop(self):
        profile.require(self.ticket is not None and not self.stop_attempted)
        self.stop_attempted = True
        _relay_documents(self.directory, self.launch, self.ticket)
        control._write(
            self.directory / "relay/STOP",
            _relay_stop_request(
                self.directory,
                self.launch,
                self.ticket,
            ),
        )
        # The parent collector is already drained. Keep unlimited cooperative
        # child drain, with no timeout escalation and no process cancellation.
        for native in (self.server, self.launcher):
            while native.exit_code() == 259:
                time.sleep(0.1)
            profile.require(native.exit_code() == 0)
        profile.require(self.child.wait() == 0)
        profile.require(not control._listeners(self.ticket["port"]))
        summary = _relay_stopped(self.directory, self.launch, self.ticket)
        self.server.close()
        if self.launcher is not self.server:
            self.launcher.close()
        profile.require(self.server.cleanup_confirmed is self.launcher.cleanup_confirmed is True)
        self.summary = summary
        return summary


def admit_stop(value, directory, launch, launch_hash, ready, ready_hash):
    expected = _stop_request(directory, launch, launch_hash, ready, ready_hash)
    control.closed(value, expected)
    expected["requested_at"] = value["requested_at"]
    profile.require(control.encode(value) == control.encode(expected))
    profile.require(
        control.clock(launch["created_at"])
        <= control.clock(value["requested_at"])
        <= control.clock(control.now())
    )
    return value


def read_run(root):
    root = profile.private_root(root)
    index, index_hash = control._read(root / "active.json")
    control.closed(index, {"contract", "run_id", "launch_sha256"})
    profile.require(index["contract"] == ACTIVE and control.ID.fullmatch(index["run_id"]))
    directory = control._private(root / "runs" / index["run_id"])
    launch, launch_hash = control._read(directory / "launch.json")
    profile.require(
        type(launch) is dict and launch.get("contract") in {LAUNCH, LAUNCH_V2, LAUNCH_V3}
    )
    v2 = launch["contract"] in {LAUNCH_V2, LAUNCH_V3}
    v3 = launch["contract"] == LAUNCH_V3
    control.closed(
        launch,
        {
            "contract",
            "run_id",
            "root",
            "owner_sid",
            "profile_sha256",
            "created_at",
            "nonce",
            "host",
            "launcher",
            "ports",
        }
        | ({"relay_config_sha256"} if v2 else set())
        | (
            {"deployment_id", "deployment_sha256", "supervision_id", "generation_id"}
            if v3
            else set()
        ),
    )
    profile.require(launch["run_id"] == directory.name)
    if v3:
        # STOP admission uses original controls, never current profile,
        # deployment, credentials, SQL or source/configuration fingerprints.
        for name in ("deployment_id", "supervision_id", "generation_id"):
            profile.require(type(launch[name]) is str and control.ID.fullmatch(launch[name]))
        profile.require(
            type(launch["deployment_sha256"]) is str
            and control.HASH.fullmatch(launch["deployment_sha256"])
        )
    if v2:
        profile.require(type(launch["relay_config_sha256"]) is str)
        profile.require(control.HASH.fullmatch(launch["relay_config_sha256"]))
    profile.require(
        launch["root"] == str(root) and launch["owner_sid"] == profile.windows.current_sid()
    )
    profile.require(index["launch_sha256"] == launch_hash)
    profile.require(type(launch["nonce"]) is str and control.HASH.fullmatch(launch["nonce"]))
    profile.require(
        type(launch["profile_sha256"]) is str and control.HASH.fullmatch(launch["profile_sha256"])
    )
    control._native(launch["host"])
    if launch["launcher"] is not None:
        control._native(launch["launcher"])
        profile.require(launch["host"]["parent_pid"] == launch["launcher"]["pid"])
    control.clock(launch["created_at"])
    ports = launch["ports"]
    profile.require(
        type(ports) is list
        and len(ports) == len(set(ports)) == (4 if v2 else 3)
        and all(type(port) is int and 1024 <= port <= 65535 for port in ports)
    )
    ready, ready_hash = control._read(directory / "ready.json")
    control.closed(
        ready,
        {"contract", "run_id", "launch_sha256", "host", "postgres"} | ({"relay"} if v2 else set()),
    )
    profile.require(
        ready["contract"] == (READY_V2 if v2 else READY)
        and ready["run_id"] == directory.name
        and ready["launch_sha256"] == launch_hash
        and ready["host"] == launch["host"]
    )
    control._native(ready["postgres"])
    profile.require(ready["postgres"]["parent_pid"] == launch["host"]["pid"])
    if v2:
        _relay_documents(directory, launch, ready["relay"])
    return root, directory, index_hash, launch, launch_hash, ready, ready_hash


def _process_ids():
    """One complete native snapshot proves absence; access denial never does."""
    import ctypes
    from ctypes import wintypes as w

    profile.require(os.name == "nt")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    class Entry(ctypes.Structure):
        _fields_ = [
            ("size", w.DWORD),
            ("usage", w.DWORD),
            ("pid", w.DWORD),
            ("heap", ctypes.c_size_t),
            ("module", w.DWORD),
            ("threads", w.DWORD),
            ("parent", w.DWORD),
            ("priority", w.LONG),
            ("flags", w.DWORD),
            ("image", w.WCHAR * 260),
        ]

    kernel.CreateToolhelp32Snapshot.argtypes = [w.DWORD, w.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = w.HANDLE
    for name in ("Process32FirstW", "Process32NextW"):
        function = getattr(kernel, name)
        function.argtypes = [w.HANDLE, ctypes.POINTER(Entry)]
        function.restype = w.BOOL
    kernel.CloseHandle.argtypes = [w.HANDLE]
    kernel.CloseHandle.restype = w.BOOL
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS, local only.
    profile.require(snapshot not in (None, ctypes.c_void_p(-1).value))
    try:
        entry = Entry()
        entry.size = ctypes.sizeof(Entry)
        profile.require(kernel.Process32FirstW(snapshot, ctypes.byref(entry)))
        values = set()
        while True:
            profile.require(entry.pid not in values and len(values) < 65536)
            values.add(entry.pid)
            if not kernel.Process32NextW(snapshot, ctypes.byref(entry)):
                profile.require(ctypes.get_last_error() == 18)  # ERROR_NO_MORE_FILES only.
                break
        return values
    finally:
        # A failed close is unknown, never a successful absence observation.
        profile.require(kernel.CloseHandle(snapshot))


def _observe_native(expected, process_ids):
    if expected is None:
        return {"expected": None, "state": "not_applicable", "actual": None, "exit_code": None}
    control._native(expected)
    value = {"expected": expected, "state": "unconfirmed", "actual": None, "exit_code": None}
    if expected["pid"] not in process_ids:
        value["state"] = "absent"
        return value
    try:
        with control.NativeProcess(expected["pid"]) as native:
            actual, code = native.identity, native.exit_code()
            control._native(actual)
            profile.require(
                actual["pid"] == expected["pid"] and type(code) is int and 0 <= code < 2**32
            )
            value.update(actual=actual, exit_code=code)
            if actual["created_at_ticks"] != expected["created_at_ticks"]:
                value["state"] = "reused"
            elif control.encode(actual) == control.encode(expected):
                value["state"] = "original_running" if code == 259 else "original_exited"
        profile.require(native.cleanup_confirmed is True)
    except Exception:
        value["state"] = "unconfirmed"
    return value


def diagnose(root):
    """Read controls, native identities and local listener tables; no secrets/SQL/HTTP."""
    names = ("host", "host_launcher", "postgres", "relay_server", "relay_launcher")
    result = {
        "contract": "monitor-runtime-diagnosis/v1",
        "observed_at": control.now(),
        "profile_id": None,
        "owner_sid": None,
        "profile_sha256": None,
        "bootstrap_sha256": None,
        "active_sha256": None,
        "run_id": None,
        "launch_sha256": None,
        "ready_sha256": None,
        "active_present": None,
        "running_lock_present": None,
        "postmaster_pid_present": None,
        "original_run_outcome": "unknown",
        "state": "unconfirmed",
        "reason": "OWNERSHIP_UNCONFIRMED",
        "source_status": "not_checked",
        "processes": {
            name: {"expected": None, "state": "unconfirmed", "actual": None, "exit_code": None}
            for name in names
        },
        "listeners": {},
    }
    try:
        root, document, bootstrap, seal = profile.load_profile(root, current=False)
        result.update(
            profile_id=root.name,
            owner_sid=document["owner_sid"],
            profile_sha256=seal,
            bootstrap_sha256=document["bootstrap_sha256"],
            active_present=(root / "active.json").exists(),
            running_lock_present=(root / "running.lock").exists(),
            postmaster_pid_present=(Path(bootstrap["data_dir"]) / "postmaster.pid").exists(),
        )
        ports = [bootstrap[key] for key in ("local_port", "public_port", "pg_port")]
        if document["contract"] == profile.PROFILE_V2:
            ports.append(document["relay"]["port"])
        if not result["active_present"]:
            result["listeners"] = {str(port): sorted(control._listeners(port)) for port in ports}
            result["reason"] = (
                "CONTROL_INCOMPLETE"
                if result["running_lock_present"]
                else ("PORT_OCCUPIED" if any(result["listeners"].values()) else "NO_ACTIVE_RUNTIME")
            )
            if result["reason"] == "NO_ACTIVE_RUNTIME":
                result.update(state="offline", original_run_outcome="not_started")
            return result
        root, directory, index_hash, launch, launch_hash, ready, ready_hash = read_run(root)
        profile.require(launch["profile_sha256"] == seal and launch["ports"] == ports)
        result.update(
            active_sha256=index_hash,
            run_id=directory.name,
            launch_sha256=launch_hash,
            ready_sha256=ready_hash,
        )
        expected = dict(
            zip(
                names,
                (
                    launch["host"],
                    launch["launcher"],
                    ready["postgres"],
                    ready.get("relay", {}).get("server"),
                    ready.get("relay", {}).get("launcher"),
                ),
                strict=True,
            )
        )
        process_ids = _process_ids()
        result["processes"] = {
            name: _observe_native(value, process_ids) for name, value in expected.items()
        }
        result["listeners"] = {str(port): sorted(control._listeners(port)) for port in ports}
        later_ids = _process_ids()
        for value in result["processes"].values():
            if value["state"] == "absent" and value["expected"]["pid"] in later_ids:
                value["state"] = "unconfirmed"
        observations = [
            item["state"]
            for item in result["processes"].values()
            if item["state"] != "not_applicable"
        ]
        controls_missing = not result["running_lock_present"]
        if controls_missing:
            result["reason"] = "CONTROL_INCOMPLETE"
        elif all(state in {"absent", "reused"} for state in observations):
            if any(result["listeners"].values()):
                result["reason"] = "PORT_OCCUPIED"
            elif any(
                (directory / name).exists() for name in ("STOP", "result.json", "completed.json")
            ):
                result["reason"] = "ORIGINAL_STOP_UNCONFIRMED"
            else:
                result.update(state="orphaned", reason="ORIGINAL_PROCESSES_NOT_RUNNING")
        elif all(state == "original_running" for state in observations):
            owners = [launch["host"]["pid"], launch["host"]["pid"], ready["postgres"]["pid"]]
            if len(ports) == 4:
                owners.append(ready["relay"]["server"]["pid"])
            if all(
                result["listeners"][str(port)] == [pid]
                for port, pid in zip(ports, owners, strict=True)
            ):
                result.update(state="running", reason="NATIVE_RUNNING_SOURCE_UNCHECKED")
            else:
                result["reason"] = "LISTENER_MISMATCH"
        else:
            result["reason"] = "NATIVE_OBSERVATION_UNCONFIRMED"
    except Exception:
        # No exception text, current source requirements, decryption or repair.
        result.update(state="unconfirmed", reason="OWNERSHIP_UNCONFIRMED")
    return result


def retire_admission(root):
    """Read-only proof for disabling one orphaned task; no repair authority."""
    diagnosis = diagnose(root)
    profile.require(diagnosis["state"] == "orphaned")
    root = profile.private_root(root)
    task = "\\LaicaiMonitor_" + root.name
    intent, intent_hash = control._read(root / "task-install-intent.json")
    control.closed(
        intent,
        {"contract", "task", "root", "sid", "expected_xml_sha256", "status", "recorded_at_utc"},
    )
    profile.require(intent["contract"] == "monitor-task-install/v1")
    profile.require(intent["task"] == task and intent["root"] == str(root))
    profile.require(intent["sid"] == diagnosis["owner_sid"] == profile.windows.current_sid())
    profile.require(intent["status"] == "outcome_unconfirmed")
    profile.require(type(intent["recorded_at_utc"]) is str)
    expected = profile.regular_bytes(root / "task-expected.xml", 32768)
    registered = profile.regular_bytes(root / "task-registered.xml", 32768)
    import hashlib

    expected_hash = hashlib.sha256(expected).hexdigest()
    registered_hash = hashlib.sha256(registered).hexdigest()
    profile.require(type(intent["expected_xml_sha256"]) is str)
    profile.require(intent["expected_xml_sha256"].lower() == expected_hash)
    profile.require(
        profile.matching_task(expected.decode("utf-8"), profile.task_xml(root, current=False))
    )
    profile.require(profile.matching_task(registered.decode("utf-8"), expected.decode("utf-8")))
    return {
        "contract": "monitor-task-retire-admission/v1",
        "task": task,
        "diagnosis": diagnosis,
        "install_intent_sha256": intent_hash,
        "expected_xml_sha256": expected_hash,
        "registered_xml_sha256": registered_hash,
    }


def same_retire_admission(before, after):
    """Compare immutable original bindings while allowing a fresh observation clock."""
    try:
        keys = {
            "contract",
            "task",
            "diagnosis",
            "install_intent_sha256",
            "expected_xml_sha256",
            "registered_xml_sha256",
        }
        for item in (before, after):
            control.closed(item, keys)
            profile.require(item["contract"] == "monitor-task-retire-admission/v1")
            value = item["diagnosis"]
            control.closed(
                value,
                {
                    "contract",
                    "observed_at",
                    "profile_id",
                    "owner_sid",
                    "profile_sha256",
                    "bootstrap_sha256",
                    "active_sha256",
                    "run_id",
                    "launch_sha256",
                    "ready_sha256",
                    "active_present",
                    "running_lock_present",
                    "postmaster_pid_present",
                    "original_run_outcome",
                    "state",
                    "reason",
                    "source_status",
                    "processes",
                    "listeners",
                },
            )
            profile.require(value["contract"] == "monitor-runtime-diagnosis/v1")
            profile.require(
                value["state"] == "orphaned" and value["original_run_outcome"] == "unknown"
            )
            profile.require(value["active_present"] is value["running_lock_present"] is True)
            profile.require(type(value["postmaster_pid_present"]) is bool)
            profile.require(value["source_status"] == "not_checked")
            profile.require(value["reason"] == "ORIGINAL_PROCESSES_NOT_RUNNING")
            control.clock(value["observed_at"])
            profile.require(control.ID.fullmatch(value["profile_id"]))
            profile.require(control.ID.fullmatch(value["run_id"]))
            profile.windows._sid(value["owner_sid"])
            for name in (
                "profile_sha256",
                "bootstrap_sha256",
                "active_sha256",
                "launch_sha256",
                "ready_sha256",
            ):
                profile.require(type(value[name]) is str and control.HASH.fullmatch(value[name]))
            profile.require(type(value["listeners"]) is dict and len(value["listeners"]) in {3, 4})
            for port, owners in value["listeners"].items():
                profile.require(type(port) is str and port.isascii() and port.isdigit())
                profile.require(
                    str(int(port)) == port and 1024 <= int(port) <= 65535 and owners == []
                )
            profile.require(not any(value["listeners"].values()))
            control.closed(
                value["processes"],
                {"host", "host_launcher", "postgres", "relay_server", "relay_launcher"},
            )
            for name, part in value["processes"].items():
                control.closed(part, {"expected", "state", "actual", "exit_code"})
                if part["expected"] is None:
                    profile.require(name in {"host_launcher", "relay_server", "relay_launcher"})
                    profile.require(
                        part
                        == {
                            "expected": None,
                            "state": "not_applicable",
                            "actual": None,
                            "exit_code": None,
                        }
                    )
                    continue
                control._native(part["expected"])
                profile.require(part["state"] in {"absent", "reused"})
                if part["state"] == "absent":
                    profile.require(part["actual"] is None and part["exit_code"] is None)
                else:
                    control._native(part["actual"])
                    profile.require(part["actual"]["pid"] == part["expected"]["pid"])
                    profile.require(
                        part["actual"]["created_at_ticks"] != part["expected"]["created_at_ticks"]
                    )
                    profile.require(
                        type(part["exit_code"]) is int and 0 <= part["exit_code"] < 2**32
                    )
        for key in keys - {"diagnosis"}:
            profile.require(before[key] == after[key])
        fields = {
            "profile_id",
            "owner_sid",
            "profile_sha256",
            "bootstrap_sha256",
            "active_sha256",
            "run_id",
            "launch_sha256",
            "ready_sha256",
            "active_present",
            "running_lock_present",
            "postmaster_pid_present",
            "original_run_outcome",
        }
        for key in fields:
            profile.require(
                control.encode(before["diagnosis"][key]) == control.encode(after["diagnosis"][key])
            )
        profile.require(
            set(before["diagnosis"]["listeners"]) == set(after["diagnosis"]["listeners"])
        )
        profile.require(
            set(before["diagnosis"]["processes"]) == set(after["diagnosis"]["processes"])
        )
        for key, value in before["diagnosis"]["processes"].items():
            profile.require(
                control.encode(value["expected"])
                == control.encode(after["diagnosis"]["processes"][key]["expected"])
            )
        return True
    except Exception:
        return False


def lifecycle_clean(server, application, *, public):
    lifecycle = getattr(server, "lifespan", None)
    return (
        server.started is True
        and server.force_exit is False
        and lifecycle is not None
        and all(
            getattr(lifecycle, key, None) is False
            for key in ("startup_failed", "shutdown_failed", "error_occurred")
        )
        and not server.server_state.connections
        and not server.server_state.tasks
        and all(not listener.is_serving() for listener in server.servers)
        and (
            getattr(application.state, "public_engine_cleanup_confirmed", None) is True
            if public
            else getattr(application.state, "local_shutdown_state", None)
            == {"monitor_drained": True, "engine_cleanup_confirmed": True}
        )
    )


async def serve_apps(
    directory,
    launch,
    launch_hash,
    pg_native,
    settings,
    sockets,
    startup_check,
    drain_receipt,
    relay=None,
):
    import uvicorn

    from laicai.main import create_app
    from laicai.market.intraday_public import create_public_app
    from laicai.platform.safe_logging import safe_asyncio_exception_handler

    class Server(uvicorn.Server):
        @contextlib.contextmanager
        def capture_signals(self):
            # Only the private original-ticket poll has shutdown authority.
            yield

    asyncio.get_running_loop().set_exception_handler(safe_asyncio_exception_handler)
    apps = [create_app(settings[0]), create_public_app(settings[1])]
    servers = [
        Server(
            uvicorn.Config(
                app,
                access_log=False,
                log_config=None,
                log_level=None,
                proxy_headers=False,
                server_header=False,
                lifespan="on",
                ws="none",
                timeout_graceful_shutdown=None,
            )
        )
        for app in apps
    ]
    tasks = [
        asyncio.create_task(server.serve(sockets=[listener]))
        for server, listener in zip(servers, sockets, strict=True)
    ]
    ready = ready_hash = stop_hash = None
    try:
        deadline = time.monotonic() + 30
        while not all(server.started for server in servers):
            profile.require(not any(task.done() for task in tasks) and time.monotonic() < deadline)
            profile.require(pg_native.exit_code() == 259)
            await asyncio.sleep(0.1)
        for port in launch["ports"][:2]:
            profile.require(control._listeners(port) == {launch["host"]["pid"]})
        startup_check(apps[0])
        ready = {
            "contract": READY,
            "run_id": directory.name,
            "launch_sha256": launch_hash,
            "host": launch["host"],
            "postgres": pg_native.identity,
        }
        if relay is not None:
            relay.ensure_alive()
            ready.update(contract=READY_V2, relay=relay.ticket)
        ready_hash = control._write(directory / "ready.json", ready)
        rejected = False
        while True:
            profile.require(not any(task.done() for task in tasks) and pg_native.exit_code() == 259)
            if relay is not None:
                relay.ensure_alive()
            if launch["contract"] == LAUNCH_V3 and (directory / "TEST-FAULT").exists():
                from laicai.market.monitor_supervisor import child_test_fault

                child_test_fault(directory, launch, launch_hash)
            if not rejected and (directory / "STOP").exists():
                try:
                    value, found_hash = control._read(directory / "STOP")
                    admit_stop(value, directory, launch, launch_hash, ready, ready_hash)
                    stop_hash = found_hash
                    break
                except Exception:
                    rejected = True
            await asyncio.sleep(0.2)
    finally:
        for server in servers:
            server.should_exit = True
        # Unlimited cooperative drain. No timeout escalation or task cancellation.
        draining = asyncio.gather(*tasks, return_exceptions=True)
        while True:
            try:
                outcomes = await asyncio.shield(draining)
                break
            except asyncio.CancelledError:
                if draining.done():
                    outcomes = draining.result()
                    break
        profile.require(all(outcome is None for outcome in outcomes))
        profile.require(
            all(
                lifecycle_clean(server, app, public=bool(index))
                for index, (server, app) in enumerate(zip(servers, apps, strict=True))
            )
        )
        drain_receipt["confirmed"] = True
    profile.require(ready is not None and ready_hash is not None and stop_hash is not None)
    return ready_hash, stop_hash


def smart_stop(bootstrap, native, directory):
    profile.require(native.exit_code() == 259)
    pid = profile.regular_bytes(Path(bootstrap["data_dir"]) / "postmaster.pid", 32768)
    profile.require(pid.splitlines()[0] == str(native.identity["pid"]).encode())
    with (directory / "pg-stop.log").open("xb") as stream:
        child = subprocess.Popen(
            pg_command(bootstrap, "stop"),
            stdin=subprocess.DEVNULL,
            stdout=stream,
            stderr=subprocess.STDOUT,
            env=child_environment(),
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        profile.require(child.wait() == 0)
    while native.exit_code() == 259:
        time.sleep(0.1)
    profile.require(native.exit_code() == 0)


def run(root, *, deployment_id=None, supervision_id=None, generation_id=None):
    admit_environment()
    binding = None
    if deployment_id is None:
        profile.require(supervision_id is generation_id is None)
        root, document, bootstrap, seal = profile.load_profile(root)
    else:
        from laicai.market.monitor_deployment import load
        from laicai.market.monitor_supervisor import admit_child

        binding = load(root, deployment_id)
        root, document, bootstrap, seal = (
            binding.root,
            binding.effective_document,
            binding.bootstrap,
            binding.base_seal,
        )
        admit_child(binding, supervision_id, generation_id)
    profile.require(not any((root / name).exists() for name in ("active.json", "running.lock")))
    ports = [bootstrap[key] for key in ("local_port", "public_port", "pg_port")]
    v2 = document["contract"] == profile.PROFILE_V2
    if v2:
        ports.append(document["relay"]["port"])
    profile.require(not any(control._listeners(port) for port in ports))
    verify_offline(bootstrap)
    control._private(root / "running.lock", create=True)
    runs = root / "runs"
    if not runs.exists():
        control._private(runs, create=True)
    else:
        control._private(runs)
    directory = control._private(runs / uuid4().hex, create=True)
    raw = profile.load_secret(root, bootstrap)
    settings = safe_settings(raw, bootstrap, document)
    sockets = []
    postgres = pg_native = relay = None
    result = None
    launcher = None
    apps_invoked = False
    drain_receipt = {"confirmed": False}
    pg_stop_attempted = False
    pg_owned = False
    with contextlib.ExitStack() as handles:
        host = handles.enter_context(control.NativeProcess(os.getpid()))
        profile.require(host.exit_code() == 259)
        if not control._same_path(host.identity["image"], sys.executable):
            launcher = handles.enter_context(control.NativeProcess(host.identity["parent_pid"]))
            profile.require(launcher.exit_code() == 259)
            profile.require(control._same_path(launcher.identity["image"], sys.executable))
        launch = {
            "contract": LAUNCH_V3 if binding is not None else (LAUNCH_V2 if v2 else LAUNCH),
            "run_id": directory.name,
            "root": str(root),
            "owner_sid": document["owner_sid"],
            "profile_sha256": seal,
            "created_at": control.now(),
            "nonce": secrets.token_hex(32),
            "host": host.identity,
            "launcher": launcher.identity if launcher is not None else None,
            "ports": ports,
        }
        if v2:
            launch["relay_config_sha256"] = profile.digest(document["relay"])
        if binding is not None:
            launch.update(
                deployment_id=binding.deployment_id,
                deployment_sha256=binding.deployment_seal,
                supervision_id=supervision_id,
                generation_id=generation_id,
            )
        launch_hash = control._write(directory / "launch.json", launch)
        control._write(
            root / "active.json",
            {
                "contract": ACTIVE,
                "run_id": directory.name,
                "launch_sha256": launch_hash,
            },
        )
        try:
            for key in ("local_port", "public_port"):
                sockets.append(bind_socket(bootstrap[key]))
            with (directory / "postgres.log").open("xb") as stream:
                postgres = subprocess.Popen(
                    pg_command(bootstrap, "start"),
                    stdin=subprocess.DEVNULL,
                    stdout=stream,
                    stderr=subprocess.STDOUT,
                    env=child_environment(),
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
            profile.require(postgres.poll() is None)
            pg_native = control.NativeProcess(postgres.pid)
            profile.require(pg_native.identity["parent_pid"] == host.identity["pid"])
            profile.require(
                control._same_path(
                    pg_native.identity["image"], Path(bootstrap["pg_bin"]) / "postgres.exe"
                )
            )
            profile.require(pg_native.exit_code() == 259)
            pg_owned = True
            control._write(
                directory / "postgres.json",
                {
                    "contract": "monitor-runtime-postgres/v1",
                    "launch_sha256": launch_hash,
                    "postgres": pg_native.identity,
                },
            )
            deadline = time.monotonic() + 30
            while True:
                profile.require(pg_native.exit_code() == 259 and time.monotonic() < deadline)
                try:
                    profile.inspect_database(raw, bootstrap)
                    break
                except Exception:
                    time.sleep(0.2)
            profile.require(control._listeners(bootstrap["pg_port"]) == {postgres.pid})
            if binding is not None:
                # An interrupted observation window never creates a crossing.
                # Existing immutable facts, commands and rule versions remain.
                from laicai.market.monitor_supervisor import reset_monitor_baselines

                reset_monitor_baselines(settings[0], directory)
            if v2:
                relay = RelayProcess(
                    directory,
                    launch,
                    document,
                    **({"cadence_dir": root / "source-cadence"} if binding is not None else {}),
                )
                relay.start()

            def startup_check(local_app):
                from laicai.platform.runtime_identity import expected_identity

                if binding is None:
                    _root, current, current_bootstrap, current_seal = profile.load_profile(root)
                else:
                    checked = load(root, deployment_id)
                    _root, current, current_bootstrap, current_seal = (
                        checked.root,
                        checked.effective_document,
                        checked.bootstrap,
                        checked.base_seal,
                    )
                    profile.require(checked.deployment_seal == binding.deployment_seal)
                profile.require(
                    current == document and current_bootstrap == bootstrap and current_seal == seal
                )
                expected = expected_identity(settings[0])
                runtime = local_app.state.local_runtime_identity
                profile.require(runtime is not None)
                for key in (
                    "schema_revision",
                    "source_fingerprint",
                    "database_target_fingerprint",
                    "access_policy_fingerprint",
                ):
                    profile.require(getattr(runtime, key) == getattr(expected, key))
                profile.inspect_database(raw, bootstrap)
                profile.require(pg_native.exit_code() == 259)
                profile.require(control._listeners(bootstrap["pg_port"]) == {postgres.pid})
                if relay is not None:
                    relay.ensure_alive()
                    _relay_documents(directory, launch, relay.ticket)
                    profile.require(
                        control._listeners(document["relay"]["port"])
                        == {relay.ticket["server"]["pid"]}
                    )

            apps_invoked = True
            ready_hash, stop_hash = asyncio.run(
                serve_apps(
                    directory,
                    launch,
                    launch_hash,
                    pg_native,
                    settings,
                    sockets,
                    startup_check,
                    drain_receipt,
                    *([relay] if relay is not None else []),
                )
            )
            relay_summary = relay.stop() if relay is not None else None
            pg_stop_attempted = True
            smart_stop(bootstrap, pg_native, directory)
            profile.require(postgres.wait() == 0)
            pg_identity = pg_native.identity
            pg_native.close()
            profile.require(pg_native.cleanup_confirmed is True)
            result = {
                "contract": RESULT_V2 if v2 else RESULT,
                "status": "stopped",
                "run_id": directory.name,
                "launch_sha256": launch_hash,
                "ready_sha256": ready_hash,
                "stop_sha256": stop_hash,
                "host": host.identity,
                "launcher": launcher.identity if launcher is not None else None,
                "postgres": pg_identity,
                "postgres_exit_code": 0,
                "apps_drained": True,
                "recorded_at": control.now(),
            }
            if v2:
                result["relay"] = relay_summary
        except BaseException:
            # A relay is stopped only with admitted original readiness and only
            # after the collector has drained (or no app was invoked). Failure
            # never upgrades the original run or retries an unknown stop.
            if (
                relay is not None
                and relay.ticket is not None
                and not relay.stop_attempted
                and (not apps_invoked or drain_receipt["confirmed"] is True)
            ):
                try:
                    relay.stop()
                except BaseException:
                    pass
            # Cleanup of this original PG is separate from the failed run.
            # Never retry an unknown stop or stop while app drain is unknown.
            if (
                pg_owned
                and not pg_stop_attempted
                and (not apps_invoked or drain_receipt["confirmed"] is True)
            ):
                pg_stop_attempted = True
                try:
                    smart_stop(bootstrap, pg_native, directory)
                    profile.require(postgres.wait() == 0)
                    pg_identity = pg_native.identity
                    pg_native.close()
                    profile.require(pg_native.cleanup_confirmed is True)
                    control._write(
                        directory / "exception-cleanup.json",
                        {
                            "contract": "monitor-runtime-exception-cleanup/v1",
                            "original_run_outcome": "unconfirmed",
                            "launch_sha256": launch_hash,
                            "postgres": pg_identity,
                            "postgres_exit_code": 0,
                            "apps": "drained" if apps_invoked else "not_started",
                            "recorded_at": control.now(),
                        }
                        | ({"relay": relay.summary} if relay is not None else {}),
                    )
                except BaseException:
                    pass
            raise
        finally:
            for listener in sockets:
                listener.close()
            if pg_native is not None and pg_native.handle:
                _RETAINED.append((postgres, pg_native, directory))
            if relay is not None and relay.summary is None:
                _RETAINED.append(relay)
    profile.require(
        result is not None
        and host.cleanup_confirmed is True
        and (launcher is None or launcher.cleanup_confirmed is True)
    )
    control._write(directory / "result.json", result)
    return {"status": "stopped", "run_id": directory.name}


def stop(root, *, timeout=30):
    profile.require(type(timeout) in (int, float) and 0 < timeout <= 30)
    deadline = time.monotonic() + timeout
    root, directory, index_hash, launch, launch_hash, ready, ready_hash = read_run(root)
    v2 = launch["contract"] in {LAUNCH_V2, LAUNCH_V3}
    launcher = None
    relay_server = relay_launcher = None
    with contextlib.ExitStack() as handles:
        host = handles.enter_context(control.NativeProcess(launch["host"]["pid"]))
        postgres = handles.enter_context(control.NativeProcess(ready["postgres"]["pid"]))
        if launch["launcher"] is not None:
            launcher = handles.enter_context(control.NativeProcess(launch["launcher"]["pid"]))
            profile.require(launcher.identity == launch["launcher"])
        profile.require(host.identity == launch["host"] and postgres.identity == ready["postgres"])
        if v2:
            ticket = ready["relay"]
            relay_server = handles.enter_context(control.NativeProcess(ticket["server"]["pid"]))
            profile.require(relay_server.identity == ticket["server"])
            if ticket["launcher"] is not None:
                relay_launcher = handles.enter_context(
                    control.NativeProcess(ticket["launcher"]["pid"])
                )
                profile.require(relay_launcher.identity == ticket["launcher"])
        path = directory / "STOP"
        if path.exists():
            value, stop_hash = control._read(path)
            admit_stop(value, directory, launch, launch_hash, ready, ready_hash)
        else:
            profile.require(host.exit_code() == postgres.exit_code() == 259)
            profile.require(
                all(
                    control._listeners(port) == {host.identity["pid"]}
                    for port in launch["ports"][:2]
                )
            )
            profile.require(control._listeners(launch["ports"][2]) == {postgres.identity["pid"]})
            if v2:
                profile.require(relay_server.exit_code() == 259)
                profile.require(relay_launcher is None or relay_launcher.exit_code() == 259)
                profile.require(control._listeners(ticket["port"]) == {ticket["server"]["pid"]})
            value = _stop_request(directory, launch, launch_hash, ready, ready_hash)
            stop_hash = control._write(path, value)
        profile.require(host.wait(deadline) == postgres.wait(deadline) == 0)
        if launcher is not None:
            profile.require(launcher.wait(deadline) == 0)
        if v2:
            profile.require(relay_server.wait(deadline) == 0)
            if relay_launcher is not None:
                profile.require(relay_launcher.wait(deadline) == 0)
        result, result_hash = control._read(directory / "result.json")
        expected = {
            "contract": RESULT_V2 if v2 else RESULT,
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
            "recorded_at": result.get("recorded_at"),
        }
        if v2:
            expected["relay"] = _relay_stopped(directory, launch, ticket)
        profile.require(control.encode(result) == control.encode(expected))
        profile.require(type(result["postgres_exit_code"]) is int)
        profile.require(type(result["apps_drained"]) is bool)
        profile.require(
            control.clock(value["requested_at"])
            <= control.clock(result["recorded_at"])
            <= control.clock(control.now())
        )
        profile.require(not any(control._listeners(port) for port in launch["ports"]))
    profile.require(
        host.cleanup_confirmed is postgres.cleanup_confirmed is True
        and (launcher is None or launcher.cleanup_confirmed is True)
        and (relay_server is None or relay_server.cleanup_confirmed is True)
        and (relay_launcher is None or relay_launcher.cleanup_confirmed is True)
    )
    completed = {
        "contract": COMPLETED_V2 if v2 else COMPLETED,
        "run_id": directory.name,
        "result_sha256": result_hash,
        "host_exit_code": 0,
        "launcher_exit_code": 0 if launcher is not None else None,
        "postgres_exit_code": 0,
        "handles_closed": True,
    }
    if v2:
        completed.update(
            relay_server_exit_code=0,
            relay_launcher_exit_code=0 if relay_launcher is not None else None,
        )
    if (directory / "completed.json").exists():
        profile.require(control._read(directory / "completed.json")[0] == completed)
    else:
        control._write(directory / "completed.json", completed)
    profile.require(control._read(root / "active.json")[1] == index_hash)
    (root / "active.json").unlink()
    (root / "running.lock").rmdir()
    return completed
