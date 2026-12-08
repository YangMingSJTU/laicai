"""Explicit immutable deployment revisions for one original monitor database.

The base profile/bootstrap/secret are never edited. Legacy load_profile remains
strict. Only a caller explicitly selecting a revision may use its effective
source/relay seals. Import performs no IO and this module never starts/stops PG,
hosts, relays or Windows tasks.
"""

import contextlib
import hashlib
import os
import re
import sys
import urllib.request
from copy import deepcopy
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

from laicai.market import monitor_runtime as profile
from laicai.platform import local_control as control

CONTRACT = "monitor-deployment/v1"
KEYS = {
    "contract",
    "deployment_id",
    "root",
    "profile_id",
    "owner_sid",
    "created_at",
    "review_note",
    "base_profile_sha256",
    "bootstrap_sha256",
    "secret_sha256",
    "database_identity",
    "data_dir",
    "ports",
    "base_source_sha256",
    "approved",
    "admission",
}
APPROVED = {
    "source_sha256",
    "python",
    "schema_revision",
    "static_dir",
    "static_sha256",
    "pg_files",
    "relay",
}
LIVE_KEYS = {
    "kind",
    "run_id",
    "active_sha256",
    "launch_sha256",
    "ready_sha256",
    "runtime",
    "runtime_before_sha256",
    "runtime_after_sha256",
    "native",
}
FRESH_FILES = (
    "creation-intent.json",
    "preparation-result.json",
    "initdb.result.json",
    "migrate.result.json",
    "profile-init.result.json",
    "bootstrap-smart-stop.result.json",
)


@dataclass(frozen=True)
class DeploymentBinding:
    root: Path
    deployment_id: str
    base_document: dict
    effective_document: dict
    bootstrap: dict
    base_seal: str
    bootstrap_seal: str
    secret_seal: str
    deployment_seal: str
    deployment_document: dict

    @property
    def effective_source_hash(self):
        return self.deployment_document["approved"]["source_sha256"]


def require(value):
    profile.require(value)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _hash(value):
    require(type(value) is str and control.HASH.fullmatch(value))
    return value


def _review(value):
    require(
        value is None
        or (
            type(value) is str
            and 0 < len(value) <= 200
            and not any(ord(char) < 32 or ord(char) == 127 for char in value)
        )
    )


def _runtime_model(value, base, launch):
    from laicai.platform.runtime_identity import RuntimeIdentity

    # RuntimeIdentity has constructor defaults; actual HTTP evidence must carry
    # every wire member rather than acquire missing identity fields on replay.
    control.closed(value, set(RuntimeIdentity.model_fields))
    model = RuntimeIdentity.model_validate(value)
    require(str(UUID(model.api_instance_id)) == model.api_instance_id)
    require(model.schema_revision == base.get("schema_revision", profile.REVISION))
    require(model.source_fingerprint == base["source_sha256"])
    require(
        control.clock(launch["created_at"])
        <= control.clock(value["started_at"])
        <= control.clock(control.now())
    )
    return model


def _ports(bootstrap, relay):
    return [bootstrap[key] for key in ("local_port", "public_port", "pg_port")] + [relay["port"]]


def _base(root):
    root, base, bootstrap, seal = profile.load_profile(root, current=False)
    require(base["contract"] == profile.PROFILE_V2)
    _hash(base["source_sha256"])
    _, bootstrap_seal = profile.read_bootstrap(root)
    secret, secret_seal = control._read(root / "secret.json")
    control.closed(secret, {"contract", "ciphertext"})
    require(secret["contract"] == "monitor-runtime-secret/v1")
    require(type(secret["ciphertext"]) is str and secret["ciphertext"])
    return root, base, bootstrap, seal, bootstrap_seal, secret_seal


