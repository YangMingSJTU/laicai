"""Static revisions: closed TEST controls only; no process, network or SQL IO."""

from copy import deepcopy
from types import SimpleNamespace

import pytest
from test_monitor_deployment import (  # noqa: F401
    case,
    complete_original,
    fresh,
    original_bytes,
    runtime_case,
)
from test_monitor_runtime import make_relay_run, replace_json

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_runtime_host as host
from laicai.market import monitor_static_deployment as static
from laicai.market import monitor_supervisor as supervisor
from laicai.platform import local_control as control
from laicai.platform import runtime_identity

REJECTED = (ValueError, KeyError, OSError)


@pytest.fixture
def running(request, monkeypatch):
    original = request.getfixturevalue("fresh")
    c, relay = original.case, original.relay
    previous = deployment.prepare(c.root, relay.config)
    directory, launch, _, ready, _ = make_relay_run(c, relay)
    launch.update(
        contract=host.LAUNCH_V3,
        profile_sha256=previous.base_seal,
        deployment_id=previous.deployment_id,
        deployment_sha256=previous.deployment_seal,
        supervision_id="1" * 32,
        generation_id="2" * 32,
        launcher=launch["host"] | {"pid": 99, "parent_pid": 90},
    )
    replace_json(directory / "launch.json", launch)
    launch_sha = profile.file_sha(directory / "launch.json")
    ready["launch_sha256"] = launch_sha
    replace_json(directory / "ready.json", ready)
    ready_sha = profile.file_sha(directory / "ready.json")
    index = {"contract": host.ACTIVE, "run_id": directory.name, "launch_sha256": launch_sha}
    replace_json(c.root / "active.json", index)
    sup = c.root / "supervisions" / launch["supervision_id"]
    gen = sup / "generations" / launch["generation_id"]
    gen.mkdir(parents=True)
    sup_launch = {
        "contract": supervisor.SUPERVISION,
        "root": str(c.root),
        "supervision_id": sup.name,
        "deployment_id": previous.deployment_id,
        "deployment_sha256": previous.deployment_seal,
        "host": launch["host"] | {"pid": 90, "parent_pid": 89},
        "launcher": launch["host"] | {"pid": 89, "parent_pid": 88},
        "host_wmi": None,
        "launcher_wmi": None,
        "nonce": "8" * 64,
        "created_at": control.now(),
        "ports": launch["ports"],
    }
    sup_sha = c.write(sup / "launch.json", sup_launch)
    sup_index = {
        "contract": "monitor-supervisor-active/v1",
        "supervision_id": sup.name,
        "launch_sha256": sup_sha,
    }
    c.write(c.root / "supervisor-active.json", sup_index)
    c.write(c.root / "supervisor-last.json", sup_index)
    c.write(sup / "generation-current.json", {"generation_id": gen.name})
    c.write(
        gen / "launch.json",
        {
            "contract": "monitor-supervisor-generation/v1",
            "generation_id": gen.name,
            "supervision_sha256": sup_sha,
            "deployment_sha256": previous.deployment_seal,
            "launcher": launch["launcher"],
            "job_atomic": True,
            "created_at": control.now(),
        },
    )
    c.write(
        gen / "ready.json",
        {
            "contract": "monitor-generation-ready/v1",
            "deployment_sha256": previous.deployment_seal,
            "ticket": {
                "run_id": directory.name,
                "active_sha256": profile.file_sha(c.root / "active.json"),
                "launch_sha256": launch_sha,
                "ready_sha256": ready_sha,
            },
            "wmi": {},
            "recorded_at": control.now(),
            "postmaster_sha256": "7" * 64,
        },
    )
    cadence = c.root / "source-cadence"
    cadence.mkdir()
    unsigned = {
        "contract": "monitor-source-cadence-binding/v1",
        "profile_root": str(c.root),
        "provider": relay.config.get("provider", "efinance"),
        "symbols": relay.config["symbols"],
    }
    c.write(
        cadence / "binding.json",
        unsigned | {"source_key": deployment.digest(control.encode(unsigned))},
    )
    (cadence / "journal.jsonl").write_bytes(b'{"TEST":"original activation"}\n')
    anchors = deployment._anchors(launch, ready) | {
        "supervisor": sup_launch["host"],
        "supervisor_launcher": sup_launch["launcher"],
    }
    natives, listeners, reads, sql = (
        [],
        dict(zip(launch["ports"], deployment._owners(launch, ready), strict=True)),
        [],
        [],
    )

    class Native:
        def __init__(self, pid):
            self.identity = deepcopy(
                next(v for v in anchors.values() if v is not None and v["pid"] == pid)
            )
            self.cleanup_confirmed = False
            natives.append(self)

        def exit_code(self):
            return 259

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.cleanup_confirmed = True

    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(
        control, "_listeners", lambda port: {listeners[port]} if port in listeners else set()
    )
    monkeypatch.setattr(profile, "load_secret", lambda *_: c.raw)

    def inspect(*args):
        sql.append(True)
        return deepcopy(c.bootstrap["identity"])

    monkeypatch.setattr(profile, "inspect_database", inspect)
    expected = runtime_identity.expected_identity(
        host.safe_settings(c.raw, c.bootstrap, previous.effective_document)[0]
    )
    api = {
        "contract": "local-runtime/v2",
        "scope": "api_process",
        "schema_revision": profile.REVISION,
        "source_fingerprint": previous.effective_source_hash,
        "database_target_fingerprint": expected.database_target_fingerprint,
        "access_policy_fingerprint": expected.access_policy_fingerprint,
        "api_instance_id": "00000000-0000-4000-8000-000000000001",
        "started_at": control.now(),
    }

    def read(port):
        reads.append(port)
        return deepcopy(api), control.encode(api)

    monkeypatch.setattr(deployment, "_runtime_read", read)
    return SimpleNamespace(
        case=c,
        relay=relay,
        previous=previous,
        directory=directory,
        launch=launch,
        ready=ready,
        sup=sup,
        gen=gen,
        sup_launch=sup_launch,
        listeners=listeners,
        api=api,
        reads=reads,
        sql=sql,
        natives=natives,
        new_static=c.static.parent / "new-normal",
    )


