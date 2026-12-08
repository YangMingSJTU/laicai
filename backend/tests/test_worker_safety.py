"""Finite production-entrypoint safety tests; fake runtime, no DB or Worker process."""

import ast
import asyncio
import importlib
import inspect
import json
import logging
import runpy
import threading
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID

import pytest
from safe_logging_support import safe_logs as _safe_logs

from laicai import worker
from laicai.platform import safe_logging
from laicai.platform.worker_guard import WorkerRejected

safe_logs = _safe_logs
CANARY = "PRIVATE_postgresql://user:password@host/db?token=secret\r\nFORGED"


def rows(stream):
    return [json.loads(line) for line in stream.getvalue().splitlines()]


@pytest.fixture
def runtime(monkeypatch, safe_logs):
    # The shared fixture installs the real sink and restores every affected
    # logger/hook/warnings setting. Do not install a stderr sink on top of it.
    monkeypatch.setattr(safe_logging, "configure_safe_logging", lambda: None)
    monkeypatch.setattr(worker.sys, "argv", ["PRIVATE_PROG", "--once"])
    events = []
    failure = {"point": None, "error": None}

    def step(point):
        events.append(point)
        if failure["point"] == point:
            raise failure["error"]

    class Engine:
        url = SimpleNamespace(database="laicai_test_worker_safety")

        def dispose(self):
            step("dispose")

    engine = Engine()

    def settings():
        step("settings")
        return SimpleNamespace(
            market_collection_enabled=False,
            fund_distributions_enabled=False,
            fund_profiles_enabled=False,
            fund_cash_sources_enabled=False,
            stock_profiles_enabled=False,
            stock_daily_display_enabled=False,
        )

    def create_engine(_):
        step("engine")
        return engine

    class Presence:
        def __init__(self, received):
            assert received is engine
            self.database = engine.url.database

        def __enter__(self):
            step("presence_enter")
            return self

        def assert_owned(self):
            step("presence_checked")

        def close(self):
            step("presence_close")

    class Scans:
        def __init__(self, *_, **__):
            pass

        def run_cycle(self, _):
            step("scan")

    class HealthTask:
        async def defer_async(self, *, check_id):
            assert str(UUID(check_id)) == check_id
            step("enqueue")

    class App:
        tasks = {"platform.health_check": HealthTask()}

        @asynccontextmanager
        async def open_async(self):
            step("app_open")
            try:
                yield self
            finally:
                step("app_close")

        async def run_worker_async(self, **options):
            events.append(("queues", options))
            assert asyncio.get_running_loop().get_exception_handler() is (
                safe_logging.safe_asyncio_exception_handler
            )
            step("consumer")

    app = App()

    def create_app(*_, **__):
        step("create_app")
        return app

    monkeypatch.setattr(worker, "Settings", settings)
    monkeypatch.setattr(worker, "create_database_engine", create_engine)
    monkeypatch.setattr(worker, "WorkerPresence", Presence)
    monkeypatch.setattr(worker, "WorkerScans", Scans)
    monkeypatch.setattr(worker, "WorkerRejected", WorkerRejected)
    monkeypatch.setattr(worker, "create_task_app", create_app)
    monkeypatch.setattr(worker, "assert_worker_safe", lambda *_, **__: step("guard"))
    monkeypatch.setattr(worker, "utc_now", lambda: datetime.now(UTC))
    for name in worker._RUNTIME:
        if name.startswith(("scan_", "recover_")):
            monkeypatch.setattr(worker, name, lambda *_, **__: None)
    return SimpleNamespace(events=events, failure=failure, app=app, engine=engine, stream=safe_logs)


def test_once_success_retains_guard_queues_cleanup_and_closed_lifecycle(runtime):
    worker.main()
    assert runtime.events[:2] == ["settings", "engine"]
    assert runtime.events.index("guard") < runtime.events.index("presence_enter")
    consumer = next(value[1] for value in runtime.events if isinstance(value, tuple))
    assert consumer == {
        "queues": ["platform", "research", "simulation"],
        "concurrency": 1,
        "wait": False,
        "install_signal_handlers": worker.sys.platform != "win32",
    }
    assert runtime.events[-3:] == ["app_close", "presence_close", "dispose"]
    assert [value["event"] for value in rows(runtime.stream)] == [
        "worker_started",
        "worker_stopped",
    ]
    assert all(set(value) == {"time", "level", "event"} for value in rows(runtime.stream))


