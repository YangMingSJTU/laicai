"""Explicit same-store deployment revisions. No process, SQL or network is started."""

from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from test_monitor_runtime import case as runtime_case  # noqa: F401
from test_monitor_runtime import make_relay_run, relay_case, replace_json

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_runtime_host as host
from laicai.platform import local_control as control
from laicai.platform import runtime_identity

REJECTED = (profile.RuntimeRejected, control.ControlError, ValueError, KeyError, OSError)


@pytest.fixture
def case(request, monkeypatch):
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "c" * 64)
    value = request.getfixturevalue("runtime_case")
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "c" * 64)
    return value


@pytest.fixture
def live(case, monkeypatch):
    relay = relay_case(case, monkeypatch)
    base = profile.initialize(case.root, case.static, relay=relay.config)
    base_seal = profile.file_sha(case.root / "profile.json")
    directory, launch, _, ready, _ = make_relay_run(case, relay)
    launch["profile_sha256"] = base_seal
    replace_json(directory / "launch.json", launch)
    launch_sha = profile.file_sha(directory / "launch.json")
    ready["launch_sha256"] = launch_sha
    replace_json(directory / "ready.json", ready)
    replace_json(
        case.root / "active.json",
        {
            "contract": host.ACTIVE,
            "run_id": directory.name,
            "launch_sha256": launch_sha,
        },
    )
    anchors = deployment._anchors(launch, ready)
    natives, listeners = (
        [],
        dict(zip(launch["ports"], deployment._owners(launch, ready), strict=True)),
    )

    class Native:
        def __init__(self, pid):
            self.identity = deepcopy(
                next(item for item in anchors.values() if item is not None and item["pid"] == pid)
            )
            self.code, self.cleanup_confirmed = 259, False
            natives.append(self)

        def exit_code(self):
            return self.code

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.cleanup_confirmed = True

    monkeypatch.setattr(control, "NativeProcess", Native)
    monkeypatch.setattr(
        control, "_listeners", lambda port: {listeners[port]} if port in listeners else set()
    )
    expected = runtime_identity.expected_identity(
        host.safe_settings(case.raw, case.bootstrap, base)[0]
    )
    api = {
        "contract": "local-runtime/v2",
        "scope": "api_process",
        "schema_revision": profile.REVISION,
        "source_fingerprint": base["source_sha256"],
        "database_target_fingerprint": expected.database_target_fingerprint,
        "access_policy_fingerprint": expected.access_policy_fingerprint,
        "api_instance_id": str(uuid4()),
        "started_at": control.now(),
    }
    reads, sql = [], []

    def runtime_read(port):
        reads.append(port)
        return deepcopy(api), control.encode(api)

    def inspect(raw, bootstrap):
        sql.append((raw, deepcopy(bootstrap)))
        return deepcopy(bootstrap["identity"])

    monkeypatch.setattr(deployment, "_runtime_read", runtime_read)
    monkeypatch.setattr(profile, "inspect_database", inspect)
    # The original API keeps its own frozen source while the reviewed deployment
    # explicitly approves the current (different) backend and relay script.
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "d" * 64)
    relay.script.write_bytes(b"# TEST explicitly reviewed new relay\n")
    candidate = deepcopy(relay.config) | {"script_sha256": profile.file_sha(relay.script)}
    return SimpleNamespace(
        case=case,
        relay=relay,
        base=base,
        base_seal=base_seal,
        directory=directory,
        launch=launch,
        ready=ready,
        anchors=anchors,
        natives=natives,
        listeners=listeners,
        api=api,
        reads=reads,
        sql=sql,
        candidate=candidate,
    )


