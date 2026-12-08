"""Explicit static-asset revisions of an original, supervised v3 deployment.

Capture uses old live ownership before a code cutover. Prepare/activation may
then replay that exact review after normal stop, without adopting another run.
Imports are inert. No function starts/stops a process, Task, PG or collector.
"""

import contextlib
import hashlib
import os
import stat
import sys
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_runtime_host as host
from laicai.market import monitor_stability as stability
from laicai.market import monitor_supervisor as supervisor
from laicai.platform import local_control as control

CONTRACT = "monitor-deployment/v2"
KIND = "static-assets"
REVIEW = "monitor-static-predecessor-review/v1"
REVIEW_KEYS = {
    "contract",
    "review_id",
    "root",
    "predecessor",
    "base_profile_sha256",
    "bootstrap_sha256",
    "secret_sha256",
    "database_identity",
    "data_dir",
    "ports",
    "created_at",
    "supervision_id",
    "generation_id",
    "supervisor_active_sha256",
    "identity",
    "runtime",
    "runtime_before_sha256",
    "runtime_after_sha256",
    "cadence",
}
CADENCE_KEYS = {"binding_sha256", "journal_prefix_bytes", "journal_prefix_sha256"}
IDENTITY_KEYS = {
    "supervision_sha256",
    "generation_sha256",
    "generation_ready_sha256",
    "postmaster_sha256",
    "ticket",
    "host_created_at",
    "roles",
}
ROLE_KEYS = {
    "supervisor",
    "supervisor_launcher",
    "host",
    "host_launcher",
    "postgres",
    "relay_server",
    "relay_launcher",
}
JOURNAL_CAP = 64 * 1024 * 1024


def require(value):
    profile.require(value)


def _predecessor(root, reference, seen=()):
    control.closed(reference, {"deployment_id", "deployment_sha256"})
    name, seal = reference["deployment_id"], reference["deployment_sha256"]
    require(type(name) is str and control.ID.fullmatch(name))
    deployment._hash(seal)
    require(name not in seen and len(seen) < 16)
    # Capture can be file-imported alongside the still-unmodified v1 loader.
    kwargs = {"_seen": seen} if seen else {}
    return deployment.load(root, name, current=False, expected_seal=seal, **kwargs)


def _reference(binding):
    return {"deployment_id": binding.deployment_id, "deployment_sha256": binding.deployment_seal}


def _journal_hash(path, length=None):
    control._unlinked(path)
    before = path.stat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1)
    require(0 < before.st_size <= JOURNAL_CAP)
    count = before.st_size if length is None else length
    require(type(count) is int and 0 < count <= before.st_size)
    digest, remaining = hashlib.sha256(), count
    with path.open("rb") as stream:
        while remaining:
            data = stream.read(min(65536, remaining))
            require(bool(data))
            digest.update(data)
            remaining -= len(data)
        opened = os.fstat(stream.fileno())
    after = path.stat()

    def fields(item):
        return item.st_dev, item.st_ino, item.st_size, item.st_mtime_ns, item.st_nlink

    require(opened.st_nlink == after.st_nlink == 1)
    require(fields(before) == fields(opened) == fields(after))
    return count, digest.hexdigest()


def _cadence(binding, expected=None):
    if binding.deployment_document["contract"] == "monitor-deployment/v4":
        from laicai.market.monitor_opportunities_deployment import cadence

        return cadence(binding, expected)
    directory = control._private(binding.root / "source-cadence")
    value, seal = control._read(directory / "binding.json")
    control.closed(value, {"contract", "profile_root", "provider", "symbols", "source_key"})
    relay = binding.effective_document["relay"]
    unsigned = {
        "contract": "monitor-source-cadence-binding/v1",
        "profile_root": str(binding.root),
        "provider": relay.get("provider", "efinance"),
        "symbols": relay["symbols"],
    }
    require(value == unsigned | {"source_key": deployment.digest(control.encode(unsigned))})
    if expected is not None:
        control.closed(expected, CADENCE_KEYS)
        require(seal == expected["binding_sha256"])
        length, sha = _journal_hash(directory / "journal.jsonl", expected["journal_prefix_bytes"])
        require(sha == expected["journal_prefix_sha256"])
    else:
        length, sha = _journal_hash(directory / "journal.jsonl")
    return {"binding_sha256": seal, "journal_prefix_bytes": length, "journal_prefix_sha256": sha}


