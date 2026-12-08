"""Pure TEST control/fault/native-boundary doubles. Never create real resources."""

import asyncio
import hashlib
import io
import logging
import math
import runpy
import sys
import time
from contextlib import contextmanager
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

import current_worker_alert_control as control
import current_worker_alert_process as process
import pytest
from pydantic import SecretStr

from laicai.execution import evidence, replay
from laicai.execution.models import (
    SimulationAccount,
    SimulationConfirmationAttempt,
    SimulationConfirmationRun,
    SimulationFact,
)
from laicai.platform import database
from laicai.platform.config import Settings

BASE = process.base
FILES = process.files
STAMP = "2026-10-23T00:00:00+00:00"
AT = datetime.fromisoformat(STAMP)
BIRTH = {
    "pid": 1234,
    "created_at_ticks": "133000000000000000",
    "witness": "original_windows_process_handle",
}
SOURCE = {
    "database": "laicai_test_process_" + "a" * 32,
    "oid": 20000,
    "owner": "laicai",
    "owner_oid": 10,
    "marker": "laicai-process-smoke-owner:" + "b" * 32,
    "system_identifier": "12345678901234567890",
}
TARGET = {
    "run_id": "a51d7cc5-7ad0-4e4d-baca-4a32c1669020",
    "account_id": "b51d7cc5-7ad0-4e4d-baca-4a32c1669020",
    "order_id": "a" * 64,
    "submit_fact_id": "b" * 64,
    "evidence_id": "c" * 64,
    "input_hash": "d" * 64,
    "instrument_id": "TEST:CURRENT-PARTIAL",
    "opens_at": (AT - timedelta(seconds=3)).isoformat(),
    "due_at": (AT - timedelta(seconds=1)).isoformat(),
}
TOKEN = "c51d7cc5-7ad0-4e4d-baca-4a32c1669020"


@pytest.fixture(autouse=True)
def no_resources(monkeypatch):
    def deny(*args, **kwargs):
        raise AssertionError("Pure test attempted a real resource")

    monkeypatch.setattr(process.subprocess, "Popen", deny)
    monkeypatch.setattr(database, "create_database_engine", deny)
    for key in tuple(process.os.environ):
        if key.upper().startswith("PG"):
            monkeypatch.delenv(key)
    for key in process.FLAGS:
        monkeypatch.setenv(key, "1")


def original_manifest():
    return {
        "contract": BASE.MANIFEST_CONTRACT,
        "source_identity": deepcopy(SOURCE),
        "target_identity": None,
        "fixture": {
            "contract": "current-worker-partial-fixture/v1",
            "schema_revision": process.HEAD,
            "database": SOURCE["database"],
            "chain": {
                "strategy_account_id": TARGET["account_id"],
                "strategy_order_id": TARGET["order_id"],
                "evidence_id": TARGET["evidence_id"],
                "instrument_id": TARGET["instrument_id"],
                "synthetic_times": {
                    "opens_at": TARGET["opens_at"],
                    "execution_close": TARGET["due_at"],
                },
                "prepared_accounts": {"strategy": {"revision": 3}},
            },
        },
        "financial_environment": {"code": "a" * 64},
        "valuation_environment": {"code": "b" * 64},
        "comparison_environment": {"code": "c" * 64},
        "created_at": STAMP,
    }


@pytest.fixture
def declared(tmp_path):
    original_path = tmp_path / "manifest.json"
    original = original_manifest()
    original_hash = FILES.write_new(original_path, original, cap=BASE.MAX_MANIFEST_BYTES)
    directory = tmp_path / "worker"
    directory.mkdir()
    manifest = {
        "contract": process.CONTRACT,
        "worker_id": "e" * 32,
        "stop_nonce": "f" * 64,
        "base_manifest_path": str(original_path),
        "base_manifest_sha256": original_hash,
        "fault": deepcopy(TARGET),
        "created_at": STAMP,
    }
    path = directory / "manifest.json"
    digest = FILES.write_new(path, manifest, cap=BASE.MAX_MANIFEST_BYTES)
    actor = control.actor_for(manifest, digest, BIRTH)
    settings = Settings(
        database_url=SecretStr(
            "postgresql+psycopg://laicai:PRIVATE@127.0.0.1:15493/" + SOURCE["database"]
        ),
        static_dir=None,
        db_connect_timeout=3,
        **dict.fromkeys(BASE.SETTING_GATES, False),
    )
    return SimpleNamespace(
        path=path,
        directory=directory,
        manifest=manifest,
        digest=digest,
        actor=actor,
        original=original,
        settings=settings,
    )


def test_closed_manifest_and_environment_keep_original_inputs(declared, monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "PRIVATE")
    monkeypatch.setenv("PYTHONPATH", "PRIVATE")
    monkeypatch.setenv("LAICAI_CURRENT_WORKER_PARTIAL_BACKUP_ACCEPTANCE", "1")
    assert process._manifest(declared.path, declared.digest) == (
        declared.manifest,
        declared.original,
    )
    value = process.checked_environment(
        declared.settings, declared.path, declared.manifest, declared.original, declared.digest
    )
    assert value[process.MANIFEST_HASH] == declared.digest
    assert value["LAICAI_DATABASE_URL"] == value["LAICAI_TEST_DATABASE_URL"]
    assert all(value[k] == "0" for k in BASE.GATES)
    assert all(value[k] == "1" for k in process.FLAGS)
    assert not set(BASE.FLAGS - process.FLAGS) & set(value)
    assert "HTTPS_PROXY" not in value and "PYTHONPATH" not in value
    assert "PRIVATE" not in repr(value)


