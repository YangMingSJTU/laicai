"""Project already admitted results after their original resource scopes have closed.

These adapters do not authorize or repeat an operation. Private metadata is read only
through the owned bounded reader; only the fixed projection returned here is public.
"""

import hashlib
import json
import re
from functools import wraps
from pathlib import Path

from laicai.platform import host_journal_contract as c
from laicai.platform import local_backup_contract as backup

_ID = re.compile(r"[0-9a-f]{32}\Z")
_HASH = re.compile(r"[0-9a-f]{64}\Z")
_PLAN_KEYS = {
    "contract",
    "id",
    "created_at",
    "root_id",
    "backup_root_id",
    "workspace",
    "python",
    "source",
    "configured_target",
    "fingerprint",
    "secret_sha256",
    "xml_sha256",
    "archive_at_planning",
    "host_journal_binding",
}


def _closed(function):
    @wraps(function)
    def call(*args, **kwargs):
        try:
            return function(*args, **kwargs)
        except Exception as error:
            rejected = c.HostJournalRejected()
            if getattr(error, "cleanup_confirmed", True) is not True:
                rejected.cleanup_confirmed = False
            raise rejected from None

    return call


def _identity(value):
    c.require(type(value) is str and _ID.fullmatch(value) is not None)
    return value


def _hash(value):
    c.require(type(value) is str and _HASH.fullmatch(value) is not None)
    return value


def _path(value):
    c.require(isinstance(value, (str, Path)))
    value = Path(value)
    c.require(value.is_absolute() and ".." not in value.parts)
    c.require(not any(char in str(value) for char in '\r\n\0"'))
    return value


def _json(raw):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            c.require(key not in result)
            result[key] = value
        return result

    def invalid(_value):
        raise c.HostJournalRejected()

    c.require(type(raw) is bytes and 0 < len(raw) <= c.MAX_FILE_BYTES)
    value = json.loads(
        raw.decode("utf-8", errors="strict"),
        object_pairs_hook=unique,
        parse_float=invalid,
        parse_constant=invalid,
    )
    c.require(backup.canonical(value) == raw)
    return value


def _reader(value):
    if value is None:
        from laicai.platform.host_journal_files import read_private_file

        return read_private_file
    c.require(callable(value))
    return value


def _read(reader, path, model=None):
    raw = reader(path, maximum=c.MAX_FILE_BYTES)
    value = _json(raw)
    if model is not None:
        value = model.model_validate(value)
        c.require(backup.canonical(value) == raw)
    return raw, value


def _root(reader, path):
    return _read(reader, path / "root.json", backup.RootDescriptor)


def _same_root(reader, path, raw):
    actual, _ = _root(reader, path)
    c.require(actual == raw)


def _reference(kind, identity, raw):
    return c.SourceRef(
        kind=kind,
        id=identity,
        sha256=hashlib.sha256(raw).hexdigest(),
        bytes=len(raw),
    ).model_dump(mode="json")


def _version(reference):
    return {key: reference[key] for key in ("kind", "id", "sha256")}


def _observed(object, outcome, *, after_version=None, source_refs=None, details=None):
    return {
        "object": object,
        "outcome": outcome,
        "reason": {"disabled": "SOURCE_DISABLED", "not_due": "SOURCE_NOT_DUE"}.get(
            outcome, "SOURCE_RESULT_OBSERVED"
        ),
        "source_refs": [] if source_refs is None else source_refs,
        "details": details,
        "after_version": after_version,
    }