@pytest.mark.parametrize(
    "point,expected_cleanup",
    [
        ("settings", []),
        ("engine", []),
        ("guard", ["dispose"]),
        ("presence_enter", ["dispose"]),
        ("create_app", ["presence_close", "dispose"]),
        ("app_open", ["presence_close", "dispose"]),
        ("scan", ["app_close", "presence_close", "dispose"]),
        ("consumer", ["app_close", "presence_close", "dispose"]),
        ("app_close", ["presence_close", "dispose"]),
        ("presence_close", ["dispose"]),
        ("dispose", []),
    ],
)
def test_initialization_runtime_and_cleanup_failure_never_escape_raw(
    runtime, point, expected_cleanup, capsys
):
    runtime.failure.update(point=point, error=RuntimeError(CANARY))
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == "WORKER_FAILED" and caught.value.__suppress_context__
    assert CANARY not in runtime.stream.getvalue()
    assert rows(runtime.stream)[-1]["event"] == "worker_failed"
    assert "worker_stopped" not in [value["event"] for value in rows(runtime.stream)]
    if expected_cleanup:
        assert runtime.events[-len(expected_cleanup) :] == expected_cleanup
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("code", sorted(worker._REFUSALS))
def test_only_known_guard_refusal_codes_keep_their_existing_cli_contract(runtime, code):
    runtime.failure.update(point="guard", error=WorkerRejected(code))
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == code
    assert runtime.events[-1] == "dispose"
    assert [value["event"] for value in rows(runtime.stream)] == ["worker_failed"]


@pytest.mark.parametrize("code", [CANARY, "WORKER_NEW_UNREVIEWED_CODE", 1, None])
def test_arbitrary_guard_codes_are_not_printed_even_when_exception_type_is_trusted(runtime, code):
    runtime.failure.update(point="guard", error=WorkerRejected(code))
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == "WORKER_FAILED"
    assert CANARY not in runtime.stream.getvalue()


@pytest.mark.parametrize(
    "arguments",
    [["--unknown", CANARY], ["--once=" + CANARY], [CANARY], ["--research-only", CANARY]],
)
def test_argument_errors_do_not_echo_prog_arguments_or_import_runtime(
    runtime, monkeypatch, arguments, capsys
):
    monkeypatch.setattr(worker.sys, "argv", [CANARY, *arguments])
    monkeypatch.setattr(worker, "_load_runtime", lambda: pytest.fail("must not import runtime"))
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == 2
    assert runtime.events == []
    assert capsys.readouterr() == ("", "")
    assert [value["event"] for value in rows(runtime.stream)] == ["worker_failed"]


def test_static_help_does_not_import_runtime_or_echo_program_name(runtime, monkeypatch, capsys):
    monkeypatch.setattr(worker.sys, "argv", [CANARY, "--help"])
    monkeypatch.setattr(worker, "_load_runtime", lambda: pytest.fail("must not import runtime"))
    worker.main()
    output = capsys.readouterr()
    assert "laicai.worker" in output.out and CANARY not in output.out + output.err
    assert runtime.events == [] and rows(runtime.stream) == []


def test_runtime_import_failure_is_controlled_after_real_log_bootstrap(
    monkeypatch, safe_logs, capsys
):
    order = []
    original_configure = safe_logging.configure_safe_logging
    original_import = importlib.import_module

    def configure():
        order.append("safe_logging")
        original_configure(stream=safe_logs)

    def load(name, *args, **kwargs):
        if name == "laicai.platform.config":
            order.append("runtime_import")
            raise RuntimeError(CANARY)
        return original_import(name, *args, **kwargs)

    monkeypatch.setattr(safe_logging, "configure_safe_logging", configure)
    monkeypatch.setattr(importlib, "import_module", load)
    monkeypatch.setattr(worker.sys, "argv", [CANARY, "--once"])
    with pytest.raises(SystemExit) as caught:
        # Executes the real __main__ branch, but refuses before any runtime/DB opens.
        runpy.run_path(worker.__file__, run_name="__main__")
    assert caught.value.code == "WORKER_FAILED" and caught.value.__suppress_context__
    assert order == ["safe_logging", "runtime_import"]
    assert capsys.readouterr() == ("", "")
    assert [value["event"] for value in rows(safe_logs)] == ["worker_failed"]
    assert CANARY not in safe_logs.getvalue()