@pytest.mark.parametrize("key", sorted(process.FLAGS))
def test_optin_rejects_before_output_creation(declared, monkeypatch, key):
    monkeypatch.delenv(key)
    path = declared.directory / "never-created"
    with pytest.raises(process.WorkerProcessError, match="INPUT_INVALID"):
        with process.owned_worker(declared.settings, declared.path, output_dir=path, fault=TARGET):
            pytest.fail("not entered")
    assert not path.exists()


@pytest.mark.parametrize("key", ["PGHOST", "pgoptions", "PGPASSWORD"])
def test_pg_overrides_rejected_before_resource(key, monkeypatch):
    monkeypatch.setenv(key, "PRIVATE")
    with pytest.raises(process.WorkerProcessError, match="INPUT_INVALID"):
        process._require_flags()


@pytest.mark.parametrize("value", [0, -1, True, 301, math.inf, math.nan, "300"])
def test_bad_timeout_has_no_directory_side_effect(declared, value):
    path = declared.directory / "never-created"
    with pytest.raises(process.WorkerProcessError):
        with process.owned_worker(
            declared.settings, declared.path, output_dir=path, fault=TARGET, timeout=value
        ):
            pytest.fail("not entered")
    assert not path.exists()


@pytest.mark.parametrize(
    "change",
    [
        {"run_id": "not-uuid"},
        {"account_id": "a" * 36},
        {"order_id": "0" * 64},
        {"evidence_id": "0" * 64},
        {"instrument_id": "SSE:600000"},
        {"opens_at": STAMP},
        {"due_at": STAMP},
        {"extra": "PRIVATE"},
    ],
)
def test_fault_identity_is_closed_and_bound(declared, change):
    value = {**TARGET, **change}
    with pytest.raises(control.FixtureAbort, match="INPUT_INVALID"):
        control.fault_spec(value, declared.original["fixture"])


@pytest.mark.parametrize("value", [True, 0, -1, 2**32])
def test_birth_pid_has_exact_integer_bounds(value):
    with pytest.raises(control.FixtureAbort):
        control.validate_birth({**BIRTH, "pid": value})


def test_direct_base_python_bootstrap_is_independent_and_persistent(declared):
    command = process.direct_python_command(declared.path)
    assert command[:6] == BASE.direct_python_command(declared.path)[:6]
    assert command[6] == process.BOOTSTRAP
    assert "current_worker_partial_process" not in command[6]
    assert "--once" not in " ".join(command)
    assert command[7:] == BASE.direct_python_command(declared.path)[7:]


@pytest.mark.parametrize("raw", [b"{}", b'{"a":1,"a":2}', b'{"a":NaN}', b"\xff"])
def test_manifest_invalid_json_is_closed(declared, raw):
    declared.path.write_bytes(raw)
    with pytest.raises(process.WorkerProcessError) as caught:
        process._manifest(declared.path, hashlib.sha256(raw).hexdigest())
    assert str(caught.value) == "CURRENT_ALERT_WORKER_INPUT_INVALID"
    assert caught.value.retain_required


def test_original_raw_manifest_hash_is_reopened(declared):
    path = declared.path.parent.parent / "manifest.json"
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(process.WorkerProcessError):
        process._manifest(declared.path, declared.digest)


def test_stop_requires_exact_actor_nonce_ready_and_canonical_bytes(declared):
    path = declared.directory / "STOP"
    value = control.stop_value(declared.manifest, declared.actor, "a" * 64)
    assert control.read_stop(path, value) is None
    digest = FILES.publish_stop(path, value)
    assert control.read_stop(path, value) == digest
    with pytest.raises(ValueError):
        FILES.publish_stop(path, value)
    path.write_bytes(path.read_bytes() + b" ")
    with pytest.raises(control.FixtureAbort, match="CONTROL_INVALID"):
        control.read_stop(path, value)


@pytest.mark.parametrize("key", ["stop_nonce", "actor", "ready_sha256", "contract"])
def test_foreign_stop_is_never_adopted(declared, key):
    expected = control.stop_value(declared.manifest, declared.actor, "a" * 64)
    value = {**expected, key: "wrong"}
    FILES.write_new(declared.directory / "STOP", value, cap=control.MAX_CONTROL)
    with pytest.raises(control.FixtureAbort):
        control.read_stop(declared.directory / "STOP", expected)


def test_scan_observer_keeps_first_baseexception_and_real_completion():
    witness = control.ScanWitness()
    primary = KeyboardInterrupt()
    with pytest.raises(KeyboardInterrupt) as caught:
        witness.call(Mock(side_effect=primary))
    assert caught.value is primary and witness.failure is primary
    assert (witness.entered, witness.finished, witness.active) == (1, 1, 0)
    witness.call(lambda: "ok")
    with pytest.raises(control.FixtureAbort, match="SCAN_UNCONFIRMED"):
        witness.proof()


def test_scan_observer_proof_is_closed():
    witness = control.ScanWitness()
    assert witness.call(lambda n: n + 1, 1) == 2
    assert witness.proof()["finished"] == 1
    witness.active = 1
    with pytest.raises(control.FixtureAbort):
        witness.proof()


def test_cleanup_witness_never_formats_or_keeps_secret_and_nests():
    class Secret:
        def __str__(self):
            pytest.fail("Secret formatted")

    witness = control.CleanupWitness()
    logger = logging.getLogger()
    with pytest.raises(control.FixtureAbort, match="CLEANUP_UNCONFIRMED"):
        with witness.watching():
            with witness.watching():
                witness.emit(
                    SimpleNamespace(
                        name="sqlalchemy.pool.impl",
                        levelno=logging.ERROR,
                        msg=Secret(),
                        args=Secret(),
                        exc_info=Secret(),
                    )
                )
            assert witness in logger.handlers
    assert witness not in logger.handlers and witness.failed is True
    assert not {"msg", "args", "exc_info"} & set(vars(witness))
    witness.close()


