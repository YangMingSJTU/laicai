"""Subprocess fixture entrypoint; deliberately absent from the distributable package."""

import sys

from sqlalchemy.orm import Session
from test_research_jobs import FixtureProvider

from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.models import ResearchRun
from laicai.platform.research_jobs import PROVIDERS, WindowSpec
from laicai.worker import main


def run() -> None:
    engine = create_database_engine(Settings())
    try:
        if "test" not in (engine.url.database or "").lower().split("_"):
            raise RuntimeError("dedicated test database required")
        with Session(engine) as session:
            record = session.get(ResearchRun, sys.argv[1])
            spec = WindowSpec.model_validate(record.request)
            if spec.data_mode != "fixture" or not spec.instrument_id.startswith("TEST:"):
                raise RuntimeError("isolated fixture identity required")
        PROVIDERS[spec.source_id] = FixtureProvider(spec)
        sys.argv = [sys.argv[0], "--once"]
        main()
    finally:
        engine.dispose()


if __name__ == "__main__":
    run()
