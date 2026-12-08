"""Fresh product restore followed by one explicitly read-only, owned local API.

No Worker, schedule, current-service cutover, archive-code execution or DROP.
Secrets are inherited through a closed child environment, never command text.
"""

import hashlib
import json
import os
import subprocess
import time
from contextlib import ExitStack
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from pydantic import SecretStr
from sqlalchemy.engine import make_url

from laicai.platform import local_backup_files as files
from laicai.platform import local_backup_service as backup
from laicai.platform import local_backup_tools as tools
from laicai.platform import local_control as control
from laicai.platform.config import Settings
from laicai.platform.local_backup_contract import SCHEMA_REVISION
from laicai.platform.restore_preview_contract import (
    PreviewRejected,
    admit_descriptor,
    load_descriptor,
)
from laicai.platform.restore_preview_frontend import preflight_preview_frontend
from laicai.platform.runtime_identity import (
    ExpectedIdentity,
    RuntimeIdentity,
    expected_identity,
    source_fingerprint,
)

OS_ENV = (
    "SYSTEMROOT",
    "WINDIR",
    "SYSTEMDRIVE",
    "COMSPEC",
    "PATH",
    "PATHEXT",
    "TEMP",
    "TMP",
    "LOCALAPPDATA",
    "APPDATA",
    "USERPROFILE",
    "PROGRAMDATA",
)
GATES = (
    "market_collection_enabled",
    "fund_distributions_enabled",
    "fund_profiles_enabled",
    "fund_cash_sources_enabled",
    "stock_profiles_enabled",
    "stock_daily_display_enabled",
    "stock_cash_evidence_enabled",
    "stock_share_evidence_enabled",
    "incident_monitor_enabled",
    "intraday_monitor_enabled",
)


def _require(value):
    if not value:
        raise PreviewRejected()


def _json(value):
    return json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":")).encode()


def _save(path, value):
    # Generic JSON includes native uint64 FILETIME values; backup manifests have
    # a different numeric domain and must not be reused as a process codec.
    control._write(path, value)