def test_cleanup_witness_preserves_original_interruption(monkeypatch):
    witness = control.CleanupWitness()
    primary = KeyboardInterrupt()
    original_remove = logging.getLogger().removeHandler

    def remove(handler):
        if handler is witness:
            raise RuntimeError()
        original_remove(handler)

    monkeypatch.setattr(logging.getLogger(), "removeHandler", remove)
    try:
        with pytest.raises(KeyboardInterrupt) as caught:
            with witness.watching():
                raise primary
        assert caught.value is primary and witness.failed
    finally:
        logging.getLogger().handlers[:] = [
            h for h in logging.getLogger().handlers if h is not witness
        ]


class FakeSession:
    def __init__(self, objects=None):
        self.objects, self.active = objects or {}, 0

    @property
    @contextmanager
    def no_autoflush(self):
        self.active += 1
        try:
            yield
        finally:
            self.active -= 1

    def get(self, model, key):
        assert self.active > 0
        return self.objects.get((model, key))


@pytest.fixture
def gate(declared, monkeypatch):
    monkeypatch.setattr(evidence, "_validate", lambda record: None)
    value = control.FaultGate(
        declared.manifest, declared.actor, declared.directory / "fault.json", declared.original
    )
    receipt = SimpleNamespace(
        id=TARGET["evidence_id"],
        input_hash=TARGET["input_hash"],
        instrument_id=TARGET["instrument_id"],
        opens_at=BASE._clock(TARGET["opens_at"]),
        available_at=AT - timedelta(seconds=1),
        recorded_at=AT - timedelta(seconds=1),
    )
    return SimpleNamespace(
        gate=value,
        receipt=receipt,
        session=FakeSession(),
        kwargs={"instrument_id": TARGET["instrument_id"], "opens_at": receipt.opens_at, "now": AT},
    )


def test_fault_runs_actual_reader_before_guard_then_fsync_once(gate, monkeypatch):
    calls = []

    def original(session, **kwargs):
        assert session is gate.session and session.active and kwargs == gate.kwargs
        calls.append("original_return")
        return gate.receipt

    def guard(*args):
        assert calls == ["original_return"]
        calls.append("guard")
        return TOKEN

    monkeypatch.setattr(gate.gate, "_guard", guard)
    with pytest.raises(TimeoutError, match="^TEST_POST_READ_DELIVERY_TIMEOUT$"):
        gate.gate.read(original, gate.session, **gate.kwargs)
    assert gate.gate.used and gate.gate.failure is None
    value = FILES.strict_json(gate.gate.path.read_bytes())
    assert value["token_sha256"] == hashlib.sha256(TOKEN.encode()).hexdigest()
    assert value["target"] == TARGET and value["original_receipt_validated"] is True
    assert TOKEN not in gate.gate.path.read_text()


def test_duplicate_first_attempt_fault_refuses_without_second_witness(gate, monkeypatch):
    monkeypatch.setattr(gate.gate, "_guard", lambda *args: TOKEN)
    original = Mock(return_value=gate.receipt)
    with pytest.raises(TimeoutError):
        gate.gate.read(original, gate.session, **gate.kwargs)
    raw = gate.gate.path.read_bytes()
    with pytest.raises(control.FixtureAbort, match="FAULT_WITNESS_UNCONFIRMED"):
        gate.gate.read(original, gate.session, **gate.kwargs)
    assert raw == gate.gate.path.read_bytes() and original.call_count == 2


@pytest.mark.parametrize("record", [None, "receipt"])
def test_benchmark_and_attempt2_return_original_object_without_witness(gate, monkeypatch, record):
    monkeypatch.setattr(gate.gate, "_guard", lambda *args: None)
    value = None if record is None else gate.receipt
    assert gate.gate.read(Mock(return_value=value), gate.session, **gate.kwargs) is value
    assert not gate.gate.used and not gate.gate.path.exists()


@pytest.mark.parametrize("error", [RuntimeError("PRIVATE"), KeyboardInterrupt()])
def test_original_reader_failure_is_not_expected_fault_or_consumed(gate, monkeypatch, error):
    guard = Mock()
    monkeypatch.setattr(gate.gate, "_guard", guard)
    with pytest.raises(type(error)) as caught:
        gate.gate.read(Mock(side_effect=error), gate.session, **gate.kwargs)
    assert caught.value is error and gate.gate.failure is error
    assert not gate.gate.used and not gate.gate.path.exists() and not guard.called


@pytest.mark.parametrize(
    "change",
    [
        {"id": "0" * 64},
        {"input_hash": "0" * 64},
        {"instrument_id": "OTHER"},
        {"recorded_at": AT + timedelta(seconds=1)},
        {"opens_at": AT},
    ],
)
def test_bad_actual_receipt_aborts_outside_business_exception_boundary(gate, monkeypatch, change):
    monkeypatch.setattr(gate.gate, "_guard", lambda *args: TOKEN)
    value = SimpleNamespace(**{**vars(gate.receipt), **change})
    with pytest.raises(control.FixtureAbort, match="SOURCE_INVALID") as caught:
        gate.gate.read(Mock(return_value=value), gate.session, **gate.kwargs)
    assert not isinstance(caught.value, Exception)
    assert not gate.gate.used and not gate.gate.path.exists()


