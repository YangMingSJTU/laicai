import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from laicai import __version__
from laicai.execution.account_routes import router as account_router
from laicai.execution.benchmark_routes import router as benchmark_router
from laicai.execution.comparison_routes import router as comparison_router
from laicai.execution.corporate_routes import router as corporate_router
from laicai.execution.creation_routes import router as creation_router
from laicai.execution.readiness_routes import router as readiness_router
from laicai.execution.valuation_routes import router as valuation_router
from laicai.market.analysis_markers import router as market_analysis_markers_router
from laicai.market.categories import router as category_router
from laicai.market.experiment_routes import router as market_experiment_router
from laicai.market.fund_cash_refresh_read import router as fund_cash_refresh_router
from laicai.market.intraday_routes import router as intraday_router
from laicai.market.opportunities_routes import router as opportunities_router
from laicai.market.routes import router as market_router
from laicai.market.stock_cash_evidence_routes import router as stock_cash_evidence_router
from laicai.market.stock_daily_routes import router as stock_daily_router
from laicai.market.stock_distribution_query_routes import router as stock_distribution_query_router
from laicai.market.stock_share_evidence_routes import router as stock_share_evidence_router
from laicai.market.strategy_routes import router as market_strategy_router
from laicai.market.summaries import router as market_summaries_router
from laicai.market.watchlist_routes import router as watchlist_router
from laicai.platform.access_control import AccessMiddleware, AccessRuntime
from laicai.platform.access_frontend import freeze_frontend
from laicai.platform.access_observation_runtime import AccessObservationRuntime, run_access_task
from laicai.platform.access_routes import router as access_router
from laicai.platform.alert_routes import router as alert_router
from laicai.platform.backup_schedule_routes import router as backup_schedule_router
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import router as health_router
from laicai.platform.host_journal import observe_effective_configuration
from laicai.platform.host_journal_routes import router as host_journal_router
from laicai.platform.http_safety import HttpSafetyMiddleware, validation_error_response
from laicai.platform.incident_monitor_routes import router as incident_monitor_router
from laicai.platform.incident_routes import router as incident_router
from laicai.platform.incident_timeline_routes import router as incident_timeline_router
from laicai.platform.operation_audit_context import (
    OperationAuditContextMiddleware,
    install_actor_context,
)
from laicai.platform.operation_audit_routes import router as operation_audit_router
from laicai.platform.restore_preview_contract import load_descriptor
from laicai.platform.restore_preview_frontend import freeze_preview_frontend
from laicai.platform.restore_preview_http import RestorePreviewMiddleware
from laicai.platform.restore_preview_http import router as restore_preview_router
from laicai.platform.restore_preview_readonly import install_readonly_engine
from laicai.platform.run_routes import router as run_router
from laicai.platform.runtime_routes import router as runtime_router
from laicai.platform.scan_routes import router as scan_router
from laicai.platform.security_audit_routes import router as security_audit_router
from laicai.platform.sensitive_access_routes import router as sensitive_access_router
from laicai.research.backtests.routes import router as backtest_router
from laicai.research.predictions.input_preview_routes import (
    router as prediction_input_preview_router,
)
from laicai.research.predictions.routes import router as prediction_router
from laicai.research.routes import router as research_router
from laicai.research.strategies.release_result_routes import router as release_results_router
from laicai.research.strategy_routes import router as strategy_router


