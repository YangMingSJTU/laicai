"""Pure product-bridge/ownership faults; no DB, file, native tool or Worker starts."""

import hashlib
import json
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import current_worker_partial_backup as bridge
import pytest
from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform import local_backup_database as database
from laicai.platform import local_backup_service as service
from laicai.platform import local_backup_tools as tools
from laicai.platform.config import Settings
from laicai.platform.local_backup_contract import SourceInfo

TOKEN = "1" * 32
ROOT_ID = "2" * 32
BACKUP_ID = "3" * 32
SOURCE_NAME = "laicai_test_process_" + "4" * 32
TARGET_NAME = "laicai_test_restore_" + TOKEN
SYSTEM = "1234567890123456789"
PRIVATE = "PRIVATE_PASSWORD_OR_SOURCE_DIAGNOSTIC"


@pytest.fixture(autouse=True)
def no_inherited_pg_overrides(monkeypatch):
    monkeypatch.setattr(bridge, "SCHEMA_REVISION", bridge.HEAD)
    for key in tuple(bridge.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)


def settings(name, **updates):
    return Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:" + PRIVATE + "@127.0.0.1:15432/" + name
        ),
        static_dir=None,
        **dict.fromkeys(bridge.GATES, False),
    ).model_copy(update=updates)


def owned():
    actual = database.ActualDatabaseIdentity(
        SYSTEM,
        202,
        TARGET_NAME,
        "laicai",
        "laicai",
        170011,
        "laicai-local-backup-restore:" + TOKEN,
        {
            "encoding": "UTF8",
            "collate": "C",
            "ctype": "C",
            "provider": "c",
            "locale": None,
            "icu_rules": None,
            "collation_version": None,
        },
    )
    return database.OwnedRestoreTarget(
        settings(TARGET_NAME), actual.marker, actual.database_oid, actual, TARGET_NAME, "laicai"
    )


def identity():
    return {
        "database": TARGET_NAME,
        "oid": 202,
        "owner": "laicai",
        "owner_oid": 10,
        "marker": "laicai-local-backup-restore:" + TOKEN,
        "system_identifier": SYSTEM,
    }


def restored_result():
    return {
        "contract": "local-backup-restore/v1",
        "status": "restored_verified",
        "root_id": ROOT_ID,
        "restore_id": TOKEN,
        "backup_id": BACKUP_ID,
        "started_at": "2026-10-24T01:00:00+00:00",
        "completed_at": "2026-10-24T01:01:00+00:00",
        "database": TARGET_NAME,
        "database_oid": 202,
        "marker": identity()["marker"],
        "target_retained": True,
        "services_started": False,
        "verification": {
            "verified": True,
            "table_count": 72,
            "protection_count": 112,
            "sequence_count": 13,
            "logical_sha256": "b" * 64,
        },
    }