def capture(running):
    return static.capture_predecessor(
        running.case.root, running.previous.deployment_id, running.previous.deployment_seal
    )


def prepare(running, review):
    if not running.new_static.exists():
        running.new_static.mkdir()
        (running.new_static / "index.html").write_text("TEST new normal UI")
        (running.new_static / "assets").mkdir()
        (running.new_static / "assets/app.js").write_text("// TEST static assets")
    return static.prepare_static(
        running.case.root,
        running.previous.deployment_id,
        running.previous.deployment_seal,
        running.new_static,
        review_id=review["review_id"],
        review_seal=review["review_sha256"],
    )


def complete(r, monkeypatch):
    complete_original(r, monkeypatch)
    completed = control._read(r.directory / "completed.json")[0]
    completed["launcher_exit_code"] = 0
    replace_json(r.directory / "completed.json", completed)
    r.case.write(r.gen / "child-completed.json", completed)
    r.case.write(
        r.gen / "normal-closed.json",
        {
            "contract": "monitor-generation-normal-closed/v1",
            "primary_exit_code": 0,
            "job_empty": True,
            "held_handles_closed": True,
            "recorded_at": control.now(),
        },
    )
    command = supervisor.set_desired(r.previous, "stopped")
    result = {
        "contract": "monitor-supervision-stopped/v1",
        "launch_sha256": profile.file_sha(r.sup / "launch.json"),
        "desired": "stopped",
        "host": r.sup_launch["host"],
        "launcher": r.sup_launch["launcher"],
        "recorded_at": control.now(),
    }
    result_sha = r.case.write(r.sup / "result.json", result)
    r.case.write(
        r.sup / "completed.json",
        {
            "contract": "monitor-supervision-completed/v1",
            "result_sha256": result_sha,
            "desired_command_id": command["command_id"],
            "host_exit_code": 0,
            "launcher_exit_code": 0,
            "handles_closed": True,
            "ports_released": True,
        },
    )
    (r.case.root / "supervisor-active.json").unlink()
    monkeypatch.setattr(
        host,
        "_observe_native",
        lambda identity, _: {
            "state": "absent" if identity else "not_applicable",
            "expected": identity,
            "actual": None,
            "exit_code": None,
        },
    )