@pytest.fixture
def fresh(case, monkeypatch):
    appdata = case.root.parent
    parent = appdata / "LaicaiMonitorTests"
    parent.mkdir()
    case.root = case.root.rename(parent / case.root.name)
    case.data = case.root / "data"
    case.bootstrap["data_dir"] = str(case.data)
    replace_json(case.root / "bootstrap.json", case.bootstrap)
    monkeypatch.setenv("LOCALAPPDATA", str(appdata))
    relay = relay_case(case, monkeypatch)
    base = profile.initialize(case.root, case.static, relay=relay.config)
    case.write(
        case.root / "creation-intent.json",
        {
            "contract": "monitor-new-store-intent/v1",
            "profile_id": case.root.name,
            "owner_sid": base["owner_sid"],
            "repo": str(control.REPO),
            "created_at": control.now(),
            "test": True,
            "data_dir": str(case.data),
            "database": case.bootstrap["identity"]["database"],
            "owner": case.bootstrap["identity"]["owner"],
            "pg_port": case.bootstrap["pg_port"],
            "local_port": case.bootstrap["local_port"],
            "public_port": case.bootstrap["public_port"],
            "relay_config": str(case.root / "original-relay-config.json"),
        },
    )
    case.write(
        case.root / "preparation-result.json",
        {
            "contract": "monitor-store-preparation/v1",
            "status": "prepared",
            "test": True,
            "profile_root": str(case.root),
            "identity": deepcopy(case.bootstrap["identity"]),
            "initial_pg_smart_stop": True,
            "initial_postgres_exit": 0,
            "cleanup_errors": [],
        },
    )
    for name in deployment.FRESH_FILES[2:]:
        case.write(case.root / name, {"pid": 123, "exit_code": 0})
    monkeypatch.setattr(control, "_listeners", lambda _: set())
    monkeypatch.setattr(profile, "load_secret", lambda *_: pytest.fail("fresh must not decrypt"))
    monkeypatch.setattr(
        profile, "inspect_database", lambda *_: pytest.fail("fresh must not connect")
    )
    monkeypatch.setattr(
        deployment, "_runtime_read", lambda *_: pytest.fail("fresh must not request")
    )
    return SimpleNamespace(case=case, relay=relay, base=base)


def original_bytes(case):
    return {
        name: (case.root / name).read_bytes()
        for name in ("bootstrap.json", "profile.json", "secret.json")
    }


def revision_path(binding):
    return binding.root / "deployments" / binding.deployment_id / "deployment.json"


def complete_original(live, monkeypatch):
    case, directory, launch, ready = live.case, live.directory, live.launch, live.ready
    launch_sha, ready_sha = (
        profile.file_sha(directory / "launch.json"),
        profile.file_sha(directory / "ready.json"),
    )
    relay_stop = host._relay_stop_request(directory, launch, ready["relay"])
    case.write(directory / "relay/STOP", relay_stop)
    case.write(
        directory / "relay/result.json",
        relay_stop
        | {
            "contract": host.RELAY_RESULT,
            "status": "stopped",
            "inflight_drained": True,
        },
    )
    stop = host._stop_request(directory, launch, launch_sha, ready, ready_sha)
    stop_sha = case.write(directory / "STOP", stop)
    result = {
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
        "recorded_at": control.now(),
        "relay": host._relay_stopped(directory, launch, ready["relay"]),
    }
    result_sha = case.write(directory / "result.json", result)
    case.write(
        directory / "completed.json",
        {
            "contract": host.COMPLETED_V2,
            "run_id": directory.name,
            "result_sha256": result_sha,
            "host_exit_code": 0,
            "launcher_exit_code": None,
            "postgres_exit_code": 0,
            "handles_closed": True,
            "relay_server_exit_code": 0,
            "relay_launcher_exit_code": 0,
        },
    )
    (case.root / "active.json").unlink()
    (case.root / "running.lock").rmdir()
    live.listeners.clear()
    monkeypatch.setattr(host, "_process_ids", lambda: set())


