"""Independent private Worker control; import performs no IO or scheduling.

Only leaf file/ACL/native primitives are shared with local API control. API
tickets, API runtime models and API readiness never authorize this protocol.
"""

import asyncio
import hmac
import logging
import os
import re
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID, uuid4

from laicai.platform import local_control as leaf

REPO, CAP = leaf.REPO, leaf.CAP
PREPARED = "local-worker-control-prepared/v1"
LAUNCH = "local-worker-control-launch/v1"
INDEX = "local-worker-control-index/v1"
READY = "local-worker-control-ready/v1"
STOP = "local-worker-control-stop/v1"
RESULT = "local-worker-control-result/v1"
COMPLETED = "local-worker-control-stopped/v1"
IDENTITY = "local-worker-identity/v1"
CLEANUP = {
    key: True
    for key in (
        "scanner_drained",
        "consumer_returned",
        "consumer_unregistered",
        "async_pool_closed",
        "sync_pool_closed",
        "presence_released",
        "engine_cleanup_confirmed",
    )
}
require, encode, now, clock, closed = leaf.require, leaf.encode, leaf.now, leaf.clock, leaf.closed


def uuid(value):
    require(type(value) is str and str(UUID(value)) == value)
    return value


def queues(research_only):
    require(type(research_only) is bool)
    return ["platform", "research"] if research_only else ["platform", "research", "simulation"]


def _root(*, create=False):
    value = os.environ.get("LOCALAPPDATA")
    require(type(value) is str and bool(value))
    parent = leaf._unlinked(Path(value))
    require(parent.is_dir())
    directory = parent / "LaicaiWorkerControl"
    if not directory.exists():
        if not create:
            raise leaf.NotReady()
        return leaf._private(directory, create=True)
    return leaf._private(directory)


def _directory(value):
    directory = leaf._unlinked(Path(value))
    require(directory.parent == _root() and re.fullmatch(r"[0-9a-f]{32}", directory.name))
    return leaf._private(directory)


def _index(target):
    require(type(target) is str and leaf.HASH.fullmatch(target))
    return _root() / (leaf._sha(encode([str(REPO), target])) + ".json")


def _expected(value):
    closed(
        value,
        {"schema_revision", "source_fingerprint", "database_target_fingerprint", "research_only"},
    )
    require(type(value["schema_revision"]) is str and bool(value["schema_revision"]))
    for key in ("source_fingerprint", "database_target_fingerprint"):
        require(type(value[key]) is str and leaf.HASH.fullmatch(value[key]))
    require(type(value["research_only"]) is bool)


def _index_value(directory, launch, digest):
    return {
        "contract": INDEX,
        "repo": str(REPO),
        "database_target_fingerprint": launch["expected"]["database_target_fingerprint"],
        "control_directory": str(directory),
        "launch_id": launch["launch_id"],
        "launch_sha256": digest,
    }


def _launch(directory, *, indexed=True):
    directory = _directory(directory)
    launch, digest = leaf._read(directory / "launch.json")
    closed(
        launch,
        {
            "contract",
            "launch_id",
            "created_at",
            "repo",
            "nonce",
            "expected",
            "base_executable",
            "database_name",
        },
    )
    require(
        launch["contract"] == LAUNCH
        and launch["launch_id"] == directory.name
        and launch["repo"] == str(REPO)
    )
    require(type(launch["nonce"]) is str and leaf.HASH.fullmatch(launch["nonce"]))
    require(
        type(launch["base_executable"]) is str and Path(launch["base_executable"]).is_absolute()
    )
    require(type(launch["database_name"]) is str and bool(launch["database_name"]))
    require(clock(launch["created_at"]) <= clock(now()))
    _expected(launch["expected"])
    if indexed:
        actual, _ = leaf._read(_index(launch["expected"]["database_target_fingerprint"]))
        require(encode(actual) == encode(_index_value(directory, launch, digest)))
    return directory, launch, digest


