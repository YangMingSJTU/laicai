"""Pure metadata callbacks; no archive, database, CLI, service or browser is run."""

import copy
import hashlib
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_backtest_engine import make_input

from laicai.platform import host_journal_adapters as a
from laicai.platform import host_journal_contract as c
from laicai.platform import local_backup_contract as b
from laicai.research.backtest.engine import report_to_dict, run_backtest
from laicai.research.backtests.routes import _export_csv, public_report

ROOT, BACKUP, RESTORE, PLAN = (f"{index:032x}" for index in range(1, 5))
INSTANCE, RELEASE, RUN = (f"00000000-0000-0000-0000-{index:012x}" for index in range(1, 4))
NOW = datetime(2026, 10, 27, 3, 4, 5, tzinfo=UTC)
PATH = Path("D:/private-product-metadata")


def source():
    return {
        "database_identity": "a" * 64,
        "role_identity": "b" * 64,
        "schema_revision": b.SCHEMA_REVISION,
        "pg_server_version": 170000,
    }


def root():
    return b.RootDescriptor(root_id=ROOT, created_at=NOW).model_dump(mode="json")


def manifest():
    info = {"bytes": 1, "sha256": "c" * 64}
    return b.BackupManifest(
        backup_id=BACKUP,
        root_id=ROOT,
        reason="manual",
        started_at=NOW,
        completed_at=NOW,
        source=source(),
        files={key: info for key in ("database", "application", "configuration", "logical")},
        release={
            "manifest_sha256": "d" * 64,
            "backend_fingerprint": "e" * 64,
            "locks_fingerprint": "f" * 64,
            "frontend_fingerprint": None,
        },
        archive_verification="toc_only",
    ).model_dump(mode="json")


def restored():
    return {
        "contract": "local-backup-restore/v1",
        "status": "restored_verified",
        "root_id": ROOT,
        "restore_id": RESTORE,
        "backup_id": BACKUP,
        "started_at": b.utc_text(NOW),
        "completed_at": b.utc_text(NOW),
        "database": "laicai_test_restore_" + RESTORE,
        "database_oid": 1234,
        "marker": "laicai-local-backup-restore:" + RESTORE,
        "target_retained": True,
        "services_started": False,
        "verification": {
            "verified": True,
            "table_count": 74,
            "protection_count": 123,
            "sequence_count": 15,
            "logical_sha256": "d" * 64,
        },
    }


def plan():
    return {
        "contract": "local-backup-schedule-plan/v2",
        "id": PLAN,
        "root_id": ROOT,
        "backup_root_id": BACKUP,
        "created_at": b.utc_text(NOW),
        "workspace": "D:/private-workspace",
        "python": "D:/private-python/python.exe",
        "source": source(),
        "configured_target": "c" * 64,
        "fingerprint": "d" * 64,
        "secret_sha256": "e" * 64,
        "xml_sha256": "f" * 64,
        "archive_at_planning": None,
        "host_journal_binding": {"state": "disabled", "root": None},
    }


class Reader:
    def __init__(self, *, package=None, receipt=None, schedule=None, state=None):
        self.values = {PATH / "root.json": b.canonical(root())}
        if package is not None:
            self.values[PATH / BACKUP / "manifest.json"] = b.canonical(package)
        if receipt is not None:
            self.values[PATH / (".restore-" + RESTORE) / "result.json"] = b.canonical(receipt)
        if schedule is not None:
            self.values[PATH / "plan.json"] = b.canonical(schedule)
        if state is not None:
            self.values[PATH / state] = b.canonical(
                {"plan_id": PLAN, "confirmed_at": b.utc_text(NOW)}
            )
        self.calls = []

    def __call__(self, path, *, maximum):
        assert maximum == 65536
        self.calls.append(path)
        return self.values[path]


def admit(action, observed):
    assert set(observed) == {
        "object",
        "outcome",
        "reason",
        "source_refs",
        "details",
        "after_version",
    }
    channel = "http" if action == "report.prepare_export" else "cli"
    started = c.Started(
        contract="host-journal-started/v1",
        root_id=ROOT,
        occurrence_id="9" * 32,
        action=action,
        actor={
            "kind": "local_program" if channel == "cli" else "authenticated_single_user",
            "channel": channel,
        },
        object={"kind": "operation_attempt", "id": "9" * 32},
        before_version=None,
        context={
            "api_instance_id": None,
            "schema_revision": None,
            "source_fingerprint": None,
            "access_policy_fingerprint": None,
        },
        occurred_at=NOW,
        recorded_at=NOW,
    )
    finished = c.Finished(
        contract="host-journal-finished/v1",
        root_id=ROOT,
        occurrence_id=started.occurrence_id,
        started_sha256=c.digest(started),
        occurred_at=NOW,
        recorded_at=NOW,
        **observed,
    )
    return c.make_record(started, finished)


