"""Bounded fake-process lifecycle; no executable, SQL, source or Task is run."""

import os
from contextlib import nullcontext
from copy import deepcopy
from types import SimpleNamespace

import pytest
from test_monitor_schema_deployment import (  # noqa: F401
    case,
    definitions,
    fresh,
    legacy,
    running,
    runtime_case,
    snapshots,
)
from test_monitor_static_deployment import complete

from laicai.market import monitor_schema_deployment as schema
from laicai.market import monitor_schema_migration as migration
from laicai.market import monitor_static_deployment as static
from laicai.platform import local_control as control
from laicai.platform import runtime_identity


@pytest.fixture
def stopped(request, monkeypatch):
    r = request.getfixturevalue("legacy")
    review = schema.capture_predecessor(
        r.case.root, r.previous.deployment_id, r.previous.deployment_seal
    )
    complete(r, monkeypatch)
    monkeypatch.delenv("LAICAI_MONITOR_DATABASE_URL")
    monkeypatch.setattr(migration, "StoreLease", lambda root: nullcontext())
    monkeypatch.setattr(migration.host, "verify_offline", lambda bootstrap: None)
    monkeypatch.setattr(runtime_identity, "source_fingerprint", lambda **_: "e" * 64)
    from alembic.script import ScriptDirectory

    monkeypatch.setattr(
        ScriptDirectory,
        "from_config",
        lambda config: SimpleNamespace(get_heads=lambda: [schema.TO]),
    )
    path = control.REPO / "backend/migrations/versions" / schema.MIGRATION_FILE
    path.parent.mkdir(parents=True)
    path.write_text("# TEST approved migration")
    for name in ("pg_dump.exe", "pg_restore.exe"):
        (r.case.binary / name).write_bytes(b"TEST backup executable")
    pg = SimpleNamespace(pid=600, code=259)
    pg.wait = lambda: pg.code
    native = SimpleNamespace(
        identity={
            "pid": 600,
            "parent_pid": os.getpid(),
            "created_at_ticks": 100,
            "image": str(r.case.binary / "postgres.exe"),
        },
        cleanup_confirmed=False,
    )
    native.exit_code = lambda: pg.code
    native.close = lambda: setattr(native, "cleanup_confirmed", True)
    monkeypatch.setattr(control, "NativeProcess", lambda pid: native)
    monkeypatch.setattr(migration.subprocess, "Popen", lambda *args, **kwargs: pg)
    monkeypatch.setattr(
        control,
        "_listeners",
        lambda port: {600} if port == r.case.bootstrap["pg_port"] and pg.code == 259 else set(),
    )
    # Original stopped admission precedes any owned PG in this test.
    pg.code = 0
    original_popen = migration.subprocess.Popen

    def start(*args, **kwargs):
        pg.code = 259
        return original_popen(*args, **kwargs)

    monkeypatch.setattr(migration.subprocess, "Popen", start)
    order = []

    def smart(bootstrap, held, directory):
        assert held is native
        order.append("smart-stop")
        pg.code = 0

    monkeypatch.setattr(migration.host, "smart_stop", smart)
    before, after = snapshots(r.case.bootstrap)
    old_schema, new_schema = definitions()

    def snapshot(raw, bootstrap, revision, directory, phase):
        order.append(phase)
        value = deepcopy(before if phase == "before" else after)
        value["schema_sha256"] = r.case.write(
            directory / (phase + "-schema.json"), old_schema if phase == "before" else new_schema
        )
        return value

    monkeypatch.setattr(migration, "snapshot", snapshot)
    failure = {"label": None}

    def process(args, directory, label, environment, *, stdout=None):
        order.append(label)
        if label == failure["label"]:
            raise ValueError("TEST external failure")
        if label == "backup-dump":
            assert environment["PGPASSWORD"]
            (directory / "before.dump").write_bytes(b"TEST full custom archive")
        elif label == "backup-list":
            stdout.write(b"TEST full archive table of contents")
        elif label == "migration":
            assert (
                "PGPASSWORD" not in environment and environment["LAICAI_DATABASE_URL"] == r.case.raw
            )
        identity = {
            "pid": 700 + len(order),
            "parent_pid": os.getpid(),
            "created_at_ticks": 100 + len(order),
            "image": str(args[0]),
        }
        return {"pid": identity["pid"], "exit_code": 0, "native": identity, "handles_closed": True}

    monkeypatch.setattr(migration, "_process", process)
    return SimpleNamespace(
        original=r, review=review, order=order, failure=failure, pg=pg, native=native
    )


def run(stopped):
    r = stopped.original
    return migration.migrate(
        r.case.root,
        r.previous.deployment_id,
        r.previous.deployment_seal,
        review_id=stopped.review["review_id"],
        review_seal=stopped.review["review_sha256"],
    )


def test_backup_and_toc_precede_single_migration_and_original_smart_stop(stopped):
    result = run(stopped)
    assert stopped.order == [
        "before",
        "backup-dump",
        "backup-list",
        "migration",
        "after",
        "smart-stop",
    ]
    directory = stopped.original.case.root / "schema-migrations" / result["migration_id"]
    receipt = control._read(directory / "migration.json")[0]
    assert receipt["backup"]["restore_tested"] is False
    assert stopped.native.cleanup_confirmed and stopped.pg.code == 0
    assert not (directory / "separate-cleanup.json").exists()


@pytest.mark.parametrize("label", ["backup-dump", "backup-list", "migration"])
def test_unknown_external_outcome_never_retries_or_writes_success(stopped, label):
    stopped.failure["label"] = label
    with pytest.raises(ValueError):
        run(stopped)
    assert stopped.order.count(label) == 1
    if label.startswith("backup"):
        assert "migration" not in stopped.order
    assert stopped.order[-1] == "smart-stop"
    assert stopped.native.cleanup_confirmed and stopped.pg.code == 0
    directory = next((stopped.original.case.root / "schema-migrations").iterdir())
    assert not (directory / "migration.json").exists()
    assert control._read(directory / "intent.json")[0]["status"] == "outcome_unconfirmed"
    assert (
        control._read(directory / "separate-cleanup.json")[0]["original_outcome"] == "unconfirmed"
    )


def test_unconfirmed_predecessor_does_not_start_pg(stopped, monkeypatch):
    monkeypatch.setattr(
        static,
        "normal_predecessor",
        lambda _: (_ for _ in ()).throw(ValueError("TEST unknown stop")),
    )
    monkeypatch.setattr(
        migration.subprocess, "Popen", lambda *a, **k: pytest.fail("must not start PG")
    )
    with pytest.raises(ValueError):
        run(stopped)
    assert not (stopped.original.case.root / "schema-migrations").exists()
