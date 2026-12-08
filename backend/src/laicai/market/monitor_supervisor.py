"""Explicit, same-store monitor supervision. Old outcomes remain old outcomes.

The supervisor owns an unnamed Job created atomically with its child. A source
failure never causes replacement. Normal STOP uses the existing drain protocol;
only an actually exited host permits abnormal containment of this owned Job.
"""

import argparse
import contextlib
import hashlib
import json
import os
import secrets
import sys
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_runtime_host as host
from laicai.market.monitor_windows import JobProcess, StoreLease, _parse_wmi, capture_wmi, read_wmi
from laicai.platform import local_control as control

SUPERVISION = "monitor-supervision/v1"
GENERATION = "monitor-supervisor-generation/v1"
DESIRED = "monitor-supervisor-desired/v1"
_RETAINED = []


def private_child(root, name):
    path = control._unlinked(Path(root) / name)
    return control._private(path, create=not path.exists())


def atomic(path, value):
    """Replace only a passive current pointer; every intent remains CreateNew."""
    path = control._unlinked(Path(path))
    if path.exists():
        control._read(path)
    temporary = path.with_name(path.name + "." + uuid4().hex + ".pending")
    control._write(temporary, value)
    os.replace(temporary, path)
    profile.require(control._read(path)[0] == value)


def desired(binding):
    path = binding.root / "supervisor-control/desired.json"
    if not path.exists():
        return "stopped"
    value, _ = control._read(path)
    control.closed(
        value,
        {"contract", "deployment_id", "deployment_sha256", "command_id", "desired", "requested_at"},
    )
    profile.require(value["contract"] == DESIRED)
    profile.require(value["desired"] in {"running", "stopped"})
    profile.require(type(value["command_id"]) is str and control.ID.fullmatch(value["command_id"]))
    control.clock(value["requested_at"])
    command, _ = control._read(path.parent / "commands" / (value["command_id"] + ".json"))
    profile.require(command == value)
    if value["deployment_id"] != binding.deployment_id:
        # Only a proven, normally stopped explicit predecessor can supply the
        # default stopped state before this new revision is explicitly resumed.
        document = getattr(binding, "deployment_document", None)
        profile.require(
            type(document) is dict
            and document.get("contract")
            in {"monitor-deployment/v2", "monitor-deployment/v3", "monitor-deployment/v4"}
        )
        profile.require(value["desired"] == "stopped")
        profile.require(
            document["predecessor"]
            == {
                "deployment_id": value["deployment_id"],
                "deployment_sha256": value["deployment_sha256"],
            }
        )
        from laicai.market.monitor_static_deployment import normal_predecessor

        original = normal_predecessor(binding)
        profile.require(original["supervision"]["desired_command_id"] == value["command_id"])
        return "stopped"
    profile.require(value["deployment_sha256"] == binding.deployment_seal)
    return value["desired"]


def set_desired(binding, value):
    profile.require(value in {"running", "stopped"})
    directory = private_child(binding.root, "supervisor-control")
    commands = private_child(directory, "commands")
    with StoreLease(directory):
        if (binding.root / "supervisor-active.json").exists():
            prior = read_supervision(binding.root)
            # Preparing a revision is not permission to interrupt a live one.
            profile.require(prior[5].deployment_seal == binding.deployment_seal)
        record = {
            "contract": DESIRED,
            "deployment_id": binding.deployment_id,
            "deployment_sha256": binding.deployment_seal,
            "command_id": uuid4().hex,
            "desired": value,
            "requested_at": control.now(),
        }
        control._write(commands / (record["command_id"] + ".json"), record)
        atomic(directory / "desired.json", record)
    return record


def _ports(binding):
    if hasattr(binding, "ports"):
        return binding.ports
    return [binding.bootstrap[key] for key in ("local_port", "public_port", "pg_port")] + [
        binding.effective_document["relay"]["port"]
    ]


def _signature(ticket):
    return {
        "active_sha256": ticket[2],
        "launch_sha256": ticket[4],
        "ready_sha256": ticket[6],
        "run_id": ticket[1].name,
    }


def validate_generation(value, directory, supervision_hash, deployment_hash):
    control.closed(
        value,
        {
            "contract",
            "generation_id",
            "supervision_sha256",
            "deployment_sha256",
            "launcher",
            "job_atomic",
            "created_at",
        },
    )
    profile.require(value["contract"] == GENERATION)
    profile.require(
        value["generation_id"] == directory.name and control.ID.fullmatch(directory.name)
    )
    profile.require(value["supervision_sha256"] == supervision_hash)
    profile.require(value["deployment_sha256"] == deployment_hash and value["job_atomic"] is True)
    control._native(value["launcher"])
    control.clock(value["created_at"])


def _roles(ticket):
    launch, ready = ticket[3], ticket[5]
    return {
        "host": launch["host"],
        "host_launcher": launch["launcher"],
        "postgres": ready["postgres"],
        "relay_server": ready["relay"]["server"],
        "relay_launcher": ready["relay"]["launcher"],
    }


def _paired(identity):
    if identity is None:
        return None
    try:
        return capture_wmi(identity)
    except Exception:
        # Missing optional WMI cannot later prove a protected PID was reused.
        return None


