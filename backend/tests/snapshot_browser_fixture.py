"""Opt-in PostgreSQL + built-UI acceptance server, never a production data adapter.

Run only against laicai_test_pipeline20260916 with both E2E isolation flags set.
All calendar days, prices and source evidence below are explicitly synthetic.
Each invocation appends one unique TEST identity; immutable history is retained.
"""

import argparse
import json
import os
import socket
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import uvicorn
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market import catalog, routes
from laicai.market.models import Instrument
from laicai.market.schemas import Capability, InstrumentSummary
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.pipeline import (
    BarInput,
    CalendarInput,
    CalendarSession,
    ObservationBatch,
    SourceEvidence,
    commit_observation,
    digest,
    prepare_batch,
)

DATABASE = "laicai_test_pipeline20260916"
HISTORY_COUNT = 24


def seed(settings: Settings) -> tuple[InstrumentSummary, dict]:
    """Publish through the same preparation and immutable transaction boundary as workers."""
    engine = create_database_engine(settings)
    try:
        database = engine.url.database or ""
        if database != DATABASE or "test" not in database.lower().split("_"):
            raise RuntimeError("the dedicated browser acceptance database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("connected database did not match the isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate the isolated test database before browser acceptance")

        suffix = uuid4().hex.upper()
        identity = InstrumentSummary(
            id=f"TEST:{suffix}",
            symbol=suffix,
            venue="TEST",
            name="链路验收 ETF（合成数据）",
            asset_type="etf",
            currency="CNY",
            timezone="UTC",
            verification_status="fixture",
            capabilities={
                key: Capability(
                    status="available" if key in ("daily_bars", "research") else "disabled",
                    reason_code="SYNTHETIC_BROWSER_FIXTURE",
                    reason="独立测试数据库中的合成夹具，不是获准的真实行情源。",
                )
                for key in ("daily_bars", "research", "profile", "distributions", "simulation")
            },
        )
        now = datetime.now(UTC)
        latest_close = now - timedelta(minutes=31)
        latest_kind = "formal"
        if latest_close.date() != now.date():
            latest_close = now.replace(hour=0, minute=0, second=0, microsecond=0)
            latest_kind = "initialization"
        sessions = tuple(
            CalendarSession(
                trading_date=(latest_close - timedelta(days=offset)).date(),
                close_at=latest_close - timedelta(days=offset),
            )
            for offset in range(HISTORY_COUNT + 19, -1, -1)
        )
        source = SourceEvidence(
            source_id=f"browser-fixture-{suffix}",
            evidence_hash=digest(["synthetic-source", suffix]),
            reviewed_at=sessions[0].close_at,
            covered_start=sessions[0].trading_date,
            covered_end=sessions[-1].trading_date,
            normalization_version="synthetic-browser-v1",
            currency="CNY",
            evidence_refs=("synthetic:browser-acceptance/no-external-market-data",),
        )
        calendar = CalendarInput(
            calendar_id=f"browser-calendar-{suffix}",
            evidence_hash=digest(["synthetic-calendar", suffix]),
            venue="TEST",
            timezone="UTC",
            covered_start=sessions[0].trading_date,
            covered_end=sessions[-1].trading_date,
            as_of=sessions[0].close_at,
            verified=True,
            sessions=sessions,
            evidence_refs=("synthetic:every-day-session-not-an-exchange-calendar",),
        )
        bars = []
        for index, session in enumerate(sessions):
            close = Decimal("2.1") + Decimal(index) * Decimal("0.007")
            close += Decimal((index % 7) - 3) * Decimal("0.004")
            bars.append(
                BarInput(
                    trading_date=session.trading_date,
                    open=close - Decimal("0.004"),
                    high=close + Decimal("0.012"),
                    low=close - Decimal("0.015"),
                    close=close,
                    volume=Decimal(500000 + index * 1000),
                    turnover=Decimal(500000 + index * 1000) * close,
                    completed_at=session.close_at,
                    received_at=session.close_at + timedelta(seconds=1),
                    raw_hash=digest(["synthetic-bar", suffix, session.trading_date.isoformat()]),
                )
            )
        prepared = []
        for index in range(19, len(bars)):
            latest = index == len(bars) - 1
            prepared.append(
                prepare_batch(
                    ObservationBatch(
                        instrument_id=identity.id,
                        data_mode="fixture",
                        decision_date=bars[index].trading_date,
                        cutoff=now if latest else sessions[index].close_at + timedelta(minutes=31),
                        kind=latest_kind if latest else "backfill",
                        source=source,
                        calendar=calendar,
                        bars=tuple(bars[: index + 1]),
                    )
                )
            )
        # No catalog/approval writes and no DELETE: the entire seed is one atomic append.
        with Session(engine) as session, session.begin():
            session.add(Instrument(**identity.model_dump(mode="json")))
            session.flush()
            for item in prepared:
                published = commit_observation(
                    session,
                    item,
                    run_id=str(uuid4()),
                    attempt=1,
                    observed_at=now,
                )
        return identity, {
            "instrument_id": identity.id,
            "snapshot_id": published.snapshot_id,
            "observation_id": published.observation_id,
            "observation_count": len(prepared),
            "bar_count": len(bars),
            "quote_close": str(bars[-1].close),
            "decision_date": bars[-1].trading_date.isoformat(),
            "kind": latest_kind,
        }
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=[8011], default=8011)
    args = parser.parse_args()
    if any(
        os.environ.get(name) != "1"
        for name in ("LAICAI_RESEARCH_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
    ):
        raise RuntimeError("both explicit browser acceptance isolation flags are required")
    static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (static_dir / "index.html").is_file():
        raise RuntimeError("build frontend/dist before browser acceptance")
    settings = Settings(static_dir=static_dir)
    # Reserve only our dedicated port before touching the database. Never reuse another API.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        identity, manifest = seed(settings)
        original_catalog = catalog.configured_instruments

        def fixture_catalog() -> list[InstrumentSummary]:
            return [identity, *original_catalog()]

        # Deliberately process-local and outside the distributable laicai package.
        catalog.configured_instruments = fixture_catalog
        routes.configured_instruments = fixture_catalog
        application = create_app(settings)
        print("LAICAI_BROWSER_FIXTURE=" + json.dumps(manifest), flush=True)
        uvicorn.Server(
            uvicorn.Config(application, host="127.0.0.1", port=args.port, access_log=False)
        ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Driver exceptions can contain connection details; never emit their values or URLs.
        print(f"Browser fixture startup failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