def test_none_target_receipt_does_not_consume_once(gate, monkeypatch):
    monkeypatch.setattr(gate.gate, "_guard", lambda *args: TOKEN)
    with pytest.raises(control.FixtureAbort, match="SOURCE_MISSING"):
        gate.gate.read(Mock(return_value=None), gate.session, **gate.kwargs)
    assert not gate.gate.used and not gate.gate.path.exists()


def test_witness_write_failure_aborts_instead_of_expected_timeout(gate, monkeypatch):
    monkeypatch.setattr(gate.gate, "_guard", lambda *args: TOKEN)
    primary = OSError("PRIVATE")
    monkeypatch.setattr(FILES, "write_new", Mock(side_effect=primary))
    with pytest.raises(control.FixtureAbort, match="FAULT_WITNESS_UNCONFIRMED"):
        gate.gate.read(Mock(return_value=gate.receipt), gate.session, **gate.kwargs)
    assert not gate.gate.used and gate.gate.failure is primary


@pytest.fixture
def guard_case(gate, monkeypatch):
    run = SimpleNamespace(
        id=TARGET["run_id"],
        account_id=TARGET["account_id"],
        order_id=TARGET["order_id"],
        submit_fact_id=TARGET["submit_fact_id"],
        due_at=BASE._clock(TARGET["due_at"]),
        status="running",
        attempt=1,
        token=TOKEN,
        lease_until=AT + timedelta(minutes=5),
        updated_at=AT,
    )
    account = SimpleNamespace(
        id=TARGET["account_id"],
        role="strategy",
        data_mode="fixture",
        instrument_id=TARGET["instrument_id"],
        revision=3,
    )
    submit = SimpleNamespace(account_id=account.id, operation="submit", payload={"request": {}})
    attempt = SimpleNamespace(
        run_id=run.id,
        number=1,
        token=TOKEN,
        status="running",
        queued_at=run.due_at,
        started_at=AT,
    )
    session = FakeSession(
        {
            (SimulationConfirmationRun, run.id): run,
            (SimulationAccount, account.id): account,
            (SimulationFact, TARGET["submit_fact_id"]): submit,
            (SimulationConfirmationAttempt, (run.id, 1)): attempt,
        }
    )
    monkeypatch.setattr(BASE, "_actual", lambda s, identity: identity == SOURCE or pytest.fail())
    monkeypatch.setattr(
        replay, "decode_request", lambda value: SimpleNamespace(order_id=run.order_id)
    )
    return SimpleNamespace(
        gate=gate, run=run, account=account, submit=submit, attempt=attempt, session=session
    )


def test_guard_uses_real_run_token_and_attempt_model_without_guess_fields(guard_case):
    c = guard_case
    with c.session.no_autoflush:
        assert (
            c.gate.gate._guard(
                c.session, TARGET["instrument_id"], BASE._clock(TARGET["opens_at"]), AT
            )
            == TOKEN
        )


@pytest.mark.parametrize(
    "obj,key,value",
    [
        ("run", "account_id", "wrong"),
        ("run", "order_id", "wrong"),
        ("run", "submit_fact_id", "wrong"),
        ("run", "token", "wrong"),
        ("run", "lease_until", AT),
        ("run", "updated_at", AT + timedelta(seconds=1)),
        ("account", "role", "benchmark"),
        ("account", "revision", 4),
        ("attempt", "token", "wrong"),
        ("attempt", "number", True),
        ("attempt", "run_id", "wrong"),
        ("attempt", "status", "queued"),
        ("attempt", "started_at", None),
        ("submit", "operation", "confirm"),
    ],
)
def test_guard_rejects_other_actual_identity_or_lease(guard_case, obj, key, value):
    c = guard_case
    setattr(getattr(c, obj), key, value)
    with c.session.no_autoflush, pytest.raises(control.FixtureAbort, match="SOURCE_INVALID"):
        c.gate.gate._guard(c.session, TARGET["instrument_id"], BASE._clock(TARGET["opens_at"]), AT)


@pytest.mark.parametrize("status,attempt", [("waiting", 0), ("retry_wait", 1), ("running", 2)])
def test_guard_never_injects_target_when_normal_benchmark_or_retry_runs(
    guard_case, status, attempt
):
    c = guard_case
    c.run.status, c.run.attempt = status, attempt
    with c.session.no_autoflush:
        assert (
            c.gate.gate._guard(
                c.session, TARGET["instrument_id"], BASE._clock(TARGET["opens_at"]), AT
            )
            is None
        )


class ConsumerDouble:
    def __init__(self, *, hold=False, forced=False, early=False):
        self.worker_id, self.cancel_count = None, 0
        self.hold, self.forced, self.early = hold, forced, early
        self.release = asyncio.Event()

    async def _abort_running_jobs(self):
        return None

    async def run(self):
        self.worker_id = 11
        if self.early:
            return
        try:
            await asyncio.Future()
        except asyncio.CancelledError:
            self.cancel_count += 1
            if self.hold:
                await self.release.wait()
            if self.forced:
                await self._abort_running_jobs()
            self.worker_id = None
            raise


async def wait_file(path, task):
    for _ in range(200):
        if path.exists():
            return
        if task.done():
            await task
        await asyncio.sleep(0.002)
    pytest.fail("Pure double did not become ready")