@_closed
def backup_result(action, result, *, options, read_private=None):
    """Bind an original local-backup CLI public result to bounded metadata only."""
    from laicai.platform.local_backup_cli import _public

    allowed = {
        "backup.create": {"created", "not_due", "disabled"},
        "backup.inspect": {"archive_verified", "disabled"},
        "backup.restore": {"restored_verified", "disabled"},
    }
    c.require(type(action) is str and action in allowed)
    _public(result)
    status = result["status"]
    c.require(status in allowed[action])
    if status in {"disabled", "not_due"}:
        return _observed(None, status)
    path, reader = _path(options.root), _reader(read_private)
    root_raw, root = _root(reader, path)
    if status == "restored_verified":
        identity = _identity(result["restore_id"])
        raw, receipt = _read(reader, path / (".restore-" + identity) / "result.json")
        _public(receipt)
        c.require(backup.canonical(receipt) == backup.canonical(result))
        c.require(receipt["root_id"] == root.root_id)
        c.require(
            receipt["database"]
            in {"laicai_test_restore_" + identity, "laicai_restored_" + identity}
        )
        c.require(receipt["marker"] == "laicai-local-backup-restore:" + identity)
        reference = _reference("restore_receipt", identity, raw)
        object = c.RestoreObject(
            kind="restore",
            id=identity,
            backup_id=receipt["backup_id"],
            root_id=root.root_id,
        ).model_dump(mode="json")
        details = c.RestoreDetails(
            kind="restore_verified",
            target_retained=True,
            services_started=False,
            verification=receipt["verification"],
        ).model_dump(mode="json")
    else:
        identity = _identity(result["backup_id"])
        raw, manifest = _read(reader, path / identity / "manifest.json", backup.BackupManifest)
        c.require(manifest.root_id == root.root_id and manifest.backup_id == identity)
        if status == "created":
            c.require(manifest.source.schema_revision == backup.SCHEMA_REVISION)
            details = c.BackupCreatedDetails(
                kind="backup_created",
                archive_verification="toc_only",
                retention=result["retention"],
                removed_count=result["removed_count"],
            ).model_dump(mode="json")
        else:
            c.require(backup.utc_text(manifest.completed_at) == result["completed_at"])
            details = c.BackupInspectedDetails(
                kind="backup_inspected",
                archive_verification="toc_only",
            ).model_dump(mode="json")
        reference = _reference("archive_manifest", identity, raw)
        object = c.ArchiveObject(
            kind="backup_archive",
            id=identity,
            root_id=root.root_id,
        ).model_dump(mode="json")
    _same_root(reader, path, root_raw)
    return _observed(
        object,
        status,
        after_version=_version(reference),
        source_refs=[reference],
        details=details,
    )


def _plan(value, root, identity):
    c.require(type(value) is dict and set(value) == _PLAN_KEYS)
    c.require(value["contract"] == "local-backup-schedule-plan/v2")
    c.require(value["id"] == identity and value["root_id"] == root.root_id)
    _identity(value["id"])
    _identity(value["backup_root_id"])
    for key in ("configured_target", "fingerprint", "secret_sha256", "xml_sha256"):
        _hash(value[key])
    for key in ("workspace", "python"):
        _path(value[key])
    _journal_binding(value["host_journal_binding"])
    c.require(backup.utc_text(value["created_at"]) == value["created_at"])
    source = backup.SourceInfo.model_validate(value["source"])
    archive = value["archive_at_planning"]
    if archive is not None:
        c.require(type(archive) is dict and set(archive) == {"id", "completed_at", "verification"})
        _identity(archive["id"])
        c.require(archive["verification"] == "toc_only")
        c.require(backup.utc_text(archive["completed_at"]) == archive["completed_at"])
        c.require(
            backup.utc_clock(archive["completed_at"]) <= backup.utc_clock(value["created_at"])
        )
    return c.SafePlanProjection(
        plan_id=identity,
        backup_root_id=value["backup_root_id"],
        schema_revision=source.schema_revision,
        workspace_fingerprint=value["fingerprint"],
        configured_target_fingerprint=value["configured_target"],
    ).model_dump(mode="json")


def _journal_binding(value):
    # This validator is pure; it opens neither COM, DPAPI nor a native process.
    from laicai.platform.backup_schedule_windows import _journal_binding as validate

    admitted = validate(value)
    c.require(value == admitted)
    return admitted


