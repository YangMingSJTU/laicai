"""Explicit current-user backup plans. GET never decrypts, backs up or installs.

Plan files use a separate private owned root. Unknown commands and runs remain
on disk; removing a task neither removes archives nor stops a running backup.
"""

import hashlib
import json
import os
import sys
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

from laicai.platform import local_backup_database as database
from laicai.platform import local_backup_files as files
from laicai.platform import local_backup_service as backup
from laicai.platform.local_backup_contract import SourceInfo, canonical, utc_clock, utc_text

CONTRACT = "local-backup-schedule-status/v2"
PLAN_CONTRACT = "local-backup-schedule-plan/v2"
RUN_CONTRACT = "local-backup-schedule-run/v1"
MAX_RUNS = 2000
PLAN_KEYS = {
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


class BackupScheduleError(ValueError):
    def __init__(self, code="SCHEDULE_OUTCOME_UNCONFIRMED"):
        self.code = (
            code
            if type(code) is str
            and code
            in {
                "SCHEDULE_INVALID",
                "SCHEDULE_UNAVAILABLE",
                "SCHEDULE_UNSUPPORTED",
                "SCHEDULE_TARGET_CHANGED",
                "SCHEDULE_RUN_REJECTED",
                "SCHEDULE_OUTCOME_UNCONFIRMED",
            }
            else "SCHEDULE_OUTCOME_UNCONFIRMED"
        )
        super().__init__(self.code)


def _reject(code="SCHEDULE_INVALID"):
    raise BackupScheduleError(code) from None


def now():
    return datetime.now(UTC)


def _id(value):
    if (
        type(value) is not str
        or len(value) != 32
        or any(c not in "0123456789abcdef" for c in value)
    ):
        _reject()
    return value


def _hash(value):
    if (
        type(value) is not str
        or len(value) != 64
        or any(c not in "0123456789abcdef" for c in value)
    ):
        _reject()
    return value


def _process_record(value):
    if type(value) is not dict or set(value) != {"pid", "parent_pid", "image", "created_at_ticks"}:
        _reject()
    for key, minimum in (("pid", 1), ("parent_pid", 0)):
        if type(value[key]) is not int or not minimum <= value[key] < 2**32:
            _reject()
    ticks = value["created_at_ticks"]
    if (
        type(ticks) is not str
        or not ticks.isascii()
        or not ticks.isdecimal()
        or not 1 <= len(ticks) <= 20
        or str(int(ticks)) != ticks
        or not 0 < int(ticks) < 2**64
    ):
        _reject()
    _path(value["image"])
    return value


def _process():
    from laicai.platform.local_control import NativeProcess

    with NativeProcess(os.getpid()) as handle:
        value = dict(handle.identity)
        value["created_at_ticks"] = str(value["created_at_ticks"])
        return _process_record(value)


def _process_alive(record):
    _process_record(record)
    try:
        from laicai.platform.local_control import NativeProcess

        with NativeProcess(record["pid"]) as handle:
            value = dict(handle.identity)
            value["created_at_ticks"] = str(value["created_at_ticks"])
            return value == record and handle.exit_code() == 259
    except Exception:
        return False


def _path(value):
    if not isinstance(value, (str, Path)):
        _reject()
    p = Path(value)
    if not p.is_absolute() or ".." in p.parts or any(c in str(p) for c in '\r\n\0"'):
        _reject()
    return p


def _native():
    if os.name != "nt":
        _reject("SCHEDULE_UNSUPPORTED")
    from laicai.platform import backup_schedule_windows

    return backup_schedule_windows


def _root(path, *, create=False):
    return files.open_root(_path(path), create=create, now=now())


def _read(root, name, *, maximum=32768):
    files.check_root(root)
    raw = files._read(root.path / name, maximum=maximum)
    files.check_root(root)
    return raw


def _json(root, name):
    raw = _read(root, name)
    value = json.loads(raw)
    if canonical(value) != raw:
        _reject()
    return value


def _write(root, name, value):
    files._writable(root)
    files._write(root.path / name, value)
    files.check_root(root)


def _write_raw(root, name, raw):
    files._writable(root)
    if type(raw) is not bytes or not 0 < len(raw) <= 32768:
        _reject()
    descriptor = os.open(root.path / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with backup._closing(os.fdopen(descriptor, "wb")) as stream:
        if stream.write(raw) != len(raw):
            _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
        stream.flush()
        os.fsync(stream.fileno())
    files._inspect(root.path / name)
    files.check_root(root)


def configured_target(settings):
    # This is configured-target matching, never actual database/OID evidence.
    target = database._target(settings)
    return hashlib.sha256(
        canonical(
            {
                "host": target.host,
                "port": target.port,
                "database": target.database,
                "user": target.username,
            }
        )
    ).hexdigest()


def fingerprint(workspace):
    workspace = _path(workspace)
    candidates = []
    for directory, suffix in (
        ("backend/src", ".py"),
        ("backend/migrations", ".py"),
        ("frontend/dist", None),
    ):
        base = workspace / directory
        if not base.is_dir() or base.is_symlink() or base.is_junction():
            _reject()
        candidates.extend(
            p for p in base.rglob("*") if p.is_file() and (suffix is None or p.suffix == suffix)
        )
    candidates.extend(
        workspace / name
        for name in (
            "backend/pyproject.toml",
            "backend/uv.lock",
            "frontend/package.json",
            "frontend/package-lock.json",
        )
    )
    if not 10 <= len(candidates) <= 5000:
        _reject()
    entries, total = {}, 0
    for path in sorted(candidates):
        before = path.stat(follow_symlinks=False)
        if (
            path.is_symlink()
            or path.is_junction()
            or before.st_nlink != 1
            or not 0 < before.st_size <= 8 * 1024 * 1024
        ):
            _reject()
        raw = path.read_bytes()
        after = path.stat(follow_symlinks=False)
        if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_dev,
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ) or len(raw) != before.st_size:
            _reject()
        total += len(raw)
        if total > 128 * 1024 * 1024:
            _reject()
        entries[path.relative_to(workspace).as_posix()] = hashlib.sha256(raw).hexdigest()
    return hashlib.sha256(canonical(entries)).hexdigest()


def _load(root):
    value = _json(root, "plan.json")
    if type(value) is not dict or set(value) != PLAN_KEYS or value["contract"] != PLAN_CONTRACT:
        _reject()
    _id(value["id"])
    _id(value["backup_root_id"])
    if value["root_id"] != root.descriptor.root_id:
        _reject()
    if utc_clock(value["created_at"]) > now():
        _reject()
    for name in ("configured_target", "fingerprint", "secret_sha256", "xml_sha256"):
        _hash(value[name])
    _path(value["workspace"])
    _path(value["python"])
    SourceInfo.model_validate(value["source"])
    archive = value["archive_at_planning"]
    if archive is not None:
        if (
            type(archive) is not dict
            or set(archive) != {"id", "completed_at", "verification"}
            or archive["verification"] != "toc_only"
            or utc_clock(archive["completed_at"]) > utc_clock(value["created_at"])
        ):
            _reject()
        _id(archive["id"])
    xml = _read(root, "task.xml").decode("utf-8")
    if hashlib.sha256(xml.encode()).hexdigest() != value["xml_sha256"]:
        _reject()
    from laicai.platform.backup_schedule_windows import _journal_binding, normalize_task_xml

    task = normalize_task_xml(xml)
    binding = _journal_binding(value["host_journal_binding"])
    if (
        task["plan_id"] != value["id"]
        or Path(task["plan_root"]) != root.path
        or Path(task["workspace"]) != Path(value["workspace"])
        or Path(task["python_path"]) != Path(value["python"])
        or task["sid"] != _native().current_sid()
        or task["host_journal_binding"] != binding
    ):
        _reject()
    return value, xml


def _name(plan):
    return "\\LaicaiBackup_" + _id(plan["id"])


def _settings_payload(settings):
    values = {key: field.default for key, field in type(settings).model_fields.items()}
    # Scheduled backups don't start API auth, providers, monitors or restore.
    for key in (
        "db_connect_timeout",
        "market_collection_enabled",
        "fund_distributions_enabled",
        "fund_profiles_enabled",
        "fund_cash_sources_enabled",
        "stock_profiles_enabled",
        "stock_daily_display_enabled",
        "stock_cash_evidence_enabled",
        "stock_share_evidence_enabled",
        "incident_monitor_enabled",
    ):
        values[key] = getattr(settings, key)
    values["database_url"] = settings.require_database_url()
    values["static_dir"] = None
    values["backup_schedule_root"] = None
    return values


def prepare_host_journal_binding(settings, *, archive_root, plan_root, workspace):
    """Freeze only a safe pointer; bad audit configuration cannot reject a plan."""
    try:
        selected = settings.host_journal_root
        if selected is None:
            return {"state": "disabled", "root": None}
        from laicai.platform.backup_schedule_windows import _journal_binding
        from laicai.platform.host_journal import placement

        binding = _journal_binding({"state": "configured", "root": str(selected)})
        path = Path(binding["root"])
        placement(path, forbidden_roots=(archive_root, plan_root, settings.static_dir))
        if workspace.is_relative_to(path) or (
            path.is_relative_to(workspace) and not path.is_relative_to(workspace / ".local")
        ):
            raise ValueError
        return binding
    except Exception:
        return {"state": "unconfirmed", "root": None}


def plan(settings, options, *, plan_root, workspace):
    if options.enabled is not True:
        return {"status": "disabled"}
    native = _native()
    backup._options(options)
    workspace = _path(workspace).resolve()
    target_hash = configured_target(settings)
    code = fingerprint(workspace)
    archive_root = _root(options.root)
    with files.locked(archive_root):
        if files.has_unconfirmed(archive_root):
            _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
        archives = files.list_archives(archive_root)
        with database.source_snapshot(settings, deadline=time.monotonic() + 120) as source:
            actual = source.source
            if any(item.source.database_identity != actual.database_identity for item in archives):
                _reject("SCHEDULE_TARGET_CHANGED")
    created = now()
    previous_archive = None
    if archives:
        latest = max(archives, key=lambda item: (item.completed_at, item.backup_id))
        if latest.completed_at > created:
            _reject()
        previous_archive = {
            "id": latest.backup_id,
            "completed_at": utc_text(latest.completed_at),
            "verification": "toc_only",
        }
    local = created.astimezone(timedelta_timezone())
    boundary = local.replace(hour=3, minute=0, second=0, microsecond=0)
    if boundary <= local:
        boundary += timedelta(days=1)
    identity = uuid4().hex
    python = _path(sys.executable).resolve()
    windowless = python.with_name("pythonw.exe")
    if os.name == "nt" and windowless.is_file():
        python = windowless
    binding = prepare_host_journal_binding(
        settings, archive_root=archive_root.path, plan_root=_path(plan_root), workspace=workspace
    )
    xml = native.task_xml(
        identity,
        native.current_sid(),
        python,
        workspace,
        _path(plan_root),
        boundary.isoformat(),
        host_journal_binding=binding,
    )
    secret = native.protect(
        canonical(
            {
                "contract": PLAN_CONTRACT,
                "plan_id": identity,
                "settings": _settings_payload(settings),
                "backup_root": str(options.root),
                "pg_bin_dir": str(options.pg_bin_dir),
            }
        )
    )
    root = _root(plan_root, create=True)
    with files.locked(root):
        _write_raw(root, "secret.dpapi", secret)
        _write_raw(root, "task.xml", xml.encode())
        value = {
            "contract": PLAN_CONTRACT,
            "id": identity,
            "created_at": utc_text(created),
            "root_id": root.descriptor.root_id,
            "backup_root_id": archive_root.descriptor.root_id,
            "workspace": str(workspace),
            "python": str(python),
            "source": actual.model_dump(mode="json"),
            "configured_target": target_hash,
            "fingerprint": code,
            "secret_sha256": hashlib.sha256(secret).hexdigest(),
            "xml_sha256": hashlib.sha256(xml.encode()).hexdigest(),
            "archive_at_planning": previous_archive,
            "host_journal_binding": binding,
        }
        _write(root, "plan.json", value)
        if fingerprint(workspace) != code:
            _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
    return {"status": "planned", "plan_id": identity}


def timedelta_timezone():
    from datetime import timezone

    return timezone(timedelta(hours=8))


def _task(native, value, xml):
    task = native.query(_name(value))
    if task is not None:
        if (
            type(task) is not dict
            or set(task) != {"xml", "state", "next_run_at"}
            or task["state"] not in {"ready", "running", "queued", "disabled"}
            or not native.matching_task(
                task["xml"], _disabled_xml(xml) if task["state"] == "disabled" else xml
            )
        ):
            _reject("SCHEDULE_INVALID")
        if task["next_run_at"] is not None:
            utc_clock(task["next_run_at"])
    return task


def _disabled_xml(xml):
    tree = ET.fromstring(xml)
    namespace = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
    nodes = tree.findall(namespace + "Settings/" + namespace + "Enabled")
    if tree.tag != namespace + "Task" or len(nodes) != 1:
        _reject()
    nodes[0].text = "false"
    return ET.tostring(tree, encoding="unicode")


def install(plan_root):
    native, root = _native(), _root(plan_root)
    with files.locked(root):
        value, xml = _load(root)
        if (root.path / "removed.json").exists() or fingerprint(Path(value["workspace"])) != value[
            "fingerprint"
        ]:
            _reject("SCHEDULE_RUN_REJECTED")
        task = _task(native, value, xml)
        if task is not None and not (root.path / "install-start.json").exists():
            _reject()
        if task is None:
            if (root.path / "install-start.json").exists():
                _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
            _write(
                root, "install-start.json", {"plan_id": value["id"], "started_at": utc_text(now())}
            )
            native.install(xml, _name(value))
            task = _task(native, value, xml)
        if task is None or task["state"] not in {"ready", "queued", "running"}:
            _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
        if not (root.path / "installed.json").exists():
            _write(
                root, "installed.json", {"plan_id": value["id"], "confirmed_at": utc_text(now())}
            )
    return {"status": "installed", "plan_id": value["id"]}


def remove(plan_root):
    native, root = _native(), _root(plan_root)
    with files.locked(root):
        value, xml = _load(root)
        task = _task(native, value, xml)
        if task is not None and not (root.path / "install-start.json").exists():
            _reject()
        if (
            task is None
            and (root.path / "install-start.json").exists()
            and not (root.path / "installed.json").exists()
        ):
            _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
        if task is not None:
            if task["state"] in {"running", "queued"}:
                _reject("SCHEDULE_RUN_REJECTED")
            native.remove(_name(value))
        if _task(native, value, xml) is not None:
            _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
        if not (root.path / "removed.json").exists():
            _write(root, "removed.json", {"plan_id": value["id"], "confirmed_at": utc_text(now())})
    return {"status": "removed", "plan_id": value["id"]}


def _runs(root, value):
    runs = []
    archives = [value["archive_at_planning"]] if value["archive_at_planning"] is not None else []
    children = list(root.path.iterdir())
    if len(children) > MAX_RUNS + 10:
        _reject()
    for path in children:
        if not path.name.startswith("run-"):
            continue
        identity = _id(path.name[4:])
        files._inspect(path, directory=True, protected=True)
        started = _json(root, path.name + "/started.json")
        if (
            type(started) is not dict
            or set(started) != {"contract", "plan_id", "id", "started_at", "process"}
            or started["contract"] != RUN_CONTRACT
            or started["plan_id"] != value["id"]
            or started["id"] != identity
        ):
            _reject()
        if utc_clock(started["started_at"]) > now():
            _reject()
        _process_record(started["process"])
        run = {
            "id": identity,
            "started_at": started["started_at"],
            "finished_at": None,
            "status": "running",
            "reason_code": None,
            "backup_id": None,
        }
        if os.path.lexists(path / "result.json"):
            result = _json(root, path.name + "/result.json")
            if type(result) is not dict or set(result) != {"run", "archive"}:
                _reject()
            admitted = result["run"]
            if (
                type(admitted) is not dict
                or set(admitted) != set(run)
                or admitted["id"] != identity
                or admitted["started_at"] != started["started_at"]
                or admitted["status"] not in {"created", "not_due", "rejected", "unconfirmed"}
                or utc_clock(admitted["finished_at"]) < utc_clock(started["started_at"])
                or utc_clock(admitted["finished_at"]) > now()
            ):
                _reject()
            reasons = {
                "created": None,
                "not_due": None,
                "rejected": "SCHEDULE_RUN_REJECTED",
                "unconfirmed": "SCHEDULE_OUTCOME_UNCONFIRMED",
            }
            if admitted["reason_code"] != reasons[admitted["status"]]:
                _reject()
            if admitted["status"] == "created":
                _id(admitted["backup_id"])
            elif admitted["backup_id"] is not None:
                _reject()
            archive = result["archive"]
            if archive is not None:
                if (
                    type(archive) is not dict
                    or set(archive) != {"id", "completed_at", "verification"}
                    or archive["verification"] != "toc_only"
                    or admitted["status"] not in {"created", "unconfirmed"}
                    or (admitted["status"] == "created" and archive["id"] != admitted["backup_id"])
                    or not utc_clock(started["started_at"])
                    <= utc_clock(archive["completed_at"])
                    <= utc_clock(admitted["finished_at"])
                ):
                    _reject()
                _id(archive["id"])
                archives.append(archive)
            elif admitted["status"] == "created":
                _reject()
            run = admitted
        elif not _process_alive(started["process"]):
            run.update(status="unconfirmed", reason_code="SCHEDULE_OUTCOME_UNCONFIRMED")
        runs.append(run)
    runs.sort(key=lambda item: (utc_clock(item["started_at"]), item["id"]))
    archives.sort(key=lambda item: (utc_clock(item["completed_at"]), item["id"]))
    return runs, archives


def run(plan_root):
    native, root = _native(), _root(plan_root)
    # Hold the plan lock through the finite operation; removing a running task is rejected.
    with files.locked(root):
        value, xml = _load(root)
        task = _task(native, value, xml)
        if (
            task is None
            or task["state"] not in {"ready", "running", "queued"}
            or (root.path / "removed.json").exists()
        ):
            _reject("SCHEDULE_RUN_REJECTED")
        runs, _ = _runs(root, value)
        if len(runs) >= MAX_RUNS or any(
            item["status"] in {"running", "unconfirmed"} for item in runs
        ):
            _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
        identity, started = uuid4().hex, now()
        directory = "run-" + identity
        files._mkdir(root.path / directory)
        _write(
            root,
            directory + "/started.json",
            {
                "contract": RUN_CONTRACT,
                "plan_id": value["id"],
                "id": identity,
                "started_at": utc_text(started),
                "process": _process(),
            },
        )
        item = {
            "id": identity,
            "started_at": utc_text(started),
            "finished_at": None,
            "status": "unconfirmed",
            "reason_code": "SCHEDULE_OUTCOME_UNCONFIRMED",
            "backup_id": None,
        }
        archive = None
        try:
            if fingerprint(Path(value["workspace"])) != value["fingerprint"] or Path(
                sys.executable
            ).resolve() != Path(value["python"]):
                _reject("SCHEDULE_RUN_REJECTED")
            secret = _read(root, "secret.dpapi")
            if hashlib.sha256(secret).hexdigest() != value["secret_sha256"]:
                _reject()
            raw = native.unprotect(secret)
            payload = json.loads(raw)
            if (
                canonical(payload) != raw
                or type(payload) is not dict
                or set(payload) != {"contract", "plan_id", "settings", "backup_root", "pg_bin_dir"}
                or payload["contract"] != PLAN_CONTRACT
                or payload["plan_id"] != value["id"]
            ):
                _reject()
            from laicai.platform.config import Settings

            settings = Settings(**payload["settings"])
            options = backup.BackupSettings(
                enabled=True,
                root=_path(payload["backup_root"]),
                pg_bin_dir=_path(payload["pg_bin_dir"]),
                restore_admin_url=None,
            )
            if (
                configured_target(settings) != value["configured_target"]
                or _root(options.root).descriptor.root_id != value["backup_root_id"]
            ):
                _reject("SCHEDULE_TARGET_CHANGED")
            result = backup.create(
                settings,
                options,
                workspace=Path(value["workspace"]),
                expected_source=SourceInfo.model_validate(value["source"]),
            )
            if result["status"] == "created":
                verified = backup.inspect(options, backup_id=result["backup_id"])
                archive = {
                    "id": result["backup_id"],
                    "completed_at": verified["completed_at"],
                    "verification": "toc_only",
                }
                item.update(status="created", reason_code=None, backup_id=result["backup_id"])
                if result["retention"] != "confirmed":
                    # Preserve the sealed archive but never invent confirmed cleanup.
                    item.update(
                        status="unconfirmed",
                        reason_code="SCHEDULE_OUTCOME_UNCONFIRMED",
                        backup_id=None,
                    )
            elif result == {"status": "not_due"}:
                item.update(status="not_due", reason_code=None)
            else:
                _reject()
        except Exception as error:
            if (
                isinstance(error, BackupScheduleError)
                and error.code
                in {"SCHEDULE_INVALID", "SCHEDULE_RUN_REJECTED", "SCHEDULE_TARGET_CHANGED"}
            ) or not backup._uncertain(error):
                item.update(status="rejected", reason_code="SCHEDULE_RUN_REJECTED")
        item["finished_at"] = utc_text(now())
        if utc_clock(item["finished_at"]) < started:
            _reject("SCHEDULE_OUTCOME_UNCONFIRMED")
        _write(root, directory + "/result.json", {"run": item, "archive": archive})
    return {"status": item["status"], "plan_id": value["id"], "run_id": identity}


def status(settings, *, plan_root=None):
    path = plan_root if plan_root is not None else settings.backup_schedule_root
    empty = {
        "contract": CONTRACT,
        "checked_at": utc_text(now()),
        "state": "unconfigured",
        "reason_code": None,
        "plan": None,
        "last_run": None,
        "last_archive": None,
    }
    if path is None:
        return empty
    try:
        native, root = _native(), _root(path)
        value, xml = _load(root)
        if configured_target(settings) != value["configured_target"]:
            _reject("SCHEDULE_TARGET_CHANGED")
        task = _task(native, value, xml)
        if task is not None and not (root.path / "install-start.json").exists():
            _reject()
        if (
            task is None
            and (root.path / "install-start.json").exists()
            and not (root.path / "installed.json").exists()
        ):
            _reject("SCHEDULE_UNAVAILABLE")
        runs, archives = _runs(root, value)
        checked = now()
        clocks = [value["created_at"]] + [
            r[k] for r in runs for k in ("started_at", "finished_at") if r[k] is not None
        ]
        if any(utc_clock(clock) > checked for clock in clocks):
            _reject()
        empty.update(
            checked_at=utc_text(checked),
            state="available",
            plan={
                "id": value["id"],
                "created_at": value["created_at"],
                "task_state": "absent" if task is None else task["state"],
                "next_run_at": task["next_run_at"]
                if task and task["state"] in {"ready", "queued"}
                else None,
                "local_time": "03:00",
                "timezone": "Asia/Shanghai",
                "session_required": True,
                "retention_days": 30,
                "host_journal_binding": value["host_journal_binding"]["state"],
            },
            last_run=runs[-1] if runs else None,
            last_archive=archives[-1] if archives else None,
        )
        return empty
    except Exception as error:
        code = getattr(error, "code", None)
        empty.update(
            checked_at=utc_text(now()),
            state="unavailable",
            reason_code=code
            if type(code) is str
            and code
            in {
                "SCHEDULE_INVALID",
                "SCHEDULE_UNAVAILABLE",
                "SCHEDULE_TARGET_CHANGED",
                "SCHEDULE_UNSUPPORTED",
            }
            else "SCHEDULE_UNAVAILABLE",
        )
        return empty
