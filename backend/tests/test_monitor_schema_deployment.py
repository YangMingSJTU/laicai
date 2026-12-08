"""Same-store schema transition boundaries; no process, SQL or Task is started."""

from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_monitor_runtime import replace_json
from test_monitor_static_deployment import (  # noqa: F401
    case,
    complete,
    fresh,
    original_bytes,
    running,
    runtime_case,
)

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_schema_deployment as schema
from laicai.market import monitor_static_deployment as static
from laicai.market import monitor_supervisor as supervisor
from laicai.platform import local_control as control
from laicai.platform import runtime_identity

REJECTED = (ValueError, KeyError, OSError)


@pytest.fixture
def legacy(request, monkeypatch):
    monkeypatch.setattr(profile, "REVISION", schema.FROM)
    result = request.getfixturevalue("running")
    monkeypatch.setattr(profile, "REVISION", schema.TO)
    return result


def snapshots(bootstrap):
    names = {
        "alembic_version",
        "intraday_quotes",
        "intraday_rules",
        "intraday_commands",
        "intraday_events",
        "intraday_runtime",
    }
    names.update("test_table_" + str(i) for i in range(79 - len(names)))
    before = {
        "contract": schema.SNAPSHOT,
        "identity": deepcopy(bootstrap["identity"]),
        "data_dir": bootstrap["data_dir"],
        "schema_revision": schema.FROM,
        "schema_sha256": "c" * 64,
        "tables": {name: {"rows": 3, "sha256": "a" * 64} for name in names},
        "sequences": {
            "test_sequence_" + str(i): {"last_value": i + 1, "is_called": False} for i in range(15)
        },
    }
    after = deepcopy(before)
    after["schema_revision"] = schema.TO
    after["tables"]["alembic_version"]["sha256"] = "b" * 64
    return before, after


def definitions():
    names = ["id", "source_key", "source_id", "instrument_id", "quote_at", "received_at", "payload"]
    before = {
        "quote_columns": [
            {"name": name, "type": "TEST original type", "not_null": True} for name in names
        ],
        "quote_constraints": {
            "ck_intraday_quote_times": "TEST strict",
            "original_primary": "TEST primary",
        },
        "triggers": {"TEST_guard_" + str(i): "TEST original guard" for i in range(129)},
    }
    after = deepcopy(before)
    after["quote_columns"].append(
        {"name": "clock_policy", "type": "character varying(40)", "not_null": False}
    )
    after["quote_constraints"].update(
        ck_intraday_quote_clock_policy=(
            "CHECK (((clock_policy IS NULL) OR ((clock_policy)::text = "
            "'source-clock-skew-60s/v1'::text)))"
        ),
        ck_intraday_quote_times="""CHECK ((isfinite(quote_at) AND isfinite(received_at) AND
CASE
    WHEN (clock_policy IS NULL) THEN (quote_at <= received_at)
    ELSE (quote_at <= (received_at + '00:01:00'::interval))
END))""",
    )
    return before, after