def consumer_state(declared, double, *, registered=None, unregistered=None):
    app = SimpleNamespace(_worker=lambda **kwargs: double)

    async def original(**kwargs):
        await app._worker(**kwargs).run()

    async def found(identifier):
        assert identifier == 11
        return {
            "worker_id": identifier,
            "heartbeat_at": datetime.now(UTC).isoformat(),
            "presence_pid": 22,
        }

    async def gone(identifier):
        return identifier == 11 and double.worker_id is None

    state = control.CooperativeConsumer(
        declared.manifest,
        declared.actor,
        declared.directory,
        deadline=time.monotonic() + 3,
        registered=registered or found,
        unregistered=unregistered or gone,
        faults=SimpleNamespace(failure=None),
        scans=SimpleNamespace(failure=None),
    )
    return state, app, original


CONSUMER_KWARGS = {
    "queues": ["platform", "research", "simulation"],
    "concurrency": 1,
    "wait": True,
    "install_signal_handlers": False,
}


def test_cooperative_real_registration_ready_single_cancel_and_normal_drain(declared):
    async def scenario():
        double = ConsumerDouble()
        state, app, original = consumer_state(declared, double)
        task = asyncio.create_task(state.run(original, app, CONSUMER_KWARGS))
        await wait_file(declared.directory / "ready.json", task)
        assert state.ready["consumer"]["worker_id"] == 11 and double.worker_id == 11
        stop = control.stop_value(declared.manifest, declared.actor, state.ready_hash)
        FILES.publish_stop(declared.directory / "STOP", stop)
        await task
        assert state.cancel_count == double.cancel_count == 1
        assert state.returned_at and state.failure is None and not state.abort_called

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "mode",
    [
        "early_stop",
        "wrong_stop",
        "consumer_early",
        "scan_error",
        "fault_error",
        "expired",
        "forced_abort",
        "not_unregistered",
    ],
)
def test_cooperative_unknown_never_confirms_normal_drain(declared, mode):
    async def scenario():
        double = ConsumerDouble(early=mode == "consumer_early", forced=mode == "forced_abort")

        async def registered(identifier):
            return None

        async def not_gone(identifier):
            return False

        state, app, original = consumer_state(
            declared,
            double,
            registered=registered if mode == "early_stop" else None,
            unregistered=not_gone if mode == "not_unregistered" else None,
        )
        if mode == "early_stop":
            FILES.write_new(declared.directory / "STOP", {}, cap=control.MAX_CONTROL)
        if mode == "expired":
            state.deadline = time.monotonic() - 1
        task = asyncio.create_task(state.run(original, app, CONSUMER_KWARGS))
        if mode not in ("early_stop", "consumer_early", "expired"):
            await wait_file(declared.directory / "ready.json", task)
            if mode in ("scan_error", "fault_error"):
                which = state.scans if mode == "scan_error" else state.faults
                which.failure = RuntimeError("PRIVATE")
            else:
                value = control.stop_value(declared.manifest, declared.actor, state.ready_hash)
                if mode == "wrong_stop":
                    value["stop_nonce"] = "0" * 64
                FILES.publish_stop(declared.directory / "STOP", value)
        with pytest.raises(control.FixtureAbort):
            await task
        assert state.failure is not None
        assert double.cancel_count <= 1

    asyncio.run(scenario())


def test_second_cancellation_cannot_cancel_original_drain_twice(declared):
    async def scenario():
        double = ConsumerDouble(hold=True)
        state, app, original = consumer_state(declared, double)
        task = asyncio.create_task(state.run(original, app, CONSUMER_KWARGS))
        await wait_file(declared.directory / "ready.json", task)
        FILES.publish_stop(
            declared.directory / "STOP",
            control.stop_value(declared.manifest, declared.actor, state.ready_hash),
        )
        while not state.cancel_count:
            await asyncio.sleep(0.002)
        task.cancel()
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.sleep(0)
        assert not state.consumer.done() and double.cancel_count == 1
        double.release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert state.cancel_count == 1 and state.failure is not None
        assert double.worker_id is None and state.returned_at is None

    asyncio.run(scenario())


@pytest.mark.parametrize(
    "change",
    [
        {"wait": False},
        {"concurrency": 2},
        {"concurrency": True},
        {"install_signal_handlers": True},
        {"queues": ["research"]},
    ],
)
def test_original_consumer_profile_cannot_be_relaxed(declared, change):
    async def scenario():
        double = ConsumerDouble()
        state, app, original = consumer_state(declared, double)
        with pytest.raises(control.FixtureAbort, match="CONSUMER_INVALID"):
            await state.run(original, app, {**CONSUMER_KWARGS, **change})
        assert double.worker_id is None

    asyncio.run(scenario())