def _current(base, bootstrap, approved):
    from laicai.platform.runtime_identity import source_fingerprint

    control.closed(approved, APPROVED)
    require(approved["schema_revision"] == profile.REVISION)
    require(approved["schema_revision"] == bootstrap["creation"]["schema_revision"])
    require(approved["source_sha256"] == source_fingerprint())
    require(control._same_path(approved["python"], base["python"]))
    require(control._same_path(approved["python"], sys.executable))
    require(approved["static_dir"] == base["static_dir"])
    require(
        approved["static_sha256"] == base["static_sha256"] == profile.static_sha(base["static_dir"])
    )
    require(approved["pg_files"] == base["pg_files"] == profile.pg_files(bootstrap))
    profile.admit_relay(approved["relay"], bootstrap, current=True)
    require(approved["relay"]["port"] == base["relay"]["port"])
    require(approved["relay"]["symbols"] == base["relay"]["symbols"])


def _run_signature(value):
    return [
        str(value[0]),
        str(value[1]),
        value[2],
        value[4],
        value[6],
        digest(control.encode(value[3])),
        digest(control.encode(value[5])),
    ]


def _anchors(launch, ready):
    values = {
        "host": launch["host"],
        "host_launcher": launch["launcher"],
        "postgres": ready["postgres"],
        "relay_server": ready["relay"]["server"],
        "relay_launcher": ready["relay"]["launcher"],
    }
    for value in values.values():
        if value is not None:
            control._native(value)
    return values


def _owners(launch, ready):
    return [
        launch["host"]["pid"],
        launch["host"]["pid"],
        ready["postgres"]["pid"],
        ready["relay"]["server"]["pid"],
    ]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_args, **_kwargs):
        return None


def _runtime_read(port):
    """Only the already ownership-verified loopback API's frozen startup identity."""
    url = f"http://127.0.0.1:{port}/api/v1/runtime"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    with opener.open(
        urllib.request.Request(url, headers={"Connection": "close"}), timeout=3
    ) as response:
        require(response.status == 200 and response.geturl() == url)
        require(response.headers.get("Cache-Control") == "no-store")
        raw = response.read(control.CAP + 1)
    return control.decode(raw), raw


def _runtime_admit(value, base, expected, launch):
    model = _runtime_model(value, base, launch)
    require(model.database_target_fingerprint == expected.database_target_fingerprint)
    require(model.access_policy_fingerprint == expected.access_policy_fingerprint)
    return model.model_dump(mode="json")


def _original_run(root, base, bootstrap, base_seal, admission):
    """Validate immutable original controls without needing a live active index."""
    from laicai.market import monitor_runtime_host as host

    directory = control._private(root / "runs" / admission["run_id"])
    launch, launch_sha = control._read(directory / "launch.json")
    ready, ready_sha = control._read(directory / "ready.json")
    require(launch_sha == admission["launch_sha256"] and ready_sha == admission["ready_sha256"])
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
        },
    )
    require(launch["contract"] == host.LAUNCH_V2 and launch["run_id"] == directory.name)
    require(launch["root"] == str(root) and launch["owner_sid"] == base["owner_sid"])
    require(launch["profile_sha256"] == base_seal)
    require(launch["relay_config_sha256"] == profile.digest(base["relay"]))
    _hash(launch["nonce"])
    require(control.clock(launch["created_at"]) <= control.clock(control.now()))
    require(control.encode(launch["ports"]) == control.encode(_ports(bootstrap, base["relay"])))
    control.closed(ready, {"contract", "run_id", "launch_sha256", "host", "postgres", "relay"})
    require(
        ready["contract"] == host.READY_V2
        and ready["run_id"] == directory.name
        and ready["launch_sha256"] == launch_sha
        and ready["host"] == launch["host"]
    )
    require(ready["postgres"]["parent_pid"] == launch["host"]["pid"])
    if launch["launcher"] is not None:
        require(launch["host"]["parent_pid"] == launch["launcher"]["pid"])
    host._relay_documents(directory, launch, ready["relay"])
    require(_anchors(launch, ready) == admission["native"])
    return directory, launch, launch_sha, ready, ready_sha


