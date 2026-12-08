"""Finite TEST controller around the ORIGINAL persistent Worker; import starts nothing.

The private STOP transport is acceptance-only. Unknown exit/drain never kills a
process or authorizes database cleanup. This is not a production stop command.
"""

import asyncio
import ctypes
import hashlib
import math
import os
import secrets
import subprocess
import sys
import threading
import time
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import current_api_monitor_process as files
import current_worker_alert_control as control
import current_worker_partial_process as base
from process_database_support import RedactedEnvironment

CONTRACT = "current-worker-alert-process/v1"
HEAD = base.HEAD
MANIFEST_HASH = "LAICAI_CURRENT_WORKER_ALERT_MANIFEST_SHA256"
FLAGS = {"LAICAI_WORKER_ALERT_RECOVERY_ACCEPTANCE", "LAICAI_E2E_DATABASE_ISOLATED"}
MAX_SECONDS, READY_SECONDS, GRACEFUL_SECONDS = 300, 20, 20
MANIFEST_KEYS = {
    "contract",
    "worker_id",
    "stop_nonce",
    "base_manifest_path",
    "base_manifest_sha256",
    "fault",
    "created_at",
}
BOOTSTRAP = base.BOOTSTRAP.replace("current_worker_partial_process", "current_worker_alert_process")


class WorkerProcessError(RuntimeError):
    def __init__(self, code="CURRENT_ALERT_WORKER_OUTCOME_UNCONFIRMED"):
        self.code = (
            code
            if type(code) is str and code in control._CODES
            else ("CURRENT_ALERT_WORKER_OUTCOME_UNCONFIRMED")
        )
        self.retain_required = True
        self.child_exit_confirmed = None
        self.process_identity = self.native_output = self.process = None
        super().__init__(self.code)


def reject(suffix):
    raise WorkerProcessError("CURRENT_ALERT_WORKER_" + suffix) from None


def _require_flags():
    if any(os.environ.get(key) != "1" for key in FLAGS) or any(
        key.upper().startswith("PG") for key in os.environ
    ):
        reject("INPUT_INVALID")


def _manifest(path, expected_hash):
    try:
        path = files.local_path(path)
        raw = files.read_bounded(path, base.MAX_MANIFEST_BYTES)
        if path.name != "manifest.json" or hashlib.sha256(raw).hexdigest() != expected_hash:
            raise ValueError
        value = files.strict_json(raw)
        if (
            type(value) is not dict
            or set(value) != MANIFEST_KEYS
            or value["contract"] != CONTRACT
            or type(value["worker_id"]) is not str
            or not control._NONCE.fullmatch(value["worker_id"])
            or type(value["stop_nonce"]) is not str
            or not control._HASH.fullmatch(value["stop_nonce"])
            or type(value["base_manifest_sha256"]) is not str
            or not control._HASH.fullmatch(value["base_manifest_sha256"])
            or not base._clock(value["created_at"]) <= datetime.now(UTC)
        ):
            raise ValueError
        original_path = files.local_path(value["base_manifest_path"])
        original = base.load_manifest(original_path, expected_hash=value["base_manifest_sha256"])
        if original["target_identity"] is not None:
            raise ValueError
        control.fault_spec(value["fault"], original["fixture"])
        return value, original
    except Exception:
        reject("INPUT_INVALID")


def direct_python_command(path):
    result = base.direct_python_command(path)
    result[6] = BOOTSTRAP
    return result


