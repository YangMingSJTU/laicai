"""Explicit 0051 -> 0052 same-store revision; imports never perform IO.

This is a schema/relay upgrade, not a static-assets revision. Every approval
retains the original base/secret/target and a normally stopped v3 predecessor.
"""

import re
from copy import deepcopy
from pathlib import Path
from uuid import uuid4

from laicai.market import monitor_deployment as deployment
from laicai.market import monitor_runtime as profile
from laicai.market import monitor_static_deployment as static
from laicai.platform import local_control as control

CONTRACT = "monitor-deployment/v3"
KIND = "schema-relay-upgrade"
FROM = "0051_intraday_monitor"
TO = "0052_intraday_clock_skew"
MIGRATION = "monitor-schema-migration/v1"
SNAPSHOT = "monitor-schema-snapshot/v1"
MIGRATION_FILE = "0052_intraday_clock_skew.py"
MIGRATION_KEYS = {
    "contract",
    "migration_id",
    "root",
    "predecessor",
    "review",
    "base_profile_sha256",
    "bootstrap_sha256",
    "secret_sha256",
    "database_identity",
    "data_dir",
    "ports",
    "from_revision",
    "to_revision",
    "source_sha256",
    "migration_script_sha256",
    "pg_files",
    "started_at",
    "finished_at",
    "before_sha256",
    "after_sha256",
    "backup",
    "postgres",
    "migration_process",
    "postgres_exit_code",
    "handles_closed",
    "smart_stop_sha256",
    "backup_tools_sha256",
}
SNAPSHOT_KEYS = {
    "contract",
    "identity",
    "data_dir",
    "schema_revision",
    "tables",
    "sequences",
    "schema_sha256",
}


def require(value):
    profile.require(value)


def capture_predecessor(root, predecessor_id, predecessor_seal):
    _previous(root, {"deployment_id": predecessor_id, "deployment_sha256": predecessor_seal})
    return static.capture_predecessor(root, predecessor_id, predecessor_seal)


def _previous(root, reference, seen=()):
    previous = static._predecessor(root, reference, seen)
    require(previous.deployment_document["approved"]["schema_revision"] == FROM)
    return previous


def _relay(previous, relay, *, current):
    original = previous.effective_document["relay"]
    profile.admit_relay(relay, previous.bootstrap, current=current)
    # Changing provider, network path, symbols, ports, SDK or credentials is not
    # part of the clock fix. Only the explicit relay script seal can change.
    require(set(relay) == set(original))
    for key in set(original) - {"script_sha256"}:
        require(relay[key] == original[key])
    deployment._hash(relay["script_sha256"])
    require(relay["script_sha256"] != original["script_sha256"])


def _current(previous, approved):
    static._current(previous.base_document, previous.bootstrap, approved)
    require(approved["schema_revision"] == TO == profile.REVISION)
    _relay(previous, approved["relay"], current=True)


def admit_snapshots(before, after, bootstrap):
    for value, revision in ((before, FROM), (after, TO)):
        control.closed(value, SNAPSHOT_KEYS)
        require(value["contract"] == SNAPSHOT and value["schema_revision"] == revision)
        require(value["identity"] == bootstrap["identity"])
        require(value["data_dir"] == bootstrap["data_dir"])
        deployment._hash(value["schema_sha256"])
        require(type(value["tables"]) is dict and len(value["tables"]) == 79)
        require(type(value["sequences"]) is dict and len(value["sequences"]) == 15)
        for part in value["tables"].values():
            control.closed(part, {"rows", "sha256"})
            require(type(part["rows"]) is int and part["rows"] >= 0)
            deployment._hash(part["sha256"])
        for part in value["sequences"].values():
            control.closed(part, {"last_value", "is_called"})
            require(type(part["last_value"]) is int and type(part["is_called"]) is bool)
    require(before["tables"].keys() == after["tables"].keys())
    require("alembic_version" in before["tables"])
    # Snapshot projection excludes only quotes.clock_policy on BOTH sides.
    # The new nullable column is separately required NULL for every old row.
    require(
        all(
            before["tables"][key] == after["tables"][key]
            for key in before["tables"]
            if key != "alembic_version"
        )
    )
    require(before["sequences"] == after["sequences"])