@pytest.fixture
def product(monkeypatch, tmp_path):
    # Product calls below are explicit fakes from the historical0046 protocol.
    # Keep its actual strict verification leaf on frozen counts; this does not
    # verify current0049 backups or change the production database module.
    monkeypatch.setattr(
        service,
        "database",
        SimpleNamespace(TABLE_COUNT=72, PROTECTION_COUNT=112, SEQUENCE_COUNT=13),
    )
    target = owned()
    source = SourceInfo(
        database_identity="a" * 64,
        role_identity=target.actual_identity.role_identity,
        schema_revision=bridge.HEAD,
        pg_server_version=170011,
    )
    source_settings = settings(SOURCE_NAME)
    options = service.BackupSettings(
        enabled=True,
        root=tmp_path / "private" / "backups",
        pg_bin_dir=tmp_path / "bin",
        restore_admin_url=settings("postgres").database_url,
    )
    calls, native_calls = [], []
    initial = {"status": "initialized", "root_id": ROOT_ID}
    created = {
        "status": "created",
        "backup_id": BACKUP_ID,
        "archive_verification": "toc_only",
        "retention": "confirmed",
        "removed_count": 0,
    }
    restored = restored_result()

    def native(executable, arguments, environment, **kwargs):
        native_calls.append((executable, arguments, environment, kwargs))
        return tools.ToolResult(
            100 + len(native_calls),
            0,
            0,
            hashlib.sha256(b"").hexdigest(),
            "17.11" if arguments == ["--version"] else None,
        )

    def tool(tool_name, arguments):
        return tools._run(Path(tool_name + ".exe"), arguments, {"DO_NOT_RETAIN": PRIVATE})

    def initialize(*args, **kwargs):
        calls.append(("initialize", args, kwargs))
        return deepcopy(initial)

    def create(*args, **kwargs):
        calls.append(("create", args, kwargs))
        for name, arguments in (
            ("pg_dump", ["--version"]),
            ("pg_restore", ["--version"]),
            ("pg_dump", ["--format=custom"]),
            ("pg_restore", ["--list", "private.dump"]),
        ):
            tool(name, arguments)
        return deepcopy(created)

    def create_target(*args, **kwargs):
        calls.append(("target", args, kwargs))
        return target

    def restore(*args, **kwargs):
        calls.append(("restore", args, kwargs))
        database.create_restore_target(
            settings("postgres"),
            source=source,
            test_scope=True,
            restore_id=TOKEN,
            deadline=50,
        )
        for name, arguments in (
            ("pg_dump", ["--version"]),
            ("pg_restore", ["--version"]),
            ("pg_restore", ["--list", "private.dump"]),
            ("pg_restore", ["--single-transaction"]),
        ):
            tool(name, arguments)
        return deepcopy(restored)

    monkeypatch.setattr(service, "initialize", initialize)
    monkeypatch.setattr(service, "create", create)
    monkeypatch.setattr(service, "restore", restore)
    monkeypatch.setattr(database, "create_restore_target", create_target)
    monkeypatch.setattr(tools, "_run", native)
    return SimpleNamespace(
        target=target,
        source=source,
        source_settings=source_settings,
        options=options,
        workspace=tmp_path / "workspace",
        calls=calls,
        native_calls=native_calls,
        initial=initial,
        created=created,
        restored=restored,
        native=native,
        create_target=create_target,
    )


def completed(product):
    witness = bridge.BackupWitness()
    bridge.create_backup(
        product.source_settings, product.options, workspace=product.workspace, witness=witness
    )
    assert (
        bridge.restore_backup(product.options, workspace=product.workspace, witness=witness)
        is product.target
    )
    return witness


def test_normal_product_calls_are_original_and_split_by_caller_observation(product):
    witness = bridge.BackupWitness()
    created = bridge.create_backup(
        product.source_settings, product.options, workspace=product.workspace, witness=witness
    )
    assert created == product.created and witness.owned_target is None
    assert tools._run is product.native and database.create_restore_target is product.create_target
    assert product.calls[:2] == [
        ("initialize", (product.options,), {}),
        (
            "create",
            (product.source_settings, product.options),
            {"workspace": product.workspace, "reason": "manual"},
        ),
    ]
    target = bridge.restore_backup(product.options, workspace=product.workspace, witness=witness)
    assert target is product.target and witness.owned_target is target
    assert witness.planned_target == {
        "database": TARGET_NAME,
        "restore_id": TOKEN,
        "marker": identity()["marker"],
    }
    assert witness.source is product.source and witness.outcome_unconfirmed is False
    assert tools._run is product.native and database.create_restore_target is product.create_target
    assert [item["operation"] for item in witness.native_results] == [
        "version",
        "version",
        "dump",
        "toc",
        "version",
        "version",
        "toc",
        "restore",
    ]
    assert [item["pid"] for item in witness.native_results] == list(range(101, 109))
    public = witness.public()
    assert PRIVATE not in json.dumps(public)
    assert "settings" not in public["owned_target"]
    public["native_results"].clear()
    assert len(witness.native_results) == 8