def checked_environment(settings, path, manifest, original, digest):
    _require_flags()
    try:
        url = base._settings(settings, original["source_identity"])
        if settings.auth_enabled is not False or settings.static_dir is not None:
            raise ValueError
        if _manifest(path, digest)[0] != manifest:
            raise ValueError
        environment = RedactedEnvironment(
            {key.upper(): value for key, value in os.environ.items() if key.upper() in base.OS_KEYS}
        )
        environment.update(dict.fromkeys(base.GATES, "0"))
        environment.update(dict.fromkeys(FLAGS, "1"))
        environment.update(
            LAICAI_DATABASE_URL=url,
            LAICAI_TEST_DATABASE_URL=url,
            LAICAI_DB_CONNECT_TIMEOUT=str(settings.db_connect_timeout),
            PYTHONUNBUFFERED="1",
            PYTHONIOENCODING="utf-8",
        )
        environment[MANIFEST_HASH] = digest
        return environment
    except Exception:
        reject("INPUT_INVALID")


def _ready(path, actor):
    value = files.strict_json(files.read_bounded(path, control.MAX_READY))
    if (
        type(value) is not dict
        or set(value) != {"contract", "actor", "consumer", "recorded_at"}
        or value["contract"] != control.READY
        or value["actor"] != actor
        or type(value["consumer"]) is not dict
        or set(value["consumer"]) != {"worker_id", "heartbeat_at", "presence_pid"}
        or any(
            type(value["consumer"][key]) is not int or not 0 < value["consumer"][key] < 2**32
            for key in ("worker_id", "presence_pid")
        )
        or not base._clock(value["consumer"]["heartbeat_at"])
        <= base._clock(value["recorded_at"])
        <= datetime.now(UTC)
    ):
        reject("CONTROL_INVALID")
    return value


def _fault(path, actor, target):
    raw = files.read_bounded(path, control.MAX_FAULT)
    value = files.strict_json(raw)
    if (
        type(value) is not dict
        or set(value)
        != {
            "contract",
            "actor",
            "target",
            "attempt",
            "token_sha256",
            "reader_now",
            "read_returned_at",
            "fault",
            "original_receipt_validated",
        }
        or value["contract"] != control.FAULT
        or value["actor"] != actor
        or value["target"] != target
        or type(value["attempt"]) is not int
        or value["attempt"] != 1
        or type(value["token_sha256"]) is not str
        or not control._HASH.fullmatch(value["token_sha256"])
        or value["fault"] != "TEST_POST_READ_DELIVERY_TIMEOUT"
        or value["original_receipt_validated"] is not True
        or not base._clock(target["due_at"])
        <= base._clock(value["reader_now"])
        <= base._clock(value["read_returned_at"])
        <= datetime.now(UTC)
        or raw != files.json_bytes(value)
    ):
        reject("FAULT_WITNESS_UNCONFIRMED")
    return value, hashlib.sha256(raw).hexdigest()


def _checkpoint(path, actor, ready, ready_hash, stop_hash, target):
    value = files.strict_json(files.read_bounded(path, control.MAX_CHECKPOINT))
    if (
        type(value) is not dict
        or set(value)
        != {
            "contract",
            "actor",
            "ready_sha256",
            "stop_sha256",
            "stop_received_at",
            "consumer_cancelled_at",
            "consumer_returned_at",
            "normal_main_returned_at",
            "recorded_at",
            "consumer_id",
            "consumer_unregistered",
            "forced_job_abort",
            "scanner",
            "cleanup_confirmed",
            "fault_sha256",
        }
        or value["contract"] != control.SHUTDOWN
        or value["actor"] != actor
        or value["ready_sha256"] != ready_hash
        or value["stop_sha256"] != stop_hash
        or value["consumer_id"] != ready["consumer"]["worker_id"]
        or type(value["consumer_id"]) is not int
        or value["consumer_unregistered"] is not True
        or value["forced_job_abort"] is not False
        or value["cleanup_confirmed"] is not True
    ):
        reject("CONTROL_INVALID")
    clocks = (
        [base._clock(ready["recorded_at"])]
        + [
            base._clock(value[key])
            for key in (
                "stop_received_at",
                "consumer_cancelled_at",
                "consumer_returned_at",
                "normal_main_returned_at",
                "recorded_at",
            )
        ]
        + [datetime.now(UTC)]
    )
    if any(left > right for left, right in zip(clocks, clocks[1:], strict=False)):
        reject("CONTROL_INVALID")
    scan = value["scanner"]
    if (
        type(scan) is not dict
        or set(scan) != {"entered", "finished", "active", "failed", "first_at", "last_at"}
        or type(scan["entered"]) is not int
        or not 1 <= scan["entered"] <= 10
        or type(scan["finished"]) is not int
        or scan["finished"] != scan["entered"]
        or type(scan["active"]) is not int
        or scan["active"] != 0
        or scan["failed"] is not False
        or not base._clock(scan["first_at"])
        <= base._clock(scan["last_at"])
        <= base._clock(value["normal_main_returned_at"])
    ):
        reject("SCAN_UNCONFIRMED")
    fault, fault_hash = _fault(path.with_name("fault.json"), actor, target)
    if fault_hash != value["fault_sha256"] or not (
        base._clock(fault["read_returned_at"]) <= base._clock(value["stop_received_at"])
    ):
        reject("FAULT_WITNESS_UNCONFIRMED")
    return value


