"""Opt-in isolated real-API valuation acceptance; never normal service startup.

Historical clocks create explicit TEST histories only. Report publication and
the HTTP application use system UTC. No clock/source/approval HTTP controls.
"""

import argparse
import json
import os
import socket
import sys
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

import pytest
import test_execution_accounts_postgres as account_fixtures
import uvicorn
from sqlalchemy import text
from sqlalchemy.orm import Session
from valuation_fixtures import approve
from valuation_fixtures import seed as seed_account

from laicai.execution import account_views, accounts, kernel, valuation_service, valuation_sources
from laicai.main import create_app
from laicai.market import catalog, routes
from laicai.market.models import Instrument
from laicai.market.schemas import Capability, InstrumentSummary
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.strategies import service as strategies

DATABASE = "laicai_test_valuation_accepted20260921"
PORT = 8019
ISOLATION_FLAGS = ("LAICAI_VALUATION_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
MARKER = "synthetic:valuation-browser-acceptance/no-external-data"


def checked_engine(settings):
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit valuation acceptance isolation flags are required")
    engine = create_database_engine(settings)
    try:
        if engine.url.database != DATABASE:
            raise RuntimeError("the exact dedicated valuation acceptance database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("connected database differs from isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate isolated valuation database before acceptance")
        return engine
    except Exception:
        engine.dispose()
        raise


def seed(settings):
    engine = checked_engine(settings)
    prepared = datetime.now(UTC)
    historical = prepared - timedelta(days=5)
    names = {
        "complete": "完整估值",
        "missing": "缺价估值",
        "pending": "待确认估值",
        "blocked": "缺依据估值",
    }
    items, identities, policy = {}, [], []
    templates = strategies.templates

    class HistoricalDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return historical.replace(tzinfo=None) if tz is None else historical.astimezone(tz)

    try:
        with (
            Session(engine) as session,
            session.begin(),
            pytest.MonkeyPatch.context() as seed_patch,
        ):
            seed_patch.setattr(account_fixtures, "datetime", HistoricalDateTime)
            seed_patch.setattr(strategies, "datetime", HistoricalDateTime)
            for mode, label in names.items():
                configured = deepcopy(templates())
                configured[0]["default_config"]["name"] = label + " · 合成估值验收"
                seed_patch.setattr(strategies, "templates", lambda values=configured: values)
                item = seed_account(session, seed_patch, mode="cash" if mode == "blocked" else mode)
                revision = accounts.read_account(session, item.account_id, test_scope=True)[
                    "revision"
                ]
                accounts.set_state(
                    session,
                    item.account_id,
                    state="paused",
                    expected_revision=revision,
                    key=account_fixtures.key(),
                    test_scope=True,
                )
                # Explicit TEST calendar, including a declared synthetic gap.
                # This is not a guessed real-exchange weekend/holiday calendar.
                calendar = replace(
                    item.calendar,
                    sessions=tuple(
                        s
                        for s in item.calendar.sessions
                        if s.closes_at <= item.valuation_input.as_of
                    )
                    + (
                        kernel.Session(
                            prepared + timedelta(days=1), prepared + timedelta(days=1, hours=1)
                        ),
                    ),
                    covers_through=prepared + timedelta(days=5),
                )
                item.calendar = calendar
                item.clock.now = prepared
                item.valuation_input = replace(
                    item.valuation_input,
                    calendar=replace(
                        item.valuation_input.calendar,
                        calendar=calendar,
                        recorded_at=prepared - timedelta(seconds=1),
                    ),
                    actions=replace(
                        item.valuation_input.actions, covered_through=calendar.covers_through
                    ),
                )
                if mode != "blocked":
                    policy.extend(approve(item, seed_patch))
                items[mode] = item
                row = session.get(Instrument, item.instrument_id)
                identity = InstrumentSummary(
                    id=row.id,
                    symbol=row.symbol,
                    venue="TEST",
                    name=label + " ETF（合成数据）",
                    asset_type="etf",
                    currency="CNY",
                    timezone="UTC",
                    verification_status="fixture",
                    capabilities={
                        name: Capability(
                            status="disabled",
                            reason_code="SYNTHETIC_VALUATION_ACCEPTANCE",
                            reason="隔离合成估值验收，不是真实市场价格或投资收益。",
                        )
                        for name in (
                            "daily_bars",
                            "research",
                            "profile",
                            "distributions",
                            "simulation",
                        )
                    },
                )
                row.name, row.capabilities = (
                    identity.name,
                    identity.model_dump(mode="json")["capabilities"],
                )
                identities.append(identity)
        # No synthetic clock remains active during report capture or HTTP reads.
        supplied = {
            item.instrument_id: item.valuation_input
            for mode, item in items.items()
            if mode != "blocked"
        }
        providers = MappingProxyType(
            {
                instrument: (lambda *_args, value=value: value)
                for instrument, value in supplied.items()
            }
        )
        with patch.object(valuation_sources, "TRUSTED_REGISTRY", tuple(policy)):
            first = dict(providers)
            full = items["complete"].valuation_input
            first[items["complete"].instrument_id] = lambda *_: replace(full, prices=())
            with (
                patch.object(valuation_sources, "PROVIDERS", first),
                Session(engine) as session,
                session.begin(),
            ):
                for item in items.values():
                    valuation_service.refresh(session, item.account_id, test_scope=True)
            with (
                patch.object(valuation_sources, "PROVIDERS", providers),
                Session(engine) as session,
                session.begin(),
            ):
                result = valuation_service.refresh(
                    session, items["complete"].account_id, test_scope=True
                )
                if result["status"] != "complete":
                    raise RuntimeError(
                        "complete valuation fixture failed: "
                        + result.get("reason_code", result["status"])
                    )
        with Session(engine) as session:
            manifest = {
                "data_mode": "fixture",
                "marker": MARKER,
                "system_clock": True,
                "historical_fixture_clock": True,
                "clock_control_exposed": False,
                "prepared_at_utc": prepared.isoformat(),
                "instrument_ids": [i.id for i in identities],
            }
            for mode, item in items.items():
                detail = account_views.detail(session, item.account_id, scope="fixture")
                history = valuation_service.history(session, item.account_id, scope="fixture")
                manifest[mode + "_account_id"] = item.account_id
                manifest[mode + "_account_name"] = detail["name"]
                manifest[mode + "_reports"] = [r["report_id"] for r in history["items"]]
                expected = "complete" if mode == "complete" else "incomplete"
                if mode == "blocked":
                    if history["items"] or history["job"]["status"] != "blocked":
                        raise RuntimeError("blocked fixture unexpectedly valued")
                elif history["items"][0]["status"] != expected:
                    raise RuntimeError("fixture valuation completeness differs")
        return identities, manifest, providers, tuple(policy)
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=[PORT], default=PORT)
    args = parser.parse_args()
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit valuation acceptance isolation flags are required")
    directory = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (directory / "index.html").is_file():
        raise RuntimeError("build frontend before static valuation acceptance")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        settings = Settings(static_dir=directory)
        identities, manifest, providers, policy = seed(settings)
        original = catalog.configured_instruments

        def fixture_catalog():
            return [*identities, *original()]

        with (
            patch.object(catalog, "configured_instruments", fixture_catalog),
            patch.object(routes, "configured_instruments", fixture_catalog),
            patch.object(valuation_sources, "PROVIDERS", providers),
            patch.object(valuation_sources, "TRUSTED_REGISTRY", policy),
        ):
            print("LAICAI_VALUATION_FIXTURE=" + json.dumps(manifest), flush=True)
            uvicorn.Server(
                uvicorn.Config(create_app(settings), host="127.0.0.1", port=PORT, access_log=False)
            ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Valuation fixture failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
