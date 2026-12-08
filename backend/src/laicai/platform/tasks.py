"""Queue registrations. Research providers still require explicit audited approval."""

from uuid import UUID

import procrastinate
import psycopg

from laicai.platform.config import Settings


def create_task_app(settings: Settings, *, synchronous: bool = False) -> procrastinate.App:
    connector_type = (
        procrastinate.SyncPsycopgConnector if synchronous else procrastinate.PsycopgConnector
    )
    task_app = procrastinate.App(
        connector=connector_type(
            conninfo=settings.psycopg_conninfo(),
            min_size=1,
            max_size=3,
            timeout=5,
            kwargs={"connect_timeout": settings.db_connect_timeout},
        ),
        worker_defaults={"concurrency": 1},
    )

    @task_app.task(name="platform.health_check", queue="platform")
    def health_check(check_id: str) -> str:
        normalized_id = str(UUID(check_id))
        with psycopg.connect(settings.psycopg_conninfo(), connect_timeout=3) as connection:
            connection.execute(
                "INSERT INTO worker_checks (id) VALUES (%s) ON CONFLICT (id) DO NOTHING",
                (normalized_id,),
            )
        return "worker_check_recorded"

    @task_app.task(name="research.observe", queue="research")
    def observe(run_id: str, attempt: int, token: str) -> None:
        from laicai.platform.database import create_database_engine
        from laicai.platform.research_jobs import execute_run

        engine = create_database_engine(settings)
        try:
            execute_run(engine, str(UUID(run_id)), attempt, str(UUID(token)))
        finally:
            engine.dispose()

    @task_app.task(name="research.backtest", queue="research")
    def backtest(run_id: str, attempt: int, token: str) -> None:
        from laicai.platform.database import create_database_engine
        from laicai.research.backtests.jobs import execute

        engine = create_database_engine(settings)
        try:
            execute(engine, str(UUID(run_id)), attempt, str(UUID(token)))
        finally:
            engine.dispose()

    @task_app.task(name="research.observe_registered", queue="research")
    def observe_registered(run_id: str, attempt: int, token: str) -> None:
        from laicai.platform.database import create_database_engine
        from laicai.research.strategies.registered_observation_jobs import execute_run

        engine = create_database_engine(settings)
        try:
            execute_run(engine, str(UUID(run_id)), attempt, str(UUID(token)))
        finally:
            engine.dispose()

    @task_app.task(name="simulation.confirm", queue="simulation")
    def confirm(run_id: str, attempt: int, token: str) -> None:
        from laicai.execution.confirmation_jobs import execute
        from laicai.platform.database import create_database_engine

        engine = create_database_engine(settings)
        try:
            execute(engine, str(UUID(run_id)), attempt, str(UUID(token)))
        finally:
            engine.dispose()

    @task_app.task(name="simulation.decide", queue="simulation")
    def decide(window_id: str) -> None:
        import re

        from laicai.execution.decision_jobs import dispatch
        from laicai.platform.database import create_database_engine

        if not isinstance(window_id, str) or re.fullmatch(r"[0-9a-f]{64}", window_id) is None:
            raise ValueError("invalid decision window identifier")
        engine = create_database_engine(settings)
        try:
            dispatch(engine, window_id)
        finally:
            engine.dispose()

    @task_app.task(name="simulation.value", queue="simulation")
    def value(account_id: str) -> None:
        from laicai.execution.valuation_jobs import dispatch
        from laicai.platform.database import create_database_engine

        normalized_id = str(UUID(account_id))
        engine = create_database_engine(settings)
        try:
            dispatch(engine, normalized_id)
        finally:
            engine.dispose()

    return task_app