def validate_pair(pair, identity):
    control.closed(
        pair,
        {"contract", "native", "pid", "parent_pid", "name", "creation_dmtf", "creation_utc_micro"},
    )
    profile.require(pair["contract"] == "monitor-wmi-pair/v1" and pair["native"] == identity)
    parsed = _parse_wmi(
        {key: pair[key] for key in ("pid", "parent_pid", "name", "creation_dmtf")}, identity["pid"]
    )
    profile.require(parsed["creation_utc_micro"] == pair["creation_utc_micro"])
    profile.require(parsed["parent_pid"] == identity["parent_pid"])
    profile.require(parsed["name"].casefold() == Path(identity["image"]).name.casefold())
    return parsed


def gone(identity, pair=None):
    """Prove old identity is gone, never assign a normal exit from absence."""
    if identity is None:
        return {"state": "not_applicable"}
    observed = host._observe_native(identity, host._process_ids())
    state = observed["state"]
    if state in {"absent", "reused", "original_exited"}:
        return observed
    if state == "unconfirmed" and pair is not None:
        validate_pair(pair, identity)
        current = read_wmi(identity["pid"])
        # Compare the paired provider's own exact microsecond values, not an
        # invented conversion tolerance against a 100ns native clock.
        if current["creation_utc_micro"] != pair["creation_utc_micro"]:
            return {
                "state": "paired_wmi_reused",
                "expected": identity,
                "original_pair": pair,
                "observation": current,
                "original_exit_code": None,
            }
    raise profile.RuntimeRejected()


def read_supervision(root, *, index_name="supervisor-active.json"):
    root = profile.private_root(root)
    profile.require(index_name in {"supervisor-active.json", "supervisor-last.json"})
    index, index_hash = control._read(root / index_name)
    control.closed(index, {"contract", "supervision_id", "launch_sha256"})
    profile.require(index["contract"] == "monitor-supervisor-active/v1")
    profile.require(
        type(index["supervision_id"]) is str and control.ID.fullmatch(index["supervision_id"])
    )
    directory = control._private(root / "supervisions" / index["supervision_id"])
    launch, launch_hash = control._read(directory / "launch.json")
    control.closed(
        launch,
        {
            "contract",
            "root",
            "supervision_id",
            "deployment_id",
            "deployment_sha256",
            "host",
            "launcher",
            "host_wmi",
            "launcher_wmi",
            "nonce",
            "created_at",
            "ports",
        },
    )
    profile.require(launch["contract"] == SUPERVISION and launch["root"] == str(root))
    profile.require(launch["supervision_id"] == directory.name)
    profile.require(index["launch_sha256"] == launch_hash)
    control._native(launch["host"])
    if launch["launcher"] is not None:
        control._native(launch["launcher"])
        profile.require(launch["host"]["parent_pid"] == launch["launcher"]["pid"])
    profile.require(control.HASH.fullmatch(launch["nonce"]))
    control.clock(launch["created_at"])
    profile.require(
        type(launch["deployment_id"]) is str and control.ID.fullmatch(launch["deployment_id"])
    )
    profile.require(
        type(launch["deployment_sha256"]) is str
        and control.HASH.fullmatch(launch["deployment_sha256"])
    )
    ports = launch["ports"]
    profile.require(type(ports) is list and len(ports) == len(set(ports)) == 4)
    profile.require(all(type(p) is int and 1024 <= p <= 65535 for p in ports))
    # A STOP capability is entirely original-ticket-bound. A removed revision
    # or changed source must never prevent stopping these original processes.
    binding = SimpleNamespace(
        root=root,
        deployment_id=launch["deployment_id"],
        deployment_seal=launch["deployment_sha256"],
        ports=ports,
    )
    return root, directory, index_hash, launch, launch_hash, binding


def admit_child(binding, supervision_id, generation_id):
    profile.require(type(supervision_id) is str and control.ID.fullmatch(supervision_id))
    profile.require(type(generation_id) is str and control.ID.fullmatch(generation_id))
    _root, directory, _index_hash, launch, launch_hash, found = read_supervision(binding.root)
    profile.require(found.deployment_seal == binding.deployment_seal)
    profile.require(directory.name == supervision_id)
    path = directory / "generations" / generation_id / "launch.json"
    deadline = time.monotonic() + 10
    while not path.exists():
        profile.require(time.monotonic() < deadline)
        time.sleep(0.05)
    generation, _ = control._read(path)
    control.closed(
        generation,
        {
            "contract",
            "generation_id",
            "supervision_sha256",
            "deployment_sha256",
            "launcher",
            "job_atomic",
            "created_at",
        },
    )
    profile.require(generation["contract"] == GENERATION)
    profile.require(generation["generation_id"] == generation_id)
    profile.require(generation["supervision_sha256"] == launch_hash)
    profile.require(generation["deployment_sha256"] == binding.deployment_seal)
    profile.require(generation["job_atomic"] is True)
    with control.NativeProcess(os.getpid()) as native:
        target = generation["launcher"]
        if native.identity != target:
            profile.require(native.identity["parent_pid"] == target["pid"])
            with control.NativeProcess(target["pid"]) as parent:
                profile.require(parent.identity == target and parent.exit_code() == 259)
            profile.require(parent.cleanup_confirmed is True)
        profile.require(target["parent_pid"] == launch["host"]["pid"])
        profile.require(native.exit_code() == 259)
    profile.require(native.cleanup_confirmed is True)
    with control.NativeProcess(launch["host"]["pid"]) as supervisor:
        profile.require(supervisor.identity == launch["host"] and supervisor.exit_code() == 259)
    profile.require(supervisor.cleanup_confirmed is True)