class OwnedWorker:
    """The retained original native child; no terminate/kill success fallback exists."""

    def __init__(
        self,
        child,
        manifest_path,
        manifest,
        digest,
        birth,
        readers,
        threads,
        timeout,
        *,
        started_at=None,
        deadline=None,
    ):
        self.child, self.path, self.manifest, self.digest = child, manifest_path, manifest, digest
        self.birth, self.readers, self.threads = birth, readers, threads
        self.actor = control.actor_for(manifest, digest, birth)
        self.deadline = time.monotonic() + timeout if deadline is None else deadline
        self.started_at = datetime.now(UTC).isoformat() if started_at is None else started_at
        self._ready = self._ready_hash = self._receipt = self._failure = None
        self._stop_attempted = False
        self.fault_path = self.path.with_name("fault.json")

    @property
    def receipt(self):
        return None if self._receipt is None else files.strict_json(files.json_bytes(self._receipt))

    def _unknown(self, suffix):
        error = WorkerProcessError("CURRENT_ALERT_WORKER_" + suffix)
        error.process, error.process_identity = self.child, self.birth
        try:
            error.child_exit_confirmed = type(self.child.poll()) is int
        except BaseException:
            pass
        try:
            error.native_output = {
                name: {
                    "bytes": reader.bytes,
                    "sha256": reader.digest.hexdigest(),
                    "capture_complete": reader.finished and not reader.failed,
                }
                for name, reader in zip(("stdout", "stderr"), self.readers, strict=True)
            }
        except BaseException:
            pass
        self._failure = self._failure or error
        return error

    def check(self):
        if self._failure is not None:
            raise self._failure
        if self._receipt is not None:
            return
        try:
            if self.child.poll() is not None or any(reader.failed for reader in self.readers):
                raise self._unknown("OUTCOME_UNCONFIRMED")
            if not self._stop_attempted and time.monotonic() >= self.deadline:
                raise self._unknown("TIMEOUT_UNCONFIRMED")
            if base._birth(self.child) != self.birth:
                raise self._unknown("OUTCOME_UNCONFIRMED")
        except WorkerProcessError:
            raise
        except BaseException as primary:
            error = self._unknown("OUTCOME_UNCONFIRMED")
            if not isinstance(primary, Exception):
                raise BaseExceptionGroup(
                    "Owned Worker check interrupted", [primary, error]
                ) from None
            raise error from None

    def wait_ready(self, timeout=READY_SECONDS):
        if type(timeout) not in (int, float) or not math.isfinite(timeout) or not 0 < timeout <= 20:
            raise self._unknown("INPUT_INVALID")
        deadline = min(self.deadline, time.monotonic() + timeout)
        try:
            while self._ready is None:
                self.check()
                if time.monotonic() >= deadline:
                    raise self._unknown("TIMEOUT_UNCONFIRMED")
                path = self.path.with_name("ready.json")
                if path.exists():
                    self._ready = _ready(path, self.actor)
                    self._ready_hash = hashlib.sha256(
                        files.read_bounded(path, control.MAX_READY)
                    ).hexdigest()
                    self.check()
                    break
                time.sleep(min(0.025, max(0, deadline - time.monotonic())))
            return files.strict_json(files.json_bytes(self._ready))
        except BaseException as error:
            if type(error) is WorkerProcessError:
                raise
            if not isinstance(error, Exception):
                raise BaseExceptionGroup(
                    "Owned Worker control interrupted", [error, self._unknown("CONTROL_INVALID")]
                ) from None
            raise self._unknown("CONTROL_INVALID") from None

    def stop(self):
        if self._receipt is not None:
            return self.receipt
        if self._stop_attempted:
            raise self._failure or self._unknown("OUTCOME_UNCONFIRMED")
        self.wait_ready()
        self.check()
        self._stop_attempted = True
        deadline = time.monotonic() + GRACEFUL_SECONDS
        try:
            stop_hash = files.publish_stop(
                self.path.with_name("STOP"),
                control.stop_value(self.manifest, self.actor, self._ready_hash),
            )
            code = self.child.wait(timeout=max(0, deadline - time.monotonic()))
            if type(code) is not int or code != 0 or base._birth(self.child) != self.birth:
                raise ValueError
            for thread in self.threads:
                thread.join(timeout=max(0, deadline - time.monotonic()))
            if any(thread.is_alive() for thread in self.threads) or any(
                not reader.finished or reader.failed for reader in self.readers
            ):
                raise ValueError
            checkpoint = _checkpoint(
                self.path.with_name("shutdown-checkpoint.json"),
                self.actor,
                self._ready,
                self._ready_hash,
                stop_hash,
                self.manifest["fault"],
            )
            if (
                _ready(self.path.with_name("ready.json"), self.actor) != self._ready
                or hashlib.sha256(
                    files.read_bounded(self.path.with_name("ready.json"), control.MAX_READY)
                ).hexdigest()
                != self._ready_hash
                or control.read_stop(
                    self.path.with_name("STOP"),
                    control.stop_value(self.manifest, self.actor, self._ready_hash),
                )
                != stop_hash
            ):
                raise ValueError
            events = self.readers[1].events
            lifecycle = [event for event in events if event["event"] != "process_diagnostic"]
            if [event["event"] for event in lifecycle] != [
                "worker_started",
                "worker_stopped",
            ]:
                raise ValueError
            finished_at = datetime.now(UTC).isoformat()
            log = files.read_bounded(self.path.with_name("worker.log"), base.MAX_LOG_BYTES)
            if (
                len(log) != self.readers[1].bytes
                or hashlib.sha256(log).hexdigest() != self.readers[1].digest.hexdigest()
                or self.readers[0].bytes != 0
                or any(
                    not base._clock(self.started_at)
                    <= base._clock(event["time"]) + timedelta(milliseconds=1)
                    <= base._clock(finished_at) + timedelta(milliseconds=1)
                    for event in events
                )
                or any(
                    base._clock(a["time"]) > base._clock(b["time"])
                    for a, b in zip(events, events[1:], strict=False)
                )
                or not base._clock(lifecycle[0]["time"])
                <= base._clock(self._ready["recorded_at"])
                <= base._clock(checkpoint["consumer_returned_at"])
                <= base._clock(lifecycle[-1]["time"]) + timedelta(milliseconds=1)
                <= base._clock(checkpoint["normal_main_returned_at"]) + timedelta(milliseconds=1)
            ):
                raise ValueError
            self._receipt = {
                "contract": CONTRACT,
                "status": "stopped_verified",
                "graceful": True,
                "pid": self.birth["pid"],
                "process_identity": self.birth,
                "exit_code": code,
                "started_at": self.started_at,
                "finished_at": finished_at,
                "manifest_sha256": self.digest,
                "ready": self._ready,
                "checkpoint": checkpoint,
                "stdout": {
                    "bytes": self.readers[0].bytes,
                    "sha256": self.readers[0].digest.hexdigest(),
                },
                "stderr": {
                    "path": str(self.path.with_name("worker.log")),
                    "bytes": self.readers[1].bytes,
                    "sha256": self.readers[1].digest.hexdigest(),
                },
                "events": events,
            }
            return self.receipt
        except BaseException as error:
            unknown = self._unknown("OUTCOME_UNCONFIRMED")
            if not isinstance(error, Exception):
                raise BaseExceptionGroup(
                    "Owned Worker stop interrupted", [error, unknown]
                ) from None
            raise unknown from None