def created(*, retention="confirmed"):
    return {
        "status": "created",
        "backup_id": BACKUP,
        "archive_verification": "toc_only",
        "retention": retention,
        "removed_count": 0 if retention == "confirmed" else None,
    }


def backup_call(result, reader, action="backup.create"):
    return a.backup_result(action, result, options=SimpleNamespace(root=PATH), read_private=reader)


@pytest.mark.parametrize("retention", ["confirmed", "unconfirmed"])
def test_created_binds_exact_manifest_and_keeps_independent_retention(retention):
    reader, result = Reader(package=manifest()), created(retention=retention)
    before = copy.deepcopy(result)
    observed = backup_call(result, reader)
    record = admit("backup.create", observed)
    assert record.journal_status == "recorded"
    assert observed["outcome"] == "created"
    assert observed["details"]["retention"] == retention
    raw = reader.values[PATH / BACKUP / "manifest.json"]
    assert observed["source_refs"][0]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert reader.calls == [PATH / "root.json", PATH / BACKUP / "manifest.json", PATH / "root.json"]
    assert result == before


def test_inspect_can_observe_old_schema_and_original_archive_completion():
    package = manifest()
    package["source"]["schema_revision"] = "0049_operation_audit"
    result = {
        "status": "archive_verified",
        "backup_id": BACKUP,
        "archive_verification": "toc_only",
        "completed_at": package["completed_at"],
    }
    observed = backup_call(result, Reader(package=package), "backup.inspect")
    admit("backup.inspect", observed)
    assert observed["details"] == {"kind": "backup_inspected", "archive_verification": "toc_only"}


@pytest.mark.parametrize(
    "action,status",
    [
        ("backup.create", "disabled"),
        ("backup.create", "not_due"),
        ("backup.inspect", "disabled"),
        ("backup.restore", "disabled"),
    ],
)
def test_noop_result_does_not_read_options_or_metadata(action, status):
    observed = a.backup_result(
        action, {"status": status}, options=None, read_private=lambda *_: pytest.fail()
    )
    admit(action, observed)
    assert observed["object"] is None and observed["source_refs"] == []


def test_restore_only_returns_opaque_source_ref_and_exact_public_verification():
    result = restored()
    reader = Reader(receipt=result)
    observed = backup_call(result, reader, "backup.restore")
    admit("backup.restore", observed)
    assert observed["object"] == {
        "kind": "restore",
        "id": RESTORE,
        "backup_id": BACKUP,
        "root_id": ROOT,
    }
    assert reader.calls == [
        PATH / "root.json",
        PATH / (".restore-" + RESTORE) / "result.json",
        PATH / "root.json",
    ]
    public = c.canonical(observed)
    for private in (
        result["database"],
        result["marker"],
        "database_oid",
        "database_identity",
        "role_identity",
        str(PATH),
    ):
        assert private.encode() not in public


@pytest.mark.parametrize("mutation", ["root", "backup", "schema", "extra", "boolbytes"])
def test_creation_rejects_bad_actual_manifest(mutation):
    package = manifest()
    if mutation == "root":
        package["root_id"] = "9" * 32
    elif mutation == "backup":
        package["backup_id"] = "9" * 32
    elif mutation == "schema":
        package["source"]["schema_revision"] = "0049_operation_audit"
    elif mutation == "extra":
        package["password"] = "private"
    else:
        package["files"]["database"]["bytes"] = True
    with pytest.raises(c.HostJournalRejected, match="^HOST_JOURNAL_INVALID$"):
        backup_call(created(), Reader(package=package))