@pytest.mark.parametrize("phase", ["initialize", "create", "restore", "target", "native"])
@pytest.mark.parametrize("kind", [RuntimeError, KeyboardInterrupt])
def test_original_unknown_is_preserved_and_observers_are_restored(
    product, monkeypatch, phase, kind
):
    witness = bridge.BackupWitness()
    if phase in {"restore", "target"}:
        bridge.create_backup(
            product.source_settings, product.options, workspace=product.workspace, witness=witness
        )
    original = kind(PRIVATE)

    def fail(*_, **__):
        if phase == "target":
            assert witness.planned_target == {
                "database": TARGET_NAME,
                "restore_id": TOKEN,
                "marker": identity()["marker"],
            }
        raise original

    module, attribute = (
        (tools, "_run")
        if phase == "native"
        else (database, "create_restore_target")
        if phase == "target"
        else (service, phase)
    )
    monkeypatch.setattr(module, attribute, fail)
    with pytest.raises(kind) as caught:
        if phase in {"restore", "target"}:
            bridge.restore_backup(product.options, workspace=product.workspace, witness=witness)
        else:
            bridge.create_backup(
                product.source_settings,
                product.options,
                workspace=product.workspace,
                witness=witness,
            )
    assert caught.value is original and witness.outcome_unconfirmed is True
    assert getattr(module, attribute) is fail
    assert PRIVATE not in json.dumps(witness.public())
    if phase == "target":
        assert witness.planned_target is not None and witness.owned_target is None


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "not_due"},
        {"retention": "unconfirmed"},
        {"removed_count": True},
        {"backup_id": "A" * 32},
        {"extra": PRIVATE},
    ],
)
def test_bad_create_results_are_not_admitted_or_retried(product, changes):
    product.created.update(changes)
    witness = bridge.BackupWitness()
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.create_backup(
            product.source_settings, product.options, workspace=product.workspace, witness=witness
        )
    assert witness.outcome_unconfirmed and witness.created is None
    before = len(product.calls)
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.create_backup(
            product.source_settings, product.options, workspace=product.workspace, witness=witness
        )
    assert len(product.calls) == before


@pytest.mark.parametrize(
    "changes",
    [
        {"database": SOURCE_NAME},
        {"database_oid": True},
        {"marker": "legacy-owner"},
        {"services_started": True},
        {"target_retained": False},
        {"root_id": "f" * 32},
        {"backup_id": "f" * 32},
        {"restore_id": "f" * 32},
        {"extra": PRIVATE},
        {"completed_at": "2026-10-23T01:00:00Z"},
    ],
)
def test_bad_restore_keeps_actual_target_but_never_allows_cleanup(product, changes):
    product.restored.update(changes)
    witness = bridge.BackupWitness()
    bridge.create_backup(
        product.source_settings, product.options, workspace=product.workspace, witness=witness
    )
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.restore_backup(product.options, workspace=product.workspace, witness=witness)
    assert witness.outcome_unconfirmed and witness.owned_target is product.target
    assert witness.restored is None and witness.planned_target is not None


class ReadSession:
    def __init__(self, target):
        self.target = target
        self.url = make_url(target.settings.require_database_url())
        self.transaction = ("on", "repeatable read")
        self.row = (
            TARGET_NAME,
            202,
            "laicai",
            10,
            "laicai",
            identity()["marker"],
            SYSTEM,
            170011,
            "127.0.0.1",
            15432,
        )
        self.revisions = [bridge.HEAD]
        self.calls = []
        self.protected = 0

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=self.url))

    @property
    @contextmanager
    def no_autoflush(self):
        self.protected += 1
        try:
            yield
        finally:
            self.protected -= 1

    def execute(self, statement):
        assert self.protected == 1
        query = str(statement)
        self.calls.append(query)
        return SimpleNamespace(
            one=lambda: self.transaction if query == bridge.TRANSACTION_SQL else self.row
        )

    def scalars(self, statement):
        assert self.protected == 1
        self.calls.append(str(statement))
        return SimpleNamespace(all=lambda: self.revisions)


