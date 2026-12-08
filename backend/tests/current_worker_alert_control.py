"""TEST-only cooperative transport and one post-read fault; import allocates nothing."""

import asyncio
import hashlib
import logging
import re
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime
from uuid import UUID

import current_api_monitor_process as files
import current_worker_partial_process as base

CONTRACT = "current-worker-alert-control/v1"
READY = "current-worker-alert-ready/v1"
STOP = "current-worker-alert-stop/v1"
FAULT = "current-worker-alert-reader-fault/v1"
SHUTDOWN = "current-worker-alert-shutdown/v1"
MAX_CONTROL, MAX_READY, MAX_FAULT, MAX_CHECKPOINT = 1024, 8192, 16384, 32768
FAULT_KEYS = {
    "run_id",
    "account_id",
    "order_id",
    "submit_fact_id",
    "evidence_id",
    "input_hash",
    "instrument_id",
    "opens_at",
    "due_at",
}
_HASH = re.compile(r"[0-9a-f]{64}\Z", re.ASCII)
_NONCE = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z", re.ASCII)
_CODES = frozenset(
    "CURRENT_ALERT_WORKER_" + name
    for name in (
        "INPUT_INVALID",
        "CONTROL_INVALID",
        "SOURCE_INVALID",
        "SOURCE_MISSING",
        "FAULT_WITNESS_UNCONFIRMED",
        "CONSUMER_EARLY_EXIT",
        "CONSUMER_INVALID",
        "CONSUMER_DRAIN_UNCONFIRMED",
        "TIMEOUT_UNCONFIRMED",
        "SCAN_UNCONFIRMED",
        "CLEANUP_UNCONFIRMED",
        "OUTCOME_UNCONFIRMED",
    )
)


class FixtureAbort(BaseException):
    """Never normalize a control/identity failure into an ordinary business retry."""

    def __init__(self, code):
        self.code = (
            code
            if type(code) is str and code in _CODES
            else next(value for value in _CODES if value.endswith("OUTCOME_UNCONFIRMED"))
        )
        self.retain_required = True
        super().__init__(self.code)


def abort(suffix):
    raise FixtureAbort("CURRENT_ALERT_WORKER_" + suffix) from None


def now():
    return datetime.now(UTC)


def validate_birth(value):
    if (
        type(value) is not dict
        or set(value) != {"pid", "created_at_ticks", "witness"}
        or type(value["pid"]) is not int
        or not 0 < value["pid"] < 2**32
        or type(value["created_at_ticks"]) is not str
        or re.fullmatch(r"[1-9][0-9]{0,19}", value["created_at_ticks"]) is None
        or int(value["created_at_ticks"]) >= 2**64
        or value["witness"] != "original_windows_process_handle"
    ):
        abort("INPUT_INVALID")
    return dict(value)


def actor_for(manifest, manifest_hash, birth):
    birth = validate_birth(birth)
    if type(manifest_hash) is not str or not _HASH.fullmatch(manifest_hash):
        abort("INPUT_INVALID")
    return {
        "worker_id": manifest["worker_id"],
        "manifest_sha256": manifest_hash,
        "pid": birth["pid"],
        "process_identity": birth,
    }


def fault_spec(value, fixture):
    try:
        if type(value) is not dict or set(value) != FAULT_KEYS:
            raise ValueError
        chain = fixture["chain"]
        for key in ("run_id", "account_id"):
            if type(value[key]) is not str or str(UUID(value[key])) != value[key]:
                raise ValueError
        if any(
            type(value[key]) is not str or not _HASH.fullmatch(value[key])
            for key in ("order_id", "submit_fact_id", "evidence_id", "input_hash")
        ):
            raise ValueError
        if (
            value["account_id"] != chain["strategy_account_id"]
            or value["order_id"] != chain["strategy_order_id"]
            or value["evidence_id"] != chain["evidence_id"]
            or value["instrument_id"] != chain["instrument_id"]
            or base._clock(value["opens_at"]) != base._clock(chain["synthetic_times"]["opens_at"])
            or base._clock(value["due_at"])
            != base._clock(chain["synthetic_times"]["execution_close"])
        ):
            raise ValueError
        return dict(value)
    except Exception:
        abort("INPUT_INVALID")