def prepare(*, research_only):
    require(type(research_only) is bool)
    from sqlalchemy.engine import make_url

    from laicai.platform.config import Settings
    from laicai.platform.health import SCHEMA_REVISION
    from laicai.platform.runtime_identity import database_target_fingerprint, source_fingerprint

    settings = Settings()
    expected = {
        "schema_revision": SCHEMA_REVISION,
        "source_fingerprint": source_fingerprint(),
        "database_target_fingerprint": database_target_fingerprint(settings),
        "research_only": research_only,
    }
    root = _root(create=True)
    index = _index(expected["database_target_fingerprint"])
    require(not index.exists() and not index.with_name(index.name + ".pending").exists())
    identifier = uuid4().hex
    directory = leaf._private(root / identifier, create=True)
    launch = {
        "contract": LAUNCH,
        "launch_id": identifier,
        "created_at": now(),
        "repo": str(REPO),
        "nonce": os.urandom(32).hex(),
        "expected": expected,
        "base_executable": str(Path(sys._base_executable).absolute()),
        "database_name": make_url(settings.require_database_url()).database,
    }
    digest = leaf._write(directory / "launch.json", launch)
    leaf._write(index, _index_value(directory, launch, digest))
    return {
        "contract": PREPARED,
        "control_directory": str(directory),
        "launch_id": identifier,
        "launch_sha256": digest,
    }


def _identity(value, launch):
    closed(
        value,
        {
            "contract",
            "scope",
            "schema_revision",
            "source_fingerprint",
            "database_target_fingerprint",
            "worker_instance_id",
            "started_at",
            "research_only",
        },
    )
    require(value["contract"] == IDENTITY and value["scope"] == "worker_process")
    uuid(value["worker_instance_id"])
    require(clock(launch["created_at"]) <= clock(value["started_at"]) <= clock(now()))
    require(
        all(
            type(value[key]) is type(expected) and value[key] == expected
            for key, expected in launch["expected"].items()
        )
    )


def _ready(directory, launch, digest):
    value, ready_hash = leaf._read(directory / "ready.json")
    closed(
        value,
        {
            "contract",
            "control_directory",
            "launch_id",
            "launch_sha256",
            "identity",
            "worker",
            "launcher",
            "presence",
            "consumer",
        },
    )
    require(value["contract"] == READY and value["control_directory"] == str(directory))
    require(value["launch_id"] == launch["launch_id"] and value["launch_sha256"] == digest)
    _identity(value["identity"], launch)
    worker, launcher = leaf._native(value["worker"]), leaf._native(value["launcher"])
    require(worker["parent_pid"] == launcher["pid"] and worker["pid"] != launcher["pid"])
    require(launcher["created_at_ticks"] <= worker["created_at_ticks"])
    require(leaf._same_path(launcher["image"], REPO / "backend/.venv/Scripts/python.exe"))
    require(leaf._same_path(worker["image"], launch["base_executable"]))
    presence, consumer = value["presence"], value["consumer"]
    closed(presence, {"instance_id", "database", "backend_pid"})
    require(presence["instance_id"] == value["identity"]["worker_instance_id"])
    require(presence["database"] == launch["database_name"])
    require(type(presence["backend_pid"]) is int and presence["backend_pid"] > 0)
    closed(consumer, {"worker_id", "queues", "concurrency", "wait"})
    require(type(consumer["worker_id"]) is int and consumer["worker_id"] > 0)
    require(
        type(consumer["concurrency"]) is int
        and consumer["concurrency"] == 1
        and consumer["wait"] is True
    )
    require(consumer["queues"] == queues(value["identity"]["research_only"]))
    return value, ready_hash


def ready(directory):
    directory, launch, digest = _launch(directory)
    value, _ = _ready(directory, launch, digest)
    # Startup admission is current; STOP below deliberately uses only the
    # original frozen ticket and never reads current source/configuration/DB.
    from laicai.platform.config import Settings
    from laicai.platform.health import SCHEMA_REVISION
    from laicai.platform.runtime_identity import database_target_fingerprint, source_fingerprint

    require(value["identity"]["schema_revision"] == SCHEMA_REVISION)
    require(value["identity"]["source_fingerprint"] == source_fingerprint())
    require(
        value["identity"]["database_target_fingerprint"] == database_target_fingerprint(Settings())
    )
    with (
        leaf.NativeProcess(value["worker"]["pid"]) as worker,
        leaf.NativeProcess(value["launcher"]["pid"]) as launcher,
    ):
        require(worker.identity == value["worker"] and launcher.identity == value["launcher"])
        require(worker.exit_code() == launcher.exit_code() == 259)
    return value