def admit_schema(before, after):
    for value in (before, after):
        control.closed(value, {"quote_columns", "quote_constraints", "triggers"})
        require(type(value["triggers"]) is dict and 0 < len(value["triggers"]) <= 1024)
        require(
            all(
                type(key) is str and type(item) is str and 0 < len(item) <= 8192
                for key, item in value["triggers"].items()
            )
        )
        require(type(value["quote_constraints"]) is dict)
        require(
            all(
                type(key) is str and type(item) is str and 0 < len(item) <= 8192
                for key, item in value["quote_constraints"].items()
            )
        )
        for column in value["quote_columns"]:
            control.closed(column, {"name", "type", "not_null"})
            require(
                type(column["name"]) is str
                and type(column["type"]) is str
                and type(column["not_null"]) is bool
            )
    require(before["triggers"] == after["triggers"])
    require(
        [item["name"] for item in before["quote_columns"]]
        == ["id", "source_key", "source_id", "instrument_id", "quote_at", "received_at", "payload"]
    )
    require(
        after["quote_columns"]
        == before["quote_columns"]
        + [{"name": "clock_policy", "type": "character varying(40)", "not_null": False}]
    )
    left, right = before["quote_constraints"], after["quote_constraints"]
    require(set(right) == set(left) | {"ck_intraday_quote_clock_policy"})
    require("ck_intraday_quote_times" in left)
    require(
        all(right[key] == item for key, item in left.items() if key != "ck_intraday_quote_times")
    )
    require(right["ck_intraday_quote_times"] != left["ck_intraday_quote_times"])

    def normalized(text):
        return re.sub(r"\s+", "", text.lower()).replace("(", "").replace(")", "")

    # pg_get_constraintdef renders interval '60 seconds' as '00:01:00'.
    # Compare the entire admitted expression, not a numeric substring: strict
    # old NULL facts and the finite bound must not silently become weaker.
    policy = normalized(right["ck_intraday_quote_clock_policy"]).replace("::text", "")
    require(policy == "checkclock_policyisnullorclock_policy='source-clock-skew-60s/v1'")
    clock = normalized(right["ck_intraday_quote_times"])
    prefix = (
        "checkisfinitequote_atandisfinitereceived_atandcasewhenclock_policyisnull"
        "thenquote_at<=received_atelsequote_at<=received_at+"
    )
    require(clock in {prefix + "'00:01:00'::intervalend", prefix + "'60seconds'::intervalend"})


def read_schema(directory, phase, expected):
    raw = profile.regular_bytes(directory / (phase + "-schema.json"), 1024 * 1024)
    require(deployment.digest(raw) == expected)
    return control.decode(raw)