def test_actual_product_identity_is_checked_in_existing_readonly_transaction():
    target = owned()
    session = ReadSession(target)
    assert bridge.assert_target(session, target) == identity()
    assert bridge.assert_target(session, target, expected=identity()) == identity()
    assert all(query.strip().startswith("SELECT ") for query in session.calls)
    assert session.protected == 0


@pytest.mark.parametrize(
    "index,value",
    [
        (0, SOURCE_NAME),
        (1, True),
        (1, 999),
        (2, "other"),
        (3, True),
        (4, "other"),
        (5, "laicai-current-worker-restore-owner:" + TOKEN),
        (6, "99"),
        (7, 170010),
        (8, "::1"),
        (9, True),
    ],
)
def test_identity_rejects_actual_database_or_cluster_drift(index, value):
    target = owned()
    session = ReadSession(target)
    row = list(session.row)
    row[index] = value
    session.row = tuple(row)
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.assert_target(session, target)


@pytest.mark.parametrize(
    "changes",
    [
        {"transaction": ("off", "repeatable read")},
        {"transaction": ("on", "read committed")},
        {"revisions": ["0043_security_audit"]},
        {"revisions": [bridge.HEAD, bridge.HEAD]},
    ],
)
def test_readonly_and_exact_current_head_are_required(changes):
    target = owned()
    session = ReadSession(target)
    for key, value in changes.items():
        setattr(session, key, value)
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.assert_target(session, target)


@pytest.mark.parametrize(
    "key,value",
    [
        ("owner_oid", True),
        ("system_identifier", "999"),
        ("oid", 999),
        ("marker", "legacy"),
    ],
)
def test_previously_observed_identity_must_remain_exact(key, value):
    target = owned()
    before = identity()
    before[key] = value
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.assert_target(ReadSession(target), target, expected=before)


@pytest.mark.parametrize("change", ["legacy_marker", "source_name", "wrong_type", "bad_system"])
def test_no_legacy_restore_lease_or_marker_can_be_adopted(change):
    target = owned()
    if change == "legacy_marker":
        target = replace(target, marker="laicai-current-worker-restore-owner:" + TOKEN)
    elif change == "source_name":
        target = replace(target, name=SOURCE_NAME)
    elif change == "wrong_type":
        target = SimpleNamespace(**vars(target))
    else:
        target = replace(
            target, actual_identity=replace(target.actual_identity, system_identifier="0")
        )
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.assert_target(ReadSession(owned()), target)


class CleanupConnection:
    def __init__(self):
        self.admin = ("postgres", "laicai", SYSTEM, 170011, 10)
        self.target = (TARGET_NAME, 202, "laicai", 10, identity()["marker"])
        self.sessions = (0,)
        self.remaining = (0,)
        self.calls = []
        self.closed = False
        self.failure_at = None
        self.failure = RuntimeError(PRIVATE)
        self.close_error = None

    def execute(self, statement, parameters=None):
        query = statement if type(statement) is str else statement.as_string(None)
        self.calls.append((query, parameters))
        if self.failure_at and self.failure_at in query:
            raise self.failure
        if "current_user,(pg_control_system())" in query:
            result = self.admin
        elif "FROM pg_database WHERE datname=%s" in query and "count(*)" not in query:
            result = self.target
        elif "FROM pg_stat_activity" in query:
            result = self.sessions
        else:
            result = self.remaining
        return SimpleNamespace(fetchone=lambda: result)

    def close(self):
        self.calls.append(("CLOSE", None))
        if self.close_error is not None:
            raise self.close_error
        self.closed = True


def test_successful_acceptance_cleanup_checks_cluster_owner_marker_and_zero_sessions(product):
    witness = completed(product)
    connection = CleanupConnection()
    seen = []

    def connect(**kwargs):
        seen.append(kwargs)
        return connection

    result = bridge.cleanup_target(
        settings("postgres"), witness, expected_identity=identity(), verified=True, connect=connect
    )
    assert result == {"status": "removed", **identity()}
    assert witness.cleanup_attempted and connection.closed
    assert seen[0]["dbname"] == "postgres" and seen[0]["autocommit"] is True
    assert any(query == f'DROP DATABASE "{TARGET_NAME}"' for query, _ in connection.calls)
    assert not any("FORCE" in query or "pg_terminate" in query for query, _ in connection.calls)
    assert PRIVATE not in json.dumps(witness.public())


