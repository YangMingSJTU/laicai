"""Test-only real interruption bootstrap, never a normal Worker/source collector.

The normal sweep commits real-UTC pending/Started before our callback inherits
its *original* production guard into a stdlib-only child. The controller must
capture that child's exact OS witness before publishing parent-exit. Exit 23
then intentionally bypasses normal cleanup; child-release ends the child with
exit 0. Both processes share one original 30-second watchdog. No source IO,
synthetic production clock, approval, recovery operation or Worker is provided.

Only the parent connects to the ownership-verified manifest DB. The child has
no DSN/environmental PG settings and admits its inherited native guard before
any runtime import. Permanent guard files and all evidence stay controller-owned.
"""

import importlib.util
import json
import math
import os
import re
import subprocess
import sys
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HEAD = "0046_forward_simulation"
CONTRACT = "fund-cash-recovery-process-fixture/v1"
FLAGS = ("LAICAI_FUND_CASH_RECOVERY_PROCESS_FIXTURE", "LAICAI_E2E_DATABASE_ISOLATED")
_FIELDS = {
    "contract",
    "schema_revision",
    "database",
    "oid",
    "marker",
    "directory",
    "nonce",
    "guard_directory",
}
_CONTROLS = (
    "parent-ready.json",
    "child-admitted.json",
    "parent-exit",
    "child-release",
    "parent-failure.json",
    "child-failure.json",
)
_SAFE_ENV = {"SYSTEMROOT", "WINDIR", "TEMP", "TMP", "LANG", "LC_ALL"}
_MAX_SECONDS = 30
_STAGES = {
    "flags": "FIXTURE_FLAGS_REQUIRED",
    "arguments": "FIXTURE_ARGUMENTS_INVALID",
    "deadline": "FIXTURE_DEADLINE_INVALID",
    "manifest": "FIXTURE_MANIFEST_REJECTED",
    "guard_admission": "FIXTURE_INHERITED_GUARD_REJECTED",
    "runtime": "FIXTURE_RUNTIME_IMPORT_FAILED",
    "configuration": "FIXTURE_CONFIGURATION_REJECTED",
    "database": "FIXTURE_DATABASE_IDENTITY_REJECTED",
    "fresh_state": "FIXTURE_FRESH_STATE_REJECTED",
    "sweep": "FIXTURE_SWEEP_DID_NOT_INTERRUPT",
    "pending": "FIXTURE_PENDING_BINDING_REJECTED",
    "guard_handoff": "FIXTURE_GUARD_HANDOFF_FAILED",
    "child_spawn": "FIXTURE_CHILD_SPAWN_FAILED",
    "admission_wait": "FIXTURE_CHILD_ADMISSION_UNCONFIRMED",
    "admission_read": "FIXTURE_CHILD_ADMISSION_READ_FAILED",
    "admission_shape": "FIXTURE_CHILD_ADMISSION_INVALID",
    "admission_pid": "FIXTURE_CHILD_PID_MISMATCH",
    "admission_clock": "FIXTURE_CHILD_CLOCK_INVALID",
    "admission_live": "FIXTURE_CHILD_EXITED_BEFORE_READY",
    "child_birth": "FIXTURE_CHILD_BIRTH_UNCONFIRMED",
    "ready_publish": "FIXTURE_READY_PUBLICATION_FAILED",
    "controller_wait": "FIXTURE_PARENT_EXIT_CONTROL_UNCONFIRMED",
    "child_release": "FIXTURE_CHILD_RELEASE_CONTROL_UNCONFIRMED",
}
_DIAGNOSTIC = {}
_OUTPUT = None


def _mark(stage):
    if stage not in _STAGES:
        raise FixtureRejected()
    _DIAGNOSTIC["stage"] = stage