def test_live_revision_preserves_originals_and_legacy_rejection(live):
    before = original_bytes(live.case)
    with pytest.raises(profile.RuntimeRejected):
        profile.load_profile(live.case.root)
    binding = deployment.prepare(
        live.case.root, live.candidate, review_note="Reviewed explicit rollout"
    )
    assert original_bytes(live.case) == before
    assert binding.base_document == live.base
    assert binding.base_seal == live.base_seal
    assert binding.base_document["source_sha256"] == "c" * 64
    assert binding.effective_source_hash == binding.effective_document["source_sha256"] == "d" * 64
    assert binding.effective_document["relay"] == live.candidate
    assert binding.base_document["relay"] != live.candidate
    assert binding.bootstrap["identity"] == live.case.bootstrap["identity"]
    assert live.reads == [8062, 8062] and live.sql == [(live.case.raw, live.case.bootstrap)]
    assert len(live.natives) == 4 and all(item.cleanup_confirmed for item in live.natives)
    assert (live.case.root / "active.json").is_file()
    assert not (live.directory / "STOP").exists()
    assert "TEST_PRIVATE_MONITOR_PASSWORD" not in revision_path(binding).read_text()
    # A second approved revision creates another directory; no revision is overwritten.
    second = deployment.prepare(live.case.root, live.candidate)
    assert second.deployment_id != binding.deployment_id
    assert revision_path(binding).is_file()


def test_readonly_load_does_not_decrypt_connect_or_recompute_source(live, monkeypatch):
    binding = deployment.prepare(live.case.root, live.candidate)
    monkeypatch.setattr(profile, "load_secret", lambda *_: pytest.fail("decrypt"))
    monkeypatch.setattr(profile, "inspect_database", lambda *_: pytest.fail("SQL"))
    monkeypatch.setattr(
        runtime_identity, "source_fingerprint", lambda: pytest.fail("current source")
    )
    read = deployment.load(
        live.case.root, binding.deployment_id, current=False, expected_seal=binding.deployment_seal
    )
    assert read == binding


@pytest.mark.parametrize("change", ["source", "script", "environment", "static", "pg"])
def test_current_load_rejects_any_unreviewed_seal_drift(live, monkeypatch, change):
    binding = deployment.prepare(live.case.root, live.candidate)
    if change == "source":
        monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda: "e" * 64)
    elif change == "script":
        live.relay.script.write_bytes(b"unreviewed change")
    elif change == "environment":
        (live.relay.environment / "Lib/site-packages/sdk.py").write_bytes(b"unreviewed package")
    elif change == "static":
        (live.case.static / "assets/main.js").write_bytes(b"unreviewed static")
    else:
        (live.case.data / "postgresql.conf").write_text("max_connections=101\n")
    with pytest.raises(REJECTED):
        deployment.load(live.case.root, binding.deployment_id)
    assert (
        deployment.load(live.case.root, binding.deployment_id, current=False).base_seal
        == binding.base_seal
    )


@pytest.mark.parametrize("change", ["source", "database", "access", "instance", "clock", "extra"])
def test_live_runtime_admission_rejects_wrong_frozen_identity(live, change):
    key, value = {
        "source": ("source_fingerprint", "d" * 64),
        "database": ("database_target_fingerprint", "e" * 64),
        "access": ("access_policy_fingerprint", "e" * 64),
        "instance": ("api_instance_id", "not-a-runtime-uuid"),
        "clock": ("started_at", "2000-01-01T00:00:00+00:00"),
        "extra": ("other", True),
    }[change]
    live.api[key] = value
    with pytest.raises(REJECTED):
        deployment.prepare(live.case.root, live.candidate)
    assert not list((live.case.root / "deployments").glob("*/deployment.json"))
    assert live.natives and all(item.cleanup_confirmed for item in live.natives)


@pytest.mark.parametrize("field", ["contract", "scope", "schema_revision"])
def test_actual_runtime_body_cannot_acquire_missing_fields_from_model_defaults(live, field):
    del live.api[field]
    with pytest.raises(REJECTED):
        deployment.prepare(live.case.root, live.candidate)
    assert not list((live.case.root / "deployments").glob("*/deployment.json"))