def _stop_value(value, launch, digest, ready_value, ready_hash):
    closed(
        value,
        {
            "contract",
            "launch_id",
            "launch_sha256",
            "ready_sha256",
            "nonce",
            "worker",
            "launcher",
            "worker_instance_id",
            "consumer_id",
            "requested_at",
        },
    )
    expected = {
        "contract": STOP,
        "launch_id": launch["launch_id"],
        "launch_sha256": digest,
        "ready_sha256": ready_hash,
        "nonce": launch["nonce"],
        "worker": ready_value["worker"],
        "launcher": ready_value["launcher"],
        "worker_instance_id": ready_value["identity"]["worker_instance_id"],
        "consumer_id": ready_value["consumer"]["worker_id"],
        "requested_at": value["requested_at"],
    }
    require(type(value["nonce"]) is str and hmac.compare_digest(value["nonce"], launch["nonce"]))
    require(encode(value) == encode(expected))
    require(
        clock(ready_value["identity"]["started_at"]) <= clock(value["requested_at"]) <= clock(now())
    )


def _completion(directory, launch, result_hash):
    return {
        "contract": COMPLETED,
        "control_directory": str(directory),
        "launch_id": launch["launch_id"],
        "worker_exit_code": 0,
        "launcher_exit_code": 0,
        "result_sha256": result_hash,
    }


def _result(directory, launch, digest, ready_value, ready_hash):
    request, stop_hash = leaf._read(directory / "STOP")
    _stop_value(request, launch, digest, ready_value, ready_hash)
    value, result_hash = leaf._read(directory / "result.json")
    closed(
        value,
        {
            "contract",
            "status",
            "launch_id",
            "launch_sha256",
            "ready_sha256",
            "stop_sha256",
            "identity",
            "worker",
            "launcher",
            "presence",
            "consumer",
            "cleanup",
            "stop_calls",
            "stop_requested_at",
            "consumer_returned_at",
            "recorded_at",
        },
    )
    expected = {
        "contract": RESULT,
        "status": "stopped",
        "launch_id": launch["launch_id"],
        "launch_sha256": digest,
        "ready_sha256": ready_hash,
        "stop_sha256": stop_hash,
        "cleanup": CLEANUP,
        "stop_calls": 1,
        "stop_requested_at": request["requested_at"],
        "consumer_returned_at": value["consumer_returned_at"],
        "recorded_at": value["recorded_at"],
        **{
            key: ready_value[key]
            for key in ("identity", "worker", "launcher", "presence", "consumer")
        },
    }
    require(encode(value) == encode(expected))
    require(
        clock(request["requested_at"])
        <= clock(value["consumer_returned_at"])
        <= clock(value["recorded_at"])
        <= clock(now())
    )
    return value, result_hash


def stop(*, directory, timeout=30):
    require(type(timeout) in (int, float) and 0 < timeout <= 30)
    deadline = time.monotonic() + timeout
    completed_path = Path(directory) / "completed.json"
    directory, launch, digest = _launch(directory, indexed=not completed_path.exists())
    value, ready_hash = _ready(directory, launch, digest)
    if completed_path.exists():
        _, result_hash = _result(directory, launch, digest, value, ready_hash)
        completion, _ = leaf._read(completed_path)
        require(encode(completion) == encode(_completion(directory, launch, result_hash)))
        index = _index(launch["expected"]["database_target_fingerprint"])
        if index.exists():
            current, _ = leaf._read(index)
            if encode(current) == encode(_index_value(directory, launch, digest)):
                _launch(directory)
                index.unlink()
        return completion
    with (
        leaf.NativeProcess(value["worker"]["pid"]) as worker,
        leaf.NativeProcess(value["launcher"]["pid"]) as launcher,
    ):
        require(worker.identity == value["worker"] and launcher.identity == value["launcher"])
        require(worker.exit_code() == launcher.exit_code() == 259)
        path = directory / "STOP"
        if path.exists():
            request, _ = leaf._read(path)
            _stop_value(request, launch, digest, value, ready_hash)
        else:
            request = {
                "contract": STOP,
                "launch_id": launch["launch_id"],
                "launch_sha256": digest,
                "ready_sha256": ready_hash,
                "nonce": launch["nonce"],
                "worker": value["worker"],
                "launcher": value["launcher"],
                "worker_instance_id": value["identity"]["worker_instance_id"],
                "consumer_id": value["consumer"]["worker_id"],
                "requested_at": now(),
            }
            leaf._write(path, request)
        worker_code, launcher_code = worker.wait(deadline), launcher.wait(deadline)
        require(
            type(worker_code) is int
            and type(launcher_code) is int
            and worker_code == launcher_code == 0
        )
        _, result_hash = _result(directory, launch, digest, value, ready_hash)
        completion = _completion(directory, launch, result_hash)
    _launch(directory)
    leaf._write(completed_path, completion)
    _launch(directory)
    _index(launch["expected"]["database_target_fingerprint"]).unlink()
    return completion