def _same_base(binding, base_data):
    root, base, bootstrap, base_seal, bootstrap_seal, secret_seal = base_data
    require(
        binding.root == root and binding.base_document == base and binding.bootstrap == bootstrap
    )
    require(
        (binding.base_seal, binding.bootstrap_seal, binding.secret_seal)
        == (base_seal, bootstrap_seal, secret_seal)
    )


def _original(binding, review):
    """Replay the captured v3 originals even after active indexes are archived."""
    control.closed(review["identity"], IDENTITY_KEYS)
    identity = review["identity"]
    control.closed(identity["roles"], ROLE_KEYS)
    control.closed(identity["ticket"], {"run_id", "active_sha256", "launch_sha256", "ready_sha256"})
    for key in ("supervision_id", "generation_id"):
        require(type(review[key]) is str and control.ID.fullmatch(review[key]))
    for key in IDENTITY_KEYS - {"ticket", "host_created_at", "roles"}:
        deployment._hash(identity[key])
    for value in identity["roles"].values():
        if value is not None:
            control._native(value)
    root = binding.root
    sup = root / "supervisions" / review["supervision_id"]
    generation = sup / "generations" / review["generation_id"]
    sup_launch, sup_sha = control._read(sup / "launch.json")
    control.closed(
        sup_launch,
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
    require(sup_launch["contract"] == supervisor.SUPERVISION and sup_launch["root"] == str(root))
    require(sup_launch["supervision_id"] == review["supervision_id"])
    require(sup_launch["deployment_id"] == binding.deployment_id)
    require(sup_launch["deployment_sha256"] == binding.deployment_seal)
    require(sup_launch["ports"] == review["ports"])
    require(sup_launch["host"] == identity["roles"]["supervisor"])
    require(sup_launch["launcher"] == identity["roles"]["supervisor_launcher"])
    require(sup_sha == identity["supervision_sha256"])
    deployment._hash(sup_launch["nonce"])
    control.clock(sup_launch["created_at"])
    if sup_launch["launcher"] is not None:
        require(sup_launch["host"]["parent_pid"] == sup_launch["launcher"]["pid"])
    gen_launch, gen_sha = control._read(generation / "launch.json")
    control.closed(
        gen_launch,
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
    require(gen_sha == identity["generation_sha256"])
    require(gen_launch["contract"] == "monitor-supervisor-generation/v1")
    require(gen_launch["generation_id"] == review["generation_id"])
    require(gen_launch["supervision_sha256"] == sup_sha)
    require(gen_launch["deployment_sha256"] == binding.deployment_seal)
    require(gen_launch["job_atomic"] is True)
    gen_ready, gen_ready_sha = control._read(generation / "ready.json")
    control.closed(
        gen_ready,
        {
            "contract",
            "deployment_sha256",
            "ticket",
            "wmi",
            "recorded_at",
            "postmaster_sha256",
        },
    )
    require(gen_ready_sha == identity["generation_ready_sha256"])
    require(gen_ready["contract"] == "monitor-generation-ready/v1")
    require(gen_ready["deployment_sha256"] == binding.deployment_seal)
    require(gen_ready["ticket"] == identity["ticket"])
    require(gen_ready["postmaster_sha256"] == identity["postmaster_sha256"])
    ticket = identity["ticket"]
    require(type(ticket["run_id"]) is str and control.ID.fullmatch(ticket["run_id"]))
    require(
        ticket["active_sha256"]
        == deployment.digest(
            control.encode(
                {
                    "contract": host.ACTIVE,
                    "run_id": ticket["run_id"],
                    "launch_sha256": ticket["launch_sha256"],
                }
            )
        )
    )
    require(
        review["supervisor_active_sha256"]
        == deployment.digest(
            control.encode(
                {
                    "contract": "monitor-supervisor-active/v1",
                    "supervision_id": review["supervision_id"],
                    "launch_sha256": identity["supervision_sha256"],
                }
            )
        )
    )
    directory = control._private(root / "runs" / ticket["run_id"])
    launch, launch_sha = control._read(directory / "launch.json")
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
            "relay_config_sha256",
            "deployment_id",
            "deployment_sha256",
            "supervision_id",
            "generation_id",
        },
    )
    require(launch_sha == ticket["launch_sha256"] and launch["contract"] == host.LAUNCH_V3)
    require(launch["run_id"] == directory.name and launch["root"] == str(root))
    require(launch["owner_sid"] == binding.base_document["owner_sid"])
    require(launch["profile_sha256"] == binding.base_seal)
    require(launch["ports"] == review["ports"])
    require(launch["deployment_id"] == binding.deployment_id)
    require(launch["deployment_sha256"] == binding.deployment_seal)
    require(launch["supervision_id"] == review["supervision_id"])
    require(launch["generation_id"] == review["generation_id"])
    require(launch["created_at"] == identity["host_created_at"])
    require(launch["relay_config_sha256"] == profile.digest(binding.effective_document["relay"]))
    deployment._hash(launch["nonce"])
    require(gen_launch["launcher"] == (launch["launcher"] or launch["host"]))
    require(gen_launch["launcher"]["parent_pid"] == sup_launch["host"]["pid"])
    ready, ready_sha = control._read(directory / "ready.json")
    control.closed(ready, {"contract", "run_id", "launch_sha256", "host", "postgres", "relay"})
    require(ready_sha == ticket["ready_sha256"] and ready["contract"] == host.READY_V2)
    require(ready["run_id"] == directory.name and ready["launch_sha256"] == launch_sha)
    require(ready["host"] == launch["host"])
    require(ready["postgres"]["parent_pid"] == launch["host"]["pid"])
    if launch["launcher"] is not None:
        require(launch["host"]["parent_pid"] == launch["launcher"]["pid"])
    host._relay_documents(directory, launch, ready["relay"])
    require(
        deployment._anchors(launch, ready)
        == {
            key: identity["roles"][key]
            for key in ("host", "host_launcher", "postgres", "relay_server", "relay_launcher")
        }
    )
    return directory, launch, launch_sha, ready, ready_sha, sup, generation