def reset_monitor_baselines(settings, directory):
    from laicai.market.intraday_contract import configured_source
    from laicai.market.intraday_service import record_failure
    from laicai.platform.database import create_database_engine
    from laicai.platform.pool_read_guard import pool_read_guard

    engine = create_database_engine(settings)
    primary = None
    try:
        with pool_read_guard(engine):
            record_failure(engine, configured_source(settings), reason="INTRADAY_UNAVAILABLE")
    except BaseException as error:
        primary = error
        raise
    finally:
        cleaned = control.dispose_checked(engine)
        if primary is None:
            profile.require(cleaned is True)
    control._write(
        directory / "baseline-reset.json",
        {
            "contract": "monitor-recovery-baseline-reset/v1",
            "recorded_at": control.now(),
            "current_withdrawn": True,
            "baselines_cleared": True,
            "immutable_history_modified": False,
            "engine_cleanup_confirmed": True,
        },
    )


def _validate_pid(raw, binding, original):
    profile.require(type(raw) is bytes and 0 < len(raw) <= 32768)
    lines = raw.decode("utf-8").splitlines()
    profile.require(6 <= len(lines) <= 16)
    profile.require(lines[0] == str(original["pid"]))
    profile.require(control._same_path(lines[1], binding.bootstrap["data_dir"]))
    profile.require(lines[3] == str(binding.bootstrap["pg_port"]))
    profile.require(lines[5] == "127.0.0.1")


def _move_inside(root, source, target, expected_hash=None, directory=False):
    source, target = control._unlinked(source), control._unlinked(target)
    profile.require(source.is_relative_to(root) and target.is_relative_to(root))
    profile.require(source != root and target != root)
    profile.require(source.exists() != target.exists())
    existing = source if source.exists() else target
    if directory:
        control._private(existing)
        profile.require(existing.is_dir() and not any(existing.iterdir()))
    else:
        profile.require(profile.file_sha(existing) == expected_hash)
    if source.exists():
        os.rename(source, target)
    if directory:
        profile.require(target.is_dir() and not any(target.iterdir()))
    else:
        profile.require(profile.file_sha(target) == expected_hash)