def _live_evidence(root, base, bootstrap, base_seal, output):
    from laicai.market import monitor_runtime_host as host
    from laicai.platform.runtime_identity import expected_identity

    original = host.read_run(root)
    launch, ready = original[3], original[5]
    require(launch["contract"] == host.LAUNCH_V2 and launch["profile_sha256"] == base_seal)
    require(launch["ports"] == _ports(bootstrap, base["relay"]))
    require((root / "running.lock").is_dir())
    require(
        not any((original[1] / name).exists() for name in ("STOP", "result.json", "completed.json"))
    )
    anchors = _anchors(launch, ready)
    with contextlib.ExitStack() as stack:
        native = {
            key: stack.enter_context(control.NativeProcess(value["pid"]))
            for key, value in anchors.items()
            if value is not None
        }

        def live():
            require(
                all(
                    item.identity == anchors[key] and item.exit_code() == 259
                    for key, item in native.items()
                )
            )
            require(
                all(
                    control._listeners(port) == {owner}
                    for port, owner in zip(launch["ports"], _owners(launch, ready), strict=True)
                )
            )
            require(_run_signature(host.read_run(root)) == _run_signature(original))

        live()
        raw = profile.load_secret(root, bootstrap)
        settings = host.safe_settings(raw, bootstrap, base)[0]
        expected = expected_identity(settings)
        before, first_raw = _runtime_read(bootstrap["local_port"])
        admitted = _runtime_admit(before, base, expected, launch)
        with (output / "runtime-before.body").open("xb") as stream:
            stream.write(first_raw)
        actual = profile.inspect_database(raw, bootstrap)
        require(actual == bootstrap["identity"])
        after, last_raw = _runtime_read(bootstrap["local_port"])
        require(_runtime_admit(after, base, expected, launch) == admitted)
        with (output / "runtime-after.body").open("xb") as stream:
            stream.write(last_raw)
        live()
    require(all(item.cleanup_confirmed is True for item in native.values()))
    return {
        "kind": "live-base",
        "run_id": original[1].name,
        "active_sha256": original[2],
        "launch_sha256": original[4],
        "ready_sha256": original[6],
        "runtime": admitted,
        "runtime_before_sha256": digest(first_raw),
        "runtime_after_sha256": digest(last_raw),
        "native": anchors,
    }


def _fresh_files(root, base, bootstrap, at):
    """The original TEST creation records, not a label applied to an old DB."""
    require(re.search(r"(?:^|_)test(?:_|$)", bootstrap["identity"]["database"]) is not None)
    require(bootstrap["identity"]["owner"] == "laicai_test_monitor_owner")
    require(
        control._same_path(root.parent, Path(os.environ["LOCALAPPDATA"]) / "LaicaiMonitorTests")
    )
    values, seals = {}, {}
    for filename in FRESH_FILES:
        values[filename], seals[filename] = control._read(root / filename)
    intent, result = values["creation-intent.json"], values["preparation-result.json"]
    control.closed(
        intent,
        {
            "contract",
            "profile_id",
            "owner_sid",
            "repo",
            "created_at",
            "test",
            "data_dir",
            "database",
            "owner",
            "pg_port",
            "local_port",
            "public_port",
            "relay_config",
        },
    )
    require(intent["contract"] == "monitor-new-store-intent/v1")
    require(intent["owner_sid"] == base["owner_sid"])
    require(intent["test"] is True and intent["profile_id"] == root.name)
    require(
        intent["database"] == bootstrap["identity"]["database"]
        and intent["owner"] == bootstrap["identity"]["owner"]
    )
    require(intent["data_dir"] == bootstrap["data_dir"] and intent["repo"] == str(control.REPO))
    require(all(intent[key] == bootstrap[key] for key in ("pg_port", "local_port", "public_port")))
    require(
        timedelta(0) <= control.clock(at) - control.clock(intent["created_at"]) < timedelta(hours=4)
    )
    control.closed(
        result,
        {
            "contract",
            "test",
            "status",
            "profile_root",
            "identity",
            "cleanup_errors",
            "initial_pg_smart_stop",
            "initial_postgres_exit",
        },
    )
    require(result["contract"] == "monitor-store-preparation/v1")
    require(result["test"] is True and result["status"] == "prepared")
    require(control._same_path(result["profile_root"], root))
    require(result["identity"] == bootstrap["identity"] and result["cleanup_errors"] == [])
    require(
        result["initial_pg_smart_stop"] is True
        and type(result["initial_postgres_exit"]) is int
        and result["initial_postgres_exit"] == 0
    )
    for filename in FRESH_FILES[2:]:
        control.closed(values[filename], {"pid", "exit_code"})
        require(type(values[filename]["exit_code"]) is int and values[filename]["exit_code"] == 0)
        require(type(values[filename]["pid"]) is int and values[filename]["pid"] > 0)
    return {"kind": "fresh-test", "files": seals}


