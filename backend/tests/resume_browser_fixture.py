"""Opt-in real-API resume acceptance with two explicitly synthetic accounts.

The seed alone uses historical release/open/pause clocks. The served application
and separately launched production worker use system UTC. Only the ready TEST
identity receives a static, independently assembled four-category fixture policy;
providers do not approve themselves. There are no seed, clock, price, evidence,
provider, or approval-control HTTP endpoints. No real market source is enabled.
"""

import argparse
import json
import os
import socket
import sys
from dataclasses import replace
from datetime import UTC, datetime, time, timedelta
from pathlib import Path
from types import MappingProxyType
from unittest.mock import patch

import pytest
import uvicorn
from resume_account_fixtures import approve
from resume_account_fixtures import seed as seed_account
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.execution import account_views, kernel, resume_gate
from laicai.main import create_app
from laicai.market import catalog, routes
from laicai.market.models import Instrument
from laicai.market.schemas import Capability, InstrumentSummary
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine
from laicai.platform.health import database_health
from laicai.research.strategies import service as strategies

DATABASE = "laicai_test_pipeline20260916"
DEVELOPMENT_DATABASE = "laicai_test_resume_work20260920"
PORT = 8018
ISOLATION_FLAGS = ("LAICAI_RESUME_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
MARKER = "synthetic:resume-browser-acceptance/no-external-data"


def checked_engine(settings: Settings, *, development: bool = False):
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit resume acceptance isolation flags are required")
    expected = DEVELOPMENT_DATABASE if development else DATABASE
    engine = create_database_engine(settings)
    try:
        if engine.url.database != expected:
            raise RuntimeError("the exact dedicated resume acceptance database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != expected:
                raise RuntimeError("connected database did not match the isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate the isolated test database before resume acceptance")
        return engine
    except Exception:
        engine.dispose()
        raise


def _intraday_calendar(calendar):
    # Fixture dates are explicit synthetic daily sessions, not an exchange or
    # weekday assumption. Clamp to UTC midnight so this helper works at any hour.
    return replace(
        calendar,
        sessions=tuple(
            kernel.Session(
                max(
                    datetime.combine(item.closes_at.date(), time.min, UTC),
                    item.closes_at - timedelta(hours=1),
                ),
                item.closes_at,
            )
            for item in calendar.sessions
        ),
    )


def _identity(session, item, label):
    row = session.get(Instrument, item.instrument_id)
    identity = InstrumentSummary(
        id=row.id,
        symbol=row.symbol,
        venue="TEST",
        name=f"{label} ETF（合成数据）",
        asset_type="etf",
        currency=row.currency,
        timezone="UTC",
        verification_status="fixture",
        capabilities={
            category: Capability(
                status="disabled",
                reason_code="SYNTHETIC_RESUME_ACCEPTANCE",
                reason="隔离测试库中的合成暂停恢复验收，不是真实开户、行情或收益。",
            )
            for category in ("daily_bars", "research", "profile", "distributions", "simulation")
        },
    )
    row.name = identity.name
    row.capabilities = identity.model_dump(mode="json")["capabilities"]
    return identity


def _seed_pair(session, prepared_at):
    decision_close = prepared_at + timedelta(hours=2)
    if decision_close.time() == time.min:
        # An exact-midnight close has no earlier open on the same UTC date.
        decision_close += timedelta(microseconds=1)
    created_at = prepared_at - timedelta(minutes=2)
    release_at = created_at - timedelta(minutes=1)

    class HistoricalSeedDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return release_at.replace(tzinfo=None) if tz is None else release_at.astimezone(tz)

    with pytest.MonkeyPatch.context() as seed_patch:
        seed_patch.setattr(strategies, "datetime", HistoricalSeedDateTime)
        ready = seed_account(
            session, seed_patch, decision_close=decision_close, now=created_at, intraday=True
        )
        blocked = seed_account(
            session, seed_patch, decision_close=decision_close, now=created_at, intraday=True
        )
        ready.calendar = _intraday_calendar(ready.calendar)
        ready.clock.now = prepared_at
        # Explicit static approval happens once, outside the provider callback.
        # Creating the blocked fixture replaced the temporary provider map; this
        # final approval deliberately enables only the ready identity.
        approve(ready, seed_patch)
        providers = MappingProxyType(dict(resume_gate.PROVIDERS))
        registry = resume_gate.TRUSTED_REGISTRY
        identities = [
            _identity(session, ready, "具备恢复条件"),
            _identity(session, blocked, "缺证据阻断"),
        ]
        session.flush()
    # All application clocks are restored before real-clock checks or serving.
    with (
        patch.object(resume_gate, "PROVIDERS", providers),
        patch.object(resume_gate, "TRUSTED_REGISTRY", registry),
    ):
        checked = account_views.resume_check(session, ready.account_id, scope="fixture")
        rejected = account_views.resume_check(session, blocked.account_id, scope="fixture")
        if checked["status"] != "ready" or rejected["status"] != "blocked":
            raise RuntimeError("synthetic ready/blocked resume contract changed")
        if rejected["reasons"][0]["code"] != "RESUME_EVIDENCE_MISSING":
            raise RuntimeError("blocked fixture unexpectedly has an approved provider")
        listed = account_views.list_accounts(
            session, scope="fixture", include_archived=False, limit=50
        )
        names = {item["id"]: item["name"] for item in listed["items"]}
        if not {ready.account_id, blocked.account_id} <= names.keys():
            raise RuntimeError("new synthetic accounts are not in the first account list page")
    manifest = {
        "data_mode": "fixture",
        "marker": MARKER,
        "ready_account_id": ready.account_id,
        "blocked_account_id": blocked.account_id,
        "ready_account_name": names[ready.account_id],
        "blocked_account_name": names[blocked.account_id],
        "ready_release_id": ready.release_id,
        "blocked_release_id": blocked.release_id,
        "ready_instrument_id": ready.instrument_id,
        "blocked_instrument_id": blocked.instrument_id,
        "instrument_ids": [item.id for item in identities],
        "initial_cash": "100000",
        "initial_revision": checked["revision"],
        "first_decision": checked["first_decision"],
        "first_decision_close_at": checked["first_decision"]["closes_at"],
        "prepared_at_utc": prepared_at.isoformat(),
        "fixture_created_at_utc": created_at.isoformat(),
        "system_clock": True,
        "historical_fixture_clock": True,
        "clock_control_exposed": False,
        "fixture_clock_note": (
            "Historical clocks only for TEST release/open/pause; "
            "live API and independent worker use system UTC."
        ),
        "provider_policy": (
            "TEST-only static four-category approvals for the ready identity; "
            "blocked identity has no provider; no real source approved."
        ),
        "expected": {
            "cash": "100000",
            "frozen_cash": "0",
            "available_cash": "100000",
            "order_count": 0,
        },
    }
    return identities, manifest, providers, registry


def seed(settings: Settings, *, development: bool = False):
    engine = checked_engine(settings, development=development)
    try:
        prepared_at = datetime.now(UTC)
        with Session(engine) as session, session.begin():
            return _seed_pair(session, prepared_at)
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=[PORT], default=PORT)
    parser.add_argument(
        "--development",
        action="store_true",
        help="use only the exact disposable development test DB",
    )
    args = parser.parse_args()
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit resume acceptance isolation flags are required")
    static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (static_dir / "index.html").is_file():
        raise RuntimeError("build frontend/dist before resume acceptance")
    settings = Settings(static_dir=static_dir)
    # Own the exact loopback socket before any database read/write. Never kill,
    # borrow, or route acceptance traffic to an existing listener.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        identities, manifest, providers, registry = seed(settings, development=args.development)
        original_catalog = catalog.configured_instruments

        def fixture_catalog():
            return [*identities, *original_catalog()]

        with (
            patch.object(catalog, "configured_instruments", fixture_catalog),
            patch.object(routes, "configured_instruments", fixture_catalog),
            patch.object(resume_gate, "PROVIDERS", providers),
            patch.object(resume_gate, "TRUSTED_REGISTRY", registry),
        ):
            application = create_app(settings)
            print("LAICAI_RESUME_FIXTURE=" + json.dumps(manifest), flush=True)
            uvicorn.Server(
                uvicorn.Config(application, host="127.0.0.1", port=args.port, access_log=False)
            ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Resume fixture failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