def capture_predecessor(root, predecessor_id, predecessor_seal):
    """Only old live evidence. Does not require approving the new code/static."""
    reference = {"deployment_id": predecessor_id, "deployment_sha256": predecessor_seal}
    previous = _predecessor(root, reference)
    root = previous.root
    # Original static/PG/relay objects must still be intact; current source can
    # differ in an isolated reviewer, while the actual API proves old source.
    original = previous.effective_document | {
        "schema_revision": previous.deployment_document["approved"]["schema_revision"]
    }
    require(profile.static_sha(original["static_dir"]) == original["static_sha256"])
    require(profile.pg_files(previous.bootstrap) == original["pg_files"])
    profile.admit_relay(original["relay"], previous.bootstrap, current=True)
    sup = supervisor.read_supervision(root)
    require(sup[5].deployment_id == predecessor_id and sup[5].deployment_seal == predecessor_seal)
    current, _ = control._read(sup[1] / "generation-current.json")
    control.closed(current, {"generation_id"})
    identity = stability.identity(previous, sup[1].name, current["generation_id"])
    parent = control._private(
        root / "static-reviews", create=not (root / "static-reviews").exists()
    )
    output = control._private(parent / uuid4().hex, create=True)
    control._write(
        output / "intent.json",
        {
            "contract": "monitor-static-review-intent/v1",
            "status": "outcome_unconfirmed",
            "predecessor": reference,
            "created_at": control.now(),
        },
    )
    require((root / "running.lock").is_dir())
    ports = deployment._ports(previous.bootstrap, original["relay"])
    roles = identity["roles"]
    with contextlib.ExitStack() as stack:
        handles = {
            key: stack.enter_context(control.NativeProcess(value["pid"]))
            for key, value in roles.items()
            if value is not None
        }

        def live():
            require(
                all(n.identity == roles[k] and n.exit_code() == 259 for k, n in handles.items())
            )
            require(stability.identity(previous, sup[1].name, current["generation_id"]) == identity)
            require(supervisor.read_supervision(root)[2] == sup[2])
            owners = [
                roles["host"]["pid"],
                roles["host"]["pid"],
                roles["postgres"]["pid"],
                roles["relay_server"]["pid"],
            ]
            require(
                all(
                    control._listeners(port) == {owner}
                    for port, owner in zip(ports, owners, strict=True)
                )
            )
            require(not any((sup[1] / name).exists() for name in ("result.json", "completed.json")))
            run = root / "runs" / identity["ticket"]["run_id"]
            require(
                not any((run / name).exists() for name in ("STOP", "result.json", "completed.json"))
            )

        live()
        raw = profile.load_secret(root, previous.bootstrap)
        settings = host.safe_settings(raw, previous.bootstrap, original)[0]
        from laicai.platform.runtime_identity import expected_identity

        expected = expected_identity(settings)
        before, first = deployment._runtime_read(previous.bootstrap["local_port"])
        launch = control._read(root / "runs" / identity["ticket"]["run_id"] / "launch.json")[0]
        normalized = deployment._runtime_admit(before, original, expected, launch)
        arguments = (
            ()
            if original["schema_revision"] == profile.REVISION
            else (original["schema_revision"],)
        )
        require(
            profile.inspect_database(raw, previous.bootstrap, *arguments)
            == previous.bootstrap["identity"]
        )
        after, last = deployment._runtime_read(previous.bootstrap["local_port"])
        require(deployment._runtime_admit(after, original, expected, launch) == normalized)
        for name, body in (("runtime-before.body", first), ("runtime-after.body", last)):
            with (output / name).open("xb") as stream:
                stream.write(body)
        cadence = _cadence(previous)
        live()
    require(all(n.cleanup_confirmed is True for n in handles.values()))
    review = {
        "contract": REVIEW,
        "review_id": output.name,
        "root": str(root),
        "predecessor": reference,
        "base_profile_sha256": previous.base_seal,
        "bootstrap_sha256": previous.bootstrap_seal,
        "secret_sha256": previous.secret_seal,
        "database_identity": previous.bootstrap["identity"],
        "data_dir": previous.bootstrap["data_dir"],
        "ports": ports,
        "created_at": control.now(),
        "supervision_id": sup[1].name,
        "generation_id": current["generation_id"],
        "supervisor_active_sha256": sup[2],
        "identity": identity,
        "runtime": normalized,
        "runtime_before_sha256": deployment.digest(first),
        "runtime_after_sha256": deployment.digest(last),
        "cadence": cadence,
    }
    _original(previous, review)
    seal = control._write(output / "review.json", review)
    return {"review_id": output.name, "review_sha256": seal}


