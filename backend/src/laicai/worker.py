"""Dedicated queue process. Works on Windows development and Linux containers."""

import argparse
import asyncio
import importlib
import sys
from uuid import UUID, uuid4

# Runtime imports follow safe logging configuration, including under ``python -m``.
# Named slots preserve the existing finite orchestration tests' injected doubles.
Settings = create_database_engine = create_task_app = None
WorkerRejected = WorkerPresence = WorkerScans = assert_worker_safe = None
scan_comparisons = scan_confirmations = scan_actions = scan_decisions = scan_valuations = None
recover_backtests = scan_predictions = scan_windows = scan_registered = utc_now = None
_RUNTIME = {
    "Settings": ("laicai.platform.config", "Settings"),
    "create_database_engine": ("laicai.platform.database", "create_database_engine"),
    "create_task_app": ("laicai.platform.tasks", "create_task_app"),
    "WorkerRejected": ("laicai.platform.worker_guard", "WorkerRejected"),
    "assert_worker_safe": ("laicai.platform.worker_guard", "assert_worker_safe"),
    "WorkerPresence": ("laicai.platform.worker_presence", "WorkerPresence"),
    "WorkerScans": ("laicai.platform.worker_scans", "WorkerScans"),
    "scan_comparisons": ("laicai.execution.comparison_jobs", "scan"),
    "scan_confirmations": ("laicai.execution.confirmation_jobs", "scan"),
    "scan_actions": ("laicai.execution.corporate_jobs", "scan"),
    "scan_decisions": ("laicai.execution.decision_jobs", "scan"),
    "scan_valuations": ("laicai.execution.valuation_jobs", "scan"),
    "recover_backtests": ("laicai.research.backtests.jobs", "recover"),
    "scan_predictions": ("laicai.research.predictions.jobs", "scan"),
    "scan_windows": ("laicai.platform.research_jobs", "scan_windows"),
    "utc_now": ("laicai.platform.research_jobs", "utc_now"),
    "scan_registered": ("laicai.research.strategies.registered_observation_jobs", "scan"),
}
_REFUSALS = frozenset(
    {
        "WORKER_DATABASE_IDENTITY_MISMATCH",
        "WORKER_SCHEMA_UNSUPPORTED",
        "WORKER_EXPERIMENT_DATABASE_UNSUPPORTED",
        "WORKER_ACCOUNT_ENVIRONMENT_MISMATCH",
        "WORKER_SAFETY_CHECK_UNAVAILABLE",
        "WORKER_INSTANCE_CONFLICT",
        "WORKER_PRESENCE_UNAVAILABLE",
        "WORKER_PRESENCE_LOST",
        "WORKER_PRESENCE_CLEANUP_UNCONFIRMED",
        "WORKER_SCAN_CLOCK_INVALID",
        "WORKER_SCAN_CLOCK_REGRESSION",
        "WORKER_SCAN_GENERATION_CHANGED",
        "WORKER_SCAN_RECORD_INVALID",
        "WORKER_SCAN_PRODUCERS_INVALID",
    }
)


class _ArgumentsRejected(ValueError):
    pass


class _SafeParser(argparse.ArgumentParser):
    def error(self, _message):
        # argparse's default error prints the raw invalid argv before exiting.
        raise _ArgumentsRejected from None


def _arguments():
    parser = _SafeParser(
        prog="laicai.worker",
        description="Persistent research worker; unapproved sources stay disabled",
    )
    parser.add_argument(
        "--enqueue-check", action="store_true", help="enqueue one harmless smoke job"
    )
    parser.add_argument("--once", action="store_true", help="drain available jobs, then exit")
    parser.add_argument(
        "--research-only",
        action="store_true",
        help="skip all simulation scans and consume only platform/research queues",
    )
    parser.add_argument("--control-directory")
    args = parser.parse_args()
    if args.control_directory is not None and (args.once or args.enqueue_check):
        raise _ArgumentsRejected()
    return args