def receipt(r, review):
    parent = r.case.root / "schema-migrations"
    parent.mkdir()
    directory = parent / ("d" * 32)
    directory.mkdir()
    before, after = snapshots(r.case.bootstrap)
    old_schema, new_schema = definitions()
    before["schema_sha256"] = r.case.write(directory / "before-schema.json", old_schema)
    after["schema_sha256"] = r.case.write(directory / "after-schema.json", new_schema)
    before_sha = r.case.write(directory / "before.json", before)
    after_sha = r.case.write(directory / "after.json", after)
    (directory / "before.dump").write_bytes(b"TEST full archive")
    (directory / "before.toc").write_bytes(b"TEST archive list")
    process = {
        "pid": 703,
        "exit_code": 0,
        "native": deepcopy(r.ready["postgres"])
        | {
            "pid": 703,
            "image": r.previous.base_document["python"],
            "created_at_ticks": r.ready["postgres"]["created_at_ticks"] + 4,
        },
        "handles_closed": True,
    }
    stopped = {
        "contract": "monitor-schema-pg-stopped/v1",
        "postgres": r.ready["postgres"],
        "exit_code": 0,
        "handles_closed": True,
    }
    stop_sha = r.case.write(directory / "postgres-smart-stop.json", stopped)
    tool_seals = {}
    for name in ("pg_dump.exe", "pg_restore.exe"):
        (r.case.binary / name).write_bytes(b"TEST backup tool")
        tool_seals[name] = profile.file_sha(r.case.binary / name)
    tool_sha = r.case.write(directory / "backup-tool-seals.json", tool_seals)
    dump, listing = deepcopy(process), deepcopy(process)
    for part, name, pid in ((dump, "pg_dump.exe", 701), (listing, "pg_restore.exe", 702)):
        part["pid"] = part["native"]["pid"] = pid
        part["native"]["image"] = str(r.case.binary / name)
    value = {
        "contract": schema.MIGRATION,
        "migration_id": directory.name,
        "root": str(r.case.root),
        "predecessor": static._reference(r.previous),
        "review": review,
        "base_profile_sha256": r.previous.base_seal,
        "bootstrap_sha256": r.previous.bootstrap_seal,
        "secret_sha256": r.previous.secret_seal,
        "database_identity": r.case.bootstrap["identity"],
        "data_dir": r.case.bootstrap["data_dir"],
        "ports": r.launch["ports"],
        "from_revision": schema.FROM,
        "to_revision": schema.TO,
        "source_sha256": "e" * 64,
        "migration_script_sha256": profile.file_sha(
            control.REPO / "backend/migrations/versions" / schema.MIGRATION_FILE
        ),
        "pg_files": r.previous.effective_document["pg_files"],
        "started_at": control.now(),
        "finished_at": control.now(),
        "before_sha256": before_sha,
        "after_sha256": after_sha,
        "backup": {
            "archive_sha256": profile.file_sha(directory / "before.dump"),
            "toc_sha256": profile.file_sha(directory / "before.toc"),
            "dump": dump,
            "list": listing,
            "restore_tested": False,
        },
        "postgres": r.ready["postgres"],
        "migration_process": process,
        "postgres_exit_code": 0,
        "handles_closed": True,
        "smart_stop_sha256": stop_sha,
        "backup_tools_sha256": tool_sha,
    }
    seal = r.case.write(directory / "migration.json", value)
    return {"migration_id": directory.name, "migration_sha256": seal}, directory


@pytest.fixture
def upgraded(legacy, monkeypatch):
    r = legacy
    originals = original_bytes(r.case)
    review = schema.capture_predecessor(
        r.case.root, r.previous.deployment_id, r.previous.deployment_seal
    )
    complete(r, monkeypatch)
    migration_file = control.REPO / "backend/migrations/versions" / schema.MIGRATION_FILE
    migration_file.parent.mkdir(parents=True)
    migration_file.write_text("# TEST pinned migration\n")
    reference, directory = receipt(r, review)
    script = r.relay.config["script"]
    Path(script).write_text("# TEST approved clock relay\n")
    relay = deepcopy(r.relay.config)
    relay["script_sha256"] = profile.file_sha(script)
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "e" * 64)
    binding = schema.prepare_upgrade(
        r.case.root,
        r.previous.deployment_id,
        r.previous.deployment_seal,
        relay,
        r.case.static,
        review_id=review["review_id"],
        review_seal=review["review_sha256"],
        migration_id=reference["migration_id"],
        migration_seal=reference["migration_sha256"],
    )
    return SimpleNamespace(original=r, binding=binding, directory=directory, originals=originals)