def test_queue_library_messages_and_exception_chain_are_not_interpolated(runtime, monkeypatch):
    class Unprintable(Exception):
        def __str__(self):
            raise AssertionError("must not format an exception")

        def __repr__(self):
            raise AssertionError("must not format arguments")

    async def consume(**_):
        try:
            raise Unprintable(CANARY)
        except Unprintable:
            logging.getLogger("procrastinate.worker").error(
                "Job token=%r " + CANARY,
                Unprintable(CANARY),
                exc_info=True,
                extra={"job": {"task_kwargs": {"token": CANARY}}},
            )
            raise RuntimeError(CANARY) from None

    monkeypatch.setattr(runtime.app, "run_worker_async", consume)
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == "WORKER_FAILED"
    assert [value["event"] for value in rows(runtime.stream)] == [
        "worker_started",
        "process_diagnostic",
        "worker_failed",
    ]
    assert CANARY not in runtime.stream.getvalue()
    assert runtime.events[-3:] == ["app_close", "presence_close", "dispose"]


def test_enqueue_check_stdout_is_only_existing_fixed_prefix_and_local_uuid(
    runtime, monkeypatch, capsys
):
    monkeypatch.setattr(worker.sys, "argv", [CANARY, "--enqueue-check", "--research-only"])
    worker.main()
    output = capsys.readouterr()
    prefix = "Enqueued worker check: "
    assert output.out.startswith(prefix) and output.err == ""
    check_id = output.out.removeprefix(prefix).strip()
    assert str(UUID(check_id)) == check_id
    assert "presence_enter" not in runtime.events and "consumer" not in runtime.events
    assert "enqueue" in runtime.events and runtime.events[-1] == "dispose"
    assert rows(runtime.stream) == []


def test_failed_health_enqueue_has_no_uuid_result_or_worker_online_claim(
    runtime, monkeypatch, capsys
):
    monkeypatch.setattr(worker.sys, "argv", [CANARY, "--enqueue-check"])
    runtime.failure.update(point="enqueue", error=RuntimeError(CANARY))
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == "WORKER_FAILED"
    assert capsys.readouterr() == ("", "")
    assert [value["event"] for value in rows(runtime.stream)] == ["worker_failed"]
    assert runtime.events[-2:] == ["app_close", "dispose"]


@pytest.mark.parametrize("failure", [SystemExit(CANARY), KeyboardInterrupt(CANARY)])
def test_non_exception_runtime_exits_are_also_controlled_after_cleanup(runtime, failure):
    runtime.failure.update(point="consumer", error=failure)
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == (130 if isinstance(failure, KeyboardInterrupt) else "WORKER_FAILED")
    assert CANARY not in runtime.stream.getvalue()
    assert runtime.events[-3:] == ["app_close", "presence_close", "dispose"]


def test_failed_log_configuration_does_not_attempt_runtime_or_expose_error(runtime, monkeypatch):
    def fail():
        raise RuntimeError(CANARY)

    monkeypatch.setattr(safe_logging, "configure_safe_logging", fail)
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == "WORKER_LOGGING_UNAVAILABLE"
    assert runtime.events == [] and CANARY not in runtime.stream.getvalue()


def test_runner_unhandled_context_uses_only_the_safe_diagnostic(runtime, monkeypatch):
    class Unprintable:
        def __str__(self):
            raise AssertionError("must not format loop context")

        __repr__ = __str__

    async def consume(**_):
        asyncio.get_running_loop().call_exception_handler(
            {"message": CANARY, "exception": Unprintable(), "task": Unprintable()}
        )

    monkeypatch.setattr(runtime.app, "run_worker_async", consume)
    worker.main()
    assert [value["event"] for value in rows(runtime.stream)] == [
        "worker_started",
        "process_diagnostic",
        "worker_stopped",
    ]
    assert CANARY not in runtime.stream.getvalue()


@pytest.mark.parametrize(
    "event,code",
    [
        ("worker_started", "WORKER_FAILED"),
        ("worker_failed", "WORKER_LOGGING_UNAVAILABLE"),
        ("worker_stopped", "WORKER_LOGGING_UNAVAILABLE"),
    ],
)
def test_emit_failure_is_static_and_never_reuses_an_unsafe_sink(runtime, monkeypatch, event, code):
    emit = safe_logging.emit_event

    def fail_event(name):
        if name == event:
            raise RuntimeError(CANARY)
        emit(name)

    monkeypatch.setattr(safe_logging, "emit_event", fail_event)
    if event == "worker_failed":
        runtime.failure.update(point="consumer", error=RuntimeError(CANARY))
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == code
    assert runtime.events[-1] == "dispose"
    assert CANARY not in runtime.stream.getvalue()


