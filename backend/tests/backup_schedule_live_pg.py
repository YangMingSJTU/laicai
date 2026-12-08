"""Finite owned scheduler/backup/restore acceptance; imports allocate nothing."""

import base64
import hashlib
import json
import os
import re
import shutil
import struct
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit
from uuid import UUID
from xml.etree import ElementTree

import current_api_monitor_browser as browser
import current_worker_restore_checks as catalog
import local_api_control_live_pg as api
import test_local_backup_pg as original

from laicai.platform import backup_schedule as schedule
from laicai.platform import backup_schedule_windows as windows
from laicai.platform import local_backup_files as files
from laicai.platform import local_backup_service as backup
from laicai.platform import local_control as control
from laicai.platform.database import create_database_engine
from laicai.platform.local_backup_contract import BackupManifest

ROOT = api.ROOT
PORT = 8054
ORIGIN = f"http://127.0.0.1:{PORT}"
CONTRACT = "local-backup-schedule-normal-process/v1"
FLAG = "LAICAI_BACKUP_SCHEDULE_LIVE_ACCEPTANCE"
BROWSER_FLAG = "LAICAI_BACKUP_SCHEDULE_BROWSER_ACCEPTANCE"
HEAD = "0046_forward_simulation"
CAP = 16 * 1024 * 1024
CLAIMS = (
    "normal_backup_schedule_task_runs_verified",
    "original_archive_restored_unchanged",
    "normal_status_tcp_verified",
    "original_task_removed_and_resources_confirmed",
)
BROWSER_CLAIM = "normal_four_width_browser_verified"
now = api.now
CLOCK_QUANTIZATION = timedelta(microseconds=31250)


def clock(value):
    assert type(value) is str and re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
        r"(?:\.[0-9]{1,6})?(?:Z|\+00:00)",
        value,
    )
    result = datetime.fromisoformat(value)
    assert result.utcoffset() == timedelta(0)
    return result


def raw(path):
    path = Path(path)
    before = path.stat(follow_symlinks=False)
    assert path.is_file() and not path.is_symlink() and not path.is_junction()
    assert before.st_nlink == 1 and 0 <= before.st_size <= CAP
    body = path.read_bytes()
    after = path.stat(follow_symlinks=False)
    assert (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ) and len(body) == before.st_size
    return body


def read(path):
    def pairs(items):
        value = {}
        for key, item in items:
            assert key not in value
            value[key] = item
        return value

    def invalid(_value):
        raise AssertionError("Non-finite JSON")

    return json.loads(raw(path), object_pairs_hook=pairs, parse_constant=invalid)


def save(output, name, value):
    body = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    assert len(body) <= CAP
    with (Path(output) / name).open("xb") as stream:
        assert stream.write(body) == len(body)
        stream.flush()
        os.fsync(stream.fileno())