def _migration(previous, reference, review_ref, *, source=None, current=False):
    control.closed(reference, {"migration_id", "migration_sha256"})
    name = reference["migration_id"]
    require(type(name) is str and control.ID.fullmatch(name))
    directory = control._private(previous.root / "schema-migrations" / name)
    value, seal = control._read(directory / "migration.json")
    require(seal == deployment._hash(reference["migration_sha256"]))
    control.closed(value, MIGRATION_KEYS)
    require(value["contract"] == MIGRATION and value["migration_id"] == name)
    require(value["root"] == str(previous.root))
    require(value["predecessor"] == static._reference(previous) and value["review"] == review_ref)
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
    require(value["from_revision"] == FROM and value["to_revision"] == TO)
    deployment._hash(value["source_sha256"])
    if source is not None:
        require(value["source_sha256"] == source)
    require(value["pg_files"] == previous.effective_document["pg_files"])
    require(
        control.clock(value["started_at"])
        <= control.clock(value["finished_at"])
        <= control.clock(control.now())
    )
    require(type(value["postgres_exit_code"]) is int and value["postgres_exit_code"] == 0)
    require(value["handles_closed"] is True)
    control._native(value["postgres"])
    require(
        control._same_path(
            value["postgres"]["image"], Path(previous.bootstrap["pg_bin"]) / "postgres.exe"
        )
    )
    control.closed(value["migration_process"], {"pid", "exit_code", "native", "handles_closed"})
    process = value["migration_process"]
    require(type(process["pid"]) is int and process["pid"] > 0)
    control._native(process["native"])
    require(process["native"]["pid"] == process["pid"])
    require(control._same_path(process["native"]["image"], previous.base_document["python"]))
    require(process["native"]["parent_pid"] == value["postgres"]["parent_pid"])
    require(process["native"]["created_at_ticks"] >= value["postgres"]["created_at_ticks"])
    require(type(process["exit_code"]) is int and process["exit_code"] == 0)
    require(process["handles_closed"] is True)
    before, before_sha = control._read(directory / "before.json")
    after, after_sha = control._read(directory / "after.json")
    require(before_sha == value["before_sha256"] and after_sha == value["after_sha256"])
    admit_snapshots(before, after, previous.bootstrap)
    admit_schema(
        read_schema(directory, "before", before["schema_sha256"]),
        read_schema(directory, "after", after["schema_sha256"]),
    )
    backup = control.closed(
        value["backup"], {"archive_sha256", "toc_sha256", "dump", "list", "restore_tested"}
    )
    tool_seals, tool_sha = control._read(directory / "backup-tool-seals.json")
    control.closed(tool_seals, {"pg_dump.exe", "pg_restore.exe"})
    require(tool_sha == value["backup_tools_sha256"])
    for name, sha in tool_seals.items():
        deployment._hash(sha)
        if current:
            require(profile.file_sha(Path(previous.bootstrap["pg_bin"]) / name) == sha)
    require(backup["restore_tested"] is False)
    require(profile.file_sha(directory / "before.dump") == backup["archive_sha256"])
    require(profile.file_sha(directory / "before.toc") == backup["toc_sha256"])
    for key in ("dump", "list"):
        part = control.closed(backup[key], {"pid", "exit_code", "native", "handles_closed"})
        control._native(part["native"])
        require(type(part["pid"]) is int and part["pid"] == part["native"]["pid"])
        require(type(part["exit_code"]) is int and part["exit_code"] == 0)
        require(part["handles_closed"] is True)
        executable = "pg_dump.exe" if key == "dump" else "pg_restore.exe"
        require(
            control._same_path(
                part["native"]["image"], Path(previous.bootstrap["pg_bin"]) / executable
            )
        )
        require(part["native"]["parent_pid"] == value["postgres"]["parent_pid"])
        require(part["native"]["created_at_ticks"] >= value["postgres"]["created_at_ticks"])
    stopped, stopped_sha = control._read(directory / "postgres-smart-stop.json")
    require(stopped_sha == value["smart_stop_sha256"])
    require(
        control.encode(stopped)
        == control.encode(
            {
                "contract": "monitor-schema-pg-stopped/v1",
                "postgres": value["postgres"],
                "exit_code": 0,
                "handles_closed": True,
            }
        )
    )
    if current:
        require(
            profile.file_sha(control.REPO / "backend/migrations/versions" / MIGRATION_FILE)
            == value["migration_script_sha256"]
        )
    return value