def test_upgrade_is_explicit_preserves_base_and_applies_schema_relay(upgraded):
    r, binding = upgraded.original, upgraded.binding
    assert original_bytes(r.case) == upgraded.originals
    assert binding.deployment_document["contract"] == "monitor-deployment/v3"
    assert binding.deployment_document["kind"] == "schema-relay-upgrade"
    assert binding.effective_document["schema_revision"] == schema.TO
    assert binding.effective_document["relay"]["script_sha256"] != r.relay.config["script_sha256"]
    assert binding.bootstrap == r.previous.bootstrap
    assert binding.base_document == r.previous.base_document
    assert deployment.load(r.case.root, r.previous.deployment_id, current=False) == r.previous
    with pytest.raises(REJECTED):
        deployment.load(r.case.root, r.previous.deployment_id)
    assert supervisor.desired(binding) == "stopped"
    assert deployment.activation_admission(binding)["original"]["run_id"] == r.directory.name


@pytest.mark.parametrize("part", ["source", "relay", "static"])
def test_old_stop_read_does_not_depend_on_current_files(upgraded, monkeypatch, part):
    binding = upgraded.binding
    if part == "source":
        monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "f" * 64)
    elif part == "relay":
        Path(binding.effective_document["relay"]["script"]).write_text("# TEST later version")
    else:
        Path(binding.effective_document["static_dir"], "index.html").write_text("TEST later UI")
    with pytest.raises(REJECTED):
        deployment.load(binding.root, binding.deployment_id)
    assert deployment.load(binding.root, binding.deployment_id, current=False) == binding


@pytest.mark.parametrize(
    "part", ["identity", "data_dir", "table", "sequence", "schema", "table_count"]
)
def test_migration_preservation_is_complete(legacy, part):
    before, after = snapshots(legacy.case.bootstrap)
    if part == "identity":
        after["identity"]["oid"] += 1
    elif part == "data_dir":
        after["data_dir"] += "-foreign"
    elif part == "table":
        after["tables"]["intraday_rules"]["sha256"] = "f" * 64
    elif part == "sequence":
        after["sequences"]["test_sequence_0"]["last_value"] += 1
    elif part == "schema":
        after["schema_revision"] = schema.FROM
    else:
        after["tables"].pop("test_table_0")
    with pytest.raises(REJECTED):
        schema.admit_snapshots(before, after, legacy.case.bootstrap)


@pytest.mark.parametrize(
    "part", ["provider", "port", "symbols", "proxy", "environment", "unchanged"]
)
def test_relay_revision_cannot_expand_scope(upgraded, part):
    binding = upgraded.binding
    path = binding.root / "deployments" / binding.deployment_id / "deployment.json"
    value = control._read(path)[0]
    relay = value["approved"]["relay"]
    if part == "provider":
        relay["provider"] = "tencent"
    elif part == "port":
        relay["port"] += 1
    elif part == "symbols":
        relay["symbols"] = ["1.510300"]
    elif part == "proxy":
        relay["outbound_proxy"] = "http://127.0.0.1:1234"
    elif part == "environment":
        relay["environment_manifest_sha256"] = "f" * 64
    else:
        relay["script_sha256"] = upgraded.original.relay.config["script_sha256"]
    replace_json(path, value)
    with pytest.raises(REJECTED):
        deployment.load(binding.root, binding.deployment_id, current=False)


@pytest.mark.parametrize(
    "part", ["backup", "migration_exit", "pg_exit", "closed", "target", "predecessor", "source"]
)
def test_migration_originals_are_reopened(upgraded, part):
    path = upgraded.directory / "migration.json"
    value = control._read(path)[0]
    if part == "backup":
        (upgraded.directory / "before.dump").write_bytes(b"TEST changed archive")
    elif part == "migration_exit":
        value["migration_process"]["exit_code"] = 1
    elif part == "pg_exit":
        value["postgres_exit_code"] = 1
    elif part == "closed":
        value["handles_closed"] = False
    elif part == "target":
        value["database_identity"]["oid"] += 1
    elif part == "predecessor":
        value["predecessor"]["deployment_sha256"] = "f" * 64
    else:
        value["source_sha256"] = "f" * 64
    replace_json(path, value)
    with pytest.raises(REJECTED):
        deployment.load(upgraded.binding.root, upgraded.binding.deployment_id, current=False)