def test_worker_source_is_not_a_member_of_existing_frozen_manifests():
    from laicai.execution import accounts, comparison_service, valuation_service
    from laicai.research.backtests.service import environment_manifest

    assert worker.__name__ not in {module.__name__ for module in accounts._FROZEN_MODULES}
    assert worker.__name__ not in {module.__name__ for module in valuation_service._MODULES}
    assert worker.__name__ not in {module.__name__ for module in comparison_service._MODULES}
    assert "worker.py" not in environment_manifest()["source_hashes"]


def _bounded_scan_once(namespace):
    """Exercise the actual nested function without hanging on a busy-loop regression."""
    tree = ast.parse(inspect.getsource(worker._run))
    function = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "scan_once"
    )
    module = ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[]))
    exec(compile(module, "<actual-worker-scan-once>", "exec"), namespace)
    return namespace["scan_once"]


@pytest.mark.parametrize(
    "kind", ["cancelled_future", "cancelled_producer", "completed_during_cancel"]
)
def test_terminal_executor_cancellation_propagates_without_reshielding(kind):
    async def exercise():
        future = asyncio.get_running_loop().create_future()
        if kind == "cancelled_future":
            future.cancel()
        elif kind == "cancelled_producer":
            future.set_exception(asyncio.CancelledError())
            assert not future.cancelled()
        else:
            future.set_result(None)
        calls = 0

        def shield(running):
            nonlocal calls
            calls += 1
            if calls > 3:
                raise AssertionError("TERMINAL_EXECUTOR_WAS_BUSY_LOOPED")
            if kind == "completed_during_cancel" and calls == 1:
                raise asyncio.CancelledError
            return asyncio.shield(running)

        scan_once = _bounded_scan_once(
            {
                "asyncio": SimpleNamespace(
                    get_running_loop=lambda: SimpleNamespace(run_in_executor=lambda *_: future),
                    shield=shield,
                    CancelledError=asyncio.CancelledError,
                ),
                "scan": lambda: None,
            }
        )
        with pytest.raises(asyncio.CancelledError):
            await scan_once()
        assert calls == 1 and future.done()

    asyncio.run(exercise())


def test_actual_executor_producer_cancel_does_not_trap_owner_forever(runtime, monkeypatch):
    calls = 0

    def shield(running):
        nonlocal calls
        calls += 1
        if calls > 3:
            raise AssertionError("TERMINAL_EXECUTOR_WAS_BUSY_LOOPED")
        return asyncio.shield(running)

    class Scans:
        def __init__(self, *_, **__):
            pass

        def run_cycle(self, _):
            runtime.events.append("thread_cancelled")
            raise asyncio.CancelledError

    monkeypatch.setattr(worker, "WorkerScans", Scans)
    monkeypatch.setattr(worker, "asyncio", SimpleNamespace(**{**vars(asyncio), "shield": shield}))
    with pytest.raises(SystemExit) as caught:
        worker.main()
    assert caught.value.code == "WORKER_FAILED"
    assert calls == 1
    assert runtime.events[-3:] == ["app_close", "presence_close", "dispose"]
    assert runtime.events.index("thread_cancelled") < runtime.events.index("presence_close")


def test_repeated_external_cancellation_drains_real_pending_thread_before_releasing_owner(
    runtime, monkeypatch
):
    started, release = threading.Event(), threading.Event()

    class Scans:
        def __init__(self, *_, **__):
            pass

        def run_cycle(self, _):
            started.set()
            assert release.wait(2), "finite test thread must be released"
            assert "presence_close" not in runtime.events and "dispose" not in runtime.events
            runtime.events.append("real_thread_finished")

    async def consuming(**_):
        assert await asyncio.to_thread(started.wait, 1)
        scanner = next(
            task
            for task in asyncio.all_tasks()
            if getattr(task.get_coro(), "__name__", None) == "scan_loop"
        )
        for _ in range(2):
            scanner.cancel()
            await asyncio.sleep(0)
            assert not scanner.done()
            assert "presence_close" not in runtime.events and "dispose" not in runtime.events
        runtime.events.append("two_external_cancels_drained")
        asyncio.get_running_loop().call_later(0.01, release.set)

    monkeypatch.setattr(worker.sys, "argv", ["worker"])
    monkeypatch.setattr(worker, "WorkerScans", Scans)
    monkeypatch.setattr(runtime.app, "run_worker_async", consuming)
    try:
        worker.main()
    finally:
        release.set()
    assert (
        runtime.events.index("two_external_cancels_drained")
        < runtime.events.index("real_thread_finished")
        < runtime.events.index("presence_close")
        < runtime.events.index("dispose")
    )