def create_app(settings: Settings | None = None) -> FastAPI:
    config = settings or Settings()
    if config.restore_preview_descriptor is not None:
        # Pydantic model_copy does not run Settings validators. Preview may not
        # inherit a copied writer/monitor flag from an internal caller either.
        config = Settings(**vars(config))
    access_runtime = AccessRuntime(config)
    preview = (
        load_descriptor(config.restore_preview_descriptor)
        if config.restore_preview_descriptor is not None
        else None
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        from laicai.platform.incident_monitor_state import MonitorRuntime
        from laicai.platform.runtime_identity import freeze_identity

        if not app.state.access_observation_runtime.idle():
            raise RuntimeError("API_PREVIOUS_ACCESS_UNCONFIRMED")
        monitor = None
        intraday_monitor = None
        opportunities_runtime = None
        cleanup = {"monitor_drained": False, "engine_cleanup_confirmed": False}
        app.state.local_shutdown_state = cleanup
        app.state.access_audit_cleanup_confirmed = True
        app.state.host_journal_cleanup_confirmed = True
        app.state.host_journal_configuration_registration = None
        app.state.access_observation_runtime = AccessObservationRuntime()
        access_runtime.clear()
        app.state.local_runtime_identity = None
        app.state.engine = None
        try:
            app.state.local_runtime_identity = freeze_identity(config)
            if preview is not None and (
                app.state.local_runtime_identity is None
                or app.state.local_runtime_identity.source_fingerprint != preview.source_fingerprint
            ):
                raise RuntimeError("RESTORE_PREVIEW_SOURCE_CHANGED")
            app.state.engine = create_database_engine(config) if config.database_url else None
            if app.state.engine is not None:
                install_actor_context(app.state.engine)
            if preview is not None:
                install_readonly_engine(app.state.engine, preview.identity.model_dump(mode="json"))
                with app.state.engine.connect() as connection:
                    connection.execute(text("SELECT current_database()"))
            app.state.incident_monitor_runtime = MonitorRuntime(
                app.state.engine, enabled=config.incident_monitor_enabled
            )
            if config.incident_monitor_enabled and app.state.engine is not None:
                from laicai.platform.incident_monitor import run_monitor

                monitor = asyncio.create_task(
                    run_monitor(app.state.engine, config, app.state.incident_monitor_runtime)
                )
            if config.intraday_monitor_enabled and app.state.engine is not None:
                from laicai.market.intraday_collector import run_collector

                intraday_monitor = asyncio.create_task(run_collector(app.state.engine, config))
            if config.opportunities_runtime_sha256 is not None and preview is None:
                from laicai.market.opportunities_runtime import run_runtime

                opportunities_runtime = asyncio.create_task(
                    run_runtime(
                        config.opportunities_root,
                        config.opportunities_runtime_sha256,
                        app.state.opportunities_monitor_reader,
                    )
                )
            if config.host_journal_root is not None and preview is None:
                app.state.host_journal_configuration_registration = await run_access_task(
                    SimpleNamespace(lifecycle_state=app.state),
                    observe_effective_configuration,
                    app.state,
                    config,
                )
            yield
        finally:
            access_drained = False
            try:
                try:
                    app.state.access_observation_runtime.close()
                    access_drained = await asyncio.to_thread(
                        app.state.access_observation_runtime.drain
                    )
                finally:
                    monitors = [
                        task
                        for task in (monitor, intraday_monitor, opportunities_runtime)
                        if task is not None
                    ]
                    if monitors:
                        for task in monitors:
                            task.cancel()
                        outcomes = await asyncio.gather(*monitors, return_exceptions=True)
                        if any(
                            outcome is not None and not isinstance(outcome, asyncio.CancelledError)
                            for outcome in outcomes
                        ):
                            raise RuntimeError("API_SHUTDOWN_UNCONFIRMED") from None
                    cleanup["monitor_drained"] = True
            finally:
                try:
                    if app.state.engine is not None:
                        from laicai.platform.local_control import dispose_checked

                        main_clean = dispose_checked(app.state.engine)
                        cleanup["engine_cleanup_confirmed"] = (
                            main_clean is True
                            and app.state.access_audit_cleanup_confirmed is True
                            and app.state.host_journal_cleanup_confirmed is True
                            and access_drained is True
                        )
                    else:
                        cleanup["engine_cleanup_confirmed"] = (
                            app.state.access_audit_cleanup_confirmed is True
                            and app.state.host_journal_cleanup_confirmed is True
                            and access_drained is True
                        )
                finally:
                    app.state.local_runtime_identity = None
                    access_runtime.clear()

    application = FastAPI(
        title="���Թ۲�̨ API",
        version=__version__,
        lifespan=lifespan,
        description="����Ŀ¼����ѡ�����԰汾����ʷ�ز⡣��ʵ��Դ����飬ǰհģ��رա�",
    )
    application.state.engine = None
    application.state.local_runtime_identity = None
    application.state.access_runtime = access_runtime
    application.state.restore_preview_descriptor = preview
    application.state.access_audit_cleanup_confirmed = True
    application.state.host_journal_cleanup_confirmed = True
    application.state.host_journal_configuration_registration = None
    application.state.access_observation_runtime = AccessObservationRuntime()
    if preview is not None:
        # AccessMiddleware is added next and therefore authenticates first.
        application.add_middleware(RestorePreviewMiddleware, descriptor=preview)
    application.add_middleware(AccessMiddleware, runtime=access_runtime)
    application.add_middleware(OperationAuditContextMiddleware, runtime=access_runtime)
    application.add_middleware(HttpSafetyMiddleware)
    application.add_exception_handler(RequestValidationError, validation_error_response)
    application.state.incident_monitor_runtime = None
    application.state.settings = config
    # Independent read-only recommendation store; startup-frozen and never provisioned by GET.
    application.state.opportunities_root = config.opportunities_root
    application.state.opportunities_public = True
    application.state.opportunities_charts_public = config.opportunities_charts_public
    if config.opportunities_root is not None and preview is None:
        from laicai.market.intraday_service import read_monitor

        application.state.opportunities_monitor_reader = lambda: read_monitor(
            application.state.engine, config
        )
    for router in (
        access_router,
        health_router,
        runtime_router,
        restore_preview_router,
        backup_schedule_router,
        alert_router,
        scan_router,
        incident_monitor_router,
        incident_router,
        incident_timeline_router,
        security_audit_router,
        host_journal_router,
        sensitive_access_router,
        operation_audit_router,
        market_router,
        market_analysis_markers_router,
        market_summaries_router,
        intraday_router,
        opportunities_router,
        fund_cash_refresh_router,
        stock_daily_router,
        stock_cash_evidence_router,
        stock_share_evidence_router,
        stock_distribution_query_router,
        market_experiment_router,
        market_strategy_router,
        category_router,
        watchlist_router,
        strategy_router,
        release_results_router,
        research_router,
        run_router,
        backtest_router,
        prediction_router,
        prediction_input_preview_router,
        readiness_router,
        creation_router,
        account_router,
        benchmark_router,
        comparison_router,
        corporate_router,
        valuation_router,
    ):
        application.include_router(router, prefix="/api/v1")

    if config.static_dir is not None:
        directory = config.static_dir.resolve()
        index = directory / "index.html"
        if not index.is_file():
            raise RuntimeError("LAICAI_STATIC_DIR must contain a built frontend index.html")
        frozen_access_html = None
        if access_runtime.enabled:
            frozen_access_html = freeze_frontend(index)
        if preview is not None:
            document = frozen_access_html or index.read_text(encoding="utf-8")
            frozen_access_html = freeze_preview_frontend(document, preview)
        assets = directory / "assets"
        if assets.is_dir():
            application.mount("/assets", StaticFiles(directory=assets), name="assets")

        # Explicit SPA entry paths: unknown API routes must never return HTML or traverse files.
        def frontend() -> FileResponse:
            if access_runtime.enabled or preview is not None:
                return HTMLResponse(
                    frozen_access_html,
                    headers={"Cache-Control": "no-store"},
                )
            return FileResponse(Path(index), headers={"Cache-Control": "no-cache"})

        for path in ("/", "/monitor", "/market", "/strategies", "/simulation"):
            application.add_api_route(path, frontend, include_in_schema=False)

    return application


app = create_app()