def blob(output, name, body):
    assert type(body) is bytes and len(body) <= CAP
    with (Path(output) / name).open("xb") as stream:
        assert stream.write(body) == len(body)
    return {"file": name, "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}


def reopen(output, entry):
    assert set(entry) == {"file", "bytes", "sha256"}
    path = Path(output) / entry["file"]
    assert path.parent == Path(output) and path.name == entry["file"]
    body = raw(path)
    assert len(body) == entry["bytes"] and hashlib.sha256(body).hexdigest() == entry["sha256"]
    return body


def file_info(path):
    before = path.stat(follow_symlinks=False)
    assert not path.is_symlink() and not path.is_junction() and before.st_nlink == 1
    assert 0 < before.st_size <= 512 * 1024 * 1024
    digest = hashlib.sha256()
    count = 0
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            count += len(block)
            assert count <= before.st_size
            digest.update(block)
    after = path.stat(follow_symlinks=False)
    assert (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) == (
        after.st_dev,
        after.st_ino,
        after.st_size,
        after.st_mtime_ns,
    ) and count == before.st_size
    return {"bytes": count, "sha256": digest.hexdigest()}


def package_info(path):
    names = set(files.FILES.values()) | {"started.json", "manifest.json"}
    assert {p.name for p in path.iterdir()} == names
    return {name: file_info(path / name) for name in sorted(names)}


def deadline_window(deadline, *, clock=None, monotonic=None):
    clock = datetime.now(UTC) if clock is None else clock
    monotonic = time.monotonic() if monotonic is None else monotonic
    assert clock.utcoffset() == timedelta(0) and 0 < deadline - monotonic <= 220
    boundary = clock.replace(hour=19, minute=0, second=0, microsecond=0)
    if boundary <= clock:
        boundary += timedelta(days=1)
    assert (boundary - clock).total_seconds() > deadline - monotonic + 30
    return boundary.isoformat()


def command(output, label, arguments, environment, deadline, seconds):
    proof = api.command(output, label, arguments, environment, deadline=deadline, seconds=seconds)
    assert proof["exit_code"] == 0 and proof["exit_confirmed"] is True
    assert reopen(output, proof["stderr"]) == b""
    return proof, control.decode(reopen(output, proof["stdout"]))


def schedule_cli(root, action):
    assert action in {"plan", "install", "status", "remove"}
    return [
        str(api.PYTHON),
        "-m",
        "laicai.platform.backup_schedule_cli",
        action,
        "--plan-root",
        str(root),
    ]


def native_record(value):
    result = dict(value)
    result["created_at_ticks"] = str(result["created_at_ticks"])
    return schedule._process_record(result)


# Constant script, no caller interpolation, no database credential in its env.
START_SCRIPT = r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$service=$folder=$task=$instance=$null
$failed=$false
try {
  $name=[Environment]::GetEnvironmentVariable('LAICAI_BACKUP_TEST_TASK','Process')
  $expected=[Environment]::GetEnvironmentVariable('LAICAI_BACKUP_TEST_XML_SHA256','Process')
  if ($name -cnotmatch '^\\LaicaiBackup_[0-9a-f]{32}$' -or
      $expected -cnotmatch '^[0-9a-f]{64}$') {throw 'invalid'}
  $service=New-Object -ComObject 'Schedule.Service'
  $service.Connect()
  $folder=$service.GetFolder('\')
  $task=$folder.GetTask($name)
  if ([int]$task.State -ne 3) {throw 'not_idle'}
  $bytes=[Text.Encoding]::UTF8.GetBytes([string]$task.Xml)
  $hash=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bytes)).ToLowerInvariant()
  if ($hash -cne $expected) {throw 'changed'}
  $instance=$task.Run($null)
  $result=@{contract='backup-schedule-original-start/v1';task_name=$name;
    instance_guid=[string]$instance.InstanceGuid;xml_sha256=$hash}
} catch {$failed=$true}
finally {
  foreach ($item in @($instance,$task,$folder,$service)) {
    if ($null -ne $item) {
      try {[void][Runtime.InteropServices.Marshal]::FinalReleaseComObject($item)}
      catch {$failed=$true}
    }
  }
}
if ($failed) {[Console]::Error.WriteLine('BACKUP_SCHEDULE_START_UNCONFIRMED');exit 3}
[Console]::Out.WriteLine(($result|ConvertTo-Json -Compress))
exit 0
"""


def task_run(output, plan_root, plan, label, environment, deadline, expected):
    assert expected in {"created", "not_due"}
    name = "\\LaicaiBackup_" + plan["id"]
    task = windows.query(name)
    assert task is not None and task["state"] == "ready"
    assert windows.matching_task(task["xml"], raw(plan_root / "task.xml").decode())
    before = {p.name for p in plan_root.glob("run-*")}
    env = {k: v for k, v in environment.items() if not k.upper().startswith("LAICAI_")}
    env.update(
        LAICAI_BACKUP_TEST_TASK=name,
        LAICAI_BACKUP_TEST_XML_SHA256=hashlib.sha256(task["xml"].encode()).hexdigest(),
    )
    executable = shutil.which("pwsh")
    assert executable is not None
    args = [
        executable,
        "-NoProfile",
        "-NonInteractive",
        "-EncodedCommand",
        base64.b64encode(START_SCRIPT.encode("utf-16le")).decode(),
    ]
    child, proof = api.spawn(output, label + "-start", args, env, deadline=deadline)
    worker = launcher = None
    try:
        bound = min(deadline, time.monotonic() + 65)
        while time.monotonic() < bound:
            added = [p for p in plan_root.glob("run-*") if p.name not in before]
            assert len(added) <= 1
            if (
                added
                and (added[0] / "started.json").is_file()
                and (added[0] / "started.json").stat().st_size
            ):
                directory = added[0]
                started = read(directory / "started.json")
                process = schedule._process_record(started["process"])
                worker = control.NativeProcess(process["pid"])
                assert native_record(worker.identity) == process
                launcher = control.NativeProcess(process["parent_pid"])
                assert Path(launcher.identity["image"]).resolve() == Path(plan["python"]).resolve()
                assert worker.identity["parent_pid"] == launcher.identity["pid"]
                assert launcher.identity["created_at_ticks"] <= worker.identity["created_at_ticks"]
                break
            assert child.poll() in {None, 0}
            time.sleep(0.01)
        assert worker is not None and launcher is not None
        start = api.finish_child(output, child, proof, deadline=deadline, seconds=10)
        assert start["exit_code"] == 0 and reopen(output, start["stderr"]) == b""
        response = control.decode(reopen(output, start["stdout"]))
        assert set(response) == {"contract", "task_name", "instance_guid", "xml_sha256"}
        assert (
            response["contract"] == "backup-schedule-original-start/v1"
            and response["task_name"] == name
        )
        UUID(response["instance_guid"].strip("{}"))
        assert response["xml_sha256"] == env["LAICAI_BACKUP_TEST_XML_SHA256"]
        assert worker.wait(bound) == launcher.wait(bound) == 0
        assert (directory / "result.json").is_file()
        result = read(directory / "result.json")
        assert result["run"]["status"] == expected and result["run"]["id"] == started["id"]
        task_after = windows.query(name)
        assert task_after is not None and task_after["state"] == "ready"
        assert windows.matching_task(task_after["xml"], raw(plan_root / "task.xml").decode())
        save(output, label + "-started.json", started)
        save(output, label + "-result.json", result)
        phase = {
            "start": start,
            "response": response,
            "directory": directory.name,
            "started": started,
            "result": result,
            "worker": native_record(worker.identity),
            "launcher": native_record(launcher.identity),
            "worker_exit_code": 0,
            "launcher_exit_code": 0,
            "checked_at": now(),
            "task_after": task_after,
        }
        save(output, label + ".json", phase)
        return phase
    finally:
        if worker is not None:
            worker.close()
        if launcher is not None:
            launcher.close()


def start_api(owned, output, environment, deadline):
    assert not control._listeners(PORT)
    start = api.command(
        output,
        "schedule-api-start",
        api.ps("start-backend.ps1", port=PORT),
        environment,
        deadline=deadline,
        seconds=31,
    )
    child_check(output, start, json_output=False)
    index, _ = control._read(control._index(PORT))
    ready = control.ready(index["control_directory"])
    assert ready["launcher"]["parent_pid"] == start["pid"]
    server = launcher = None
    try:
        server = control.NativeProcess(ready["server"]["pid"])
        launcher = control.NativeProcess(ready["launcher"]["pid"])
        assert server.identity == ready["server"] and launcher.identity == ready["launcher"]
        runtime, runtime_http = api.http(
            output, "schedule-api-runtime", "/api/v1/runtime", port=PORT
        )
        assert runtime == ready["runtime"]
        healthy, healthy_http = api.http(output, "schedule-api-ready", "/api/v1/ready", port=PORT)
        assert healthy["database"]["status"] == "ready"
        phase = {
            "name": "schedule-api",
            "ready": ready,
            "children": [start],
            "http": [runtime_http, healthy_http],
            "database_before": api.fingerprint(owned.engine),
        }
        save(output, "schedule-api-ready-original.json", ready)
        return phase, server, launcher
    except BaseException:
        if server is not None:
            server.close()
        if launcher is not None:
            launcher.close()
        raise


def finish_api(owned, output, phase, server, launcher, deadline):
    api._end(owned, output, phase, server, launcher, deadline, port=PORT)
    # The old oracle compares its native tuple results before writing JSON.
    # Only normalize these two collected values after that comparison; retain
    # every field and Python integer without a float or JavaScript conversion.
    for field in ("database_before", "database_after"):
        phase[field] = json_fingerprint(phase[field])


def json_fingerprint(value):
    if type(value) is dict:
        assert all(type(key) is str for key in value)
        return {key: json_fingerprint(item) for key, item in value.items()}
    if type(value) in (list, tuple):
        return [json_fingerprint(item) for item in value]
    assert type(value) in (str, int, bool, type(None))
    return value


def status_matches(value, plan_id, run_id, archive_id):
    assert set(value) == {
        "contract",
        "checked_at",
        "state",
        "reason_code",
        "plan",
        "last_run",
        "last_archive",
    }
    assert (
        value["contract"] == schedule.CONTRACT
        and value["state"] == "available"
        and value["reason_code"] is None
    )
    checked = clock(value["checked_at"])
    assert set(value["plan"]) == {
        "id",
        "created_at",
        "task_state",
        "next_run_at",
        "local_time",
        "timezone",
        "session_required",
        "retention_days",
    }
    assert value["plan"]["id"] == plan_id and value["plan"]["task_state"] == "ready"
    assert value["plan"]["local_time"] == "03:00" and value["plan"]["timezone"] == "Asia/Shanghai"
    assert value["plan"]["session_required"] is True and value["plan"]["retention_days"] == 30
    created = clock(value["plan"]["created_at"])
    assert created <= checked
    if value["plan"]["next_run_at"] is not None:
        assert clock(value["plan"]["next_run_at"]) >= checked
    assert set(value["last_run"]) == {
        "id",
        "started_at",
        "finished_at",
        "status",
        "reason_code",
        "backup_id",
    }
    assert value["last_run"]["id"] == run_id and value["last_run"]["status"] == "not_due"
    assert value["last_run"]["reason_code"] is value["last_run"]["backup_id"] is None
    assert (
        created
        <= clock(value["last_run"]["started_at"])
        <= clock(value["last_run"]["finished_at"])
        <= checked
    )
    assert set(value["last_archive"]) == {"id", "completed_at", "verification"}
    assert (
        value["last_archive"]["id"] == archive_id
        and value["last_archive"]["verification"] == "toc_only"
    )
    assert (
        created
        <= clock(value["last_archive"]["completed_at"])
        <= clock(value["last_run"]["started_at"])
    )


def exercise(owned, output, receipt, deadline, *, browser_callback=None):
    assert owned.outcome_unconfirmed is True and api.identity(owned.engine) == owned.identity
    assert not control._listeners(PORT)
    receipt.update(
        schema_revision=HEAD,
        api_port=PORT,
        identity=owned.identity,
        next_real_boundary=deadline_window(deadline),
        scope={
            "new_owned_test_only": True,
            "task_scheduler": True,
            "manual_task_starts": 2,
            "natural_0300": False,
            "worker": False,
            "source_io": False,
            "financial_facts": False,
            "browser": browser_callback is not None,
        },
    )
    migrated, old_rows = catalog.snapshot(owned.engine), original._seed_rows(owned.engine)
    instrument, audit_rows = original._seed(owned.engine, os.urandom(16).hex())
    baseline, seeded = catalog.snapshot(owned.engine), original._seed_rows(owned.engine)
    original._seed_delta(migrated, baseline, old_rows, seeded, instrument)
    save(output, "migrated-before-seed.json", migrated)
    save(
        output,
        "seed-evidence.json",
        {"instrument_id": instrument, "before": old_rows, "after": seeded},
    )
    save(output, "source-before.json", baseline)
    save(output, "audit-source.json", audit_rows)
    save(output, "source-types.json", original._types(owned.engine))
    plan_root, archive_root = output / "plan", output / "backups"
    receipt.update(plan_root=str(plan_root), backup_root=str(archive_root))
    environment = api.environment(owned.settings)
    environment.update(
        LAICAI_BACKUP_ENABLED="1",
        LAICAI_BACKUP_ROOT=str(archive_root),
        LAICAI_BACKUP_PG_BIN_DIR=str(ROOT / ".tools/postgresql-17.11/pgsql/bin"),
    )
    children = []
    child, initialized = command(
        output,
        "backup-init",
        [str(api.PYTHON), "-m", "laicai.platform.local_backup_cli", "init"],
        environment,
        deadline,
        15,
    )
    children.append(child)
    assert initialized["status"] == "initialized"
    child, planned = command(
        output, "backup-plan", schedule_cli(plan_root, "plan"), environment, deadline, 35
    )
    children.append(child)
    assert planned["status"] == "planned"
    plan = read(plan_root / "plan.json")
    assert plan["id"] == planned["plan_id"] and plan["backup_root_id"] == initialized["root_id"]
    receipt["plan"] = plan
    save(output, "plan-original.json", plan)
    receipt["task_xml"] = blob(output, "task-original.xml", raw(plan_root / "task.xml"))
    receipt["cipher_info"] = file_info(plan_root / "secret.dpapi")
    child, installed = command(
        output, "backup-install", schedule_cli(plan_root, "install"), environment, deadline, 20
    )
    children.append(child)
    assert installed == {"status": "installed", "plan_id": plan["id"]}
    first = task_run(output, plan_root, plan, "task-created", environment, deadline, "created")
    receipt["first_task"] = first
    backup_id = first["result"]["archive"]["id"]
    archive = files.read_archive(files.open_root(archive_root, now=datetime.now(UTC)), backup_id)
    package = package_info(archive)
    save(output, "archive-first.json", package)
    second = task_run(output, plan_root, plan, "task-not-due", environment, deadline, "not_due")
    assert second["started"]["id"] != first["started"]["id"]
    assert second["response"]["instance_guid"] != first["response"]["instance_guid"]
    assert package_info(archive) == package
    receipt["second_task"] = second
    save(output, "archive-second.json", package_info(archive))
    receipt.update(archive_id=backup_id, archive_path=str(archive), children=children)
    assert catalog.snapshot(owned.engine) == baseline
    child, final_status = command(
        output, "backup-status", schedule_cli(plan_root, "status"), environment, deadline, 15
    )
    children.append(child)
    status_matches(final_status, plan["id"], second["started"]["id"], backup_id)
    receipt["status"] = "unknown"
    receipt["scheduled_status"] = final_status
    api_env = api.environment(owned.settings)
    api_env.update(
        LAICAI_STATIC_DIR=str(ROOT / "frontend/dist"), LAICAI_BACKUP_SCHEDULE_ROOT=str(plan_root)
    )
    phase, server, launcher = start_api(owned, output, api_env, deadline)
    receipt["api"] = phase
    try:
        status, actual_http = api.http(
            output, "schedule-status", "/api/v1/backup-schedule", port=PORT
        )
        phase["http"].append(actual_http)
        headers = {k.lower(): v for k, v in actual_http["headers"]}
        assert (
            headers["cache-control"] == "no-store"
            and headers["x-content-type-options"] == "nosniff"
        )
        status_matches(status, plan["id"], second["started"]["id"], backup_id)
        assert {k: v for k, v in status.items() if k != "checked_at"} == {
            k: v for k, v in final_status.items() if k != "checked_at"
        }
        assets = browser.asset_manifest()
        save(output, "asset-before.json", assets)
        manifest = {
            "contract": "local-backup-schedule-browser/v1",
            "schema_revision": HEAD,
            "origin": ORIGIN,
            "created_at": now(),
            "identity": owned.identity,
            "status": status,
            "assets": assets,
        }
        save(output, "browser-manifest.json", manifest)
        receipt["browser"] = (
            None
            if browser_callback is None
            else browser_callback(output, output / "browser-manifest.json", deadline)
        )
        save(output, "asset-after.json", browser.asset_manifest())
        assert read(output / "asset-before.json") == read(output / "asset-after.json")
        stop = api.command(
            output,
            "schedule-api-stop",
            api.cli(10, port=PORT),
            api_env,
            deadline=deadline,
            seconds=12,
        )
        assert stop["exit_code"] == 0
        phase["children"].append(stop)
        finish_api(owned, output, phase, server, launcher, deadline)
    finally:
        server.close()
        launcher.close()
    child, removed = command(
        output, "backup-remove", schedule_cli(plan_root, "remove"), environment, deadline, 15
    )
    children.append(child)
    assert removed == {"status": "removed", "plan_id": plan["id"]}
    assert windows.query("\\LaicaiBackup_" + plan["id"]) is None
    receipt["task_absent_after_remove"] = True
    options = backup.BackupSettings(
        enabled=True,
        root=archive_root,
        pg_bin_dir=ROOT / ".tools/postgresql-17.11/pgsql/bin",
        restore_admin_url=original._target_settings(owned.settings, "postgres").database_url,
    )
    assert time.monotonic() + 30 < deadline
    restored = backup.restore(options, backup_id=backup_id, workspace=ROOT)
    receipt["restore"] = restored
    target_settings = original._target_settings(owned.settings, restored["database"])
    target = create_database_engine(target_settings)
    try:
        target_identity = api.identity(target)
        assert (
            target_identity["database"] != owned.identity["database"]
            and target_identity["oid"] != owned.identity["oid"]
        )
        assert all(
            target_identity[k] == owned.identity[k]
            for k in ("owner", "owner_oid", "system_identifier")
        )
        assert (
            target_identity["marker"] == restored["marker"]
            and target_identity["oid"] == restored["database_oid"]
        )
        resource = original._resource(target)
        receipt["target_identity"] = target_identity
        save(output, "target-resource.json", resource)
        save(output, "target-snapshot.json", catalog.snapshot(target))
        save(output, "target-audits.json", original._audits(target))
        save(output, "target-types.json", original._types(target))
        save(output, "source-after.json", catalog.snapshot(owned.engine))
        assert (
            read(output / "target-snapshot.json") == baseline == read(output / "source-after.json")
        )
        assert read(output / "target-audits.json") == audit_rows
        assert read(output / "target-types.json") == read(output / "source-types.json")
    finally:
        target.dispose()
    receipt.update(finished_at=now(), target_cleanup_confirmed=False)
    save(output, "receipt-before-cleanup.json", receipt)
    candidate = read(output / "receipt-before-cleanup.json")
    assert candidate == receipt
    validate_evidence(output, candidate)
    original._cleanup_target(original._target_settings(owned.settings, "postgres"), resource)
    receipt["target_cleanup_confirmed"] = True
    save(output, "target-cleanup.json", {"identity": target_identity, "confirmed": True})


def child_check(output, child, *, json_output=True):
    assert (
        child["exit_code"] == 0
        and type(child["exit_code"]) is int
        and child["exit_confirmed"] is True
    )
    assert child["process_identity"]["pid"] == child["pid"]
    assert reopen(output, child["stderr"]) == b""
    body = reopen(output, child["stdout"])
    if json_output:
        return control.decode(body)
    assert body
    return body


def validate_evidence(output, receipt):
    output = Path(output).resolve()
    assert (
        receipt["contract"] == CONTRACT
        and receipt["schema_revision"] == HEAD
        and receipt["api_port"] == PORT
    )
    assert receipt["plan"] == read(output / "plan-original.json")
    plan = receipt["plan"]
    assert Path(receipt["plan_root"]).resolve() == output / "plan"
    assert Path(receipt["backup_root"]).resolve() == output / "backups"
    assert Path(receipt["archive_path"]).resolve() == output / "backups" / receipt["archive_id"]
    private_root = files.open_root(output / "plan", now=datetime.now(UTC))
    assert private_root.descriptor.root_id == plan["root_id"]
    assert read(Path(receipt["plan_root"]) / "plan.json") == plan
    assert hashlib.sha256(reopen(output, receipt["task_xml"])).hexdigest() == plan["xml_sha256"]
    assert file_info(Path(receipt["plan_root"]) / "secret.dpapi") == receipt["cipher_info"]
    assert (
        read(output / "archive-first.json")
        == read(output / "archive-second.json")
        == package_info(Path(receipt["archive_path"]))
    )
    manifest = BackupManifest.model_validate(read(Path(receipt["archive_path"]) / "manifest.json"))
    assert (
        manifest.backup_id == receipt["archive_id"]
        and manifest.source.model_dump(mode="json") == plan["source"]
    )
    verified_archive = files.read_archive(
        files.open_root(output / "backups", now=datetime.now(UTC)), manifest.backup_id
    )
    assert verified_archive.resolve() == Path(receipt["archive_path"]).resolve()
    first, second = receipt["first_task"], receipt["second_task"]
    assert first["started"]["id"] != second["started"]["id"]
    assert first["response"]["instance_guid"] != second["response"]["instance_guid"]
    assert (
        first["result"]["archive"]["id"]
        == first["result"]["run"]["backup_id"]
        == receipt["archive_id"]
    )
    assert second["result"]["archive"] is second["result"]["run"]["backup_id"] is None
    for label, phase, expected in (
        ("task-created", first, "created"),
        ("task-not-due", second, "not_due"),
    ):
        assert phase == read(output / (label + ".json"))
        response = child_check(output, phase["start"])
        assert response == phase["response"]
        assert response["task_name"] == "\\LaicaiBackup_" + plan["id"]
        UUID(response["instance_guid"].strip("{}"))
        assert phase["task_after"]["state"] == "ready"
        assert windows.matching_task(
            phase["task_after"]["xml"], reopen(output, receipt["task_xml"]).decode()
        )
        assert phase["result"] == read(output / (label + "-result.json"))
        assert phase["started"] == read(output / (label + "-started.json"))
        assert re.fullmatch(r"run-[0-9a-f]{32}", phase["directory"])
        assert phase["directory"] == "run-" + phase["started"]["id"]
        directory = Path(receipt["plan_root"]) / phase["directory"]
        assert (
            read(directory / "started.json") == phase["started"]
            and read(directory / "result.json") == phase["result"]
        )
        assert phase["result"]["run"]["status"] == expected
        assert (
            phase["started"]["contract"] == schedule.RUN_CONTRACT
            and phase["started"]["plan_id"] == plan["id"]
        )
        assert (
            clock(plan["created_at"])
            <= clock(phase["started"]["started_at"])
            <= clock(phase["result"]["run"]["finished_at"])
            <= clock(phase["checked_at"])
        )
        assert phase["worker_exit_code"] == phase["launcher_exit_code"] == 0
        assert phase["worker"] == phase["started"]["process"]
        assert phase["worker"]["parent_pid"] == phase["launcher"]["pid"]
        assert Path(phase["launcher"]["image"]).resolve() == Path(plan["python"]).resolve()
    assert [child["name"] for child in receipt["children"]] == [
        "backup-init",
        "backup-plan",
        "backup-install",
        "backup-status",
        "backup-remove",
    ]
    for child in receipt["children"]:
        child_check(output, child)
    for label, phase in (("task-created", first), ("task-not-due", second)):
        assert read(output / (label + "-start.json")) == phase["start"]
    assert receipt["task_absent_after_remove"] is True
    assert read(Path(receipt["plan_root"]) / "removed.json")["plan_id"] == plan["id"]
    target = receipt["target_identity"]
    resource = read(output / "target-resource.json")
    assert resource == {
        "database": target["database"],
        "oid": target["oid"],
        "owner": target["owner_oid"],
        "marker": target["marker"],
        "schema_revision": HEAD,
        "table_count": 69,
        "protection_count": 106,
        "sequence_count": 13,
    }
    restored = receipt["restore"]
    assert (
        restored["contract"] == "local-backup-restore/v1"
        and restored["status"] == "restored_verified"
    )
    assert (
        restored["database"] == target["database"]
        and restored["database_oid"] == target["oid"]
        and restored["marker"] == target["marker"]
    )
    assert (
        restored["backup_id"] == receipt["archive_id"]
        and restored["root_id"] == plan["backup_root_id"]
    )
    assert restored["services_started"] is False and restored["target_retained"] is True
    assert (
        read(output / "backups" / (".restore-" + restored["restore_id"]) / "result.json")
        == restored
    )
    assert all(
        target[k] == receipt["identity"][k] for k in ("owner", "owner_oid", "system_identifier")
    )
    assert (
        target["database"] != receipt["identity"]["database"]
        and target["oid"] != receipt["identity"]["oid"]
    )
    assert (
        read(output / "source-before.json")
        == read(output / "source-after.json")
        == read(output / "target-snapshot.json")
    )
    assert read(output / "audit-source.json") == read(output / "target-audits.json")
    assert read(output / "source-types.json") == read(output / "target-types.json")
    before, after, seed = (
        read(output / "migrated-before-seed.json"),
        read(output / "source-before.json"),
        read(output / "seed-evidence.json"),
    )
    original._seed_delta(before, after, seed["before"], seed["after"], seed["instrument_id"])
    phase = receipt["api"]
    assert phase == read(output / "schedule-api.json")
    assert phase["database_before"] == phase["database_after"]
    assert (
        phase["native_exit"]["server_exit_code"] == phase["native_exit"]["launcher_exit_code"] == 0
    )
    assert phase["controls"] == api.stopped_files(output, phase["ready"], port=PORT)
    assert [child["name"] for child in phase["children"]] == [
        "schedule-api-start",
        "schedule-api-stop",
    ]
    for child in phase["children"]:
        child_check(output, child, json_output=child["name"] != "schedule-api-start")
    for entry in phase["http"]:
        body = reopen(output, entry["body"])
        assert (
            entry["method"] == "GET"
            and entry["status"] == 200
            and entry["url"].startswith(ORIGIN + "/api/v1/")
        )
        headers = {k.lower(): v for k, v in entry["headers"]}
        assert headers["content-type"].split(";")[0] == "application/json"
        if entry["url"] == ORIGIN + "/api/v1/backup-schedule":
            status_matches(
                control.decode(body), plan["id"], second["started"]["id"], receipt["archive_id"]
            )
    for group in (phase["api_logs"],):
        for entry in group.values():
            reopen(output, entry)
    from dataset_preparation_live_pg import validate_lifecycle_log

    assert reopen(output, phase["api_logs"]["stdout"]) == b""
    validate_lifecycle_log(reopen(output, phase["api_logs"]["stderr"]), "server")
    assert read(output / "asset-before.json") == read(output / "asset-after.json")
    browser_manifest = read(output / "browser-manifest.json")
    assert browser_manifest["identity"] == receipt["identity"]
    status_matches(
        browser_manifest["status"], plan["id"], second["started"]["id"], receipt["archive_id"]
    )
    if receipt["browser"] is not None:
        assert verify_browser(output / "ui", output / "browser-manifest.json") == receipt["browser"]


def revalidate(output, *, receipt_name="receipt.json"):
    output = Path(output).resolve(strict=True)
    receipt = read(output / receipt_name)
    assert (
        receipt["status"] in {"passed", "backend_verified"}
        and receipt["target_cleanup_confirmed"] is True
    )
    assert (receipt["browser"] is not None) == (receipt["status"] == "passed")
    validate_evidence(output, receipt)
    assert read(output / "target-cleanup.json") == {
        "identity": receipt["target_identity"],
        "confirmed": True,
    }
    return {
        "source": receipt["identity"],
        "target": receipt["target_identity"],
        "browser_verified": receipt["browser"] is not None,
    }


def run_browser(output, manifest_path, deadline):
    assert deadline - time.monotonic() >= 105
    output = Path(output)
    directory = output / "ui"
    assert not directory.exists()
    directory.mkdir()
    environment = {
        key: value
        for key, value in os.environ.items()
        if key.upper() in {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL", "TZ"}
    }
    environment.update(
        LAICAI_BACKUP_SCHEDULE_LIVE_E2E="1",
        LAICAI_E2E_DATABASE_ISOLATED="1",
        LAICAI_BACKUP_SCHEDULE_BROWSER_MANIFEST=str(Path(manifest_path).resolve()),
        LAICAI_BACKUP_SCHEDULE_BROWSER_OUTPUT=str(directory.resolve()),
    )
    from current_api_monitor_browser import NODE

    arguments = [
        str(NODE),
        str(ROOT / "frontend/node_modules/@playwright/test/cli.js"),
        "test",
        "--config",
        str(ROOT / "frontend/playwright.backup-schedule-live.config.ts"),
        "--workers=1",
        "--retries=0",
        "--global-timeout=90000",
    ]
    execution = {"started_at": now(), "exit_code": None, "descendants_confirmed": False}
    try:
        execution["exit_code"] = browser._execute(
            arguments, environment, output / "browser.log", 100
        )
        execution["descendants_confirmed"] = True
    finally:
        execution["finished_at"] = now()
        logfile = output / "browser.log"
        if logfile.is_file():
            execution["log"] = {"file": logfile.name, **file_info(logfile)}
        save(output, "browser-execution.json", execution)
    assert type(execution["exit_code"]) is int and execution["exit_code"] == 0
    return verify_browser(directory, manifest_path)


def verify_browser(output, manifest_path):
    output, manifest_path = Path(output), Path(manifest_path)
    manifest_bytes = raw(manifest_path)
    manifest, digest = read(manifest_path), hashlib.sha256(manifest_bytes).hexdigest()
    assert set(manifest) == {
        "contract",
        "schema_revision",
        "origin",
        "created_at",
        "identity",
        "status",
        "assets",
    }
    assert (
        manifest["contract"] == "local-backup-schedule-browser/v1" and manifest["origin"] == ORIGIN
    )
    assert manifest["schema_revision"] == HEAD
    status_matches(
        manifest["status"],
        manifest["status"]["plan"]["id"],
        manifest["status"]["last_run"]["id"],
        manifest["status"]["last_archive"]["id"],
    )
    assert clock(manifest["status"]["checked_at"]) <= clock(manifest["created_at"])
    execution = read(output.parent / "browser-execution.json")
    assert (
        type(execution["exit_code"]) is int
        and execution["exit_code"] == 0
        and execution["descendants_confirmed"] is True
    )
    reopen(output.parent, execution["log"])
    execution_start, execution_end = clock(execution["started_at"]), clock(execution["finished_at"])
    assert clock(manifest["created_at"]) <= execution_start <= execution_end
    results = read(output / "results.json")
    assert results["errors"] == [] and results["stats"]["expected"] == 4
    assert all(results["stats"][k] == 0 for k in ("unexpected", "flaky", "skipped"))
    terminals = []

    def walk(suites):
        for suite in suites:
            for spec in suite.get("specs", []):
                assert spec["ok"] is True
                for test in spec["tests"]:
                    assert test["status"] == "expected" and len(test["results"]) == 1
                    terminal = test["results"][0]
                    assert (
                        terminal["status"] == "passed"
                        and terminal["errors"] == []
                        and terminal.get("error") is None
                    )
                    terminals.append(test["projectName"])
            walk(suite.get("suites", []))

    walk(results["suites"])
    projects = {"desktop": 1440, "tablet": 1024, "mobile": 390, "narrow320": 320}
    assert sorted(terminals) == sorted(projects)
    xml = ElementTree.fromstring(raw(output / "junit.xml"))
    assert len(list(xml.iter("testcase"))) == 4
    assert not any(list(xml.iter(tag)) for tag in ("failure", "error", "skipped"))
    references, bodies, screenshots, documents, assets = [], 0, 0, 0, set()
    document_ids = set()

    def child(relative):
        assert type(relative) is str and not Path(relative).is_absolute()
        path = (output / relative).resolve(strict=True)
        assert path.is_relative_to(output.resolve())
        return path

    for project, width in projects.items():
        path = output / project / "proof.json"
        proof = read(path)
        assert set(proof) == {
            "contract",
            "project",
            "manifest_sha256",
            "started_at",
            "finished_at",
            "viewport",
            "completed",
            "context_closed",
            "requests",
            "screenshots",
            "measurements",
            "observations",
            "rejected",
            "errors",
            "request_guard",
            "guard_rejections",
            "response_copy_observer",
            "response_copy",
        }
        assert (
            proof["contract"] == "local-backup-schedule-browser-proof/v1"
            and proof["project"] == project
        )
        assert (
            proof["manifest_sha256"] == digest
            and proof["completed"] is proof["context_closed"] is True
        )
        assert proof["rejected"] == proof["errors"] == [] and proof["viewport"]["width"] == width
        assert proof["request_guard"] == "native-fetch-parameter-guard/v1"
        assert proof["guard_rejections"] == []
        assert proof["response_copy_observer"] == "single-native-backup-summary-copy/v1"
        assert proof["viewport"] == {
            "width": width,
            "height": {"desktop": 900, "tablet": 768}.get(project, 844),
        }
        proof_start, proof_end = clock(proof["started_at"]), clock(proof["finished_at"])
        assert execution_start <= proof_start <= proof_end <= execution_end
        observed = proof["observations"]
        assert set(observed) == {
            "initial_backup_reads",
            "explicit_backup_reads",
            "reopened_backup_reads",
            "mode",
            "document_id",
        }
        assert [
            observed[k]
            for k in ("initial_backup_reads", "explicit_backup_reads", "reopened_backup_reads")
        ] == [0, 1, 1]
        assert observed["mode"] == "demo"
        assert str(UUID(observed["document_id"])) == observed["document_id"]
        assert observed["document_id"] not in document_ids
        document_ids.add(observed["document_id"])
        endpoint = []
        seen_document = seen_js = seen_css = False
        for ordinal, request in enumerate(proof["requests"], 1):
            assert set(request) == {
                "id",
                "phase",
                "resource_type",
                "method",
                "url",
                "started_at",
                "received_at",
                "finished_at",
                "status",
                "failure",
                "headers",
                "capture",
                "body_file",
                "body_sha256",
                "body_bytes",
            }
            assert (
                request["method"] == "GET"
                and request["status"] == 200
                and request["failure"] is None
            )
            assert request["capture"] == "actual_bytes"
            assert type(request["id"]) is int and request["id"] == ordinal
            assert request["phase"] in {
                "initial",
                "explicit-check",
                "expanded-evidence",
                "closed-reopened",
            }
            request_start, request_end = clock(request["started_at"]), clock(request["finished_at"])
            assert (
                proof_start
                <= request_start
                <= clock(request["received_at"])
                <= request_end
                <= proof_end
            )
            assert set(request["headers"]) == {
                "content_type",
                "cache_control",
                "nosniff",
                "content_length",
            }
            assert all(value is None or type(value) is str for value in request["headers"].values())
            assert request["body_file"] == project + f"/http-{ordinal:04d}.bin"
            url = urlsplit(request["url"])
            assert url.scheme + "://" + url.netloc == ORIGIN and not url.fragment
            query = parse_qsl(url.query, keep_blank_values=True)
            if url.path == "/":
                assert query == [("page", "market")]
                asset = "index.html"
                assert request["resource_type"] == "document"
                assert seen_document is False
                seen_document = True
                documents += 1
            elif url.path.startswith("/api/"):
                asset = None
                if url.path == "/api/v1/backup-schedule":
                    assert query == []
                    assert request["phase"] == "explicit-check"
                    endpoint.append(request)
                elif url.path in {"/api/v1/system/scans", "/api/v1/system/incident-monitor"}:
                    assert query == [("scope", "fixture")]
                else:
                    assert (
                        url.path == "/api/v1/system/alerts"
                        and dict(query) == {"scope": "fixture", "status": "active", "limit": "20"}
                        and len(query) == 3
                    )
            else:
                asset = url.path.removeprefix("/")
                assert not query and asset in manifest["assets"]
            body = raw(child(request["body_file"]))
            assert (
                len(body) == request["body_bytes"]
                and hashlib.sha256(body).hexdigest() == request["body_sha256"]
            )
            if asset is not None:
                assert request["body_sha256"] == manifest["assets"][asset]
                assets.add(url.path)
                seen_js |= asset.endswith(".js")
                seen_css |= asset.endswith(".css")
            if url.path == "/api/v1/backup-schedule":
                value = read(child(request["body_file"]))
                status_matches(
                    value,
                    manifest["status"]["plan"]["id"],
                    manifest["status"]["last_run"]["id"],
                    manifest["status"]["last_archive"]["id"],
                )
                checked = clock(value["checked_at"])
                assert (
                    request_start - CLOCK_QUANTIZATION
                    <= checked
                    <= request_end + CLOCK_QUANTIZATION
                )
                assert {k: v for k, v in value.items() if k != "checked_at"} == {
                    k: v for k, v in manifest["status"].items() if k != "checked_at"
                }
                headers = request["headers"]
                assert (
                    headers["content_type"].split(";")[0] == "application/json"
                    and headers["cache_control"] == "no-store"
                    and headers["nosniff"] == "nosniff"
                )
            bodies += 1
        assert len(endpoint) == 1 and seen_document and seen_js and seen_css
        copied = proof["response_copy"]
        assert type(copied) is dict and set(copied) == {
            "url",
            "bytes",
            "sha256",
            "error",
            "body_file",
            "started_at",
            "finished_at",
        }
        assert copied["url"] == endpoint[0]["url"] == ORIGIN + "/api/v1/backup-schedule"
        assert (
            copied["error"] is None
            and type(copied["bytes"]) is int
            and 0 < copied["bytes"] <= 65536
        )
        assert copied["body_file"] == project + "/backup-response-copy.bin"
        assert (
            proof_start <= clock(copied["started_at"]) <= clock(copied["finished_at"]) <= proof_end
        )
        copy_body = raw(child(copied["body_file"]))
        assert (
            len(copy_body) == copied["bytes"]
            and hashlib.sha256(copy_body).hexdigest() == copied["sha256"]
        )
        assert copy_body == raw(child(endpoint[0]["body_file"]))
        assert (copied["bytes"], copied["sha256"]) == (
            endpoint[0]["body_bytes"],
            endpoint[0]["body_sha256"],
        )
        assert len(proof["screenshots"]) == 2
        assert [shot["file"] for shot in proof["screenshots"]] == [
            project + "/core.png",
            project + "/evidence.png",
        ]
        for shot in proof["screenshots"]:
            assert set(shot) == {"file", "sha256", "bytes", "width", "height"}
            body = raw(child(shot["file"]))
            assert len(body) == shot["bytes"] and hashlib.sha256(body).hexdigest() == shot["sha256"]
            assert body[:8] == b"\x89PNG\r\n\x1a\n"
            assert struct.unpack(">II", body[16:24]) == (shot["width"], shot["height"])
            assert shot["width"] == width and shot["height"] >= proof["viewport"]["height"]
            screenshots += 1
        assert set(proof["measurements"]) == {"core", "expanded"}
        for measurement in proof["measurements"].values():
            assert measurement["client_width"] == measurement["scroll_width"] <= width
            assert len(measurement["controls"]) == 2
            for button in measurement["controls"]:
                assert button["width"] >= 44 and button["height"] >= 44 and button["inside"] is True
            for text in measurement["text"]:
                assert text["left"] >= -0.5 and text["right"] <= measurement["client_width"] + 0.5
        references.append(
            {
                "project": project,
                "file": project + "/proof.json",
                "sha256": hashlib.sha256(raw(path)).hexdigest(),
            }
        )
    summary = {
        "contract": "local-backup-schedule-browser-summary/v1",
        "manifest_sha256": digest,
        "cases": 4,
        "captured_bodies": bodies,
        "screenshots": screenshots,
        "documents": documents,
        "assets": len(assets),
        "proofs": references,
    }
    assert read(output / "summary.json") == summary
    return summary