@pytest.mark.parametrize(
    "part",
    [
        "trigger",
        "old_column",
        "new_column",
        "other_constraint",
        "extra_constraint",
        "clock_constraint",
    ],
)
def test_only_declared_schema_changes_are_admitted(part):
    before, after = definitions()
    schema.admit_schema(before, after)
    if part == "trigger":
        after["triggers"]["TEST_guard_0"] = "TEST changed guard"
    elif part == "old_column":
        after["quote_columns"][0]["type"] = "TEST changed type"
    elif part == "new_column":
        after["quote_columns"][-1]["not_null"] = True
    elif part == "other_constraint":
        after["quote_constraints"]["original_primary"] = "TEST changed primary"
    elif part == "extra_constraint":
        after["quote_constraints"]["extra"] = "TEST unauthorized"
    else:
        after["quote_constraints"]["ck_intraday_quote_times"] = "TEST missing policy"
    with pytest.raises(REJECTED):
        schema.admit_schema(before, after)


def test_original_profile_cannot_admit_new_schema_without_revision(legacy):
    assert (
        profile.load_profile(legacy.case.root, current=False)[2]["creation"]["schema_revision"]
        == schema.FROM
    )
    with pytest.raises(REJECTED):
        profile.load_profile(legacy.case.root)


def test_schema_revision_reaches_supervised_first_generation_with_real_activation(
    upgraded, monkeypatch
):
    import os
    import sys
    from contextlib import nullcontext

    binding = upgraded.binding
    supervisor.set_desired(binding, "running")
    handles, launches = [], []

    class OwnNative:
        def __init__(self, pid):
            assert pid == os.getpid()
            self.identity = {
                "pid": pid,
                "parent_pid": 1,
                "created_at_ticks": 999,
                "image": sys.executable,
            }
            self.cleanup_confirmed = False
            handles.append(self)

        def __enter__(self):
            return self

        def __exit__(self, *_):
            self.cleanup_confirmed = True

    class FirstGenerationReached(Exception):
        pass

    def launch(args, **kwargs):
        launches.append(args)
        raise FirstGenerationReached

    monkeypatch.setattr(supervisor, "StoreLease", lambda root: nullcontext())
    monkeypatch.setattr(control, "NativeProcess", OwnNative)
    monkeypatch.setattr(supervisor, "_paired", lambda identity: {"TEST": "paired native"})
    monkeypatch.setattr(supervisor, "JobProcess", launch)
    with pytest.raises(FirstGenerationReached):
        supervisor.supervise(binding.root, binding.deployment_id)
    assert (
        len(launches) == 1
        and launches[0][launches[0].index("--deployment") + 1] == binding.deployment_id
    )
    activation = control._read(
        binding.root / "deployments" / binding.deployment_id / "activation.json"
    )[0]
    assert activation["original"]["predecessor"] == static._reference(upgraded.original.previous)
    assert not (
        binding.root / "deployments" / binding.deployment_id / "legacy-source-admission.json"
    ).exists()
    assert handles and all(handle.cleanup_confirmed for handle in handles)


@pytest.mark.parametrize("interval", ["00:01:00", "60 seconds"])
def test_actual_pg_interval_rendering_is_exactly_one_minute(interval):
    before, after = definitions()
    after["quote_constraints"]["ck_intraday_quote_times"] = after["quote_constraints"][
        "ck_intraday_quote_times"
    ].replace("00:01:00", interval)
    schema.admit_schema(before, after)