def archive_generation(binding, supervision_directory, generation_directory, *, reason):
    """Recover operational markers only after original members are proven gone."""
    root = binding.root
    profile.require(reason in {"host_exited", "supervisor_gone"})
    generation, generation_hash = control._read(generation_directory / "launch.json")
    profile.require(generation["deployment_sha256"] == binding.deployment_seal)
    # A ready original is required. Partial launch is deliberately not guessed.
    saved, _ = control._read(generation_directory / "ready.json")
    control.closed(
        saved,
        {"contract", "deployment_sha256", "ticket", "wmi", "recorded_at", "postmaster_sha256"},
    )
    profile.require(saved["contract"] == "monitor-generation-ready/v1")
    profile.require(saved["deployment_sha256"] == binding.deployment_seal)
    control.clock(saved["recorded_at"])
    profile.require(
        type(saved["postmaster_sha256"]) is str
        and control.HASH.fullmatch(saved["postmaster_sha256"])
    )
    control.closed(saved["ticket"], {"run_id", "active_sha256", "launch_sha256", "ready_sha256"})
    profile.require(
        type(saved["ticket"]["run_id"]) is str and control.ID.fullmatch(saved["ticket"]["run_id"])
    )
    for key in ("active_sha256", "launch_sha256", "ready_sha256"):
        profile.require(
            type(saved["ticket"][key]) is str and control.HASH.fullmatch(saved["ticket"][key])
        )
    _supervision, supervision_hash = control._read(supervision_directory / "launch.json")
    validate_generation(generation, generation_directory, supervision_hash, binding.deployment_seal)
    child = root / "runs" / saved["ticket"]["run_id"]
    launch, launch_hash = control._read(child / "launch.json")
    ready, ready_hash = control._read(child / "ready.json")
    profile.require(launch_hash == saved["ticket"]["launch_sha256"])
    profile.require(ready_hash == saved["ticket"]["ready_sha256"])
    profile.require(launch["contract"] == host.LAUNCH_V3)
    profile.require(launch["deployment_sha256"] == binding.deployment_seal)
    profile.require(launch["supervision_id"] == supervision_directory.name)
    profile.require(launch["generation_id"] == generation_directory.name)
    profile.require(launch["launcher"] == generation["launcher"])
    control.closed(
        saved["wmi"], {"host", "host_launcher", "postgres", "relay_server", "relay_launcher"}
    )
    for name, identity in {
        "host": launch["host"],
        "host_launcher": launch["launcher"],
        "postgres": ready["postgres"],
        "relay_server": ready["relay"]["server"],
        "relay_launcher": ready["relay"]["launcher"],
    }.items():
        if saved["wmi"][name] is not None:
            validate_pair(saved["wmi"][name], identity)
    # Reuse the full original ticket validator before archiving its pointer.
    recovery = private_child(generation_directory, "recovery")
    plan_path = recovery / "plan.json"
    if not plan_path.exists():
        ticket = host.read_run(root)
        profile.require(_signature(ticket) == saved["ticket"])
        observations = {
            name: gone(identity, saved["wmi"].get(name))
            for name, identity in _roles(ticket).items()
        }
        profile.require(not any(control._listeners(port) for port in _ports(binding)))
        index_raw = profile.regular_bytes(root / "active.json", 32768)
        moves = [
            {
                "source": str(root / "active.json"),
                "name": "original-active.json",
                "sha256": hashlib.sha256(index_raw).hexdigest(),
                "directory": False,
            },
            {
                "source": str(root / "running.lock"),
                "name": "original-running.lock",
                "sha256": None,
                "directory": True,
            },
        ]
        pid = Path(binding.bootstrap["data_dir"]) / "postmaster.pid"
        if pid.exists():
            raw = profile.regular_bytes(pid, 32768)
            _validate_pid(raw, binding, ready["postgres"])
            profile.require(hashlib.sha256(raw).hexdigest() == saved["postmaster_sha256"])
            moves.insert(
                0,
                {
                    "source": str(pid),
                    "name": "original-postmaster.pid",
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "directory": False,
                },
            )
        control._write(
            plan_path,
            {
                "contract": "monitor-marker-recovery/v1",
                "deployment_sha256": binding.deployment_seal,
                "generation_sha256": generation_hash,
                "ticket": saved["ticket"],
                "reason": reason,
                "original_run_outcome": "unknown",
                "observations": observations,
                "moves": moves,
                "recorded_at": control.now(),
            },
        )
    plan, plan_hash = control._read(plan_path)
    control.closed(
        plan,
        {
            "contract",
            "deployment_sha256",
            "generation_sha256",
            "ticket",
            "reason",
            "original_run_outcome",
            "observations",
            "moves",
            "recorded_at",
        },
    )
    profile.require(plan["contract"] == "monitor-marker-recovery/v1")
    profile.require(plan["reason"] in {"host_exited", "supervisor_gone"})
    profile.require(plan["original_run_outcome"] == "unknown")
    profile.require(plan["deployment_sha256"] == binding.deployment_seal)
    profile.require(
        plan["generation_sha256"] == generation_hash and plan["ticket"] == saved["ticket"]
    )
    allowed = {
        "original-active.json": (root / "active.json", False),
        "original-running.lock": (root / "running.lock", True),
        "original-postmaster.pid": (Path(binding.bootstrap["data_dir"]) / "postmaster.pid", False),
    }
    profile.require(type(plan["moves"]) is list and len(plan["moves"]) in {2, 3})
    names = set()
    for item in plan["moves"]:
        control.closed(item, {"source", "name", "sha256", "directory"})
        profile.require(
            type(item["name"]) is str and item["name"] in allowed and item["name"] not in names
        )
        names.add(item["name"])
        path, is_directory = allowed[item["name"]]
        profile.require(item["source"] == str(path) and item["directory"] is is_directory)
        profile.require(
            item["sha256"] is None
            if is_directory
            else type(item["sha256"]) is str and control.HASH.fullmatch(item["sha256"])
        )
        if item["name"] == "original-active.json":
            profile.require(item["sha256"] == saved["ticket"]["active_sha256"])
            existing = path if path.exists() else recovery / item["name"]
            index, _ = control._read(existing)
            profile.require(
                index
                == {"contract": host.ACTIVE, "run_id": child.name, "launch_sha256": launch_hash}
            )
        if item["name"] == "original-postmaster.pid":
            profile.require(item["sha256"] == saved["postmaster_sha256"])
            existing = path if path.exists() else recovery / item["name"]
            _validate_pid(profile.regular_bytes(existing, 32768), binding, ready["postgres"])
    profile.require({"original-active.json", "original-running.lock"} <= names)
    # Every resumed move still rechecks original processes and all ports.
    for name, identity in {
        "host": launch["host"],
        "host_launcher": launch["launcher"],
        "postgres": ready["postgres"],
        "relay_server": ready["relay"]["server"],
        "relay_launcher": ready["relay"]["launcher"],
    }.items():
        gone(identity, saved["wmi"].get(name))
    profile.require(not any(control._listeners(port) for port in _ports(binding)))
    for item in plan["moves"]:
        _move_inside(
            root, Path(item["source"]), recovery / item["name"], item["sha256"], item["directory"]
        )
    receipt = {
        "contract": "monitor-marker-recovery-completed/v1",
        "plan_sha256": plan_hash,
        "original_run_outcome": "unknown",
        "recorded_at": control.now(),
    }
    if not (recovery / "completed.json").exists():
        control._write(recovery / "completed.json", receipt)
    return control._read(recovery / "completed.json")[1]


def _old_supervision(binding):
    root, directory, index_hash, launch, launch_hash, old = read_supervision(binding.root)
    profile.require(old.deployment_seal == binding.deployment_seal)
    gone(launch["host"], launch["host_wmi"])
    gone(launch["launcher"], launch["launcher_wmi"])
    if (root / "active.json").exists() or (root / "running.lock").exists():
        current, _ = control._read(directory / "generation-current.json")
        control.closed(current, {"generation_id"})
        profile.require(control.ID.fullmatch(current["generation_id"]))
        archive_generation(
            binding,
            directory,
            directory / "generations" / current["generation_id"],
            reason="supervisor_gone",
        )
    profile.require(not any(control._listeners(port) for port in _ports(binding)))
    target = directory / "archived-supervisor-active.json"
    _move_inside(root, root / "supervisor-active.json", target, index_hash)
    control._write(
        directory / ("recovery-observation-" + uuid4().hex + ".json"),
        {
            "contract": "monitor-supervisor-old-observation/v1",
            "launch_sha256": launch_hash,
            "original_supervisor_outcome": "unknown",
            "observed_at": control.now(),
        },
    )