@pytest.mark.parametrize("reason", ["unverified", "original", "witness_unknown"])
def test_original_unknown_or_unverified_acceptance_causes_no_cleanup_io(product, reason):
    witness = completed(product)
    witness.outcome_unconfirmed = reason == "witness_unknown"
    original = KeyboardInterrupt(PRIVATE) if reason == "original" else None
    result = bridge.cleanup_target(
        settings("postgres"),
        witness,
        expected_identity=identity(),
        verified=reason != "unverified",
        primary=original,
        connect=lambda **_: pytest.fail("No DB IO before successful verification"),
    )
    assert result["status"] == "retained" and not witness.cleanup_attempted
    assert witness.owned_target is product.target


@pytest.mark.parametrize(
    "field,value",
    [
        ("admin", ("postgres", "laicai", "wrong-cluster", 170011, 10)),
        ("admin", ("postgres", "other", SYSTEM, 170011, 10)),
        ("target", (TARGET_NAME, True, "laicai", 10, identity()["marker"])),
        ("target", (TARGET_NAME, 202, "laicai", True, identity()["marker"])),
        ("target", (TARGET_NAME, 202, "laicai", 10, "legacy")),
        ("sessions", (1,)),
        ("sessions", (False,)),
    ],
)
def test_bad_cleanup_ownership_or_live_sessions_never_drop(product, field, value):
    witness = completed(product)
    connection = CleanupConnection()
    setattr(connection, field, value)
    with pytest.raises(bridge.PartialBackupRejected) as caught:
        bridge.cleanup_target(
            settings("postgres"),
            witness,
            expected_identity=identity(),
            verified=True,
            connect=lambda **_: connection,
        )
    assert caught.value.code == "PARTIAL_BACKUP_CLEANUP_UNCONFIRMED"
    assert not any(query.startswith("DROP") for query, _ in connection.calls)
    assert witness.outcome_unconfirmed and connection.closed


@pytest.mark.parametrize("phase", ["DROP DATABASE", "remaining", "close"])
def test_ambiguous_drop_or_cleanup_is_not_claimed_removed_or_retried(product, phase):
    witness = completed(product)
    connection = CleanupConnection()
    if phase == "DROP DATABASE":
        connection.failure_at = phase
    elif phase == "remaining":
        connection.remaining = (1,)
    else:
        connection.close_error = OSError(PRIVATE)
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.cleanup_target(
            settings("postgres"),
            witness,
            expected_identity=identity(),
            verified=True,
            connect=lambda **_: connection,
        )
    assert witness.cleanup["status"] == "unconfirmed" and witness.outcome_unconfirmed
    original_cleanup = deepcopy(witness.cleanup)
    assert (
        bridge.cleanup_target(
            settings("postgres"),
            witness,
            expected_identity=identity(),
            verified=True,
            connect=lambda **_: pytest.fail("Unknown cleanup may not retry"),
        )
        == original_cleanup
    )
    assert witness.cleanup == original_cleanup


def test_original_cleanup_interruption_wins_over_secondary_connection_close(product):
    witness = completed(product)
    connection = CleanupConnection()
    original = KeyboardInterrupt(PRIVATE)
    connection.failure_at = "DROP DATABASE"
    connection.failure = original
    connection.close_error = RuntimeError("PRIVATE_SECONDARY")
    with pytest.raises(KeyboardInterrupt) as caught:
        bridge.cleanup_target(
            settings("postgres"),
            witness,
            expected_identity=identity(),
            verified=True,
            connect=lambda **_: connection,
        )
    assert caught.value is original and witness.outcome_unconfirmed