def _review(previous, reference):
    control.closed(reference, {"review_id", "review_sha256"})
    name = reference["review_id"]
    require(type(name) is str and control.ID.fullmatch(name))
    directory = control._private(previous.root / "static-reviews" / name)
    value, seal = control._read(directory / "review.json")
    require(seal == deployment._hash(reference["review_sha256"]))
    control.closed(value, REVIEW_KEYS)
    require(value["contract"] == REVIEW and value["review_id"] == name)
    require(value["root"] == str(previous.root) and value["predecessor"] == _reference(previous))
    require(
        (value["base_profile_sha256"], value["bootstrap_sha256"], value["secret_sha256"])
        == (previous.base_seal, previous.bootstrap_seal, previous.secret_seal)
    )
    require(value["database_identity"] == previous.bootstrap["identity"])
    require(value["data_dir"] == previous.bootstrap["data_dir"])
    require(
        value["ports"]
        == deployment._ports(previous.bootstrap, previous.effective_document["relay"])
    )
    require(control.clock(value["created_at"]) <= control.clock(control.now()))
    _, launch, _, _, _, _, _ = _original(previous, value)
    normalized = deployment._runtime_model(value["runtime"], previous.effective_document, launch)
    require(normalized.model_dump(mode="json") == value["runtime"])
    for filename, key in (
        ("runtime-before.body", "runtime_before_sha256"),
        ("runtime-after.body", "runtime_after_sha256"),
    ):
        body, body_sha = control._read(directory / filename)
        require(body_sha == deployment._hash(value[key]))
        require(
            deployment._runtime_model(body, previous.effective_document, launch).model_dump(
                mode="json"
            )
            == value["runtime"]
        )
    _cadence(previous, value["cadence"])
    return value


def _current(base, bootstrap, approved):
    from laicai.platform.runtime_identity import source_fingerprint

    control.closed(approved, deployment.APPROVED)
    require(approved["source_sha256"] == source_fingerprint())
    require(
        approved["python"] == base["python"] and control._same_path(sys.executable, base["python"])
    )
    require(approved["schema_revision"] == profile.REVISION)
    require(Path(approved["static_dir"]).is_absolute())
    require(profile.static_sha(approved["static_dir"]) == approved["static_sha256"])
    require(profile.pg_files(bootstrap) == approved["pg_files"] == base["pg_files"])
    profile.admit_relay(approved["relay"], bootstrap, current=True)


