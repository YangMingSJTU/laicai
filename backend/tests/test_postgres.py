"""Opt-in integration checks; never silently replace PostgreSQL with SQLite."""

import os
from uuid import uuid4

import psycopg
import pytest
from pydantic import SecretStr
from sqlalchemy import text

from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import SCHEMA_REVISION, database_health
from laicai.platform.migrate import initialize_queue
from laicai.platform.tasks import create_task_app

pytestmark = pytest.mark.integration


@pytest.fixture
def settings():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    return Settings(database_url=SecretStr(url))


def test_schema_ready_and_repeated_queue_initialization(settings):
    initialize_queue(settings)
    initialize_queue(settings)
    engine = create_database_engine(settings)
    try:
        assert database_health(engine).status == "ready"
        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT version_num FROM alembic_version"))
                == SCHEMA_REVISION
            )
            assert connection.execute(
                text(
                    "SELECT data_type, identity_generation FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND table_name = 'account_valuations' "
                    "AND column_name = 'sequence'"
                )
            ).one() == ("bigint", "ALWAYS")
            assert connection.scalar(text("SELECT to_regclass('public.valuation_jobs')"))
            candidate = connection.execute(
                text("SELECT verification_status FROM instruments WHERE id = 'XSHG:510300'")
            ).scalar_one()
            assert candidate == "unverified"
    finally:
        engine.dispose()


def test_health_job_round_trip_and_idempotent_receipt(settings):
    import asyncio
    import sys

    task_app = create_task_app(settings)
    assert {
        "platform.health_check",
        "research.observe",
        "research.observe_registered",
        "research.backtest",
        "simulation.confirm",
        "simulation.decide",
        "simulation.value",
    } <= task_app.tasks.keys()
    assert task_app.tasks["simulation.value"].queue == "simulation"
    check_id = str(uuid4())

    async def round_trip():
        async with task_app.open_async():
            task = task_app.tasks["platform.health_check"]
            await task.defer_async(check_id=check_id)
            await task.defer_async(check_id=check_id)
            await task_app.run_worker_async(
                queues=["platform"], wait=False, concurrency=1, install_signal_handlers=False
            )

    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        runner.run(round_trip())
    with psycopg.connect(settings.psycopg_conninfo()) as connection:
        row = connection.execute(
            "SELECT COUNT(*) FROM worker_checks WHERE id = %s", (check_id,)
        ).fetchone()
        assert row[0] == 1