def stop_value(manifest, actor, ready_hash):
    if type(ready_hash) is not str or not _HASH.fullmatch(ready_hash):
        abort("CONTROL_INVALID")
    return {
        "contract": STOP,
        "actor": actor,
        "stop_nonce": manifest["stop_nonce"],
        "ready_sha256": ready_hash,
    }


def read_stop(path, expected):
    try:
        files.local_path(path)
        if not path.exists():
            return None
        raw = files.read_bounded(path, MAX_CONTROL)
        if files.strict_json(raw) != expected or raw != files.json_bytes(expected):
            raise ValueError
        return hashlib.sha256(raw).hexdigest()
    except Exception:
        abort("CONTROL_INVALID")


class ScanWitness:
    """Observe the original synchronous scan even when original gather drops its error."""

    def __init__(self):
        self.lock = threading.Lock()
        self.entered = self.finished = self.active = 0
        self.failure = None
        self.first_at = self.last_at = None

    def call(self, original, *args, **kwargs):
        with self.lock:
            self.entered += 1
            self.active += 1
            self.first_at = self.first_at or now().isoformat()
        try:
            return original(*args, **kwargs)
        except BaseException as error:
            with self.lock:
                if self.failure is None:
                    self.failure = error
            raise
        finally:
            with self.lock:
                self.finished += 1
                self.active -= 1
                self.last_at = now().isoformat()

    def proof(self):
        with self.lock:
            if self.failure is not None or self.active or not self.entered:
                abort("SCAN_UNCONFIRMED")
            return {
                "entered": self.entered,
                "finished": self.finished,
                "active": self.active,
                "failed": False,
                "first_at": self.first_at,
                "last_at": self.last_at,
            }


class CleanupWitness(logging.Handler):
    """Severity and logger-name only; never retain msg, args or exc_info."""

    def __init__(self):
        super().__init__(logging.WARNING)
        self.failed = False

    def emit(self, record):
        if (record.name.startswith("sqlalchemy.pool") and record.levelno >= logging.ERROR) or (
            record.name == "laicai.platform.worker_presence" and record.levelno >= logging.WARNING
        ):
            self.failed = True

    @contextmanager
    def watching(self):
        logger = logging.getLogger()
        primary = None
        already_attached = self in logger.handlers
        try:
            if not already_attached:
                logger.addHandler(self)
            yield
        except BaseException as error:
            primary = error
            raise
        finally:
            try:
                if not already_attached:
                    logger.removeHandler(self)
            except BaseException:
                self.failed = True
            if self.failed and primary is None:
                abort("CLEANUP_UNCONFIRMED")