def test_snapshot_only_reuses_current_readonly_catalog_and_never_old_lease_guard(monkeypatch):
    expected = {
        "logical": {"synthetic": True},
        "protection_and_sequences": {
            "schema_revision": bridge.HEAD,
            "table_count": 72,
            "triggers": {"count": 112},
            "sequences": {"count": 13},
        },
    }
    sentinel = object()
    monkeypatch.setattr(
        bridge.catalog, "snapshot", lambda engine: expected if engine is sentinel else None
    )
    assert bridge.snapshot(sentinel) is expected
    expected["protection_and_sequences"]["table_count"] = 66
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.snapshot(sentinel)


@pytest.mark.parametrize(
    "change",
    [
        "retained_database",
        "target_as_source",
        "other_host",
        "other_port",
        "query_override",
        "source_gate",
        "auth_gate",
        "pg_environment",
    ],
)
def test_source_or_environment_cannot_expand_owned_test_scope(product, monkeypatch, change):
    source = product.source_settings
    url = make_url(source.require_database_url())
    if change == "retained_database":
        url = url.set(database="laicai_local_20261020")
    elif change == "target_as_source":
        url = url.set(database=TARGET_NAME)
    elif change == "other_host":
        url = url.set(host="example.invalid")
    elif change == "other_port":
        url = url.set(port=5432)
    elif change == "query_override":
        url = url.set(query={"dbname": "laicai_local_20261020"})
    elif change == "source_gate":
        source = source.model_copy(update={"market_collection_enabled": True})
    elif change == "auth_gate":
        source = source.model_copy(update={"auth_enabled": True})
    else:
        monkeypatch.setenv("PGDATABASE", "laicai_local_20261020")
    source = source.model_copy(
        update={"database_url": SecretStr(url.render_as_string(hide_password=False))}
    )
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.create_backup(
            source, product.options, workspace=product.workspace, witness=bridge.BackupWitness()
        )
    assert product.calls == [] and product.native_calls == []


@pytest.mark.parametrize(
    "change", ["pid", "exit", "output_type", "output_limit", "digest", "version"]
)
def test_invalid_original_toolresult_never_creates_false_backup_success(
    product, monkeypatch, change
):
    value = tools.ToolResult(123, 0, 0, hashlib.sha256(b"").hexdigest(), "17.11")
    changes = {
        "pid": {"pid": True},
        "exit": {"exit_code": True},
        "output_type": {"output_bytes": True},
        "output_limit": {"output_bytes": tools.MAX_VERSION + 1},
        "digest": {"output_sha256": "A" * 64},
        "version": {"version": "17.12"},
    }
    value = replace(value, **changes[change])
    monkeypatch.setattr(tools, "_run", lambda *_, **__: value)
    witness = bridge.BackupWitness()
    with pytest.raises(bridge.PartialBackupRejected) as caught:
        bridge.create_backup(
            product.source_settings, product.options, workspace=product.workspace, witness=witness
        )
    assert caught.value.code == "PARTIAL_BACKUP_NATIVE_RESULT_INVALID"
    assert witness.outcome_unconfirmed and witness.created is None


def test_successful_restore_is_never_retried_on_same_witness(product):
    witness = completed(product)
    original_calls = list(product.calls)
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.restore_backup(product.options, workspace=product.workspace, witness=witness)
    assert product.calls == original_calls and witness.owned_target is product.target


def test_target_captured_before_failed_admission_does_not_break_safe_public_witness(
    product, monkeypatch
):
    witness = bridge.BackupWitness()
    bridge.create_backup(
        product.source_settings, product.options, workspace=product.workspace, witness=witness
    )
    bad_target = object()
    monkeypatch.setattr(database, "create_restore_target", lambda *_, **__: bad_target)
    with pytest.raises(bridge.PartialBackupRejected):
        bridge.restore_backup(product.options, workspace=product.workspace, witness=witness)
    assert witness.owned_target is bad_target and witness.outcome_unconfirmed
    assert witness.public()["owned_target"] is None