def _record_ready(binding, directory, generation_directory, process):
    ticket = host.read_run(binding.root)
    launch, ready = ticket[3], ticket[5]
    profile.require(launch["contract"] == host.LAUNCH_V3)
    profile.require(launch["deployment_sha256"] == binding.deployment_seal)
    profile.require(launch["supervision_id"] == directory.name)
    profile.require(launch["generation_id"] == generation_directory.name)
    profile.require(launch["launcher"] == process.identity)
    members = set(process.members())
    roles = _roles(ticket)
    profile.require(
        all(identity is None or identity["pid"] in members for identity in roles.values())
    )
    observations, held = {}, {}
    try:
        for name, identity in roles.items():
            if identity is not None:
                native = control.NativeProcess(identity["pid"])
                held[name] = native
                profile.require(native.identity == identity and native.exit_code() == 259)
            observations[name] = _paired(identity)
        pid_raw = profile.regular_bytes(
            Path(binding.bootstrap["data_dir"]) / "postmaster.pid", 32768
        )
        _validate_pid(pid_raw, binding, ready["postgres"])
        profile.require(all(native.exit_code() == 259 for native in held.values()))
        value = {
            "contract": "monitor-generation-ready/v1",
            "deployment_sha256": binding.deployment_seal,
            "ticket": _signature(ticket),
            "wmi": observations,
            "recorded_at": control.now(),
            "postmaster_sha256": hashlib.sha256(pid_raw).hexdigest(),
        }
        control._write(generation_directory / "ready.json", value)
        return ticket, held
    except BaseException:
        for native in held.values():
            try:
                native.close()
            except BaseException:
                _RETAINED.append(native)
        raise


def _test_scope(binding):
    root = binding.root
    intent, _ = control._read(root / "creation-intent.json")
    profile.require(root.parent.name == "LaicaiMonitorTests" and intent["test"] is True)
    profile.require(binding.bootstrap["identity"]["database"].startswith("laicai_test_monitor_"))


def inject_test_fault(root, mode):
    profile.require(mode in {"host_exit", "supervisor_exit"})
    _root, directory, _, launch, launch_hash, binding = read_supervision(root)
    binding = deployment.load(
        root, binding.deployment_id, current=False, expected_seal=binding.deployment_seal
    )
    _test_scope(binding)
    current, _ = control._read(directory / "generation-current.json")
    path = directory / "generations" / current["generation_id"] / "TEST-FAULT"
    value = {
        "contract": "monitor-test-fault/v1",
        "mode": mode,
        "supervision_sha256": launch_hash,
        "generation_id": current["generation_id"],
        "request_id": uuid4().hex,
    }
    control._write(path, value)
    return value


def _fault(binding, directory, generation_directory, ticket):
    path = generation_directory / "TEST-FAULT"
    if not path.exists():
        return
    _test_scope(binding)
    value, found_hash = control._read(path)
    control.closed(value, {"contract", "mode", "supervision_sha256", "generation_id", "request_id"})
    profile.require(value["contract"] == "monitor-test-fault/v1")
    profile.require(value["generation_id"] == generation_directory.name)
    profile.require(value["supervision_sha256"] == control._read(directory / "launch.json")[1])
    if (generation_directory / "fault-observed.json").exists():
        return
    control._write(
        generation_directory / "fault-observed.json",
        {
            "contract": "monitor-test-fault-observed/v1",
            "fault_sha256": found_hash,
            "abnormal_not_graceful": True,
            "recorded_at": control.now(),
        },
    )
    if value["mode"] == "supervisor_exit":
        os._exit(87)  # Owned TEST fault; kernel closes the private Job handle.
    profile.require(value["mode"] == "host_exit")
    control._write(
        ticket[1] / "TEST-FAULT",
        {
            "contract": "monitor-test-host-exit/v1",
            "launch_sha256": ticket[4],
            "request_id": value["request_id"],
        },
    )


def child_test_fault(directory, launch, launch_hash):
    path = directory / "TEST-FAULT"
    if not path.exists() or launch["contract"] != host.LAUNCH_V3:
        return
    binding = deployment.load(
        launch["root"],
        launch["deployment_id"],
        current=False,
        expected_seal=launch["deployment_sha256"],
    )
    _test_scope(binding)
    value, _ = control._read(path)
    control.closed(value, {"contract", "launch_sha256", "request_id"})
    profile.require(value["contract"] == "monitor-test-host-exit/v1")
    profile.require(
        value["launch_sha256"] == launch_hash and control.ID.fullmatch(value["request_id"])
    )
    os._exit(86)