def prepare_static(
    root, predecessor_id, predecessor_seal, static_dir, *, review_id, review_seal, review_note=None
):
    previous = _predecessor(
        root, {"deployment_id": predecessor_id, "deployment_sha256": predecessor_seal}
    )
    base_data = deployment._base(root)
    _same_base(previous, base_data)
    _, base, bootstrap, base_seal, bootstrap_seal, secret_seal = base_data
    deployment._review(review_note)
    review_ref = {"review_id": review_id, "review_sha256": review_seal}
    review = _review(previous, review_ref)
    from laicai.platform.runtime_identity import source_fingerprint

    approved = deepcopy(previous.deployment_document["approved"])
    directory = control._unlinked(Path(static_dir).absolute())
    require(not control._same_path(directory, previous.effective_document["static_dir"]))
    approved.update(
        source_sha256=source_fingerprint(),
        static_dir=str(directory),
        static_sha256=profile.static_sha(directory),
    )
    _current(base, bootstrap, approved)
    parent = control._private(previous.root / "deployments")
    output = control._private(parent / uuid4().hex, create=True)
    control._write(
        output / "prepare-intent.json",
        {
            "contract": "monitor-static-deployment-prepare/v1",
            "status": "outcome_unconfirmed",
            "predecessor": _reference(previous),
            "review": review_ref,
            "created_at": control.now(),
        },
    )
    value = {
        "contract": CONTRACT,
        "kind": KIND,
        "deployment_id": output.name,
        "root": str(previous.root),
        "profile_id": previous.root.name,
        "owner_sid": base["owner_sid"],
        "created_at": control.now(),
        "review_note": review_note,
        "base_profile_sha256": base_seal,
        "bootstrap_sha256": bootstrap_seal,
        "secret_sha256": secret_seal,
        "database_identity": bootstrap["identity"],
        "data_dir": bootstrap["data_dir"],
        "ports": review["ports"],
        "base_source_sha256": base["source_sha256"],
        "predecessor": _reference(previous),
        "approved": approved,
        "admission": {"kind": "static-predecessor", "review": review_ref},
    }
    require(deployment._base(root) == base_data)
    _current(base, bootstrap, approved)
    seal = control._write(output / "deployment.json", value)
    return deployment.load(root, output.name, expected_seal=seal)


def load(root, deployment_id, *, current=True, expected_seal=None, _seen=()):
    require(type(deployment_id) is str and control.ID.fullmatch(deployment_id))
    require(deployment_id not in _seen and len(_seen) < 16)
    base_data = deployment._base(root)
    root, base, bootstrap, base_seal, bootstrap_seal, secret_seal = base_data
    directory = control._private(root / "deployments" / deployment_id)
    value, seal = control._read(directory / "deployment.json")
    if expected_seal is not None:
        require(seal == deployment._hash(expected_seal))
    control.closed(value, deployment.KEYS | {"kind", "predecessor"})
    require(value["contract"] == CONTRACT and value["kind"] == KIND)
    require(value["deployment_id"] == deployment_id and value["root"] == str(root))
    require(value["profile_id"] == root.name and value["owner_sid"] == base["owner_sid"])
    require(value["owner_sid"] == profile.windows.current_sid())
    require(
        (value["base_profile_sha256"], value["bootstrap_sha256"], value["secret_sha256"])
        == (base_seal, bootstrap_seal, secret_seal)
    )
    require(
        value["database_identity"] == bootstrap["identity"]
        and value["data_dir"] == bootstrap["data_dir"]
    )
    require(value["base_source_sha256"] == base["source_sha256"])
    require(control.clock(value["created_at"]) <= control.clock(control.now()))
    deployment._review(value["review_note"])
    previous = _predecessor(root, value["predecessor"], (*_seen, deployment_id))
    _same_base(previous, base_data)
    approved = control.closed(value["approved"], deployment.APPROVED)
    require(approved is value["approved"])
    for key in deployment.APPROVED - {"source_sha256", "static_dir", "static_sha256"}:
        require(approved[key] == previous.deployment_document["approved"][key])
    deployment._hash(approved["source_sha256"])
    deployment._hash(approved["static_sha256"])
    require(type(approved["static_dir"]) is str and Path(approved["static_dir"]).is_absolute())
    require(
        not control._same_path(approved["static_dir"], previous.effective_document["static_dir"])
    )
    require(value["ports"] == deployment._ports(bootstrap, approved["relay"]))
    admission = control.closed(value["admission"], {"kind", "review"})
    require(admission["kind"] == "static-predecessor")
    _review(previous, admission["review"])
    if current:
        _current(base, bootstrap, approved)
    effective = deepcopy(previous.effective_document)
    effective.update(
        source_sha256=approved["source_sha256"],
        static_dir=approved["static_dir"],
        static_sha256=approved["static_sha256"],
        schema_revision=approved["schema_revision"],
    )
    return deployment.DeploymentBinding(
        root,
        deployment_id,
        deepcopy(base),
        effective,
        deepcopy(bootstrap),
        base_seal,
        bootstrap_seal,
        secret_seal,
        seal,
        deepcopy(value),
    )