def _fresh_evidence(root, base, bootstrap):
    require(not any((root / name).exists() for name in ("runs", "active.json", "running.lock")))
    require(not (Path(bootstrap["data_dir"]) / "postmaster.pid").exists())
    require(not any(control._listeners(port) for port in _ports(bootstrap, base["relay"])))
    # A fresh TEST cannot use source drift as a shortcut to adopt an old target.
    require(profile.load_profile(root, current=True)[1] == base)
    return _fresh_files(root, base, bootstrap, control.now())


def prepare(root, relay_config, *, review_note=None):
    """Create one explicit revision; live preparation performs only RR/RO SQL.

    Live lineage is deliberately the original base v2. Preparing from a later
    deployment requires a future explicit predecessor contract, never discovery
    or automatic adoption of whichever source happens to be running.
    """
    root, base, bootstrap, base_seal, bootstrap_seal, secret_seal = _base(root)
    _review(review_note)
    relay = deepcopy(relay_config)
    from laicai.platform.runtime_identity import source_fingerprint

    approved = {
        "source_sha256": source_fingerprint(),
        "python": base["python"],
        "schema_revision": profile.REVISION,
        "static_dir": base["static_dir"],
        "static_sha256": base["static_sha256"],
        "pg_files": deepcopy(base["pg_files"]),
        "relay": relay,
    }
    _current(base, bootstrap, approved)
    parent = root / "deployments"
    control._private(parent, create=not parent.exists())
    deployment_id = uuid4().hex
    output = control._private(parent / deployment_id, create=True)
    control._write(
        output / "prepare-intent.json",
        {
            "contract": "monitor-deployment-prepare/v1",
            "status": "outcome_unconfirmed",
            "deployment_id": deployment_id,
            "base_profile_sha256": base_seal,
            "recorded_at": control.now(),
        },
    )
    admission = (
        _live_evidence(root, base, bootstrap, base_seal, output)
        if (root / "active.json").exists()
        else _fresh_evidence(root, base, bootstrap)
    )
    require(_base(root) == (root, base, bootstrap, base_seal, bootstrap_seal, secret_seal))
    _current(base, bootstrap, approved)
    value = {
        "contract": CONTRACT,
        "deployment_id": deployment_id,
        "root": str(root),
        "profile_id": root.name,
        "owner_sid": base["owner_sid"],
        "created_at": control.now(),
        "review_note": review_note,
        "base_profile_sha256": base_seal,
        "bootstrap_sha256": bootstrap_seal,
        "secret_sha256": secret_seal,
        "database_identity": deepcopy(bootstrap["identity"]),
        "data_dir": bootstrap["data_dir"],
        "ports": _ports(bootstrap, base["relay"]),
        "base_source_sha256": base["source_sha256"],
        "approved": approved,
        "admission": admission,
    }
    seal = control._write(output / "deployment.json", value)
    return load(root, deployment_id, current=True, expected_seal=seal)