def protocol_files(declared):
    now = datetime.now(UTC) - timedelta(seconds=1)
    clocks = [(now + timedelta(milliseconds=n)).isoformat() for n in range(9)]
    ready = {
        "contract": control.READY,
        "actor": declared.actor,
        "consumer": {"worker_id": 11, "heartbeat_at": clocks[1], "presence_pid": 22},
        "recorded_at": clocks[2],
    }
    ready_hash = FILES.write_new(declared.directory / "ready.json", ready, cap=control.MAX_READY)
    fault = {
        "contract": control.FAULT,
        "actor": declared.actor,
        "target": deepcopy(TARGET),
        "attempt": 1,
        "token_sha256": hashlib.sha256(TOKEN.encode()).hexdigest(),
        "reader_now": clocks[2],
        "read_returned_at": clocks[3],
        "fault": "TEST_POST_READ_DELIVERY_TIMEOUT",
        "original_receipt_validated": True,
    }
    fault_hash = FILES.write_new(declared.directory / "fault.json", fault, cap=control.MAX_FAULT)
    stop = control.stop_value(declared.manifest, declared.actor, ready_hash)
    stop_hash = hashlib.sha256(FILES.json_bytes(stop)).hexdigest()
    checkpoint = {
        "contract": control.SHUTDOWN,
        "actor": declared.actor,
        "ready_sha256": ready_hash,
        "stop_sha256": stop_hash,
        "stop_received_at": clocks[4],
        "consumer_cancelled_at": clocks[4],
        "consumer_returned_at": clocks[5],
        "normal_main_returned_at": clocks[7],
        "recorded_at": clocks[8],
        "consumer_id": 11,
        "consumer_unregistered": True,
        "forced_job_abort": False,
        "scanner": {
            "entered": 1,
            "finished": 1,
            "active": 0,
            "failed": False,
            "first_at": clocks[0],
            "last_at": clocks[6],
        },
        "cleanup_confirmed": True,
        "fault_sha256": fault_hash,
    }
    FILES.write_new(
        declared.directory / "shutdown-checkpoint.json", checkpoint, cap=control.MAX_CHECKPOINT
    )
    events = [
        {"time": clocks[0], "level": "INFO", "event": "worker_started"},
        {"time": clocks[6], "level": "INFO", "event": "worker_stopped"},
    ]
    raw = b"".join(FILES.json_bytes(v) + b"\n" for v in events)
    (declared.directory / "worker.log").write_bytes(raw)
    return SimpleNamespace(
        ready=ready,
        ready_hash=ready_hash,
        checkpoint=checkpoint,
        fault=fault,
        fault_hash=fault_hash,
        stop_hash=stop_hash,
        events=events,
        log=raw,
        started_at=clocks[0],
    )


def owned_double(declared, monkeypatch):
    proof = protocol_files(declared)
    child = SimpleNamespace(
        pid=BIRTH["pid"], poll=Mock(return_value=None), wait=Mock(return_value=0)
    )
    monkeypatch.setattr(BASE, "_birth", lambda value: deepcopy(BIRTH))
    readers = [
        SimpleNamespace(bytes=0, digest=hashlib.sha256(), failed=False, finished=True),
        SimpleNamespace(
            bytes=len(proof.log),
            digest=hashlib.sha256(proof.log),
            failed=False,
            finished=True,
            events=proof.events,
        ),
    ]
    threads = [SimpleNamespace(join=Mock(), is_alive=lambda: False) for _ in readers]
    owned = process.OwnedWorker(
        child,
        declared.path,
        declared.manifest,
        declared.digest,
        deepcopy(BIRTH),
        readers,
        threads,
        300,
        started_at=proof.started_at,
    )
    return owned, proof


def test_owned_native_stop_closed_receipt_and_repeat_idempotency(declared, monkeypatch):
    owned, proof = owned_double(declared, monkeypatch)
    assert owned.receipt is None and owned.wait_ready() == proof.ready
    receipt = owned.stop()
    assert receipt["process_identity"] == BIRTH and receipt["exit_code"] == 0
    assert receipt["graceful"] is True and receipt["checkpoint"] == proof.checkpoint
    assert receipt["events"] == proof.events
    assert receipt["stderr"]["sha256"] == hashlib.sha256(proof.log).hexdigest()
    receipt["graceful"] = False
    assert owned.receipt["graceful"] is True and owned.stop() == owned.receipt
    assert owned.child.wait.call_count == 1


def test_owned_stop_uses_lifecycle_not_cleanup_diagnostics_for_main_boundaries(
    declared, monkeypatch
):
    """Original logging may precede main and follow main during own pool cleanup."""
    owned, proof = owned_double(declared, monkeypatch)
    started = BASE._clock(proof.events[0]["time"])
    returned = BASE._clock(proof.checkpoint["normal_main_returned_at"])
    events = [
        {
            "event": "process_diagnostic",
            "level": "INFO",
            "time": (started - timedelta(milliseconds=1)).isoformat(),
        },
        *proof.events,
        {
            "event": "process_diagnostic",
            "level": "INFO",
            "time": (returned + timedelta(milliseconds=3)).isoformat(),
        },
    ]
    owned.started_at = (started - timedelta(milliseconds=2)).isoformat()
    proof.checkpoint["recorded_at"] = (returned + timedelta(milliseconds=4)).isoformat()
    (declared.directory / "shutdown-checkpoint.json").write_bytes(
        FILES.json_bytes(proof.checkpoint)
    )
    raw = b"".join(FILES.json_bytes(event) + b"\n" for event in events)
    (declared.directory / "worker.log").write_bytes(raw)
    owned.readers[1].bytes, owned.readers[1].digest = len(raw), hashlib.sha256(raw)
    owned.readers[1].events = events
    receipt = owned.stop()
    assert receipt["events"] == events
    assert receipt["stderr"]["bytes"] == len(raw)
    assert receipt["stderr"]["sha256"] == hashlib.sha256(raw).hexdigest()
    assert receipt["graceful"] and receipt["exit_code"] == 0


@pytest.mark.parametrize("mode", ["future", "out_of_order"])
def test_diagnostic_stream_still_requires_original_process_window_and_complete_order(
    declared, monkeypatch, mode
):
    owned, proof = owned_double(declared, monkeypatch)
    clock = (
        (datetime.now(UTC) + timedelta(seconds=1))
        if mode == "future"
        else (BASE._clock(proof.events[0]["time"]) + timedelta(milliseconds=1))
    )
    events = [
        *proof.events,
        {"event": "process_diagnostic", "level": "INFO", "time": clock.isoformat()},
    ]
    raw = b"".join(FILES.json_bytes(event) + b"\n" for event in events)
    (declared.directory / "worker.log").write_bytes(raw)
    owned.readers[1].bytes, owned.readers[1].digest = len(raw), hashlib.sha256(raw)
    owned.readers[1].events = events
    with pytest.raises(process.WorkerProcessError):
        owned.stop()
    assert owned.receipt is None