@pytest.mark.parametrize("mutation", ["root", "id", "oid", "count", "logical", "services", "extra"])
def test_restore_rejects_different_or_invalid_original_receipt(mutation):
    original, receipt = restored(), restored()
    if mutation == "root":
        receipt["root_id"] = "8" * 32
    elif mutation == "id":
        receipt["restore_id"] = "8" * 32
    elif mutation == "oid":
        receipt["database_oid"] += 1
    elif mutation == "count":
        receipt["verification"]["table_count"] = 73
    elif mutation == "logical":
        receipt["verification"]["logical_sha256"] = "8" * 64
    elif mutation == "services":
        receipt["services_started"] = True
    else:
        receipt["password"] = "private"
    with pytest.raises(c.HostJournalRejected):
        backup_call(original, Reader(receipt=receipt), "backup.restore")


@pytest.mark.parametrize("field", ["database", "marker"])
def test_restore_rejects_mutually_equal_result_and_receipt_for_wrong_target_id(field):
    result = restored()
    result[field] = result[field].replace(RESTORE, "8" * 32)
    with pytest.raises(c.HostJournalRejected):
        backup_call(result, Reader(receipt=result), "backup.restore")


@pytest.mark.parametrize(
    "action,state",
    [
        ("backup.schedule.plan", None),
        ("backup.schedule.install", "installed.json"),
        ("backup.schedule.remove", "removed.json"),
    ],
)
def test_schedule_hashes_only_safe_projection_or_actual_state_receipt(action, state):
    reader = Reader(schedule=plan(), state=state)
    status = {
        "backup.schedule.plan": "planned",
        "backup.schedule.install": "installed",
        "backup.schedule.remove": "removed",
    }[action]
    observed = a.schedule_result(
        action, {"status": status, "plan_id": PLAN}, plan_root=PATH, read_private=reader
    )
    admit(action, observed)
    assert reader.calls[0] == reader.calls[-1] == PATH / "root.json"
    assert set(reader.calls) <= {
        PATH / "root.json",
        PATH / "plan.json",
        PATH / state if state else PATH / "plan.json",
    }
    public = c.canonical(observed)
    for private in (
        plan()["workspace"],
        plan()["python"],
        "secret_sha256",
        "xml_sha256",
        "database_identity",
        "role_identity",
        "e" * 64,
        "f" * 64,
    ):
        assert private.encode() not in public
    if state is None:
        assert observed["source_refs"] == []
        assert observed["after_version"]["sha256"] == c.digest(
            observed["details"]["safe_projection"]
        )
        assert (
            observed["after_version"]["sha256"]
            != hashlib.sha256(reader.values[PATH / "plan.json"]).hexdigest()
        )
    else:
        assert observed["details"] is None
        assert (
            observed["source_refs"][0]["sha256"]
            == hashlib.sha256(reader.values[PATH / state]).hexdigest()
        )
        assert "native_changed" not in public.decode()


def test_disabled_schedule_reads_nothing():
    observed = a.schedule_result(
        "backup.schedule.plan",
        {"status": "disabled"},
        plan_root=None,
        read_private=lambda *_: pytest.fail(),
    )
    admit("backup.schedule.plan", observed)


@pytest.mark.parametrize(
    "field",
    [
        "id",
        "root_id",
        "backup_root_id",
        "contract",
        "source",
        "workspace",
        "secret_sha256",
        "extra",
    ],
)
def test_schedule_rejects_detached_or_invalid_plan_metadata(field):
    value = plan()
    value[field] = {
        "source": {**source(), "extra": 1},
        "workspace": "../private",
        "extra": "private",
    }.get(field, "wrong")
    reader = Reader(schedule=value)
    with pytest.raises(c.HostJournalRejected):
        a.schedule_result(
            "backup.schedule.plan",
            {"status": "planned", "plan_id": PLAN},
            plan_root=PATH,
            read_private=reader,
        )


def test_schedule_rejects_receipt_from_other_plan():
    reader = Reader(schedule=plan(), state="installed.json")
    reader.values[PATH / "installed.json"] = b.canonical(
        {"plan_id": "8" * 32, "confirmed_at": b.utc_text(NOW)}
    )
    with pytest.raises(c.HostJournalRejected):
        a.schedule_result(
            "backup.schedule.install",
            {"status": "installed", "plan_id": PLAN},
            plan_root=PATH,
            read_private=reader,
        )