def prepare_upgrade(
    root,
    predecessor_id,
    predecessor_seal,
    relay,
    static_dir,
    *,
    review_id,
    review_seal,
    migration_id,
    migration_seal,
    review_note=None,
):
    previous = _previous(
        root, {"deployment_id": predecessor_id, "deployment_sha256": predecessor_seal}
    )
    base_data = deployment._base(root)
    static._same_base(previous, base_data)
    review_ref = {"review_id": review_id, "review_sha256": review_seal}
    static._review(previous, review_ref)
    from laicai.platform.runtime_identity import source_fingerprint

    approved = deepcopy(previous.deployment_document["approved"])
    approved.update(
        source_sha256=source_fingerprint(),
        schema_revision=TO,
        relay=deepcopy(relay),
        static_dir=str(Path(static_dir).absolute()),
        static_sha256=profile.static_sha(static_dir),
    )
    _current(previous, approved)
    migration_ref = {"migration_id": migration_id, "migration_sha256": migration_seal}
    _migration(previous, migration_ref, review_ref, source=approved["source_sha256"], current=True)
    deployment._review(review_note)
    parent = control._private(previous.root / "deployments")
    directory = control._private(parent / uuid4().hex, create=True)
    value = deepcopy(previous.deployment_document)
    value.update(
        contract=CONTRACT,
        kind=KIND,
        deployment_id=directory.name,
        created_at=control.now(),
        review_note=review_note,
        predecessor=static._reference(previous),
        approved=approved,
        schema_transition={"from": FROM, "to": TO},
        admission={"kind": "schema-predecessor", "review": review_ref, "migration": migration_ref},
    )
    # The old deployment may have extra fields from an earlier contract.
    value = {
        key: value[key] for key in deployment.KEYS | {"kind", "predecessor", "schema_transition"}
    }
    provisional = deployment.DeploymentBinding(
        previous.root,
        directory.name,
        previous.base_document,
        previous.effective_document,
        previous.bootstrap,
        previous.base_seal,
        previous.bootstrap_seal,
        previous.secret_seal,
        "0" * 64,
        value,
    )
    static.normal_predecessor(provisional)
    require(deployment._base(root) == base_data)
    seal = control._write(directory / "deployment.json", value)
    return deployment.load(root, directory.name, expected_seal=seal)


def load(root, deployment_id, *, current=True, expected_seal=None, _seen=()):
    require(type(deployment_id) is str and control.ID.fullmatch(deployment_id))
    require(deployment_id not in _seen and len(_seen) < 16)
    base_data = deployment._base(root)
    root, base, bootstrap, base_seal, bootstrap_seal, secret_seal = base_data
    value, seal = control._read(
        control._private(root / "deployments" / deployment_id) / "deployment.json"
    )
    if expected_seal is not None:
        require(seal == deployment._hash(expected_seal))
    control.closed(value, deployment.KEYS | {"kind", "predecessor", "schema_transition"})
    require(value["contract"] == CONTRACT and value["kind"] == KIND)
    require(value["deployment_id"] == deployment_id and value["root"] == str(root))
    require(
        value["profile_id"] == root.name
        and value["owner_sid"] == base["owner_sid"] == profile.windows.current_sid()
    )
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
    require(value["schema_transition"] == {"from": FROM, "to": TO})
    previous = _previous(root, value["predecessor"], (*_seen, deployment_id))
    static._same_base(previous, base_data)
    approved = control.closed(value["approved"], deployment.APPROVED)
    for key in deployment.APPROVED - {
        "source_sha256",
        "schema_revision",
        "relay",
        "static_dir",
        "static_sha256",
    }:
        require(approved[key] == previous.deployment_document["approved"][key])
    require(approved["schema_revision"] == TO)
    deployment._hash(approved["source_sha256"])
    deployment._hash(approved["static_sha256"])
    require(type(approved["static_dir"]) is str and Path(approved["static_dir"]).is_absolute())
    _relay(previous, approved["relay"], current=False)
    require(value["ports"] == deployment._ports(bootstrap, approved["relay"]))
    admission = control.closed(value["admission"], {"kind", "review", "migration"})
    require(admission["kind"] == "schema-predecessor")
    static._review(previous, admission["review"])
    _migration(
        previous,
        admission["migration"],
        admission["review"],
        source=approved["source_sha256"],
        current=current,
    )
    if current:
        _current(previous, approved)
    effective = deepcopy(previous.effective_document)
    effective.update(
        {
            key: deepcopy(approved[key])
            for key in ("source_sha256", "schema_revision", "relay", "static_dir", "static_sha256")
        }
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