def legacy_source_admission(binding):
    """Never use a new durable journal to erase a legacy source restriction."""
    original = binding.deployment_document["admission"]
    if original["kind"] in {
        "fresh-test",
        "static-predecessor",
        "schema-predecessor",
        "opportunities-predecessor",
    }:
        return None
    profile.require(original["kind"] == "live-base")
    directory = binding.root / "runs" / original["run_id"]
    summary, summary_hash = control._read(directory / "relay" / "summary.json")
    control.closed(
        summary,
        {
            "contract",
            "run_id",
            "config_sha256",
            "provider",
            "attempts",
            "successes",
            "failures",
            "last_attempt_at",
            "last_received_at",
            "last_success_at",
            "last_error_code",
            "last_http_status",
            "blocked",
            "retry_at",
            "failure_layers",
            "failure_category",
        },
    )
    profile.require(summary["contract"] == "monitor-relay-summary/v1")
    profile.require(summary["run_id"] == original["run_id"])
    profile.require(summary["config_sha256"] == profile.digest(binding.base_document["relay"]))
    profile.require(summary["provider"] == binding.base_document["relay"]["provider"])
    profile.require(
        all(
            type(summary[k]) is int and summary[k] >= 0
            for k in ("attempts", "successes", "failures")
        )
    )
    profile.require(
        summary["attempts"] == summary["successes"] + summary["failures"]
        and summary["attempts"] > 0
    )
    profile.require(
        summary["blocked"] is False
        and summary["last_error_code"]
        not in {"SOURCE_DENIED", "EFINANCE_UPSTREAM_DENIED", "INTRADAY_SOURCE_DENIED"}
    )
    observed_at = control.now()
    for key in ("last_attempt_at", "last_received_at", "last_success_at"):
        if summary[key] is not None:
            profile.require(control.clock(summary[key]) <= control.clock(observed_at))
    profile.require(summary["last_attempt_at"] is not None)
    if summary["retry_at"] is not None:
        profile.require(control.clock(summary["retry_at"]) <= control.clock(observed_at))
    profile.require(summary["last_http_status"] != 403)
    return {
        "contract": "monitor-legacy-source-admission/v1",
        "deployment_sha256": binding.deployment_seal,
        "run_id": original["run_id"],
        "summary_sha256": summary_hash,
        "summary": summary,
        "observed_at": observed_at,
        "blocked": False,
        "new_epoch_minimum_wait_seconds": 300,
    }


def _activation(binding):
    path = binding.root / "deployments" / binding.deployment_id / "activation.json"
    if not path.exists():
        value = deployment.activation_admission(binding)
        source_admission = legacy_source_admission(binding)
        if source_admission is not None:
            control._write(path.parent / "legacy-source-admission.json", source_admission)
        control._write(path, value)
        return
    value, _ = control._read(path)
    control.closed(
        value,
        {
            "contract",
            "deployment_id",
            "deployment_sha256",
            "base_profile_sha256",
            "observed_at",
            "original",
            "task_activation_performed",
        },
    )
    profile.require(value["contract"] == "monitor-deployment-activation-admission/v1")
    profile.require(
        value["deployment_id"] == binding.deployment_id
        and value["task_activation_performed"] is False
    )
    profile.require(value["deployment_sha256"] == binding.deployment_seal)
    profile.require(value["base_profile_sha256"] == binding.base_seal)
    control.clock(value["observed_at"])
    normal_supervision(binding)


def normal_supervision(binding):
    """Validate original normal-stop receipts; never current source or SQL."""
    previous = read_supervision(binding.root, index_name="supervisor-last.json")
    profile.require(previous[5].deployment_seal == binding.deployment_seal)
    gone(previous[3]["host"], previous[3]["host_wmi"])
    gone(previous[3]["launcher"], previous[3]["launcher_wmi"])
    result, result_hash = control._read(previous[1] / "result.json")
    completed, _ = control._read(previous[1] / "completed.json")
    expected_result = {
        "contract": "monitor-supervision-stopped/v1",
        "launch_sha256": previous[4],
        "desired": "stopped",
        "host": previous[3]["host"],
        "launcher": previous[3]["launcher"],
        "recorded_at": result.get("recorded_at"),
    }
    profile.require(control.encode(result) == control.encode(expected_result))
    control.clock(result["recorded_at"])
    command_id = completed.get("desired_command_id")
    profile.require(type(command_id) is str and control.ID.fullmatch(command_id))
    command, _ = control._read(
        binding.root / "supervisor-control" / "commands" / (command_id + ".json")
    )
    control.closed(
        command,
        {"contract", "deployment_id", "deployment_sha256", "command_id", "desired", "requested_at"},
    )
    profile.require(command["contract"] == DESIRED and command["desired"] == "stopped")
    profile.require(
        command["deployment_id"] == binding.deployment_id
        and command["deployment_sha256"] == binding.deployment_seal
        and command["command_id"] == command_id
    )
    profile.require(control.clock(command["requested_at"]) <= control.clock(result["recorded_at"]))
    expected_completed = {
        "contract": "monitor-supervision-completed/v1",
        "result_sha256": result_hash,
        "desired_command_id": command_id,
        "host_exit_code": 0,
        "launcher_exit_code": 0 if previous[3]["launcher"] else None,
        "handles_closed": True,
        "ports_released": True,
    }
    profile.require(control.encode(completed) == control.encode(expected_completed))
    profile.require(not any((binding.root / n).exists() for n in ("active.json", "running.lock")))
    profile.require(not any(control._listeners(port) for port in _ports(binding)))
    return {
        "supervision_id": previous[1].name,
        "result_sha256": result_hash,
        "completed_sha256": control._read(previous[1] / "completed.json")[1],
        "desired_command_id": command_id,
    }


def park_generation(process, held, directory):
    """A controlled error retains the Job, lease and handles without a Kill."""
    _RETAINED.append((process, held))
    with contextlib.suppress(Exception):
        if not (directory / "blocked.json").exists():
            control._write(
                directory / "blocked.json",
                {
                    "contract": "monitor-supervision-blocked/v1",
                    "code": "OWNERSHIP_OR_STOP_UNCONFIRMED",
                    "recorded_at": control.now(),
                },
            )
    while True:
        time.sleep(0.2)


@contextlib.contextmanager
def retained_generation(process, held, directory):
    try:
        yield
    except Exception:
        if process.cleanup_confirmed is not True:
            park_generation(process, held, directory)
        raise