def load(root, deployment_id, *, current=True, expected_seal=None, _seen=()):
    require(type(deployment_id) is str and control.ID.fullmatch(deployment_id))
    root, base, bootstrap, base_seal, bootstrap_seal, secret_seal = _base(root)
    directory = control._private(root / "deployments" / deployment_id)
    value, seal = control._read(directory / "deployment.json")
    if expected_seal is not None:
        require(seal == _hash(expected_seal))
    require(type(value) is dict)
    if value.get("contract") == "monitor-deployment/v2":
        from laicai.market.monitor_static_deployment import load as load_static

        return load_static(
            root, deployment_id, current=current, expected_seal=expected_seal, _seen=_seen
        )
    if value.get("contract") == "monitor-deployment/v3":
        from laicai.market.monitor_schema_deployment import load as load_schema

        return load_schema(
            root, deployment_id, current=current, expected_seal=expected_seal, _seen=_seen
        )
    if value.get("contract") == "monitor-deployment/v4":
        from laicai.market.monitor_opportunities_deployment import load as load_opportunities

        return load_opportunities(
            root, deployment_id, current=current, expected_seal=expected_seal, _seen=_seen
        )
    control.closed(value, KEYS)
    require(value["contract"] == CONTRACT and value["deployment_id"] == deployment_id)
    require(value["root"] == str(root) and value["profile_id"] == root.name)
    require(value["owner_sid"] == base["owner_sid"] == profile.windows.current_sid())
    require(
        value["base_profile_sha256"] == base_seal
        and value["bootstrap_sha256"] == bootstrap_seal
        and value["secret_sha256"] == secret_seal
    )
    require(
        value["database_identity"] == bootstrap["identity"]
        and value["data_dir"] == bootstrap["data_dir"]
    )
    require(value["ports"] == _ports(bootstrap, base["relay"]))
    require(value["base_source_sha256"] == base["source_sha256"])
    require(control.clock(value["created_at"]) <= control.clock(control.now()))
    _review(value["review_note"])
    approved = control.closed(value["approved"], APPROVED)
    _hash(approved["source_sha256"])
    require(approved["schema_revision"] == bootstrap["creation"]["schema_revision"])
    require(approved["python"] == base["python"] and approved["static_dir"] == base["static_dir"])
    require(
        approved["static_sha256"] == base["static_sha256"]
        and approved["pg_files"] == base["pg_files"]
    )
    profile.admit_relay(approved["relay"], bootstrap, current=False)
    require(
        approved["relay"]["port"] == base["relay"]["port"]
        and approved["relay"]["symbols"] == base["relay"]["symbols"]
    )
    admission = value["admission"]
    require(type(admission) is dict)
    if admission.get("kind") == "live-base":
        control.closed(admission, LIVE_KEYS)
        require(type(admission["run_id"]) is str and control.ID.fullmatch(admission["run_id"]))
        for key in (
            "active_sha256",
            "launch_sha256",
            "ready_sha256",
            "runtime_before_sha256",
            "runtime_after_sha256",
        ):
            _hash(admission[key])
        control.closed(
            admission["native"],
            {"host", "host_launcher", "postgres", "relay_server", "relay_launcher"},
        )
        for native in admission["native"].values():
            if native is not None:
                control._native(native)
        _, launch, _, _, _ = _original_run(root, base, bootstrap, base_seal, admission)
        runtime_base = base | {"schema_revision": approved["schema_revision"]}
        normalized = _runtime_model(admission["runtime"], runtime_base, launch).model_dump(
            mode="json"
        )
        require(normalized == admission["runtime"])
        for name, sha in (
            ("runtime-before.body", admission["runtime_before_sha256"]),
            ("runtime-after.body", admission["runtime_after_sha256"]),
        ):
            body, body_sha = control._read(directory / name)
            require(
                body_sha == sha
                and _runtime_model(body, runtime_base, launch).model_dump(mode="json") == normalized
            )
    else:
        control.closed(admission, {"kind", "files"})
        require(admission["kind"] == "fresh-test")
        control.closed(admission["files"], FRESH_FILES)
        for filename, sha in admission["files"].items():
            require(control._read(root / filename)[1] == _hash(sha))
        require(_fresh_files(root, base, bootstrap, value["created_at"]) == admission)
    if current:
        _current(base, bootstrap, approved)
    effective = deepcopy(base)
    effective.update(
        source_sha256=approved["source_sha256"],
        relay=deepcopy(approved["relay"]),
        schema_revision=approved["schema_revision"],
    )
    return DeploymentBinding(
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


def _normal_completed(binding):
    """Original history only; no current SQL, source or instance adoption."""
    from laicai.market import monitor_runtime_host as host

    admission = binding.deployment_document["admission"]
    directory, launch, launch_sha, ready, ready_sha = _original_run(
        binding.root, binding.base_document, binding.bootstrap, binding.base_seal, admission
    )
    stop, stop_sha = control._read(directory / "STOP")
    result, result_sha = control._read(directory / "result.json")
    completed, completed_sha = control._read(directory / "completed.json")
    host.admit_stop(stop, directory, launch, launch_sha, ready, ready_sha)
    expected_result = {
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
    require(control.encode(result) == control.encode(expected_result))
    require(
        control.clock(stop["requested_at"])
        <= control.clock(result["recorded_at"])
        <= control.clock(control.now())
    )
    expected = {
        "contract": host.COMPLETED_V2,
        "run_id": directory.name,
        "result_sha256": result_sha,
        "host_exit_code": 0,
        "launcher_exit_code": 0 if launch["launcher"] is not None else None,
        "postgres_exit_code": 0,
        "handles_closed": True,
        "relay_server_exit_code": 0,
        "relay_launcher_exit_code": 0 if ready["relay"]["launcher"] is not None else None,
    }
    require(control.encode(completed) == control.encode(expected))
    # Reuse the complete native snapshot observer: absent/reused is not inferred
    # from access denial, an empty port, or a guessed current process image.
    before = host._process_ids()
    observations = {
        name: host._observe_native(value, before) for name, value in admission["native"].items()
    }
    after = host._process_ids()
    for part in observations.values():
        state = part["state"]
        require(state in {"absent", "reused", "original_exited", "not_applicable"})
        if state == "absent":
            require(part["expected"]["pid"] not in after)
        if state == "original_exited":
            require(type(part["exit_code"]) is int and part["exit_code"] == 0)
    return {
        "run_id": directory.name,
        "completed_sha256": completed_sha,
        "result_sha256": result_sha,
        "native_observations": observations,
    }


def activation_admission(binding):
    """Read-only approval boundary; the caller owns Task/launch activation."""
    checked = load(
        binding.root, binding.deployment_id, current=True, expected_seal=binding.deployment_seal
    )
    require(not any((checked.root / name).exists() for name in ("active.json", "running.lock")))
    require(not (Path(checked.bootstrap["data_dir"]) / "postmaster.pid").exists())
    require(not any(control._listeners(port) for port in checked.deployment_document["ports"]))
    admission = checked.deployment_document["admission"]
    if checked.deployment_document["contract"] in {
        "monitor-deployment/v2",
        "monitor-deployment/v3",
        "monitor-deployment/v4",
    }:
        from laicai.market.monitor_static_deployment import normal_predecessor

        original = normal_predecessor(checked)
    else:
        original = (
            _fresh_evidence(checked.root, checked.base_document, checked.bootstrap)
            if admission["kind"] == "fresh-test"
            else _normal_completed(checked)
        )
    require(not any(control._listeners(port) for port in checked.deployment_document["ports"]))
    return {
        "contract": "monitor-deployment-activation-admission/v1",
        "deployment_id": checked.deployment_id,
        "deployment_sha256": checked.deployment_seal,
        "base_profile_sha256": checked.base_seal,
        "observed_at": control.now(),
        "original": original,
        "task_activation_performed": False,
    }