@pytest.mark.parametrize(
    "raw",
    [
        b"{}\n",
        b'{"a":1,"a":2}',
        b'{"a":1.1}',
        b'{"a":NaN}',
        b"\xff",
        b" " * 65537,
        b"",
        "not-bytes",
    ],
    ids=["newline", "duplicate", "float", "nan", "encoding", "oversize", "empty", "type"],
)
def test_private_json_requires_bounded_canonical_originals(raw):
    reader = Reader(package=manifest())
    reader.values[PATH / BACKUP / "manifest.json"] = raw
    with pytest.raises(c.HostJournalRejected):
        backup_call(created(), reader)


@pytest.mark.parametrize("kind", ["backup", "schedule"])
def test_root_descriptor_cannot_change_between_metadata_reads(kind):
    reader = Reader(package=manifest(), schedule=plan())

    def read(path, *, maximum):
        raw = reader(path, maximum=maximum)
        if len(reader.calls) > 1 and path.name == "root.json":
            return b.canonical({**root(), "root_id": "8" * 32})
        return raw

    with pytest.raises(c.HostJournalRejected):
        if kind == "backup":
            backup_call(created(), read)
        else:
            a.schedule_result(
                "backup.schedule.plan",
                {"status": "planned", "plan_id": PLAN},
                plan_root=PATH,
                read_private=read,
            )


def test_reader_failure_retains_own_cleanup_unknown_without_private_message():
    class Failure(Exception):
        cleanup_confirmed = False

    def read(*_args, **_kwargs):
        raise Failure("private-path-or-credential")

    with pytest.raises(c.HostJournalRejected) as captured:
        backup_call(created(), read)
    assert captured.value.cleanup_confirmed is False
    assert str(captured.value) == "HOST_JOURNAL_INVALID"
    assert captured.value.__cause__ is None


def test_primary_interrupt_is_preserved():
    primary = KeyboardInterrupt()

    def read(*_args, **_kwargs):
        raise primary

    with pytest.raises(KeyboardInterrupt) as captured:
        backup_call(created(), read)
    assert captured.value is primary


@pytest.fixture(scope="module")
def report():
    spec = make_input()
    result = run_backtest(spec, fixture_evaluator=lambda *_: None)
    return public_report(
        SimpleNamespace(
            id="a" * 64,
            run_id=RUN,
            created_at=spec.end_at,
            payload={
                "kind": "historical_backtest",
                "data_mode": "fixture",
                "release_id": RELEASE,
                "dataset_id": "b" * 64,
                "environment": {},
                "strategy_config": {},
                "result": report_to_dict(result),
            },
        )
    )


@pytest.mark.parametrize("format", ["json", "csv"])
def test_export_binds_actual_response_bytes_not_download_completion(report, format):
    body = (
        json.dumps(report, ensure_ascii=False, allow_nan=False)
        if format == "json"
        else _export_csv(report)
    ).encode()
    before = copy.deepcopy(report)
    observed = a.export_result(report, body=body, format=format)
    admit("report.prepare_export", observed)
    assert observed["details"] == {
        "kind": "report_prepared",
        "format": format,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
    }
    assert observed["source_refs"] == [] and observed["outcome"] == "prepared"
    assert report == before
    if format == "csv":
        assert body.startswith(b"\xef\xbb\xbf")


@pytest.mark.parametrize(
    "mutation", ["missing_bom", "different", "empty", "string", "extra", "raw", "identity", "nan"]
)
def test_export_rejects_missing_body_or_source_mismatch(report, mutation):
    result = copy.deepcopy(report)
    body = _export_csv(result).encode()
    if mutation == "missing_bom":
        body = body[3:]
    elif mutation == "different":
        body += b"\n"
    elif mutation == "empty":
        body = b""
    elif mutation == "string":
        body = body.decode()
    elif mutation == "extra":
        result["password"] = "private"
    elif mutation == "raw":
        result["result"]["source_hash"] = "c" * 64
    elif mutation == "identity":
        result["run_id"] = "not-uuid"
    else:
        result["result"]["nan"] = float("nan")
        body = b"invalid"
    with pytest.raises(c.HostJournalRejected):
        a.export_result(result, body=body, format="csv")


@pytest.mark.parametrize(
    "action,result",
    [
        ("backup.run", created()),
        ("backup.restore", created()),
        ("backup.create", {"status": "unconfirmed", "reason_code": "secret"}),
        ("backup.inspect", {"status": "not_due"}),
    ],
)
def test_invalid_action_status_does_not_read_metadata(action, result):
    reader = Reader()
    with pytest.raises(c.HostJournalRejected):
        backup_call(result, reader, action)
    assert reader.calls == []