@pytest.mark.parametrize(
    "change", ["birth", "exit", "port", "sql", "clock", "runtime_change", "controls"]
)
def test_live_rechecks_native_listener_sql_and_runtime_around_read(live, monkeypatch, change):
    original = deployment._runtime_read

    def read(port):
        result = original(port)
        if len(live.reads) == 1:
            if change == "birth":
                live.natives[0].identity["created_at_ticks"] += 1
            elif change == "exit":
                live.natives[0].code = 7
            elif change == "port":
                live.listeners[8062] = 999
            elif change == "runtime_change":
                live.api["api_instance_id"] = str(uuid4())
            elif change == "controls":
                value, _ = control._read(live.case.root / "active.json")
                value["launch_sha256"] = "0" * 64
                replace_json(live.case.root / "active.json", value)
            elif change == "clock":
                live.api["started_at"] = (
                    control.clock(control.now()) + timedelta(days=1)
                ).isoformat()
        return result

    monkeypatch.setattr(deployment, "_runtime_read", read)
    if change == "sql":
        monkeypatch.setattr(
            profile, "inspect_database", lambda *_: live.case.bootstrap["identity"] | {"oid": 1}
        )
    with pytest.raises(REJECTED):
        deployment.prepare(live.case.root, live.candidate)
    assert not list((live.case.root / "deployments").glob("*/deployment.json"))
    assert all(item.cleanup_confirmed for item in live.natives)


@pytest.mark.parametrize(
    "change", ["secret", "bootstrap", "profile", "sha", "body", "runtime", "extra", "note"]
)
def test_load_rejects_original_or_revision_corruption(live, change):
    binding = deployment.prepare(live.case.root, live.candidate)
    if change in {"secret", "bootstrap", "profile"}:
        path = live.case.root / (change + ".json")
        path.write_bytes(path.read_bytes() + b" ")
    elif change == "body":
        path = revision_path(binding).parent / "runtime-after.body"
        path.write_bytes(path.read_bytes() + b" ")
    elif change in {"runtime", "extra", "note"}:
        value = deepcopy(binding.deployment_document)
        if change == "runtime":
            value["admission"]["runtime"]["database_target_fingerprint"] = "0" * 64
        elif change == "note":
            value["review_note"] = "not\nclosed"
        else:
            value["unexpected"] = True
        replace_json(revision_path(binding), value)
    with pytest.raises(REJECTED):
        deployment.load(
            live.case.root,
            binding.deployment_id,
            current=False,
            expected_seal="0" * 64 if change == "sha" else binding.deployment_seal,
        )


def test_prepared_live_revision_cannot_activate_until_original_stop(live, monkeypatch):
    binding = deployment.prepare(live.case.root, live.candidate)
    with pytest.raises(REJECTED):
        deployment.activation_admission(binding)
    complete_original(live, monkeypatch)
    # Activation never needs a functioning database or the old process's runtime endpoint.
    monkeypatch.setattr(profile, "load_secret", lambda *_: pytest.fail("decrypt"))
    monkeypatch.setattr(profile, "inspect_database", lambda *_: pytest.fail("SQL"))
    monkeypatch.setattr(deployment, "_runtime_read", lambda *_: pytest.fail("HTTP"))
    result = deployment.activation_admission(binding)
    assert result["task_activation_performed"] is False
    assert result["original"]["run_id"] == live.directory.name
    assert result["deployment_sha256"] == binding.deployment_seal
    assert all(
        part["state"] in {"absent", "not_applicable"}
        for part in result["original"]["native_observations"].values()
    )