def _failure_report():
    stage = _DIAGNOSTIC.get("stage", "arguments")
    if stage not in _STAGES:
        stage = "arguments"
    report = {
        "contract": "fund-cash-recovery-process-failure/v1",
        "error": "RECOVERY_PROCESS_FIXTURE_REJECTED",
        "role": _DIAGNOSTIC.get("role", "parent"),
        "stage": stage,
        "reason_code": _STAGES[stage],
        "process_pid": os.getpid(),
        "launcher_pid": _DIAGNOSTIC.get("launcher_pid"),
        "reported_child_pid": _DIAGNOSTIC.get("reported_child_pid"),
        "checked_at": datetime.now(UTC).isoformat(),
        "admission_at": _DIAGNOSTIC.get("admission_at"),
    }
    # No exception object/text/code enters either output. If evidence IO itself
    # failed, stdout still carries this same finite, closed diagnostic.
    if _OUTPUT is not None:
        try:
            name = (
                "child-failure.json" if report["role"] == "guard_child" else "parent-failure.json"
            )
            _publish(_OUTPUT / name, report)
        except BaseException:
            pass
    sys.stdout.write(json.dumps(report, sort_keys=True, separators=(",", ":")) + "\n")


class FixtureRejected(ValueError):
    pass


class FixtureInterrupted(BaseException):
    """Do not let a callback failure become an ordinary source-failed record."""


def _flags():
    if any(os.environ.get(key) != "1" for key in FLAGS):
        raise FixtureRejected()


def _pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise FixtureRejected()
        value[key] = item
    return value


def _path(value):
    if type(value) is not str or not value or ".." in Path(value).parts:
        raise FixtureRejected()
    path = Path(value)
    if not path.is_absolute() or path.resolve() != path.absolute():
        raise FixtureRejected()
    if any(item.is_symlink() or item.is_junction() for item in (path, *path.parents)):
        raise FixtureRejected()
    return path


def _json_read(path, cap=16384):
    path = _path(str(path))
    if not path.is_file() or path.stat().st_size > cap:
        raise FixtureRejected()
    return json.loads(path.read_bytes().decode("utf-8"), object_pairs_hook=_pairs)


def read_manifest(value, *, fresh):
    _flags()
    path = _path(value)
    raw = _json_read(path)
    if (
        type(raw) is not dict
        or set(raw) != _FIELDS
        or raw["contract"] != CONTRACT
        or raw["schema_revision"] != HEAD
        or type(raw["nonce"]) is not str
        or re.fullmatch(r"[0-9a-f]{32}", raw["nonce"]) is None
        or type(raw["database"]) is not str
        or re.fullmatch(r"laicai_test_process_[0-9a-f]{32}", raw["database"]) is None
        or type(raw["oid"]) is not int
        or not 0 < raw["oid"] < 2**32
        or type(raw["marker"]) is not str
        or re.fullmatch(r"laicai-process-smoke-owner:[0-9a-f]{32}", raw["marker"]) is None
    ):
        raise FixtureRejected()
    output = _path(raw["directory"])
    guards = _path(raw["guard_directory"])
    if (
        output != ROOT.resolve() / "artifacts" / ("fund-cash-recovery-process-" + raw["nonce"])
        or path != output / "fixture-manifest.json"
        or guards != output / "guards"
        or not output.is_dir()
        or not guards.is_dir()
    ):
        raise FixtureRejected()
    if fresh and (
        any(
            (output / name).exists() or (output / (name + ".pending")).exists()
            for name in _CONTROLS
        )
        or any(guards.iterdir())
    ):
        raise FixtureRejected()
    return raw


def _publish(path, value):
    """Exclusive complete pending file, fsync, then no-overwrite Windows rename."""
    path = _path(str(path))
    pending = path.with_name(path.name + ".pending")
    if path.exists():
        raise FixtureRejected()
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    if len(raw) > 16384:
        raise FixtureRejected()
    with pending.open("xb") as target:
        target.write(raw)
        target.flush()
        os.fsync(target.fileno())
    # This is a private controller-owned directory, not an adversarial namespace.
    if path.exists():
        raise FixtureRejected()
    os.rename(pending, path)


def _control(path, nonce):
    if not path.exists():
        return False
    _path(str(path))
    if (
        not path.is_file()
        or path.stat().st_size != 33
        or path.read_bytes() != (nonce + "\n").encode()
    ):
        raise FixtureRejected()
    return True