@pytest.mark.parametrize(
    "part",
    [
        "61seconds",
        "120seconds",
        "160seconds",
        "null_relaxed",
        "or_true",
        "extra_interval",
        "policy_or_true",
        "not_finite",
    ],
)
def test_pg_constraint_normalization_does_not_expand_clock_authority(part):
    before, after = definitions()
    constraints = after["quote_constraints"]
    clock = constraints["ck_intraday_quote_times"]
    if part.endswith("seconds"):
        clock = clock.replace("00:01:00", part.removesuffix("seconds") + " seconds")
    elif part == "null_relaxed":
        clock = clock.replace("THEN (quote_at <= received_at)", "THEN true")
    elif part == "or_true":
        clock += " OR true"
    elif part == "extra_interval":
        clock = clock.replace("'00:01:00'::interval", "'00:01:00'::interval + '00:01:00'::interval")
    elif part == "not_finite":
        clock = clock.replace("isfinite(quote_at) AND ", "")
    else:
        constraints["ck_intraday_quote_clock_policy"] += " OR true"
    constraints["ck_intraday_quote_times"] = clock
    with pytest.raises(REJECTED):
        schema.admit_schema(before, after)


@pytest.mark.parametrize("status", [403, 429])
def test_schema_activation_preserves_real_cadence_denial_and_retry(legacy, monkeypatch, status):
    import importlib.util
    from datetime import UTC, datetime, timedelta

    script = Path(__file__).resolve().parents[2] / "scripts/efinance_monitor_relay.py"
    spec = importlib.util.spec_from_file_location("schema_cadence_integration_test", script)
    relay_module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(relay_module)
    r = legacy
    directory = r.case.root / "source-cadence"
    # Replace only this pure fixture's synthetic journal with a genuine ledger.
    for name in ("binding.json", "journal.jsonl"):
        (directory / name).unlink()
    clock = {"wall": datetime.now(UTC) - timedelta(seconds=600), "mono": 1_000_000_000_000}

    class Lease:
        def __init__(self, *_):
            pass

        def close(self):
            pass

    provider = r.relay.config.get("provider", "efinance")

    def open_store():
        return relay_module.CadenceStore(
            control,
            directory,
            profile_root=r.case.root,
            provider=provider,
            clock=lambda: clock["wall"],
            monotonic_ns=lambda: clock["mono"],
            lease_factory=Lease,
        )

    first = open_store()
    clock["wall"] += timedelta(seconds=300)
    clock["mono"] += 300_000_000_000
    attempt, _ = first.reserve(provider)
    cutoff = (datetime.now(UTC) + timedelta(seconds=3600)).isoformat()
    first.restrict(attempt, status, cutoff if status == 429 else None)
    first.close()
    before = (directory / "journal.jsonl").read_bytes()
    review = schema.capture_predecessor(
        r.case.root, r.previous.deployment_id, r.previous.deployment_seal
    )
    complete(r, monkeypatch)
    migration_file = control.REPO / "backend/migrations/versions" / schema.MIGRATION_FILE
    migration_file.parent.mkdir(parents=True)
    migration_file.write_text("# TEST approved migration")
    reference, _ = receipt(r, review)
    Path(r.relay.config["script"]).write_text("# TEST approved relay")
    relay = r.relay.config | {"script_sha256": profile.file_sha(r.relay.config["script"])}
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "e" * 64)
    binding = schema.prepare_upgrade(
        r.case.root,
        r.previous.deployment_id,
        r.previous.deployment_seal,
        relay,
        r.case.static,
        review_id=review["review_id"],
        review_seal=review["review_sha256"],
        migration_id=reference["migration_id"],
        migration_seal=reference["migration_sha256"],
    )
    supervisor._activation(binding)  # Full real predecessor/migration/cadence admission.
    assert (directory / "journal.jsonl").read_bytes() == before
    second = open_store()
    try:
        assert (directory / "journal.jsonl").read_bytes().startswith(before)
        assert second.blocked is (status == 403)
        assert second.retry_at == (cutoff if status == 429 else None)
        with pytest.raises(relay_module.RelayRejected) as rejected:
            second.check(provider)
        assert rejected.value.code == (
            "EFINANCE_UPSTREAM_DENIED" if status == 403 else "INTRADAY_SOURCE_RATE_LIMITED"
        )
        tail = (directory / "journal.jsonl").read_bytes()[len(before) :]
        assert b'"kind":"attempt"' not in tail
    finally:
        second.close()