class FaultGate:
    """The original reader runs first; only its verified target return may fail once."""

    def __init__(self, manifest, actor, path, base_manifest):
        self.manifest, self.actor, self.path = manifest, actor, path
        self.base = base_manifest
        self.target = fault_spec(manifest["fault"], base_manifest["fixture"])
        self.lock, self.used, self.failure = threading.Lock(), False, None

    def _guard(self, session, instrument_id, opens_at, at):
        from laicai.execution import replay
        from laicai.execution.models import (
            SimulationAccount,
            SimulationConfirmationAttempt,
            SimulationConfirmationRun,
            SimulationFact,
        )

        target = self.target
        base._actual(session, self.base["source_identity"])
        run = session.get(SimulationConfirmationRun, target["run_id"])
        account = session.get(SimulationAccount, target["account_id"])
        submit = session.get(SimulationFact, target["submit_fact_id"])
        if (
            run is None
            or account is None
            or submit is None
            or run.account_id != target["account_id"]
            or run.order_id != target["order_id"]
            or run.submit_fact_id != target["submit_fact_id"]
            or run.due_at != base._clock(target["due_at"])
            or account.role != "strategy"
            or account.data_mode != "fixture"
            or account.instrument_id != target["instrument_id"]
            or submit.account_id != account.id
            or submit.operation != "submit"
            or replay.decode_request(submit.payload["request"]).order_id != target["order_id"]
        ):
            abort("SOURCE_INVALID")
        eligible = run.status == "running" and type(run.attempt) is int and run.attempt == 1
        if not eligible:
            return None
        attempt = session.get(SimulationConfirmationAttempt, (run.id, 1))
        if (
            instrument_id != target["instrument_id"]
            or opens_at != base._clock(target["opens_at"])
            or type(run.token) is not str
            or not _UUID.fullmatch(run.token)
            or attempt is None
            or attempt.run_id != run.id
            or type(attempt.number) is not int
            or attempt.number != 1
            or attempt.token != run.token
            or attempt.status != "running"
            or attempt.started_at is None
            or run.lease_until is None
            or not run.due_at <= attempt.queued_at <= attempt.started_at <= at < run.lease_until
            or not run.updated_at <= at
            or account.revision
            != self.base["fixture"]["chain"]["prepared_accounts"]["strategy"]["revision"]
        ):
            abort("SOURCE_INVALID")
        return run.token

    def read(self, original, session, *, instrument_id, opens_at, now):
        try:
            with session.no_autoflush:
                # Preserve the real receipt and clock. The TEST delivery fault is
                # considered only AFTER this exact reader has actually returned.
                record = original(session, instrument_id=instrument_id, opens_at=opens_at, now=now)
        except BaseException as error:
            self.failure = self.failure or error
            raise
        try:
            with session.no_autoflush:
                token = self._guard(session, instrument_id, opens_at, now)
        except FixtureAbort as error:
            self.failure = self.failure or error
            raise
        except BaseException as error:
            self.failure = self.failure or error
            abort("SOURCE_INVALID")
        if token is None:
            return record
        try:
            from laicai.execution import evidence

            if record is None:
                abort("SOURCE_MISSING")
            evidence._validate(record)
            if (
                record.id != self.target["evidence_id"]
                or record.input_hash != self.target["input_hash"]
                or record.instrument_id != instrument_id
                or record.opens_at != opens_at
                or record.available_at > now
                or record.recorded_at > now
            ):
                abort("SOURCE_INVALID")
            with self.lock:
                if self.used:
                    abort("FAULT_WITNESS_UNCONFIRMED")
                value = {
                    "contract": FAULT,
                    "actor": self.actor,
                    "target": self.target,
                    "attempt": 1,
                    "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
                    "reader_now": now.isoformat(),
                    "read_returned_at": datetime.now(UTC).isoformat(),
                    "fault": "TEST_POST_READ_DELIVERY_TIMEOUT",
                    "original_receipt_validated": True,
                }
                files.write_new(self.path, value, cap=MAX_FAULT)
                self.used = True
        except BaseException as error:
            self.failure = self.failure or error
            if isinstance(error, FixtureAbort):
                raise
            abort("FAULT_WITNESS_UNCONFIRMED")
        raise TimeoutError("TEST_POST_READ_DELIVERY_TIMEOUT") from None