def normal_predecessor(binding):
    previous = _predecessor(binding.root, binding.deployment_document["predecessor"])
    review = _review(previous, binding.deployment_document["admission"]["review"])
    directory, launch, launch_sha, ready, ready_sha, sup, generation = _original(previous, review)
    require(
        not any(
            (binding.root / name).exists()
            for name in ("active.json", "running.lock", "supervisor-active.json")
        )
    )
    original_sup = supervisor.read_supervision(binding.root, index_name="supervisor-last.json")
    require(original_sup[1] == sup and original_sup[2] == review["supervisor_active_sha256"])
    sup_result = supervisor.normal_supervision(previous)
    current, _ = control._read(sup / "generation-current.json")
    require(current == {"generation_id": review["generation_id"]})
    stop, stop_sha = control._read(directory / "STOP")
    host.admit_stop(stop, directory, launch, launch_sha, ready, ready_sha)
    result, result_sha = control._read(directory / "result.json")
    expected = {
        "contract": host.RESULT_V2,
        "status": "stopped",
        "run_id": directory.name,
        "launch_sha256": launch_sha,
        "ready_sha256": ready_sha,
        "stop_sha256": stop_sha,
        "host": launch["host"],
        "launcher": launch["launcher"],
        "postgres": ready["postgres"],
        "apps_drained": True,
        "postgres_exit_code": 0,
        "recorded_at": result.get("recorded_at"),
        "relay": host._relay_stopped(directory, launch, ready["relay"]),
    }
    require(control.encode(result) == control.encode(expected))
    require(
        control.clock(stop["requested_at"])
        <= control.clock(result["recorded_at"])
        <= control.clock(control.now())
    )
    completed, completed_sha = control._read(directory / "completed.json")
    expected = {
        "contract": host.COMPLETED_V2,
        "run_id": directory.name,
        "result_sha256": result_sha,
        "host_exit_code": 0,
        "launcher_exit_code": 0 if launch["launcher"] else None,
        "postgres_exit_code": 0,
        "handles_closed": True,
        "relay_server_exit_code": 0,
        "relay_launcher_exit_code": 0 if ready["relay"]["launcher"] else None,
    }
    require(control.encode(completed) == control.encode(expected))
    child, child_sha = control._read(generation / "child-completed.json")
    require(control.encode(child) == control.encode(completed))
    normal, normal_sha = control._read(generation / "normal-closed.json")
    control.closed(
        normal, {"contract", "primary_exit_code", "job_empty", "held_handles_closed", "recorded_at"}
    )
    require(normal["contract"] == "monitor-generation-normal-closed/v1")
    require(type(normal["primary_exit_code"]) is int and normal["primary_exit_code"] == 0)
    require(normal["job_empty"] is True and normal["held_handles_closed"] is True)
    observations = {}
    for name, native in review["identity"]["roles"].items():
        observation = supervisor.gone(native)
        if observation["state"] == "original_exited":
            require(type(observation["exit_code"]) is int and observation["exit_code"] == 0)
        observations[name] = observation
    _cadence(previous, review["cadence"])
    return {
        "predecessor": _reference(previous),
        "supervision": sup_result,
        "run_id": directory.name,
        "result_sha256": result_sha,
        "completed_sha256": completed_sha,
        "child_completed_sha256": child_sha,
        "normal_closed_sha256": normal_sha,
        "native_observations": observations,
    }