def _command(directory, name, arguments, environment, *, timeout):
    """One original child; timeout preserves the process and unknown evidence."""
    output = directory / (name + ".stdout")
    errors = directory / (name + ".stderr")
    started = datetime.now(UTC).isoformat()
    result = {
        "arguments": arguments,
        "started_at": started,
        "exit_code": None,
        "exit_confirmed": False,
    }
    with output.open("xb") as stdout, errors.open("xb") as stderr:
        child = subprocess.Popen(
            arguments,
            env=environment,
            cwd=control.REPO / "backend",
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        result["pid"] = child.pid
        try:
            result["exit_code"] = child.wait(timeout=timeout)
            result["exit_confirmed"] = True
        except subprocess.TimeoutExpired:
            _save(directory / (name + ".json"), result)
            raise PreviewRejected("RESTORE_PREVIEW_UNCONFIRMED") from None
    result["finished_at"] = datetime.now(UTC).isoformat()
    raw, err = files._read(output, maximum=32768), files._read(errors, maximum=32768)
    result.update(
        stdout_sha256=hashlib.sha256(raw).hexdigest(), stderr_sha256=hashlib.sha256(err).hexdigest()
    )
    _save(directory / (name + ".json"), result)
    _require(result["exit_code"] == 0 and not err)
    try:
        value = json.loads(raw, object_pairs_hook=files._pairs)
        _require(type(value) is dict)
        return value
    except Exception:
        raise PreviewRejected("RESTORE_PREVIEW_UNCONFIRMED") from None


def _admin_url(options):
    _require(options.enabled is True and options.restore_admin_url is not None)
    value = make_url(options.restore_admin_url.get_secret_value())
    _require(
        value.get_backend_name() == "postgresql"
        and value.host == "127.0.0.1"
        and type(value.port) is int
        and value.database == "postgres"
        and value.username
        and not value.query
    )
    return value


def _identity(url, *, database):
    """Bounded RR/RO actual cluster and role observation, no retained DSN."""
    import psycopg

    settings = Settings(database_url=SecretStr(url.render_as_string(hide_password=False)))
    with psycopg.connect(
        settings.psycopg_conninfo(), connect_timeout=3, options="-c statement_timeout=3000"
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            cursor.execute("""SELECT current_database(), d.oid::bigint,
                pg_catalog.pg_get_userbyid(d.datdba), d.datdba::bigint,
                pg_catalog.shobj_description(d.oid, 'pg_database'),
                (pg_catalog.pg_control_system()).system_identifier::text,
                current_user, r.oid::bigint FROM pg_catalog.pg_database d,
                pg_catalog.pg_roles r WHERE d.datname=current_database()
                AND r.rolname=current_user""")
            return _observed_identity(cursor.fetchone(), url, database=database)


def _observed_identity(row, url, *, database):
    _require(row is not None and len(row) == 8 and row[0] == database and row[6] == url.username)
    values = list(row[:6])
    if database == "postgres":
        # The admin database may be owned by postgres while the explicitly
        # configured restore role is laicai. Freeze that connected role's OID.
        values[2:4] = row[6:8]
    else:
        _require(row[6] == row[2] and row[7] == row[3])
    return dict(
        zip(
            ("database", "oid", "owner", "owner_oid", "marker", "system_identifier"),
            values,
            strict=True,
        )
    )


def _environment(settings):
    result = {key: os.environ[key] for key in OS_ENV if key in os.environ}
    result.update(
        LAICAI_DATABASE_URL=settings.require_database_url(),
        LAICAI_STATIC_DIR=str(settings.static_dir),
        LAICAI_RESTORE_PREVIEW_DESCRIPTOR=str(settings.restore_preview_descriptor),
        LAICAI_AUTH_ENABLED="true" if settings.auth_enabled else "false",
    )
    for name in GATES:
        result["LAICAI_" + name.upper()] = "false"
    if settings.auth_enabled:
        result["LAICAI_AUTH_ORIGIN"] = settings.auth_origin
        result["LAICAI_AUTH_PASSWORD_HASH"] = settings.auth_password_hash.get_secret_value()
    return result


def _ready(value, prepared, expected, launcher):
    _require(
        type(value) is dict
        and set(value)
        == {
            "contract",
            "control_directory",
            "launch_id",
            "launch_sha256",
            "runtime",
            "server",
            "launcher",
        }
    )
    _require(
        value["contract"] == control.READY
        and all(
            value[key] == prepared[key]
            for key in ("control_directory", "launch_id", "launch_sha256")
        )
    )
    runtime = RuntimeIdentity.model_validate(value["runtime"])
    _require(runtime.model_dump(mode="json") == value["runtime"])
    for key in ExpectedIdentity.model_fields:
        if key != "contract":
            _require(getattr(runtime, key) == getattr(expected, key))
    _require(value["launcher"] == launcher.identity)
    return value


def start(options, *, backup_id, port, workspace, settings):
    """Always restore a new target. Never adopt an existing target or listener."""
    _require(
        type(port) is int
        and 1024 <= port <= 65535
        and type(workspace) is type(Path())
        and workspace.is_absolute()
        and settings.restore_preview_descriptor is None
    )
    # A pre-v1 UI does not understand the server preview marker. Reject it
    # before probing a port/DB, making a target or starting any process.
    require_access = getattr(settings, "auth_enabled", False)
    frontend_build = preflight_preview_frontend(
        workspace / "frontend/dist/index.html", require_access_capability=require_access
    )
    _require(not control._listeners(port))
    local_root, local_identity = _preview_root(workspace)
    identifier = uuid4().hex
    directory = local_root / ("restore-preview-" + identifier)
    files._mkdir(directory)
    progress = {"phase": "intent"}

    def phase(name):
        progress["phase"] = name
        _save(
            directory / ("operation-phase-" + name + ".json"),
            {"phase": name, "recorded_at": datetime.now(UTC).isoformat()},
        )

    try:
        description = tools.describe_release(workspace)
        _require(description["frontend_fingerprint"] is not None)
        _save(
            directory / "operation-intent.json",
            {
                "contract": "restore-preview-operation/v1",
                "operation_id": identifier,
                "backup_id": backup_id,
                "origin": f"http://127.0.0.1:{port}",
                "started_at": datetime.now(UTC).isoformat(),
                "status": "unconfirmed",
                "source_fingerprint": source_fingerprint(),
                "release": description,
                "frontend_build": frontend_build,
            },
        )
        result = _start(
            options,
            backup_id=backup_id,
            port=port,
            workspace=workspace,
            settings=settings,
            identifier=identifier,
            directory=directory,
            local_root=local_root,
            local_identity=local_identity,
            frontend_build=frontend_build,
            require_access=require_access,
            description=description,
            phase=phase,
        )
        phase("ready-publication")
        _save(
            directory / "operation-outcome.json",
            {
                "contract": "restore-preview-operation-outcome/v1",
                "operation_id": identifier,
                "status": "preview_ready",
                "phase": progress["phase"],
                "recorded_at": datetime.now(UTC).isoformat(),
            },
        )
        return result
    except BaseException:
        # Diagnostic persistence can itself fail. Never replace the original
        # unknown outcome, overwrite an earlier record, or print arbitrary text.
        try:
            _save(
                directory / "operation-outcome.json",
                {
                    "contract": "restore-preview-operation-outcome/v1",
                    "operation_id": identifier,
                    "status": "unconfirmed",
                    "phase": progress["phase"],
                    "recorded_at": datetime.now(UTC).isoformat(),
                },
            )
        except BaseException:
            pass
        raise PreviewRejected("RESTORE_PREVIEW_UNCONFIRMED", operation_id=identifier) from None


def _preview_root(workspace):
    root = workspace / ".local"
    try:
        files._path(root)
        if not root.exists():
            files._mkdir(root)
        identity = files._inspect(root, directory=True, protected=True)
    except Exception:
        raise PreviewRejected("RESTORE_PREVIEW_CONFIGURATION_INVALID") from None
    return root, identity


def _start(
    options,
    *,
    backup_id,
    port,
    workspace,
    settings,
    identifier,
    directory,
    local_root,
    local_identity,
    frontend_build,
    require_access,
    description,
    phase,
):
    phase("source-identity")
    admin = _admin_url(options)
    original_cluster = _identity(admin, database="postgres")
    _save(directory / "operation-source.json", original_cluster)
    phase("archive-inspect")
    checked_archive = backup.inspect(options, backup_id=backup_id)
    _require(checked_archive.get("status") == "archive_verified")
    # Original restore verifies schema, protections, logical contents, release
    # bytes and toolchain. It always creates and retains a fresh database.
    _require(files._inspect(local_root, directory=True, protected=True) == local_identity)
    phase("restore")
    restored = backup.restore(options, backup_id=backup_id, workspace=workspace)
    _require(
        restored.get("status") == "restored_verified"
        and restored.get("services_started") is False
        and restored.get("target_retained") is True
    )
    _save(directory / "restore.json", restored)
    phase("target-identity")
    target_url = admin.set(database=restored["database"])
    identity = _identity(target_url, database=restored["database"])
    _require(
        identity["system_identifier"] == original_cluster["system_identifier"]
        and identity["owner"] == original_cluster["owner"]
        and identity["owner_oid"] == original_cluster["owner_oid"]
        and identity["oid"] == restored["database_oid"]
        and identity["marker"] == restored["marker"]
    )
    _require(
        preflight_preview_frontend(
            workspace / "frontend/dist/index.html", require_access_capability=require_access
        )
        == frontend_build
    )
    _require(files._inspect(local_root, directory=True, protected=True) == local_identity)
    phase("descriptor")
    _save(directory / "frontend-preflight.json", frontend_build)
    target = Settings(
        database_url=SecretStr(target_url.render_as_string(hide_password=False)),
        static_dir=workspace / "frontend/dist",
        auth_enabled=settings.auth_enabled,
        auth_origin=f"http://127.0.0.1:{port}" if settings.auth_enabled else None,
        auth_password_hash=settings.auth_password_hash,
        **dict.fromkeys(GATES, False),
    )
    descriptor = admit_descriptor(
        {
            "contract": "restore-preview-descriptor/v1",
            "preview_id": identifier,
            "restore_id": restored["restore_id"],
            "backup_id": restored["backup_id"],
            "schema_revision": SCHEMA_REVISION,
            "created_at": datetime.now(UTC).isoformat(),
            "archive_completed_at": checked_archive["completed_at"],
            "origin": f"http://127.0.0.1:{port}",
            "identity": identity,
            "source_fingerprint": expected_identity(target).source_fingerprint,
            "backend_fingerprint": description["backend_fingerprint"],
            "frontend_fingerprint": description["frontend_fingerprint"],
        }
    )
    _save(directory / "descriptor.json", descriptor.model_dump(mode="json"))
    target = target.model_copy(update={"restore_preview_descriptor": directory / "descriptor.json"})
    # Reconstruct Settings, rather than trusting model_copy to run validators.
    target = Settings(**target.model_dump())
    environment = _environment(target)
    python = workspace / "backend/.venv/Scripts/python.exe"
    expected = expected_identity(target)
    startup = time.monotonic() + 30
    phase("prepare")
    prepared = _command(
        directory,
        "prepare",
        [
            str(python),
            "-m",
            "laicai.local_control",
            "prepare",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        environment,
        timeout=5,
    )
    _require(
        set(prepared) == {"contract", "control_directory", "launch_id", "launch_sha256"}
        and prepared["contract"] == control.PREPARED
    )
    # Recheck the listener after prepare. A race never authorizes adoption.
    _require(not control._listeners(port))
    phase("server-start")
    with ExitStack() as stack:
        stdout = stack.enter_context((directory / "api.stdout").open("xb"))
        stderr = stack.enter_context((directory / "api.stderr").open("xb"))
        child = subprocess.Popen(
            [
                str(python),
                "-m",
                "laicai.server",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--control-directory",
                prepared["control_directory"],
            ],
            env=environment,
            cwd=workspace / "backend",
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        launcher = stack.enter_context(control.NativeProcess(child.pid))
        _save(
            directory / "launch-observation.json",
            {"prepared": prepared, "launcher": launcher.identity, "exit_confirmed": False},
        )
        ready = None
        while time.monotonic() < startup:
            _require(child.poll() is None)
            try:
                # Missing ready during normal startup is not STOP authority.
                control_directory, launch, digest = control._launch(prepared["control_directory"])
                candidate, _ = control._ready(control_directory, launch, digest)
            except control.NotReady:
                time.sleep(min(0.1, max(0, startup - time.monotonic())))
                continue
            with control.NativeProcess(candidate["server"]["pid"]) as server:
                _require(server.identity == candidate["server"] and server.exit_code() == 259)
                _require(control._listeners(port) == {server.identity["pid"]})
                phase("probes")
                first = _command(
                    directory,
                    "probe-first",
                    [str(python), "-m", "laicai.local_control", "probe", "--port", str(port)],
                    environment,
                    timeout=min(9, max(0.001, startup - time.monotonic())),
                )
                _ready(first, prepared, expected, launcher)
                _require(first == candidate)
                second = _command(
                    directory,
                    "probe-second",
                    [str(python), "-m", "laicai.local_control", "probe", "--port", str(port)],
                    environment,
                    timeout=min(9, max(0.001, startup - time.monotonic())),
                )
                _ready(second, prepared, expected, launcher)
                _require(
                    first == second
                    and time.monotonic() < startup
                    and launcher.exit_code() == server.exit_code() == 259
                    and control._listeners(port) == {server.identity["pid"]}
                )
                ready = second
                break
        _require(ready is not None)
        _save(directory / "ready-observation.json", ready)
    result = {
        "contract": "restore-preview-started/v1",
        "status": "preview_ready",
        "preview_id": identifier,
        "restore_id": restored["restore_id"],
        "backup_id": backup_id,
        "url": descriptor.origin + "/?page=market",
        "descriptor": str(directory / "descriptor.json"),
        "control_directory": prepared["control_directory"],
        "read_only": True,
        "worker_started": False,
        "target_retained": True,
        "api_instance_id": ready["runtime"]["api_instance_id"],
    }
    _save(directory / "started.json", result)
    return result


def stop(*, descriptor_path):
    """Use only original tickets; no current source, target or auth dependency."""
    descriptor = load_descriptor(descriptor_path)
    directory = descriptor_path.parent
    started, _ = control._read(directory / "started.json")
    _require(
        started["preview_id"] == descriptor.preview_id
        and started["descriptor"] == str(descriptor_path)
    )
    ready, _ = control._read(directory / "ready-observation.json")
    _require(
        ready["control_directory"] == started["control_directory"]
        and ready["runtime"]["api_instance_id"] == started["api_instance_id"]
    )
    completion = control.stop(directory=Path(started["control_directory"]), timeout=30)
    _require(completion["server_exit_code"] == completion["launcher_exit_code"] == 0)
    result = {
        "contract": "restore-preview-stopped/v1",
        "status": "preview_stopped",
        "preview_id": descriptor.preview_id,
        "target_retained": True,
        "completion": completion,
    }
    if (directory / "stopped.json").exists():
        prior, _ = control._read(directory / "stopped.json")
        _require(prior == result)
    else:
        _save(directory / "stopped.json", result)
    return result