@pytest.mark.parametrize(
    "mode",
    [
        "exit1",
        "wait_timeout",
        "bad_birth",
        "no_eof",
        "bad_log",
        "changed_ready",
        "bad_checkpoint",
        "bad_fault",
        "early_exit",
    ],
)
def test_owned_unknown_never_kills_or_claims_exit_success(declared, monkeypatch, mode):
    owned, proof = owned_double(declared, monkeypatch)
    if mode == "exit1":
        owned.child.wait.return_value = 1
    elif mode == "wait_timeout":
        owned.child.wait.side_effect = process.subprocess.TimeoutExpired("hidden", 20)
    elif mode == "bad_birth":
        monkeypatch.setattr(BASE, "_birth", lambda value: {**BIRTH, "created_at_ticks": "1"})
    elif mode == "no_eof":
        owned.readers[1].finished = False
    elif mode == "bad_log":
        (declared.directory / "worker.log").write_bytes(proof.log + b"\n")
    elif mode == "changed_ready":
        owned.wait_ready()
        path = declared.directory / "ready.json"
        path.write_bytes(path.read_bytes() + b" ")
    elif mode == "bad_checkpoint":
        path = declared.directory / "shutdown-checkpoint.json"
        path.write_bytes(FILES.json_bytes({**proof.checkpoint, "forced_job_abort": True}))
    elif mode == "bad_fault":
        path = declared.directory / "fault.json"
        path.write_bytes(FILES.json_bytes({**proof.fault, "attempt": 2}))
    elif mode == "early_exit":
        owned.child.poll.return_value = 0
    with pytest.raises(process.WorkerProcessError) as caught:
        owned.stop()
    assert owned.receipt is None and caught.value.retain_required
    assert caught.value.process is owned.child and caught.value.process_identity == BIRTH
    assert caught.value.native_output["stderr"]["bytes"] == len(proof.log)
    assert not hasattr(owned.child, "kill") and not hasattr(owned.child, "terminate")


def test_owned_stop_interruption_is_primary_and_retains_native_proof(declared, monkeypatch):
    owned, _ = owned_double(declared, monkeypatch)
    primary = KeyboardInterrupt()
    owned.child.wait.side_effect = primary
    with pytest.raises(BaseExceptionGroup) as caught:
        owned.stop()
    assert caught.value.exceptions[0] is primary
    assert type(caught.value.exceptions[1]) is process.WorkerProcessError
    assert caught.value.exceptions[1].process_identity == BIRTH and owned.receipt is None


@pytest.mark.parametrize(
    "change",
    [
        {"attempt": True},
        {"attempt": 2},
        {"original_receipt_validated": False},
        {"target": {}},
        {"actor": {}},
        {"token_sha256": "PRIVATE"},
        {"read_returned_at": "2999-01-01T00:00:00+00:00"},
    ],
)
def test_parent_reopens_actual_fault_shape_not_only_file_hash(declared, change):
    proof = protocol_files(declared)
    path = declared.directory / "fault.json"
    path.write_bytes(FILES.json_bytes({**proof.fault, **change}))
    with pytest.raises(process.WorkerProcessError):
        process._fault(path, declared.actor, TARGET)


def test_default_and_help_do_not_load_runtime_or_start_resources(capsys, monkeypatch):
    monkeypatch.setattr(process, "worker_fixture", Mock(side_effect=AssertionError()))
    assert process.main([]) == 2
    assert process.main(["--once"]) == 2
    assert process.main(["--help"]) == 0
    assert "private TEST persistent Worker" in capsys.readouterr().out


def test_import_has_no_resource_or_log_hook_side_effect(monkeypatch):
    handlers = list(logging.getLogger().handlers)
    hooks = sys.excepthook
    monkeypatch.setattr(sys, "argv", ["unrelated"])
    loaded = runpy.run_module("current_worker_alert_process", run_name="pure_import")
    assert loaded["CONTRACT"] == process.CONTRACT
    assert logging.getLogger().handlers == handlers and sys.excepthook is hooks


def test_reader_native_pipe_boundary_captures_actual_closed_original_bytes():
    raw = b'{"time":"2026-10-23T00:00:00+00:00","level":"INFO","event":"worker_started"}\n'
    target = io.BytesIO()
    reader = BASE._Reader(io.BufferedReader(io.BytesIO(raw)), target)
    reader.read()
    assert reader.finished and not reader.failed
    assert reader.bytes == len(raw) and reader.digest.hexdigest() == hashlib.sha256(raw).hexdigest()