def _remaining(deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise FixtureRejected()
    return remaining


def _watchdog(deadline):
    timer = threading.Timer(_remaining(deadline), lambda: os._exit(24))
    timer.daemon = True
    timer.start()
    return timer


def _guard_admit(handle, anchor):
    # Reuse the production stdlib bootstrap, never duplicate native guard IO.
    path = ROOT / "backend/src/laicai/market/providers/_sse_fund_cash_bootstrap.py"
    spec = importlib.util.spec_from_file_location("_cash_fixture_guard_bootstrap", path)
    if spec is None or spec.loader is None:
        raise FixtureRejected()
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module._admit_guard(handle, anchor)


def _child_environment():
    result = {key: value for key, value in os.environ.items() if key.upper() in _SAFE_ENV}
    result.update({key: "1" for key in FLAGS})
    result["PYTHONIOENCODING"] = "utf-8"
    return result


def _birth(child):
    """Read creation identity of our existing Popen handle; controller owns witness."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes as w

        api = ctypes.WinDLL("kernel32", use_last_error=True)
        api.GetProcessTimes.argtypes = [w.HANDLE, *([ctypes.POINTER(w.FILETIME)] * 4)]
        api.GetProcessTimes.restype = w.BOOL
        stamps = [w.FILETIME() for _ in range(4)]
        if not api.GetProcessTimes(int(child._handle), *(ctypes.byref(item) for item in stamps)):
            raise FixtureRejected()
        return str((stamps[0].dwHighDateTime << 32) | stamps[0].dwLowDateTime)
    status = Path(f"/proc/{child.pid}/stat").read_bytes()
    return status.rsplit(b") ", 1)[1].split()[19].decode("ascii")


def _guard_child(path, handle, anchor, deadline):
    global _OUTPUT

    _mark("guard_admission")
    _guard_admit(handle, anchor)  # Before manifest processing or runtime imports.
    _mark("manifest")
    manifest = read_manifest(path, fresh=False)
    output = Path(manifest["directory"])
    _OUTPUT = output
    _mark("ready_publish")
    _publish(
        output / "child-admitted.json",
        {
            "contract": "fund-cash-recovery-guard-child/v1",
            "pid": os.getpid(),
            "admitted_at": datetime.now(UTC).isoformat(),
        },
    )
    _mark("child_release")
    while not _control(output / "child-release", manifest["nonce"]):
        _remaining(deadline)
        time.sleep(0.025)
    return 0


def _load_runtime():
    # Parent-only. -I avoids user/editable startup; this exact checkout is explicit.
    sys.path.insert(0, str(ROOT / "backend/src"))
    from sqlalchemy import text
    from sqlalchemy.engine import make_url
    from sqlalchemy.orm import Session

    from laicai.market import fund_cash_recovery as recovery
    from laicai.market import fund_cash_recovery_contract as contract
    from laicai.market import fund_cash_recovery_store as journal
    from laicai.market import fund_cash_refresh as refresh
    from laicai.market.fund_cash_refresh_contract import encode_record
    from laicai.platform.config import Settings
    from laicai.platform.database import create_database_engine
    from laicai.platform.health import SCHEMA_REVISION

    return {
        "text": text,
        "make_url": make_url,
        "Session": Session,
        "recovery": recovery,
        "contract": contract,
        "journal": journal,
        "refresh": refresh,
        "encode_record": encode_record,
        "Settings": Settings,
        "create_database_engine": create_database_engine,
        "SCHEMA_REVISION": SCHEMA_REVISION,
    }


def _settings(runtime, manifest):
    if any(key.upper().startswith("PG") for key in os.environ):
        raise FixtureRejected()
    settings = runtime["Settings"]()
    url = runtime["make_url"](settings.require_database_url())
    if (
        url.drivername != "postgresql+psycopg"
        or (url.host, url.port, url.username, url.database)
        != ("127.0.0.1", 15432, "laicai", manifest["database"])
        or not url.password
        or url.query
        or settings.static_dir is not None
        or not settings.fund_cash_sources_enabled
        or any(
            getattr(settings, key)
            for key in (
                "market_collection_enabled",
                "fund_distributions_enabled",
                "fund_profiles_enabled",
                "stock_profiles_enabled",
                "stock_daily_display_enabled",
                "incident_monitor_enabled",
            )
        )
        or os.environ.get("LAICAI_FUND_CASH_GUARD_DIR") != manifest["guard_directory"]
        or runtime["SCHEMA_REVISION"] != HEAD
    ):
        raise FixtureRejected()
    return settings


def _identity(runtime, engine, manifest):
    with engine.connect() as connection:
        row = connection.execute(
            runtime["text"](
                "SELECT current_database(),d.oid,shobj_description(d.oid,'pg_database'),"
                "pg_get_userbyid(d.datdba)=current_user FROM pg_database d "
                "WHERE datname=current_database()"
            )
        ).one()
        head = connection.scalar(runtime["text"]("SELECT version_num FROM alembic_version"))
    if (
        type(row[1]) is not int
        or row[3] is not True
        or tuple(row) != (manifest["database"], manifest["oid"], manifest["marker"], True)
        or head != HEAD
    ):
        raise FixtureRejected()


def _pending(runtime, engine, manifest, held, parent_started_at):
    checked = datetime.now(UTC)
    with runtime["Session"](engine, autoflush=False) as session:
        _identity(runtime, engine, manifest)
        record = runtime["refresh"]._validated_state(session, checked_at=checked)
        current = runtime["journal"].load_state(session, now=checked)
        values = runtime["refresh"]._values(session)
    if (
        record is None
        or record.outcome != "in_progress"
        or record.finished is not None
        or record.next_attempt is not None
        or record.success is not None
        or record.failures != 0
        or not parent_started_at <= record.attempt <= checked
        or current.ordinal != 1
        or current.started is None
        or current.rearm is not None
        or current.consumed is not None
        or current.started.source_head is not None
        or current.started.database_name != manifest["database"]
        or current.started.database_oid != manifest["oid"]
        or current.started.attempt_at != record.attempt.isoformat()
        or current.started.original_pending_digest != runtime["contract"].pending_digest(record)
        or current.started.guard.model_dump(mode="json") != held.anchor()
        or values != runtime["encode_record"](record)
    ):
        raise FixtureRejected()
    return values, current.started.model_dump(mode="json")


def _capture_factory(original, captured):
    def create(*args, **kwargs):
        if captured:
            raise FixtureRejected()
        held = original(*args, **kwargs)
        captured.append(held)
        return held

    return create


def _interrupt(runtime, engine, manifest, path, captured, started_at, deadline):
    _mark("pending")
    if len(captured) != 1:
        raise FixtureRejected()
    held = captured[0]
    values, started = _pending(runtime, engine, manifest, held, started_at)
    output = Path(manifest["directory"])
    _mark("guard_handoff")
    with (output / "child.stdout").open("xb") as stdout, held.inheritance() as inherited:
        command = [
            sys._base_executable,
            "-I",
            "-S",
            str(Path(__file__).resolve()),
            "--guard-child",
            str(path),
            *inherited["arguments"],
            repr(deadline),
        ]
        _mark("child_spawn")
        child = subprocess.Popen(
            command,
            cwd=ROOT,
            env=_child_environment(),
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            **inherited["popen_options"],
        )
        _DIAGNOSTIC["launcher_pid"] = child.pid
        _mark("guard_handoff")
    admission = output / "child-admitted.json"
    _mark("admission_wait")
    while not admission.exists():
        if child.poll() is not None:
            raise FixtureRejected()
        _remaining(deadline)
        time.sleep(0.025)
    _mark("admission_read")
    raw = _json_read(admission)
    _mark("admission_shape")
    if (
        type(raw) is not dict
        or set(raw) != {"contract", "pid", "admitted_at"}
        or raw["contract"] != "fund-cash-recovery-guard-child/v1"
        or type(raw["pid"]) is not int
        or raw["pid"] <= 0
    ):
        raise FixtureRejected()
    _DIAGNOSTIC["reported_child_pid"] = raw["pid"]
    _mark("admission_pid")
    if raw["pid"] != child.pid:
        raise FixtureRejected()
    _mark("admission_clock")
    admitted_at = datetime.fromisoformat(raw["admitted_at"])
    if admitted_at.utcoffset() != timedelta(0) or not started_at <= admitted_at <= datetime.now(
        UTC
    ):
        raise FixtureRejected()
    _DIAGNOSTIC["admission_at"] = admitted_at.isoformat()
    _mark("admission_live")
    if child.poll() is not None:
        raise FixtureRejected()
    _mark("child_birth")
    birth = _birth(child)
    _mark("ready_publish")
    _publish(
        output / "parent-ready.json",
        {
            "contract": "fund-cash-recovery-process-ready/v1",
            "schema_revision": HEAD,
            "database": manifest["database"],
            "oid": manifest["oid"],
            "marker": manifest["marker"],
            "parent_pid": os.getpid(),
            "parent_started_at": started_at.isoformat(),
            "child_pid": child.pid,
            "birth": birth,
            "pending_values": values,
            "original_started": started,
            "child_admitted_at": raw["admitted_at"],
        },
    )
    _mark("controller_wait")
    while not _control(output / "parent-exit", manifest["nonce"]):
        if child.poll() is not None:
            raise FixtureRejected()
        _remaining(deadline)
        time.sleep(0.025)
    if child.poll() is not None:
        raise FixtureRejected()
    os._exit(23)
    raise FixtureInterrupted()  # Defensive if a test substitutes os._exit.


def _parent(path, manifest, deadline):
    from unittest.mock import patch

    _mark("runtime")
    runtime = _load_runtime()
    _mark("configuration")
    settings = _settings(runtime, manifest)
    started_at = datetime.now(UTC)
    engine = runtime["create_database_engine"](settings)
    try:
        _mark("database")
        _identity(runtime, engine, manifest)
        _mark("fresh_state")
        with runtime["Session"](engine, autoflush=False) as session:
            now = datetime.now(UTC)
            if (
                runtime["refresh"]._validated_state(session, checked_at=now) is not None
                or runtime["journal"].load_state(session, now=now).started is not None
                or runtime["recovery"]._head(session, now) is not None
            ):
                raise FixtureRejected()
        captured = []

        def callback():
            try:
                _interrupt(runtime, engine, manifest, path, captured, started_at, deadline)
            except BaseException:
                # sweep catches ordinary Exception as a known source failure. This
                # test interruption must leave the already committed pending alone.
                raise FixtureInterrupted() from None

        original = runtime["recovery"].guards.create_guard
        with patch.object(
            runtime["recovery"].guards, "create_guard", _capture_factory(original, captured)
        ):
            _mark("sweep")
            runtime["refresh"].sweep(engine, now=datetime.now(UTC), collect=callback)
        raise FixtureRejected()  # A returned/not_due sweep did not manufacture interruption.
    finally:
        engine.dispose()


def main(argv=None):
    global _OUTPUT

    argv = list(sys.argv[1:] if argv is None else argv)
    _OUTPUT = None
    _DIAGNOSTIC.clear()
    _DIAGNOSTIC["role"] = "guard_child" if argv[:1] == ["--guard-child"] else "parent"
    timer = None
    try:
        _mark("flags")
        _flags()
        _mark("arguments")
        if len(argv) == 2 and argv[0] == "--manifest":
            deadline = time.monotonic() + _MAX_SECONDS
            timer = _watchdog(deadline)
            _mark("manifest")
            manifest = read_manifest(argv[1], fresh=True)
            _OUTPUT = Path(manifest["directory"])
            return _parent(Path(argv[1]), manifest, deadline)
        if len(argv) == 5 and argv[0] == "--guard-child":
            _mark("deadline")
            deadline = float(argv[4])
            if not math.isfinite(deadline) or not 0 < deadline - time.monotonic() <= _MAX_SECONDS:
                raise FixtureRejected()
            timer = _watchdog(deadline)
            return _guard_child(argv[1], argv[2], argv[3], deadline)
        raise FixtureRejected()
    except BaseException:
        _failure_report()
        return 2
    finally:
        if timer is not None:
            timer.cancel()


if __name__ == "__main__":
    raise SystemExit(main())