def passive_observation(binding, directory, generation_directory, cooldown_until):
    """Diagnostics have no restart, source, or collector-stop authority."""
    try:
        from laicai.market.monitor_stability import observe

        result = observe(
            binding,
            directory.name,
            generation_directory.name,
            interval_seconds=60,
            recovery_cooldown_until=cooldown_until,
        )
        atomic(directory / "observer-status.json", result)
    except Exception:
        with contextlib.suppress(Exception):
            atomic(
                directory / "observer-status.json",
                {
                    "status": "unconfirmed",
                    "code": "MONITOR_STABILITY_UNCONFIRMED",
                    "recorded_at": control.now(),
                },
            )


def finish_normal_child(root, generation_directory, process, held):
    """No normal supervisor receipt until child, Job AND held handles close."""
    path = generation_directory / "child-completed.json"
    if not path.exists():
        completed = host.stop(root)
        control._write(path, completed)
    profile.require(process.wait(timeout=30) == 0)
    process.wait_empty(timeout=30)
    for native in held.values():
        profile.require(native.exit_code() == 0)
        native.close()
        profile.require(native.cleanup_confirmed is True)
    process.close_handles()
    profile.require(process.cleanup_confirmed is True)
    control._write(
        generation_directory / "normal-closed.json",
        {
            "contract": "monitor-generation-normal-closed/v1",
            "primary_exit_code": 0,
            "job_empty": True,
            "held_handles_closed": True,
            "recorded_at": control.now(),
        },
    )
    return True


def supervise(root, deployment_id):
    binding = deployment.load(root, deployment_id)
    root = binding.root
    with StoreLease(root):
        if desired(binding) == "stopped":
            return {"status": "desired_stopped", "deployment_id": deployment_id}
        if (root / "supervisor-active.json").exists():
            _old_supervision(binding)
        else:
            _activation(binding)
        supervisions = private_child(root, "supervisions")
        directory = control._private(supervisions / uuid4().hex, create=True)
        with contextlib.ExitStack() as native_handles:
            own = native_handles.enter_context(control.NativeProcess(os.getpid()))
            parent = None
            if not control._same_path(own.identity["image"], sys.executable):
                parent = native_handles.enter_context(
                    control.NativeProcess(own.identity["parent_pid"])
                )
                profile.require(control._same_path(parent.identity["image"], sys.executable))
            launch = {
                "contract": SUPERVISION,
                "root": str(root),
                "supervision_id": directory.name,
                "deployment_id": deployment_id,
                "deployment_sha256": binding.deployment_seal,
                "host": own.identity,
                "launcher": parent.identity if parent else None,
                "host_wmi": _paired(own.identity),
                "launcher_wmi": _paired(parent.identity) if parent else None,
                "ports": _ports(binding),
                "nonce": secrets.token_hex(32),
                "created_at": control.now(),
            }
            launch_hash = control._write(directory / "launch.json", launch)
            active = {
                "contract": "monitor-supervisor-active/v1",
                "supervision_id": directory.name,
                "launch_sha256": launch_hash,
            }
            control._write(root / "supervisor-active.json", active)
            atomic(root / "supervisor-last.json", active)
            generations = private_child(directory, "generations")
            failures = 0
            while desired(binding) == "running":
                deployment.load(root, deployment_id, expected_seal=binding.deployment_seal)
                profile.require(
                    not any((root / name).exists() for name in ("active.json", "running.lock"))
                )
                profile.require(not any(control._listeners(port) for port in _ports(binding)))
                generation_directory = control._private(generations / uuid4().hex, create=True)
                atomic(
                    directory / "generation-current.json",
                    {"generation_id": generation_directory.name},
                )
                held = {}
                try:
                    with (generation_directory / "host.log").open("xb") as log:
                        process = JobProcess(
                            [
                                str(binding.effective_document["python"]),
                                "-I",
                                "-B",
                                "-m",
                                "laicai.market.monitor_runtime",
                                "host",
                                "--root",
                                str(root),
                                "--deployment",
                                deployment_id,
                                "--supervision",
                                directory.name,
                                "--generation",
                                generation_directory.name,
                            ],
                            cwd=str(control.REPO),
                            env=host.child_environment(),
                            stdout=log,
                        )
                except Exception as error:
                    created = getattr(error, "monitor_windows_process", None)
                    if created is not None:
                        park_generation(created, held, generation_directory)
                    raise
                with retained_generation(process, held, generation_directory):
                    control._write(
                        generation_directory / "launch.json",
                        {
                            "contract": GENERATION,
                            "generation_id": generation_directory.name,
                            "supervision_sha256": launch_hash,
                            "deployment_sha256": binding.deployment_seal,
                            "launcher": process.identity,
                            "job_atomic": True,
                            "created_at": control.now(),
                        },
                    )
                    ticket = None
                    normal_child_confirmed = False
                    next_observation = 0
                    cooldown_until = None
                    while process.poll() is None or (
                        desired(binding) == "stopped" and not normal_child_confirmed
                    ):
                        try:
                            if ticket is None:
                                ticket, admitted_handles = _record_ready(
                                    binding, directory, generation_directory, process
                                )
                                held.update(admitted_handles)
                                cooldown_until = (
                                    control.clock(control.now()) + timedelta(seconds=300)
                                ).isoformat()
                            _fault(binding, directory, generation_directory, ticket)
                            if desired(binding) == "stopped":
                                normal_child_confirmed = finish_normal_child(
                                    root, generation_directory, process, held
                                )
                                break
                            if time.monotonic() >= next_observation:
                                next_observation = time.monotonic() + 60
                                passive_observation(
                                    binding, directory, generation_directory, cooldown_until
                                )
                        except control.NotReady:
                            pass
                        except Exception:
                            park_generation(process, held, generation_directory)
                        time.sleep(0.2)
                    if desired(binding) == "stopped" and normal_child_confirmed:
                        break
                    code = process.poll()
                    profile.require(type(code) is int and code != 259)
                    control._write(
                        generation_directory / "abnormal-intent.json",
                        {
                            "contract": "monitor-owned-job-abnormal/v1",
                            "host_launcher": process.identity,
                            "actual_exit_code": code,
                            "original_run_outcome": "unknown",
                            "recorded_at": control.now(),
                        },
                    )
                    process.contain_abnormal(exit_code=code)
                    process.wait_empty(timeout=30)
                    observations = {}
                    for name, native in held.items():
                        profile.require(native.exit_code() != 259)
                        observations[name] = {
                            "identity": native.identity,
                            "exit_code": native.exit_code(),
                        }
                        native.close()
                        profile.require(native.cleanup_confirmed is True)
                    process.close_handles()
                    profile.require(process.cleanup_confirmed is True)
                    control._write(
                        generation_directory / "abnormal-contained.json",
                        {
                            "contract": "monitor-job-contained/v1",
                            "original_run_outcome": "unknown",
                            "job_empty": True,
                            "members": observations,
                            "recorded_at": control.now(),
                        },
                    )
                    archive_generation(
                        binding, directory, generation_directory, reason="host_exited"
                    )
                    failures += 1
                    # Retry only known dead process generations, not quote errors.
                    until = time.monotonic() + min(60, 2 ** min(failures, 6))
                    while desired(binding) == "running" and time.monotonic() < until:
                        time.sleep(0.2)
            control._write(
                directory / "result.json",
                {
                    "contract": "monitor-supervision-stopped/v1",
                    "launch_sha256": launch_hash,
                    "desired": "stopped",
                    "host": own.identity,
                    "launcher": parent.identity if parent else None,
                    "recorded_at": control.now(),
                },
            )
        profile.require(
            own.cleanup_confirmed is True and (parent is None or parent.cleanup_confirmed is True)
        )
        return {"status": "supervisor_stopped", "supervision_id": directory.name}


