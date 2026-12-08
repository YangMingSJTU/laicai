"""Opt-in real-HTTP strategy acceptance server; never a production source adapter.

Append one synthetic TEST identity and a sealed 60-session execution dataset only
after reserving the owned port. Strategies and reports are created by the browser.
Immutable acceptance history stays in the dedicated test database.
"""

import argparse
import json
import os
import socket
import sys
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import uvicorn
from sqlalchemy import text
from sqlalchemy.orm import Session
from test_backtest_engine import make_input

from laicai.main import create_app
from laicai.market import catalog, routes
from laicai.market.models import Instrument
from laicai.market.schemas import Capability, InstrumentSummary
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.backtests.service import register_dataset
from laicai.research.strategies import service as strategy_service

DATABASE = "laicai_test_pipeline20260916"


def seed(settings: Settings) -> tuple[InstrumentSummary, dict]:
    engine = create_database_engine(settings)
    try:
        if engine.url.database != DATABASE:
            raise RuntimeError("the dedicated strategy acceptance database is required")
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
            name="策略验收 ETF（合成数据）",
            asset_type="etf",
            currency="CNY",
            timezone="UTC",
            verification_status="fixture",
            capabilities={
                key: Capability(
                    status="available" if key == "research" else "disabled",
                    reason_code="SYNTHETIC_STRATEGY_ACCEPTANCE",
                    reason="专用测试数据库中的合成执行夹具，不是真实行情或投资业绩。",
                )
                for key in ("daily_bars", "research", "profile", "distributions", "simulation")
            },
        )
        prices = tuple(
            str(
                Decimal("10")
                + Decimal(index) * Decimal("0.04")
                + Decimal((index % 7) - 3) * Decimal("0.02")
            )
            for index in range(60)
        )
        spec = replace(make_input(prices, manual=False), instrument_id=identity.id)
        with Session(engine) as session, session.begin():
            session.add(Instrument(**identity.model_dump(mode="json")))
            session.flush()
            dataset = register_dataset(
                session,
                spec,
                label="60 日工程验收数据 · 合成非真实行情",
                evidence={
                    "kind": "synthetic-strategy-browser-acceptance",
                    "identity": identity.id,
                    "source": "synthetic:no-external-market-data",
                    "calendar": "synthetic:every-day-session-not-an-exchange-calendar",
                    "execution_rules": "synthetic:explicit-test-only-fees-lots-slippage",
                    "corporate_actions": "synthetic:complete-no-actions",
                    "export": "synthetic:derived-test-report-permitted",
                },
            )
            manifest = {
                "instrument_id": identity.id,
                "dataset_id": dataset.id,
                "bar_count": len(spec.bars),
                "data_mode": "fixture",
            }
        return identity, manifest
    finally:
        engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=[8013], default=8013)
    args = parser.parse_args()
    if any(
        os.environ.get(name) != "1"
        for name in ("LAICAI_STRATEGY_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
    ):
        raise RuntimeError("both explicit strategy acceptance isolation flags are required")
    static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (static_dir / "index.html").is_file():
        raise RuntimeError("build frontend/dist before browser acceptance")
    settings = Settings(static_dir=static_dir)
    # Refuse occupied ports before writing anything; do not reuse/kill another service.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        identity, manifest = seed(settings)
        original_catalog = catalog.configured_instruments
        original_templates = strategy_service.templates

        def fixture_catalog() -> list[InstrumentSummary]:
            return [identity, *original_catalog()]

        def fixture_templates() -> list[dict]:
            templates = original_templates()
            for item in templates:
                item["default_config"]["instrument_ids"] = [identity.id]
            return templates

        # This harness is outside the production package. No approval gate is patched.
        catalog.configured_instruments = fixture_catalog
        routes.configured_instruments = fixture_catalog
        strategy_service.templates = fixture_templates
        application = create_app(settings)
        print("LAICAI_STRATEGY_FIXTURE=" + json.dumps(manifest), flush=True)
        uvicorn.Server(
            uvicorn.Config(application, host="127.0.0.1", port=args.port, access_log=False)
        ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Keep connection details and environment variables out of browser test artifacts.
        print(f"Strategy fixture startup failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