def _run_process(value):
    """Validate the original private identity shape without opening a process."""
    c.require(
        type(value) is dict and set(value) == {"pid", "parent_pid", "image", "created_at_ticks"}
    )
    for name, minimum in (("pid", 1), ("parent_pid", 0)):
        c.require(type(value[name]) is int and minimum <= value[name] < 2**32)
    c.require(type(value["image"]) is str)
    _path(value["image"])
    ticks = value["created_at_ticks"]
    c.require(type(ticks) is str and ticks.isascii() and ticks.isdecimal())
    c.require(1 <= len(ticks) <= 20 and str(int(ticks)) == ticks and 0 < int(ticks) < 2**64)


@_closed
def schedule_run_result(result, *, plan_root, journal_binding, read_private=None):
    """Read one completed run's metadata; never run a task or inspect an archive."""
    c.require(type(result) is dict and set(result) == {"status", "plan_id", "run_id"})
    status = result["status"]
    c.require(type(status) is str and status in {"created", "not_due", "rejected", "unconfirmed"})
    identity, plan_id = _identity(result["run_id"]), _identity(result["plan_id"])
    binding = _journal_binding(journal_binding)
    c.require(binding["state"] == "configured")
    path, reader = _path(plan_root), _reader(read_private)
    root_raw, root = _root(reader, path)
    plan_raw, plan = _read(reader, path / "plan.json")
    _plan(plan, root, plan_id)
    c.require(plan["host_journal_binding"] == binding)
    directory = path / ("run-" + identity)
    started_raw, started = _read(reader, directory / "started.json")
    c.require(
        type(started) is dict
        and set(started) == {"contract", "plan_id", "id", "started_at", "process"}
    )
    c.require(started["contract"] == "local-backup-schedule-run/v1")
    c.require(started["plan_id"] == plan_id and started["id"] == identity)
    c.require(backup.utc_text(started["started_at"]) == started["started_at"])
    _run_process(started["process"])
    receipt_raw, receipt = _read(reader, directory / "result.json")
    c.require(type(receipt) is dict and set(receipt) == {"run", "archive"})
    run = receipt["run"]
    c.require(
        type(run) is dict
        and set(run) == {"id", "started_at", "finished_at", "status", "reason_code", "backup_id"}
    )
    c.require(run["id"] == identity and run["started_at"] == started["started_at"])
    c.require(type(run["status"]) is str and run["status"] == status)
    c.require(
        run["reason_code"]
        == {
            "created": None,
            "not_due": None,
            "rejected": "SCHEDULE_RUN_REJECTED",
            "unconfirmed": "SCHEDULE_OUTCOME_UNCONFIRMED",
        }[status]
    )
    c.require(backup.utc_text(run["finished_at"]) == run["finished_at"])
    archive = receipt["archive"]
    if archive is not None:
        c.require(type(archive) is dict and set(archive) == {"id", "completed_at", "verification"})
        _identity(archive["id"])
        c.require(backup.utc_text(archive["completed_at"]) == archive["completed_at"])
    if status == "created":
        c.require(archive is not None and _identity(run["backup_id"]) == archive["id"])
    else:
        c.require(run["backup_id"] is None)
    details = c.ScheduleRunDetails(
        kind="schedule_run_observed",
        status=status,
        started_at=run["started_at"],
        finished_at=run["finished_at"],
        archive=archive,
    )
    refs = [
        _reference("schedule_run_started", identity, started_raw),
        _reference("schedule_run_result", identity, receipt_raw),
    ]
    # Reopen every original member and the root descriptor before exposing facts.
    for original, raw in (
        (path / "plan.json", plan_raw),
        (directory / "started.json", started_raw),
        (directory / "result.json", receipt_raw),
    ):
        actual, _ = _read(reader, original)
        c.require(actual == raw)
    _same_root(reader, path, root_raw)
    observed = _observed(
        c.ScheduleRunObject(kind="backup_schedule_run", id=identity, plan_id=plan_id).model_dump(
            mode="json"
        ),
        status,
        after_version=_version(refs[1]),
        source_refs=refs,
        details=details.model_dump(mode="json"),
    )
    observed["reason"] = {
        "created": "SOURCE_RESULT_OBSERVED",
        "not_due": "SOURCE_NOT_DUE",
        "rejected": "SOURCE_REJECTED",
        "unconfirmed": "SOURCE_OUTCOME_UNCONFIRMED",
    }[status]
    return observed