def stop(root, *, timeout=30):
    root, directory, index_hash, launch, launch_hash, binding = read_supervision(root)
    with contextlib.ExitStack() as handles:
        own = handles.enter_context(control.NativeProcess(launch["host"]["pid"]))
        profile.require(own.identity == launch["host"])
        parent = None
        if launch["launcher"] is not None:
            parent = handles.enter_context(control.NativeProcess(launch["launcher"]["pid"]))
            profile.require(parent.identity == launch["launcher"])
        command = set_desired(binding, "stopped")
        deadline = time.monotonic() + timeout
        profile.require(own.wait(deadline) == 0)
        if parent is not None:
            profile.require(parent.wait(deadline) == 0)
        result, result_hash = control._read(directory / "result.json")
        profile.require(
            result
            == {
                "contract": "monitor-supervision-stopped/v1",
                "launch_sha256": launch_hash,
                "desired": "stopped",
                "host": launch["host"],
                "launcher": launch["launcher"],
                "recorded_at": result["recorded_at"],
            }
        )
        profile.require(not any(control._listeners(port) for port in _ports(binding)))
    profile.require(
        own.cleanup_confirmed is True and (parent is None or parent.cleanup_confirmed is True)
    )
    completed = {
        "contract": "monitor-supervision-completed/v1",
        "result_sha256": result_hash,
        "desired_command_id": command["command_id"],
        "host_exit_code": 0,
        "launcher_exit_code": 0 if parent else None,
        "handles_closed": True,
        "ports_released": True,
    }
    control._write(directory / "completed.json", completed)
    _move_inside(
        root,
        root / "supervisor-active.json",
        directory / "normal-supervisor-active.json",
        index_hash,
    )
    return completed


def main(argv=None):
    parser = argparse.ArgumentParser(allow_abbrev=False)
    parser.add_argument(
        "operation", choices=("prepare", "run", "resume", "stop", "fault", "stability-report")
    )
    parser.add_argument("--root", required=True)
    parser.add_argument("--deployment")
    parser.add_argument("--relay-config")
    parser.add_argument("--mode", choices=("host_exit", "supervisor_exit"))
    args = parser.parse_args(argv)
    from laicai.platform.safe_logging import configure_safe_logging

    configure_safe_logging()
    if args.operation == "prepare":
        profile.require(args.relay_config is not None)
        binding = deployment.prepare(args.root, control._read(Path(args.relay_config))[0])
        result = {
            "status": "deployment_prepared",
            "deployment_id": binding.deployment_id,
            "deployment_sha256": binding.deployment_seal,
        }
    elif args.operation == "stop":
        result = stop(args.root)
    elif args.operation == "fault":
        result = inject_test_fault(args.root, args.mode)
    elif args.operation == "stability-report":
        from laicai.market.monitor_stability import report

        profile.require(args.deployment is not None)
        result = report(args.root, args.deployment)
    else:
        profile.require(args.deployment is not None)
        if args.operation == "resume":
            binding = deployment.load(args.root, args.deployment)
            result = set_desired(binding, "running")
        else:
            result = supervise(args.root, args.deployment)
    print(json.dumps(result), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        print('{"status":"unconfirmed","code":"MONITOR_SUPERVISION_UNCONFIRMED"}', file=sys.stderr)
        raise SystemExit(3) from None