@pytest.mark.parametrize(
    "mode", ["normal", "body_interrupt", "dispose_failed", "body_and_dispose", "session_pool_error"]
)
def test_child_keeps_original_persistent_main_and_cleanup_boundaries(declared, monkeypatch, mode):
    """Mock runtime joins only: no claim that these doubles prove a real Worker."""
    import current_worker_confirmation_acceptance as common
    import current_worker_partial_fixture as fixture

    from laicai import worker
    from laicai.execution import accounts, comparison_service, valuation_service
    from laicai.market import profile_collection
    from laicai.platform import config
    from laicai.platform.worker_scans import WorkerScans

    state = SimpleNamespace(sessions=0, providers=False, consumer=None, gate=None, main_calls=0)
    primary = KeyboardInterrupt()
    engine = object()
    monkeypatch.setattr(process, "_self_birth", lambda: deepcopy(BIRTH))
    monkeypatch.setattr(database, "create_database_engine", lambda settings: engine)
    monkeypatch.setattr(config, "Settings", lambda: declared.settings)
    monkeypatch.setattr(BASE, "_settings", lambda settings, identity: None)
    monkeypatch.setattr(BASE, "_actual", lambda session, identity: None)
    monkeypatch.setattr(fixture, "validate_descriptor", lambda descriptor: descriptor)
    monkeypatch.setattr(
        accounts, "environment_manifest", lambda: declared.original["financial_environment"]
    )
    monkeypatch.setattr(
        valuation_service, "manifest", lambda: declared.original["valuation_environment"]
    )
    monkeypatch.setattr(
        comparison_service, "manifest", lambda: declared.original["comparison_environment"]
    )
    monkeypatch.setattr(evidence, "_validate", lambda record: None)
    monkeypatch.setattr(sys, "argv", ["pure-test-original"])
    monkeypatch.setattr(
        process.os,
        "environ",
        {
            **dict.fromkeys(process.FLAGS, "1"),
            **dict.fromkeys(BASE.GATES, "0"),
            process.MANIFEST_HASH: declared.digest,
            "LAICAI_DATABASE_URL": declared.settings.database_url.get_secret_value(),
            "LAICAI_TEST_DATABASE_URL": declared.settings.database_url.get_secret_value(),
        },
    )

    @contextmanager
    def session_scope(value):
        assert value is engine
        state.sessions += 1
        try:
            yield SimpleNamespace(scalar=lambda *args, **kwargs: 0)
        finally:
            state.sessions -= 1
            if mode == "session_pool_error":
                record = SimpleNamespace(name="sqlalchemy.pool.impl", levelno=logging.ERROR)
                for handler in tuple(logging.getLogger().handlers):
                    if isinstance(handler, control.CleanupWitness):
                        handler.emit(record)

    @contextmanager
    def inputs(session, descriptor, now):
        assert state.sessions == 1 and descriptor == declared.original["fixture"]
        state.providers = True
        try:
            yield
        finally:
            state.providers = False

    monkeypatch.setattr(common, "read_session", session_scope)
    monkeypatch.setattr(fixture, "provide_inputs", inputs)
    consumer_type, fault_type = control.CooperativeConsumer, control.FaultGate

    def consumer(*args, **kwargs):
        state.consumer = consumer_type(*args, **kwargs)
        return state.consumer

    def fault(*args, **kwargs):
        state.gate = fault_type(*args, **kwargs)
        monkeypatch.setattr(state.gate, "_guard", lambda *args: TOKEN)
        return state.gate

    monkeypatch.setattr(control, "CooperativeConsumer", consumer)
    monkeypatch.setattr(control, "FaultGate", fault)
    monkeypatch.setattr(WorkerScans, "run_cycle", lambda instance: None)
    receipt = SimpleNamespace(
        id=TARGET["evidence_id"],
        input_hash=TARGET["input_hash"],
        instrument_id=TARGET["instrument_id"],
        opens_at=BASE._clock(TARGET["opens_at"]),
        available_at=AT,
        recorded_at=AT,
    )
    monkeypatch.setattr(evidence, "latest_evidence", lambda *args, **kwargs: receipt)

    def original_run(*args):
        assert state.providers and state.sessions == 0
        if mode in ("body_interrupt", "body_and_dispose"):
            raise primary
        current = state.consumer
        stamp = datetime.now(UTC).isoformat()
        current.ready = {
            "contract": control.READY,
            "actor": declared.actor,
            "consumer": {"worker_id": 11, "presence_pid": 22, "heartbeat_at": stamp},
            "recorded_at": stamp,
        }
        current.ready_hash = FILES.write_new(
            declared.directory / "ready.json", current.ready, cap=control.MAX_READY
        )
        WorkerScans.run_cycle(None)
        with pytest.raises(TimeoutError, match="TEST_POST_READ_DELIVERY_TIMEOUT"):
            evidence.latest_evidence(
                FakeSession(),
                instrument_id=TARGET["instrument_id"],
                opens_at=receipt.opens_at,
                now=datetime.now(UTC),
            )
        current.stop_hash = FILES.publish_stop(
            declared.directory / "STOP",
            control.stop_value(declared.manifest, declared.actor, current.ready_hash),
        )
        current.stop_at = current.cancel_at = current.returned_at = datetime.now(UTC).isoformat()
        current.cancel_count = 1

    def original_main():
        state.main_calls += 1
        assert sys.argv == ["laicai.worker"]
        worker._run(None)

    monkeypatch.setattr(worker, "_run", original_run)
    monkeypatch.setattr(worker, "main", original_main)
    disposed = Mock(return_value=mode not in ("dispose_failed", "body_and_dispose"))
    monkeypatch.setattr(profile_collection, "_dispose", disposed)
    if mode in ("body_interrupt", "body_and_dispose"):
        with pytest.raises(KeyboardInterrupt) as caught:
            process.worker_fixture(declared.path)
        assert caught.value is primary
    elif mode == "normal":
        process.worker_fixture(declared.path)
    else:
        with pytest.raises(control.FixtureAbort, match="CLEANUP_UNCONFIRMED"):
            process.worker_fixture(declared.path)
    assert not state.providers and state.sessions == 0
    disposed.assert_called_once_with(engine)
    checkpoint = declared.directory / "shutdown-checkpoint.json"
    assert checkpoint.exists() is (mode == "normal")
    assert state.main_calls == (0 if mode == "session_pool_error" else 1)