class WorkerControl:
    def __init__(self, directory, settings, *, research_only):
        from laicai.platform.runtime_identity import database_target_fingerprint, source_fingerprint

        self.directory, self.launch, self.digest = _launch(directory)
        expected = self.launch["expected"]
        require(type(research_only) is bool and research_only == expected["research_only"])
        require(
            source_fingerprint() == expected["source_fingerprint"]
            and database_target_fingerprint(settings) == expected["database_target_fingerprint"]
        )
        require(
            not any(
                (self.directory / name).exists() for name in ("ready.json", "STOP", "result.json")
            )
        )
        self.started_at = now()
        self.value = self.ready_hash = self.request = self.stop_hash = None
        self.control_rejected = False
        self.stop_calls = 0
        self.returned_at = None

    def publish_ready(self, presence, consumer):
        presence.assert_owned()
        require(consumer.worker_id is not None and consumer.shutdown_graceful_timeout is None)
        require(isinstance(getattr(consumer, "_running_jobs", None), dict))
        with (
            leaf.NativeProcess(os.getpid()) as worker,
            leaf.NativeProcess(worker.identity["parent_pid"]) as launcher,
        ):
            require(worker.exit_code() == launcher.exit_code() == 259)
            value = {
                "contract": READY,
                "control_directory": str(self.directory),
                "launch_id": self.launch["launch_id"],
                "launch_sha256": self.digest,
                "identity": {
                    "contract": IDENTITY,
                    "scope": "worker_process",
                    **self.launch["expected"],
                    "worker_instance_id": uuid(presence.instance_id),
                    "started_at": self.started_at,
                },
                "worker": worker.identity,
                "launcher": launcher.identity,
                "presence": {
                    "instance_id": presence.instance_id,
                    "database": presence.database,
                    "backend_pid": presence.backend_pid,
                },
                "consumer": {
                    "worker_id": consumer.worker_id,
                    "queues": list(consumer.queues),
                    "concurrency": consumer.concurrency,
                    "wait": consumer.wait,
                },
            }
            self.ready_hash = leaf._write(self.directory / "ready.json", value)
            admitted, digest = _ready(self.directory, self.launch, self.digest)
            require(encode(value) == encode(admitted) and digest == self.ready_hash)
            self.value = value

    def poll(self):
        if self.control_rejected:
            return False
        if self.request is not None:
            return True
        try:
            require(self.value is not None)
            if not (self.directory / "STOP").exists():
                return False
            request, digest = leaf._read(self.directory / "STOP")
            _stop_value(request, self.launch, self.digest, self.value, self.ready_hash)
            self.request, self.stop_hash = request, digest
            return True
        except Exception:
            self.control_rejected = True
            return False

    def request_stop(self, consumer):
        require(
            self.request is not None
            and self.stop_calls == 0
            and consumer.worker_id == self.value["consumer"]["worker_id"]
        )
        self.stop_calls += 1
        consumer.stop()  # The real installed Worker API, no task/job cancellation.

    def consumer_returned(self, consumer):
        require(self.stop_calls == 1 and consumer.worker_id is None and not consumer._running_jobs)
        self.returned_at = now()

    def finish(self, cleanup):
        require(
            self.value is not None
            and self.request is not None
            and self.stop_calls == 1
            and self.returned_at is not None
        )
        require(encode(cleanup) == encode(CLEANUP))
        value = {
            "contract": RESULT,
            "status": "stopped",
            "launch_id": self.launch["launch_id"],
            "launch_sha256": self.digest,
            "ready_sha256": self.ready_hash,
            "stop_sha256": self.stop_hash,
            **{
                key: self.value[key]
                for key in ("identity", "worker", "launcher", "presence", "consumer")
            },
            "cleanup": cleanup,
            "stop_calls": 1,
            "stop_requested_at": self.request["requested_at"],
            "consumer_returned_at": self.returned_at,
            "recorded_at": now(),
        }
        leaf._write(self.directory / "result.json", value)
        _result(self.directory, self.launch, self.digest, self.value, self.ready_hash)