def test_capture_records_original_v3_and_no_source_or_store_mutation(running):
    before = original_bytes(running.case)
    review = capture(running)
    value = static._review(running.previous, review)
    assert value["runtime"]["source_fingerprint"] == running.previous.effective_source_hash
    assert running.reads == [8062, 8062] and running.sql == [True]
    assert len(value["identity"]["roles"]) == 7
    assert all(n.cleanup_confirmed for n in running.natives)
    assert original_bytes(running.case) == before


def test_static_revision_applies_new_directory_and_preserves_originals(running, monkeypatch):
    before = original_bytes(running.case)
    review = capture(running)
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "9" * 64)
    binding = prepare(running, review)
    assert binding.base_document == running.previous.base_document
    assert binding.effective_document["static_dir"] == str(running.new_static)
    assert binding.effective_document["relay"] == running.previous.effective_document["relay"]
    assert binding.effective_source_hash == "9" * 64
    assert original_bytes(running.case) == before
    with pytest.raises(REJECTED):
        deployment.load(running.case.root, running.previous.deployment_id)
    assert (
        deployment.load(running.case.root, running.previous.deployment_id, current=False)
        == running.previous
    )
    with pytest.raises(REJECTED):
        deployment.activation_admission(binding)
    complete(running, monkeypatch)
    monkeypatch.setattr(profile, "inspect_database", lambda *_: pytest.fail("activation SQL"))
    monkeypatch.setattr(profile, "load_secret", lambda *_: pytest.fail("activation secret"))
    result = deployment.activation_admission(binding)
    assert result["original"]["run_id"] == running.directory.name
    assert supervisor.legacy_source_admission(binding) is None


def test_append_only_cadence_tail_is_preserved(running):
    review = capture(running)
    with (running.case.root / "source-cadence/journal.jsonl").open("ab") as f:
        f.write(b'{"TEST":"later attempt"}\n')
    binding = prepare(running, review)
    assert (
        deployment.load(binding.root, binding.deployment_id).deployment_seal
        == binding.deployment_seal
    )


@pytest.mark.parametrize("change", ["source", "static"])
def test_current_rejects_drift_but_original_read_remains_available(running, monkeypatch, change):
    binding = prepare(running, capture(running))
    if change == "source":
        monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "f" * 64)
    else:
        (running.new_static / "index.html").write_text("TEST changed after sealing")
    with pytest.raises(REJECTED):
        deployment.load(binding.root, binding.deployment_id)
    assert (
        deployment.load(binding.root, binding.deployment_id, current=False).deployment_seal
        == binding.deployment_seal
    )


@pytest.mark.parametrize(
    "change", ["predecessor", "port", "relay", "database", "static_old", "review_hash"]
)
def test_revision_does_not_expand_approved_scope(running, change):
    binding = prepare(running, capture(running))
    p = binding.root / "deployments" / binding.deployment_id / "deployment.json"
    value = control._read(p)[0]
    if change == "predecessor":
        value["predecessor"]["deployment_sha256"] = "f" * 64
    elif change == "port":
        value["ports"][0] += 1
    elif change == "relay":
        value["approved"]["relay"]["port"] += 1
    elif change == "database":
        value["database_identity"]["oid"] += 1
    elif change == "static_old":
        value["approved"]["static_dir"] = running.previous.effective_document["static_dir"]
    else:
        value["admission"]["review"]["review_sha256"] = "f" * 64
    replace_json(p, value)
    with pytest.raises(REJECTED):
        deployment.load(binding.root, binding.deployment_id, current=False)


@pytest.mark.parametrize(
    "change",
    [
        "runtime_clock",
        "runtime_source",
        "native_birth",
        "foreign_listener",
        "sql_identity",
        "cadence_binding",
    ],
)
def test_capture_rejects_unbound_evidence(running, monkeypatch, change):
    if change == "runtime_clock":
        running.api.pop("scope")
    elif change == "runtime_source":
        running.api["source_fingerprint"] = "f" * 64
    elif change == "native_birth":
        running.launch["host"]["created_at_ticks"] += 1
    elif change == "foreign_listener":
        running.listeners[8062] = 99999
    elif change == "sql_identity":
        monkeypatch.setattr(profile, "inspect_database", lambda *_: {})
    else:
        (running.case.root / "source-cadence/binding.json").write_text("{}")
    if change == "native_birth":
        replace_json(running.directory / "launch.json", running.launch)
    with pytest.raises(REJECTED):
        capture(running)