def _outcome(primary, failures):
    failures = [failure for failure in failures if failure is not primary]
    if primary is not None:
        if failures:
            raise primary from BaseExceptionGroup("Worker cleanup unconfirmed", failures)
        raise primary
    if failures:
        raise BaseExceptionGroup("Worker cleanup unconfirmed", failures)


async def _settle(tasks):
    """Retain in-flight ownership through repeated cancellation; never hide errors."""
    failures = []
    owner = asyncio.current_task()
    cancelling = owner.cancelling()
    for task in tasks:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError as error:
                # The original task's own terminal cancellation is observed below.
                # Cancelling this waiter cannot abandon its still-running job/thread.
                if owner.cancelling() > cancelling:
                    failures.append(error)
                    cancelling = owner.cancelling()
                continue
            except BaseException:
                break
        try:
            task.result()
        except asyncio.CancelledError:
            pass
        except BaseException as error:
            failures.append(error)
    return failures


def _load_runtime():
    for name, (module, member) in _RUNTIME.items():
        if globals()[name] is None:
            globals()[name] = getattr(importlib.import_module(module), member)


def _run(args, emit_event, exception_handler) -> None:
    settings = Settings()
    if getattr(settings, "restore_preview_descriptor", None) is not None:
        raise RuntimeError("RESTORE_PREVIEW_WORKER_FORBIDDEN")
    control = None
    if getattr(args, "control_directory", None) is not None:
        from laicai.platform.worker_control import WorkerControl

        control = WorkerControl(args.control_directory, settings, research_only=args.research_only)
    lifecycle = {
        key: False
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
    engine = create_database_engine(settings)

    def check_database() -> None:
        assert_worker_safe(engine, research_only=args.research_only)

    async def consume(task_app, enqueue_app, presence) -> None:
        scan_options = {"run_id": UUID(presence.instance_id).hex} if control is not None else {}
        scans = WorkerScans(
            engine,
            presence,
            research_only=args.research_only,
            market_enabled=settings.market_collection_enabled,
            disclosures_enabled=settings.fund_distributions_enabled,
            profiles_enabled=settings.fund_profiles_enabled,
            fund_cash_sources_enabled=settings.fund_cash_sources_enabled,
            stock_profiles_enabled=settings.stock_profiles_enabled,
            stock_daily_enabled=settings.stock_daily_display_enabled,
            clock=utc_now,
            guard=assert_worker_safe,
            **scan_options,
        )

        def collection():
            from laicai.market.collection import sweep

            return sweep(engine, enqueue_app.tasks["research.observe"], now=utc_now())

        def distributions():
            from laicai.market.distribution_collection import sweep

            return sweep(engine, now=utc_now())

        def profiles():
            from laicai.market.profile_refresh import sweep

            return sweep(engine, now=utc_now())

        def stock_profiles():
            from laicai.market.stock_profile_refresh import sweep

            return sweep(engine, now=utc_now())

        def fund_cash_sources():
            from laicai.market.fund_cash_refresh import sweep

            return sweep(engine, now=utc_now())

        def stock_daily():
            from laicai.market.stock_daily_refresh import sweep

            return sweep(engine, now=utc_now())

        producers = {
            "market_collection": collection,
            "fund_distributions": distributions,
            "fund_profiles": profiles,
            "fund_cash_sources": fund_cash_sources,
            "stock_profiles": stock_profiles,
            "stock_daily": stock_daily,
            "corporate_action": lambda: scan_actions(engine),
            "account_valuation": lambda: scan_valuations(engine),
            "account_comparison": lambda: scan_comparisons(engine),
            "decision_window": lambda: scan_decisions(engine),
            "order_confirmation": lambda: scan_confirmations(
                engine, enqueue_app.tasks["simulation.confirm"], now=utc_now()
            ),
            "backtest": lambda: recover_backtests(
                engine, enqueue_app.tasks["research.backtest"], now=utc_now()
            ),
            "prediction": lambda: scan_predictions(engine),
            "market_research": lambda: scan_windows(
                engine, enqueue_app.tasks["research.observe"], now=utc_now(), report=True
            ),
            "registered_observation": lambda: scan_registered(
                engine, enqueue_app.tasks["research.observe_registered"], mode="real", now=utc_now()
            ),
        }

        def scan():
            scans.run_cycle(producers)

        async def scan_once():
            # An executor Future is not another Task cancelled by Runner's
            # shutdown sweep. Shield it through repeated cancellation requests.
            running = asyncio.get_running_loop().run_in_executor(None, scan)
            cancelled = False
            while True:
                try:
                    await asyncio.shield(running)
                    break
                except asyncio.CancelledError:
                    if running.done():
                        # The executor may itself finish with CancelledError.
                        # Re-shielding a terminal failed/cancelled Future never yields.
                        running.result()
                        cancelled = True
                        break
                    # Cancelling the await does not stop its OS thread. Retain
                    # ownership until the in-flight cycle has really ended.
                    cancelled = True
            if cancelled:
                raise asyncio.CancelledError

        stopping = asyncio.Event()

        async def scan_loop():
            while not stopping.is_set():
                # Every unexpected ownership/clock/generation refusal is fatal;
                # producer and metadata outages are handled inside the boundary.
                await scan_once()
                if control is None:
                    await asyncio.sleep(60)
                elif not stopping.is_set():
                    try:
                        await asyncio.wait_for(stopping.wait(), timeout=60)
                    except TimeoutError:
                        pass

        context = task_app.open_async()
        await context.__aenter__()
        original_pool = getattr(getattr(task_app, "connector", None), "_async_pool", None)
        primary, cleanup_failures = None, []
        try:
            emit_event("worker_started")
            if args.once:
                await scan_once()
            await asyncio.to_thread(check_database)
            await asyncio.to_thread(presence.assert_owned)
            options = dict(
                queues=(
                    ["platform", "research"]
                    if args.research_only
                    else ["platform", "research", "simulation"]
                ),
                concurrency=1,
                wait=not args.once,
                install_signal_handlers=sys.platform != "win32",
            )
            queue_worker = consumer = scanner = None
            try:
                if control is None:
                    consumer = asyncio.create_task(task_app.run_worker_async(**options))
                else:
                    # Exactly the installed App wrapper, retaining its real Worker.
                    task_app.perform_import_paths()
                    queue_worker = task_app._worker(**options)
                    if queue_worker.shutdown_graceful_timeout is not None:
                        raise RuntimeError("WORKER_CONTROL_INVALID")
                    consumer = asyncio.create_task(queue_worker.run())
                scanner = None if args.once else asyncio.create_task(scan_loop())
                if control is not None:
                    # Worker.run clears a stale stop before its first await.
                    await asyncio.sleep(0)
                if control is not None:
                    from laicai.platform.worker_control import run_controlled_consumer

                    await run_controlled_consumer(
                        control,
                        queue_worker,
                        consumer,
                        scanner,
                        presence,
                        stopping,
                        engine,
                        lifecycle,
                        settle=_settle,
                    )
                elif scanner is None:
                    await consumer
                else:
                    finished, _ = await asyncio.wait(
                        (scanner, consumer), return_when=asyncio.FIRST_COMPLETED
                    )
                    # A rejected scan must terminate the consumer, not merely die
                    # in an unobserved background task while work keeps being claimed.
                    for task in finished:
                        await task
            except BaseException as error:
                primary = error
            finally:
                tasks = [task for task in (consumer, scanner) if task is not None]
                if control is None:
                    for task in tasks:
                        task.cancel()
                else:
                    stopping.set()
                    if consumer is not None and not consumer.done() and control.stop_calls == 0:
                        queue_worker.stop()  # Internal failure cleanup, never a successful STOP.
                cleanup_failures.extend(await _settle(tasks))
        except BaseException as error:
            primary = primary or error
        finally:
            from laicai.platform.worker_control import close_async_context

            try:
                await close_async_context(
                    context, task_app, original_pool, controlled=control is not None
                )
                lifecycle["async_pool_closed"] = True
            except BaseException as error:
                cleanup_failures.append(error)
        _outcome(primary, cleanup_failures)

    async def run() -> None:
        await asyncio.to_thread(check_database)
        if args.enqueue_check:
            # A client health request neither owns a Worker session nor changes
            # the scan profile, and cannot imply a persistent Worker is online.
            task_app = create_task_app(settings)
            async with task_app.open_async():
                check_id = str(uuid4())
                await task_app.tasks["platform.health_check"].defer_async(check_id=check_id)
                # A command result, not a diagnostic: only this local UUID is printed.
                print(f"Enqueued worker check: {check_id}")
            return
        presence = WorkerPresence(engine)
        await asyncio.to_thread(presence.__enter__)
        task_app = enqueue_app = None
        primary, cleanup_failures = None, []
        try:
            task_app = create_task_app(settings)
            enqueue_app = create_task_app(settings, synchronous=True)
            await consume(task_app, enqueue_app, presence)
        except BaseException as error:
            primary = error
        finally:
            from laicai.platform.worker_control import close_sync_apps

            try:
                await close_sync_apps(task_app, enqueue_app, controlled=control is not None)
                lifecycle["sync_pool_closed"] = True
            except BaseException as error:
                cleanup_failures.append(error)
            try:
                closer = getattr(presence, "close_confirmed", presence.close)
                await asyncio.to_thread(closer)
                lifecycle["presence_released"] = (
                    getattr(presence, "release_confirmed", False) is True
                )
            except BaseException as error:
                cleanup_failures.append(error)
        _outcome(primary, cleanup_failures)

    # psycopg async connections require SelectorEventLoop on Windows; no global policy mutation.
    primary, cleanup_failures = None, []
    try:
        loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
        with asyncio.Runner(loop_factory=loop_factory) as runner:
            runner.get_loop().set_exception_handler(exception_handler)
            runner.run(run())
    except BaseException as error:
        primary = error
    finally:
        try:
            from laicai.platform.local_control import dispose_checked

            lifecycle["engine_cleanup_confirmed"] = dispose_checked(engine)
        except BaseException as error:
            cleanup_failures.append(error)
    _outcome(primary, cleanup_failures)
    if control is not None:
        control.finish(lifecycle)


def _failure_code(error):
    if isinstance(error, _ArgumentsRejected):
        return 2
    try:
        if WorkerRejected is not None and isinstance(error, WorkerRejected):
            code = vars(error).get("code")
            if type(code) is str and code in _REFUSALS:
                return code
    except Exception:
        pass
    return "WORKER_FAILED"


def main() -> None:
    try:
        from laicai.platform.safe_logging import (
            configure_safe_logging,
            emit_event,
            safe_asyncio_exception_handler,
        )

        configure_safe_logging()
    except BaseException:
        # The safe sink itself failed; never route its exception through an old sink.
        raise SystemExit("WORKER_LOGGING_UNAVAILABLE") from None
    try:
        try:
            args = _arguments()
        except SystemExit as error:
            if type(error.code) is int and error.code == 0:
                return  # --help prints only the static parser contract.
            raise _ArgumentsRejected from None
        _load_runtime()
        _run(args, emit_event, safe_asyncio_exception_handler)
    except BaseException as error:
        try:
            emit_event("worker_failed")
        except BaseException:
            raise SystemExit("WORKER_LOGGING_UNAVAILABLE") from None
        if isinstance(error, KeyboardInterrupt):
            raise SystemExit(130) from None
        raise SystemExit(_failure_code(error)) from None
    if not args.enqueue_check:
        try:
            emit_event("worker_stopped")
        except BaseException:
            raise SystemExit("WORKER_LOGGING_UNAVAILABLE") from None


if __name__ == "__main__":
    main()