def _registered(presence, worker_id, *, expected):
    """Use the original held presence session, never a substitute connection."""
    presence.assert_owned()
    with presence._driver.cursor() as cursor:
        cursor.execute(
            "SELECT EXISTS (SELECT 1 FROM procrastinate_workers WHERE id=%s)", (worker_id,)
        )
        row = cursor.fetchone()
    require(type(row) is tuple and len(row) == 1 and row[0] is expected)


async def run_controlled_consumer(
    control, worker, consumer, scanner, presence, stopping, engine, lifecycle, *, settle
):
    del engine  # Presence owns the exact connection used for registry admission.
    require(scanner is not None)
    while True:
        for task in (consumer, scanner):
            if task.done():
                task.result()
                raise RuntimeError("WORKER_CONTROL_EARLY_EXIT")
        if control.value is None:
            if worker.worker_id is not None and isinstance(
                getattr(worker, "_running_jobs", None), dict
            ):
                await asyncio.to_thread(_registered, presence, worker.worker_id, expected=True)
                await asyncio.to_thread(control.publish_ready, presence, worker)
        elif control.poll():
            stopping.set()  # Prevent a new scan; the current shielded scan still drains.
            control.request_stop(worker)
            break
        await asyncio.sleep(0.05)
    failures = await settle([consumer, scanner])
    if failures:
        raise BaseExceptionGroup("Worker drain unconfirmed", failures)
    require(not consumer.cancelled() and not scanner.cancelled())
    lifecycle["scanner_drained"] = lifecycle["consumer_returned"] = True
    control.consumer_returned(worker)
    await asyncio.to_thread(
        _registered, presence, control.value["consumer"]["worker_id"], expected=False
    )
    lifecycle["consumer_unregistered"] = True


class _ClosingWitness(logging.Handler):
    def __init__(self):
        super().__init__(logging.WARNING)
        self.failed = False

    def emit(self, _record):
        self.failed = True


@contextmanager
def _pool_close_window():
    """Only queue-pool close diagnostics, never earlier task failures or text."""
    logger, witness = logging.getLogger("psycopg.pool"), _ClosingWitness()
    logger.addHandler(witness)
    try:
        yield
        require(not witness.failed)
    finally:
        logger.removeHandler(witness)
        witness.close()


async def close_async_context(context, app, original_pool, *, controlled):
    with _pool_close_window():
        await context.__aexit__(None, None, None)
    if controlled:
        require(original_pool is not None and original_pool.closed is True)
        require(app.connector._async_pool is None)


async def close_sync_apps(app, enqueue_app, *, controlled):
    failures = []
    pending = getattr(getattr(app, "connector", None), "_async_pool", None)
    if pending is not None:
        try:
            with _pool_close_window():
                await app.close_async()
            require(pending.closed is True and app.connector._async_pool is None)
        except BaseException as error:
            failures.append(error)
    if enqueue_app is not None:
        closer = getattr(enqueue_app, "close", None)
        try:
            if closer is not None:
                pool = getattr(getattr(enqueue_app, "connector", None), "_pool", None)
                with _pool_close_window():
                    await asyncio.to_thread(closer)
                if controlled:
                    require(pool is None or pool.closed is True)
                    require(enqueue_app.connector._pool is None)
            else:
                require(not controlled)
        except BaseException as error:
            failures.append(error)
    existing = getattr(getattr(app, "connector", None), "_sync_connector", None)
    if existing is not None:
        try:
            original = existing._pool
            with _pool_close_window():
                await asyncio.to_thread(existing.close)
            require(existing._pool is None and (original is None or original.closed is True))
        except BaseException as error:
            failures.append(error)
    if failures:
        raise BaseExceptionGroup("Worker sync pool cleanup unconfirmed", failures)