@pytest.mark.parametrize(
    "change",
    [
        "host_exit",
        "supervisor_exit",
        "job",
        "relay_drain",
        "desired",
        "unknown_generation",
        "cadence_prefix",
    ],
)
def test_activation_requires_exact_normal_predecessor(running, monkeypatch, change):
    binding = prepare(running, capture(running))
    complete(running, monkeypatch)
    paths = {
        "host_exit": running.directory / "completed.json",
        "supervisor_exit": running.sup / "completed.json",
        "job": running.gen / "normal-closed.json",
        "relay_drain": running.directory / "relay/result.json",
    }
    if change in paths:
        p = paths[change]
        value = control._read(p)[0]
        if change in {"host_exit", "supervisor_exit"}:
            value["host_exit_code"] = 87
        elif change == "job":
            value["job_empty"] = False
        else:
            value["inflight_drained"] = False
        replace_json(p, value)
    elif change == "desired":
        p = running.sup / "completed.json"
        value = control._read(p)[0]
        value["desired_command_id"] = "f" * 32
        replace_json(p, value)
    elif change == "unknown_generation":
        replace_json(running.sup / "generation-current.json", {"generation_id": "f" * 32})
    else:
        (running.case.root / "source-cadence/journal.jsonl").write_bytes(b'{"TEST":"replaced"}\n')
    with pytest.raises(REJECTED):
        deployment.activation_admission(binding)


def test_new_task_can_remain_stopped_without_adopting_foreign_desired(running, monkeypatch):
    binding = prepare(running, capture(running))
    complete(running, monkeypatch)
    assert supervisor.desired(binding) == "stopped"
    path = running.case.root / "supervisor-control/desired.json"
    value = control._read(path)[0]
    value["deployment_id"] = "f" * 32
    value["deployment_sha256"] = "f" * 64
    command = path.parent / "commands" / (value["command_id"] + ".json")
    replace_json(command, value)
    replace_json(path, value)
    with pytest.raises(REJECTED):
        supervisor.desired(binding)


def test_predecessor_running_desired_never_becomes_new_running(running):
    binding = prepare(running, capture(running))
    supervisor.set_desired(running.previous, "running")
    with pytest.raises(REJECTED):
        supervisor.desired(binding)


def test_unknown_stop_does_not_authorize_default_stopped_handoff(running, monkeypatch):
    binding = prepare(running, capture(running))
    complete(running, monkeypatch)
    value = control._read(running.sup / "completed.json")[0]
    value["host_exit_code"] = 87
    replace_json(running.sup / "completed.json", value)
    with pytest.raises(REJECTED):
        supervisor.desired(binding)


def test_static_revision_rejects_self_predecessor_cycle(running):
    binding = prepare(running, capture(running))
    path = binding.root / "deployments" / binding.deployment_id / "deployment.json"
    value = control._read(path)[0]
    value["predecessor"] = {"deployment_id": binding.deployment_id, "deployment_sha256": "f" * 64}
    replace_json(path, value)
    with pytest.raises(REJECTED):
        deployment.load(binding.root, binding.deployment_id, current=False)


def test_loader_never_accepts_wrong_requested_seal(running):
    binding = prepare(running, capture(running))
    with pytest.raises(REJECTED):
        deployment.load(binding.root, binding.deployment_id, current=False, expected_seal="f" * 64)


def test_journal_link_state_is_rechecked_for_open_handle(tmp_path, monkeypatch):
    path = tmp_path / "journal.jsonl"
    path.write_bytes(b'{"TEST":"immutable prefix"}\n')
    original = static.os.fstat

    def changed_link(fd):
        value = original(fd)
        return SimpleNamespace(
            st_dev=value.st_dev,
            st_ino=value.st_ino,
            st_size=value.st_size,
            st_mtime_ns=value.st_mtime_ns,
            st_nlink=2,
        )

    monkeypatch.setattr(static.os, "fstat", changed_link)
    with pytest.raises(REJECTED):
        static._journal_hash(path)