@pytest.mark.parametrize(
    "change",
    [
        "missing_completed",
        "result_extra",
        "exit_bool",
        "drain_unknown",
        "relay_result",
        "native_unknown",
        "port",
        "lock",
        "postmaster",
    ],
)
def test_activation_rejects_unknown_or_foreign_cleanup(live, monkeypatch, change):
    binding = deployment.prepare(live.case.root, live.candidate)
    complete_original(live, monkeypatch)
    if change == "missing_completed":
        (live.directory / "completed.json").unlink()
    elif change in {"result_extra", "drain_unknown"}:
        path = live.directory / "result.json"
        value, _ = control._read(path)
        value["extra" if change == "result_extra" else "apps_drained"] = None
        replace_json(path, value)
    elif change == "exit_bool":
        path = live.directory / "completed.json"
        value, _ = control._read(path)
        value["host_exit_code"] = False
        replace_json(path, value)
    elif change == "relay_result":
        path = live.directory / "relay/result.json"
        value, _ = control._read(path)
        value["inflight_drained"] = False
        replace_json(path, value)
    elif change == "native_unknown":
        monkeypatch.setattr(host, "_observe_native", lambda value, _: {"state": "unconfirmed"})
    elif change == "port":
        live.listeners[8062] = 999
    elif change == "lock":
        (live.case.root / "running.lock").mkdir()
    else:
        (live.case.data / "postmaster.pid").write_text("101")
    with pytest.raises(REJECTED):
        deployment.activation_admission(binding)


def test_fresh_new_test_revision_needs_no_live_service_or_database(fresh):
    before = original_bytes(fresh.case)
    binding = deployment.prepare(fresh.case.root, fresh.relay.config)
    assert binding.deployment_document["admission"]["kind"] == "fresh-test"
    assert original_bytes(fresh.case) == before
    assert deployment.activation_admission(binding)["task_activation_performed"] is False
    assert not (fresh.case.root / "runs").exists()


@pytest.mark.parametrize(
    "change",
    [
        "old_runs",
        "old_intent",
        "unknown_stop",
        "boolean_exit",
        "identity",
        "sid",
        "source",
        "different_parent",
    ],
)
def test_fresh_branch_cannot_adopt_retained_or_unconfirmed_target(fresh, monkeypatch, change):
    case = fresh.case
    if change == "old_runs":
        (case.root / "runs").mkdir()
    elif change in {"old_intent", "sid"}:
        path = case.root / "creation-intent.json"
        value, _ = control._read(path)
        if change == "old_intent":
            value["created_at"] = (control.clock(control.now()) - timedelta(days=1)).isoformat()
        else:
            value["owner_sid"] += "1"
        replace_json(path, value)
    elif change in {"unknown_stop", "identity"}:
        path = case.root / "preparation-result.json"
        value, _ = control._read(path)
        if change == "unknown_stop":
            value["initial_pg_smart_stop"] = False
        else:
            value["identity"]["system_identifier"] = "7500000000000000002"
        replace_json(path, value)
    elif change == "boolean_exit":
        replace_json(case.root / "initdb.result.json", {"pid": 123, "exit_code": False})
    elif change == "source":
        monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda: "e" * 64)
    else:
        monkeypatch.setenv("LOCALAPPDATA", str(case.root.parent))
    with pytest.raises(REJECTED):
        deployment.prepare(case.root, fresh.relay.config)
    assert not list((case.root / "deployments").glob("*/deployment.json"))


def test_caller_mutation_cannot_change_reload_or_activation_selection(live, monkeypatch):
    binding = deployment.prepare(live.case.root, live.candidate)
    binding.effective_document["relay"]["port"] = 9999
    binding.deployment_document["approved"]["source_sha256"] = "0" * 64
    complete_original(live, monkeypatch)
    result = deployment.activation_admission(binding)
    assert result["deployment_sha256"] == binding.deployment_seal
    read = deployment.load(live.case.root, binding.deployment_id)
    assert read.effective_document["relay"]["port"] == 8063
    assert read.effective_source_hash == "d" * 64