@contextmanager
def owned_worker(settings, base_manifest_path, *, output_dir, fault, timeout=MAX_SECONDS):
    _require_flags()
    if (
        type(timeout) not in (int, float)
        or not math.isfinite(timeout)
        or not 0 < timeout <= MAX_SECONDS
    ):
        reject("INPUT_INVALID")
    path = files.local_path(base_manifest_path)
    base_raw = files.read_bounded(path, base.MAX_MANIFEST_BYTES)
    original = base.load_manifest(path, expected_hash=hashlib.sha256(base_raw).hexdigest())
    fault = control.fault_spec(fault, original["fixture"])
    directory = files.local_path(output_dir)
    if directory.exists() or original["target_identity"] is not None:
        reject("INPUT_INVALID")
    directory.mkdir(mode=0o700)
    manifest_path = directory / "manifest.json"
    manifest = {
        "contract": CONTRACT,
        "worker_id": uuid4().hex,
        "stop_nonce": secrets.token_hex(32),
        "base_manifest_path": str(path),
        "base_manifest_sha256": hashlib.sha256(base_raw).hexdigest(),
        "fault": fault,
        "created_at": datetime.now(UTC).isoformat(),
    }
    digest = files.write_new(manifest_path, manifest, cap=base.MAX_MANIFEST_BYTES)
    environment = checked_environment(settings, manifest_path, manifest, original, digest)
    command = direct_python_command(manifest_path)
    readers, threads, child, handle = [], [], None, None
    started_at, deadline = datetime.now(UTC).isoformat(), time.monotonic() + timeout
    try:
        handle = (directory / "worker.log").open("xb")
        child = subprocess.Popen(
            command,
            cwd=base.BACKEND,
            env=environment.copy(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
        )
        birth = base._birth(child)
        readers = [base._Reader(child.stdout), base._Reader(child.stderr, handle)]
        handle = None
        for reader in readers:
            thread = threading.Thread(target=reader.read, daemon=True)
            threads.append(thread)
            thread.start()
        owned = OwnedWorker(
            child,
            manifest_path,
            manifest,
            digest,
            birth,
            readers,
            threads,
            timeout,
            started_at=started_at,
            deadline=deadline,
        )
    except BaseException as primary:
        if handle is not None:
            try:
                handle.close()
            except BaseException:
                pass
        error = WorkerProcessError()
        error.process = child
        if child is not None:
            try:
                error.process_identity = base._birth(child)
                error.child_exit_confirmed = type(child.poll()) is int
            except BaseException:
                pass
        if not isinstance(primary, Exception):
            raise BaseExceptionGroup("Owned Worker launch interrupted", [primary, error]) from None
        raise error from None
    primary = None
    try:
        yield owned
    except BaseException as error:
        primary = error
    try:
        owned.stop()
    except BaseException as cleanup:
        if primary is not None:
            raise BaseExceptionGroup(
                "Owned Worker body and stop unconfirmed", [primary, cleanup]
            ) from None
        raise
    if primary is not None:
        raise primary from None


def _self_birth():
    if sys.platform != "win32":
        control.abort("INPUT_INVALID")
    from ctypes import wintypes

    function = ctypes.WinDLL("kernel32", use_last_error=True).GetCurrentProcess
    function.argtypes, function.restype = [], wintypes.HANDLE
    return base._birth(type("Self", (), {"pid": os.getpid(), "_handle": function()})())


def worker_fixture(path):
    _require_flags()
    allowed = (
        base.OS_KEYS
        | base.GATES
        | FLAGS
        | {
            MANIFEST_HASH,
            "LAICAI_DATABASE_URL",
            "LAICAI_TEST_DATABASE_URL",
            "LAICAI_DB_CONNECT_TIMEOUT",
            "PYTHONUNBUFFERED",
            "PYTHONIOENCODING",
        }
    )
    if (
        not set(os.environ) <= allowed
        or any(os.environ.get(key) != "0" for key in base.GATES)
        or os.environ.get("LAICAI_DATABASE_URL") != os.environ.get("LAICAI_TEST_DATABASE_URL")
    ):
        control.abort("INPUT_INVALID")
    manifest_hash = os.environ.get(MANIFEST_HASH)
    manifest, original = _manifest(path, manifest_hash)
    birth = _self_birth()
    actor = control.actor_for(manifest, manifest_hash, birth)
    directory = path.parent
    if any(
        (directory / name).exists()
        for name in ("STOP", "STOP.pending", "ready.json", "fault.json", "shutdown-checkpoint.json")
    ):
        control.abort("CONTROL_INVALID")
    with redirect_stdout(base._Discard()), redirect_stderr(base._Discard()):
        import current_worker_confirmation_acceptance as common
        import current_worker_partial_fixture as fixture
        import procrastinate
        from sqlalchemy import text

        from laicai import worker
        from laicai.execution import accounts, comparison_service, evidence, valuation_service
        from laicai.market.profile_collection import _dispose
        from laicai.platform.config import Settings
        from laicai.platform.database import create_database_engine
        from laicai.platform.worker_scans import WorkerScans

    fixture.validate_descriptor(original["fixture"])
    if any(
        original[key] != value
        for key, value in {
            "financial_environment": accounts.environment_manifest(),
            "valuation_environment": valuation_service.manifest(),
            "comparison_environment": comparison_service.manifest(),
        }.items()
    ):
        control.abort("INPUT_INVALID")
    settings = Settings()
    base._settings(settings, original["source_identity"])
    engine, scans, cleanup = (
        create_database_engine(settings),
        control.ScanWitness(),
        control.CleanupWitness(),
    )
    fault = control.FaultGate(manifest, actor, directory / "fault.json", original)
    state = None

    def observe_registration(identifier, *, present):
        with cleanup.watching(), common.read_session(engine) as session:
            base._actual(session, original["source_identity"])
            row = session.execute(
                text("SELECT id,last_heartbeat FROM procrastinate_workers WHERE id=:id"),
                {"id": identifier},
            ).one_or_none()
            if not present:
                return row is None
            if row is None:
                return None
            pids = session.scalars(
                text(
                    "SELECT pid FROM pg_locks WHERE database=(SELECT oid FROM pg_database "
                    "WHERE datname=current_database()) AND locktype='advisory' "
                    "AND classid=91816 AND objid=20261016 AND objsubid=2 AND granted"
                )
            ).all()
            if len(pids) != 1 or type(pids[0]) is not int:
                control.abort("CONSUMER_INVALID")
            return {
                "worker_id": row[0],
                "heartbeat_at": row[1].astimezone(UTC).isoformat(),
                "presence_pid": pids[0],
            }

    async def registered(identifier):
        return await asyncio.to_thread(observe_registration, identifier, present=True)

    async def unregistered(identifier):
        return await asyncio.to_thread(observe_registration, identifier, present=False)

    state = control.CooperativeConsumer(
        manifest,
        actor,
        directory,
        deadline=time.monotonic() + MAX_SECONDS,
        registered=registered,
        unregistered=unregistered,
        faults=fault,
        scans=scans,
    )
    original_consumer, original_scan, original_reader, original_run = (
        procrastinate.App.run_worker_async,
        WorkerScans.run_cycle,
        evidence.latest_evidence,
        worker._run,
    )

    async def consume(app, **kwargs):
        return await state.run(original_consumer.__get__(app), app, kwargs)

    def scan(instance, *args, **kwargs):
        return scans.call(original_scan, instance, *args, **kwargs)

    def reader(session, **kwargs):
        return fault.read(original_reader, session, **kwargs)

    def run(*args, **kwargs):
        # worker.main has configured its normal safe sink before this boundary.
        with cleanup.watching():
            return original_run(*args, **kwargs)

    primary = None
    try:
        with ExitStack() as supplied:
            with cleanup.watching(), common.read_session(engine) as session:
                base._actual(session, original["source_identity"])
                supplied.enter_context(
                    fixture.provide_inputs(session, original["fixture"], datetime.now(UTC))
                )
            with (
                patch.object(procrastinate.App, "run_worker_async", consume),
                patch.object(WorkerScans, "run_cycle", scan),
                patch.object(evidence, "latest_evidence", reader),
                patch.object(worker, "_run", run),
            ):
                sys.argv = ["laicai.worker"]
                with redirect_stdout(base._Discard()):
                    worker.main()
            returned_at = datetime.now(UTC).isoformat()
        if state.failure is not None or fault.failure is not None or cleanup.failed:
            control.abort("OUTCOME_UNCONFIRMED")
        scanner = scans.proof()
        if not state.returned_at or not fault.used or state.cancel_count != 1:
            control.abort("OUTCOME_UNCONFIRMED")
        with cleanup.watching(), common.read_session(engine) as session:
            presence = state.ready["consumer"]["presence_pid"]
            if (
                session.scalar(
                    text("SELECT count(*) FROM pg_stat_activity WHERE pid=:pid"), {"pid": presence}
                )
                != 0
            ):
                control.abort("CLEANUP_UNCONFIRMED")
            if (
                session.scalar(text("SELECT count(*) FROM procrastinate_jobs WHERE status='doing'"))
                != 0
            ):
                control.abort("CLEANUP_UNCONFIRMED")
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            with cleanup.watching():
                closed = _dispose(engine) is True
            cleanup.close()
        except BaseException:
            closed = False
        if (not closed or cleanup.failed) and primary is None:
            control.abort("CLEANUP_UNCONFIRMED")
    value = {
        "contract": control.SHUTDOWN,
        "actor": actor,
        "ready_sha256": state.ready_hash,
        "stop_sha256": state.stop_hash,
        "stop_received_at": state.stop_at,
        "consumer_cancelled_at": state.cancel_at,
        "consumer_returned_at": state.returned_at,
        "normal_main_returned_at": returned_at,
        "recorded_at": datetime.now(UTC).isoformat(),
        "consumer_id": state.ready["consumer"]["worker_id"],
        "consumer_unregistered": True,
        "forced_job_abort": False,
        "scanner": scanner,
        "cleanup_confirmed": True,
        "fault_sha256": hashlib.sha256(
            files.read_bounded(directory / "fault.json", control.MAX_FAULT)
        ).hexdigest(),
    }
    files.write_new(directory / "shutdown-checkpoint.json", value, cap=control.MAX_CHECKPOINT)


def main(argv=None):
    args = list(sys.argv[1:] if argv is None else argv)
    if args == ["--help"]:
        print(
            "Usage: current_worker_alert_process --child MANIFEST (private TEST persistent Worker)"
        )
        return 0
    if len(args) != 2 or args[0] != "--child":
        return 2
    try:
        from laicai.platform.safe_logging import configure_safe_logging

        configure_safe_logging()
        worker_fixture(Path(args[1]))
        return 0
    except BaseException:
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