class CooperativeConsumer:
    """Race a private STOP with the ORIGINAL consumer, cancel it exactly once and drain."""

    def __init__(
        self, manifest, actor, directory, *, deadline, registered, unregistered, faults, scans
    ):
        self.manifest, self.actor, self.directory = manifest, actor, directory
        self.deadline, self.registered, self.unregistered = deadline, registered, unregistered
        self.faults, self.scans = faults, scans
        self.worker = self.consumer = None
        self.ready = self.ready_hash = self.stop_hash = None
        self.stop_at = self.cancel_at = self.returned_at = None
        self.cancel_count, self.abort_called, self.called = 0, False, False
        self.failure = None

    async def _drain(self):
        if self.consumer is None or self.consumer.done():
            abort("CONSUMER_EARLY_EXIT")
        if self.cancel_count:
            abort("CONSUMER_DRAIN_UNCONFIRMED")
        self.cancel_count += 1
        identifier = self.worker.worker_id if self.worker is not None else None
        current = asyncio.current_task()
        cancelling = current.cancelling()
        self.cancel_at = now().isoformat()
        self.consumer.cancel()
        interruption = None
        while not self.consumer.done():
            try:
                await asyncio.shield(self.consumer)
            except asyncio.CancelledError as error:
                if current.cancelling() > cancelling:
                    interruption = interruption or error
            except BaseException:
                break
        if not self.consumer.cancelled():
            self.consumer.result()
            abort("CONSUMER_DRAIN_UNCONFIRMED")
        if interruption is not None:
            raise interruption
        if self.abort_called or self.worker.worker_id is not None:
            abort("CONSUMER_DRAIN_UNCONFIRMED")
        if identifier is None or not await self.unregistered(identifier):
            abort("CONSUMER_DRAIN_UNCONFIRMED")
        self.returned_at = now().isoformat()

    async def run(self, original, app, kwargs):
        from unittest.mock import patch

        expected = {
            "queues": ["platform", "research", "simulation"],
            "concurrency": 1,
            "wait": True,
            "install_signal_handlers": False,
        }
        if (
            self.called
            or kwargs != expected
            or any(type(kwargs[k]) is not bool for k in ("wait", "install_signal_handlers"))
            or type(kwargs["concurrency"]) is not int
        ):
            abort("CONSUMER_INVALID")
        self.called = True
        factory = app._worker

        def observed(**values):
            if self.worker is not None:
                abort("CONSUMER_INVALID")
            self.worker = factory(**values)
            abort_original = self.worker._abort_running_jobs

            async def observe_abort(*args, **named):
                self.abort_called = True
                return await abort_original(*args, **named)

            self.worker._abort_running_jobs = observe_abort
            return self.worker

        with patch.object(app, "_worker", observed):
            self.consumer = asyncio.create_task(original(**kwargs))
            try:
                while True:
                    if self.consumer.done():
                        abort("CONSUMER_EARLY_EXIT")
                    if self.faults.failure is not None or self.scans.failure is not None:
                        abort("OUTCOME_UNCONFIRMED")
                    if time.monotonic() >= self.deadline:
                        abort("TIMEOUT_UNCONFIRMED")
                    stop_path = self.directory / "STOP"
                    if self.ready is None:
                        if stop_path.exists():
                            abort("CONTROL_INVALID")
                        if self.worker is not None and self.worker.worker_id is not None:
                            registered = await self.registered(self.worker.worker_id)
                            if registered is not None:
                                if self.consumer.done() or stop_path.exists():
                                    abort("CONTROL_INVALID")
                                self.ready = {
                                    "contract": READY,
                                    "actor": self.actor,
                                    "consumer": registered,
                                    "recorded_at": now().isoformat(),
                                }
                                self.ready_hash = files.write_new(
                                    self.directory / "ready.json", self.ready, cap=MAX_READY
                                )
                    else:
                        self.stop_hash = read_stop(
                            stop_path, stop_value(self.manifest, self.actor, self.ready_hash)
                        )
                        if self.stop_hash is not None:
                            self.stop_at = now().isoformat()
                            await self._drain()
                            return
                    await asyncio.sleep(0.05)
            except BaseException as error:
                self.failure = self.failure or error
                if self.consumer is not None and not self.consumer.done() and not self.cancel_count:
                    try:
                        await self._drain()
                    except BaseException:
                        pass
                raise