def test_effective_settings_keep_public_and_financial_gates_closed(live):
    binding = deployment.prepare(live.case.root, live.candidate)
    local, public = host.safe_settings(live.case.raw, binding.bootstrap, binding.effective_document)
    assert local.intraday_source_url.get_secret_value() == "http://127.0.0.1:8063/api/v1/quotes"
    assert public.database_url is public.intraday_source_url is None
    assert public.intraday_monitor_enabled is False
    assert all(
        not value
        for name, value in vars(local).items()
        if name.endswith("_enabled") and name != "intraday_monitor_enabled"
    )


@pytest.mark.parametrize("change", ["body_runtime", "stored_runtime", "native", "future_created"])
def test_load_validates_evidence_semantics_even_when_revision_hash_is_not_supplied(live, change):
    binding = deployment.prepare(live.case.root, live.candidate)
    value = deepcopy(binding.deployment_document)
    if change == "body_runtime":
        body = deepcopy(live.api) | {"api_instance_id": str(uuid4())}
        path = revision_path(binding).parent / "runtime-after.body"
        replace_json(path, body)
        value["admission"]["runtime_after_sha256"] = profile.file_sha(path)
    elif change == "stored_runtime":
        value["admission"]["runtime"]["database_target_fingerprint"] = "0" * 64
    elif change == "native":
        value["admission"]["native"]["postgres"]["created_at_ticks"] += 1
    else:
        value["created_at"] = (control.clock(control.now()) + timedelta(days=1)).isoformat()
    replace_json(revision_path(binding), value)
    with pytest.raises(REJECTED):
        deployment.load(live.case.root, binding.deployment_id, current=False)


def test_unknown_native_handle_close_retains_intent_without_valid_revision(live, monkeypatch):
    original = control.NativeProcess

    class UnknownClose(original):
        def __exit__(self, *_):
            self.cleanup_confirmed = False

    monkeypatch.setattr(control, "NativeProcess", UnknownClose)
    with pytest.raises(profile.RuntimeRejected):
        deployment.prepare(live.case.root, live.candidate)
    assert len(list((live.case.root / "deployments").glob("*/prepare-intent.json"))) == 1
    assert not list((live.case.root / "deployments").glob("*/deployment.json"))
    assert not (live.directory / "STOP").exists()


def test_activation_rechecks_absence_after_full_native_snapshot(live, monkeypatch):
    binding = deployment.prepare(live.case.root, live.candidate)
    complete_original(live, monkeypatch)
    snapshots = iter([set(), {live.launch["host"]["pid"]}])
    monkeypatch.setattr(host, "_process_ids", lambda: next(snapshots))
    with pytest.raises(profile.RuntimeRejected):
        deployment.activation_admission(binding)


@pytest.mark.parametrize("change", [None, "status", "redirect", "cache", "oversized"])
def test_runtime_probe_is_only_bounded_no_proxy_loopback_get(monkeypatch, change):
    url = "http://127.0.0.1:8062/api/v1/runtime"
    seen = []

    class Response:
        status = 503 if change == "status" else 200
        headers = {"Cache-Control": "public" if change == "cache" else "no-store"}

        def geturl(self):
            return "https://example.invalid/" if change == "redirect" else url

        def read(self, limit):
            assert limit == control.CAP + 1
            return b"x" * limit if change == "oversized" else b'{"runtime":"TEST"}'

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

    class Opener:
        def open(self, request, *, timeout):
            assert request.full_url == url and request.get_method() == "GET"
            assert request.headers == {"Connection": "close"} and timeout == 3
            return Response()

    def opener(*handlers):
        assert handlers[0].proxies == {}
        assert isinstance(handlers[1], deployment._NoRedirect)
        assert handlers[1].redirect_request(None) is None
        seen.append(True)
        return Opener()

    monkeypatch.setattr(deployment.urllib.request, "build_opener", opener)
    if change is None:
        assert deployment._runtime_read(8062) == ({"runtime": "TEST"}, b'{"runtime":"TEST"}')
    else:
        with pytest.raises(REJECTED):
            deployment._runtime_read(8062)
    assert seen == [True]