@_closed
def schedule_result(action, result, *, plan_root, read_private=None):
    """Observe plan/confirmed state; never claim a fresh Task Scheduler mutation."""
    allowed = {
        "backup.schedule.plan": "planned",
        "backup.schedule.install": "installed",
        "backup.schedule.remove": "removed",
    }
    c.require(type(action) is str and action in allowed and type(result) is dict)
    if action == "backup.schedule.plan" and result == {"status": "disabled"}:
        return _observed(None, "disabled")
    c.require(set(result) == {"status", "plan_id"} and result["status"] == allowed[action])
    identity = _identity(result["plan_id"])
    path, reader = _path(plan_root), _reader(read_private)
    root_raw, root = _root(reader, path)
    _, plan = _read(reader, path / "plan.json")
    projection = _plan(plan, root, identity)
    object = c.PlanObject(kind="backup_plan", id=identity).model_dump(mode="json")
    refs, details = [], None
    if result["status"] == "planned":
        after = c.VersionRef(
            kind="schedule_safe_projection",
            id=identity,
            sha256=c.digest(projection),
        ).model_dump(mode="json")
        details = c.PlanDetails(
            kind="schedule_planned",
            safe_projection=projection,
        ).model_dump(mode="json")
    else:
        verb = "install" if result["status"] == "installed" else "remove"
        filename = "installed.json" if verb == "install" else "removed.json"
        raw, receipt = _read(reader, path / filename)
        c.require(type(receipt) is dict and set(receipt) == {"plan_id", "confirmed_at"})
        c.require(receipt["plan_id"] == identity)
        c.require(backup.utc_text(receipt["confirmed_at"]) == receipt["confirmed_at"])
        c.require(backup.utc_clock(receipt["confirmed_at"]) >= backup.utc_clock(plan["created_at"]))
        reference = _reference("schedule_" + verb + "_receipt", identity, raw)
        refs, after = [reference], _version(reference)
    _same_root(reader, path, root_raw)
    return _observed(
        object,
        result["status"],
        after_version=after,
        source_refs=refs,
        details=details,
    )


@_closed
def export_result(result, *, body: bytes, format):
    """Project an _export_report-admitted result and the exact constructed body.

    Original permission/source admission and owned pool cleanup must precede this
    call. Prepared response bytes do not prove a browser or operating-system save.
    """
    from laicai.research.backtests.routes import EXPORT_RAW_KEYS, _export_csv

    required = {
        "id",
        "run_id",
        "created_at",
        "kind",
        "data_mode",
        "release_id",
        "dataset_id",
        "environment",
        "strategy_config",
        "result",
    }
    optional = {"replaces_report_id", "revision_reason", "dataset_basis"}
    c.require(type(result) is dict and required <= set(result) <= required | optional)
    c.require(
        result["kind"] == "historical_backtest" and result["data_mode"] in {"fixture", "real"}
    )
    c.require(backup.utc_text(result["created_at"]) == result["created_at"])
    _hash(result["dataset_id"])
    object = c.ReportObject(
        kind="backtest_report",
        id=result["id"],
        run_id=result["run_id"],
        release_id=result["release_id"],
    ).model_dump(mode="json")

    def source_free(value):
        if type(value) is dict:
            c.require(not EXPORT_RAW_KEYS.intersection(value))
            for item in value.values():
                source_free(item)
        elif type(value) is list:
            for item in value:
                source_free(item)

    source_free(result)
    c.require(
        type(body) is bytes and len(body) > 0 and type(format) is str and format in {"json", "csv"}
    )
    expected = (
        json.dumps(result, ensure_ascii=False, allow_nan=False)
        if format == "json"
        else _export_csv(result)
    ).encode("utf-8")
    c.require(body == expected)
    details = c.ReportPreparedDetails(
        kind="report_prepared",
        format=format,
        bytes=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    ).model_dump(mode="json")
    return _observed(
        object,
        "prepared",
        details=details,
        after_version={"kind": "backtest_report", "id": object["id"], "sha256": object["id"]},
    )
