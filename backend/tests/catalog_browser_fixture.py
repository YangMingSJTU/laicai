"""Opt-in category acceptance API: synthetic history, real PostgreSQL and HTTP.

Not part of the distributable app. It never starts a Worker, approves a source,
opens an account, or alters immutable history. Restarting reuses sealed TEST
snapshots; changing the directory does not delete registered identities.
"""

import argparse
import hashlib
import json
import os
import socket
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import NAMESPACE_URL, uuid4, uuid5

import uvicorn
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market import catalog, categories, routes
from laicai.market.history import load_view, snapshot_bars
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

PORT = 8031


def isolated_engine(settings):
    if any(
        os.environ.get(name) != "1"
        for name in ("LAICAI_CATEGORY_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")
    ):
        raise RuntimeError("both explicit category acceptance isolation flags are required")
    engine = create_database_engine(settings)
    database = engine.url.database or ""
    if not database.startswith("laicai_test_categories_browser"):
        engine.dispose()
        raise RuntimeError("a dedicated category browser database is required")
    try:
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != database:
                raise RuntimeError("connected database differs from the isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate the isolated database before category acceptance")
    except Exception:
        engine.dispose()
        raise
    return engine


def audit(engine):
    """Fingerprints exclude mutable, acceptance-owned watchlist membership only."""
    result = {}
    with engine.connect() as connection:
        tables = connection.scalars(
            text(
                "SELECT tablename FROM pg_catalog.pg_tables "
                "WHERE schemaname = 'public' AND tablename != 'watchlist_items' "
                "ORDER BY tablename"
            )
        )
        for table in tables:
            # Quote database-owned identifiers; no HTTP/environment SQL interpolation.
            quoted = engine.dialect.identifier_preparer.quote(table)
            rows = list(
                connection.scalars(
                    text(f"SELECT to_jsonb(t)::text FROM {quoted} t ORDER BY to_jsonb(t)::text")
                )
            )
            result[table] = {
                "count": len(rows),
                "sha256": hashlib.sha256("\n".join(rows).encode()).hexdigest(),
            }
    return result


def identities(database):
    def priced(key, name, quote_only):
        token = uuid5(NAMESPACE_URL, f"laicai-category/{database}/{key}").hex.upper()
        return InstrumentSummary(
            id=f"TEST:{token}",
            symbol=token,
            venue="TEST",
            name=name,
            asset_type="etf",
            currency="CNY",
            timezone="UTC",
            verification_status="fixture",
            capabilities={
                key: Capability(
                    status="available"
                    if key == "daily_bars" or (key == "research" and not quote_only)
                    else "disabled",
                    reason_code="SYNTHETIC_CATEGORY_FIXTURE",
                    reason="明确合成的分类验收数据，不是已接入的真实市场。",
                )
                for key in ("daily_bars", "research", "profile", "distributions", "simulation")
            },
        )

    gold = priced("gold", "TEST 黄金 ETF（仅行情）", True)
    normal = priced("equity", "TEST 宽基 ETF（研究夹具）", False)
    peers = [
        InstrumentSummary(
            id=f"{venue}:ETF001",
            symbol="ETF001",
            venue=venue,
            name=f"TEST 同代码 {venue} ETF",
            asset_type="etf",
            currency=currency,
            timezone=timezone,
            verification_status="fixture",
            capabilities=catalog.candidate_instrument().capabilities,
        )
        for venue, currency, timezone in (
            ("XTA", "USD", "America/New_York"),
            ("XTB", "HKD", "Asia/Hong_Kong"),
        )
    ]
    return gold, normal, peers


def seed(settings):
    engine = isolated_engine(settings)
    try:
        gold, normal, peers = identities(engine.url.database)
        configured = [gold, normal, *peers, catalog.candidate_instrument()]
        with Session(engine) as session, session.begin():
            for identity in configured:
                existing = session.get(Instrument, identity.id)
                if existing is None:
                    session.add(Instrument(**identity.model_dump(mode="json")))
                elif identity.id.startswith(("TEST:", "XTA:", "XTB:")):
                    if existing.capabilities != identity.model_dump(mode="json")["capabilities"]:
                        raise RuntimeError("existing test identity differs; use a new database")
            session.flush()
            manifests = []
            for index, identity in enumerate((gold, normal)):
                view = load_view(session, identity.id)
                if view is None:
                    publish_fixture(session, identity, index)
                    view = load_view(session, identity.id)
                if view is None or view.snapshot.data_mode != "fixture":
                    raise RuntimeError("a sealed synthetic view is required")
                bars = snapshot_bars(session, view.snapshot.id)
                manifests.append(
                    {
                        "instrument_id": identity.id,
                        "snapshot_id": view.snapshot.id,
                        "quote_close": str(bars[-1].close),
                        "bar_count": len(bars),
                    }
                )
        return configured, {
            "gold": manifests[0],
            "normal": manifests[1],
            "peers": [item.model_dump(mode="json") for item in peers],
            "guarded_state": audit(engine),
        }
    finally:
        engine.dispose()


def publish_fixture(session, identity, index):
    now = datetime.now(UTC)
    latest = now - timedelta(minutes=31)
    kind = "formal"
    if latest.date() != now.date():
        latest = now.replace(hour=0, minute=0, second=0, microsecond=0)
        kind = "initialization"
    sessions = tuple(
        CalendarSession(
            trading_date=(latest - timedelta(days=offset)).date(),
            close_at=latest - timedelta(days=offset),
        )
        for offset in range(39, -1, -1)
    )
    source = SourceEvidence(
        source_id=f"category-fixture-{identity.symbol}",
        evidence_hash=digest(["synthetic-category-source", identity.id]),
        reviewed_at=sessions[0].close_at,
        covered_start=sessions[0].trading_date,
        covered_end=sessions[-1].trading_date,
        normalization_version="synthetic-category-v1",
        currency=identity.currency,
        evidence_refs=("synthetic:category-acceptance/no-external-market-data",),
    )
    calendar = CalendarInput(
        calendar_id=f"category-calendar-{identity.symbol}",
        evidence_hash=digest(["synthetic-category-calendar", identity.id]),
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
    for position, item in enumerate(sessions):
        close = Decimal(2 + index) + Decimal(position) * Decimal("0.009")
        bars.append(
            BarInput(
                trading_date=item.trading_date,
                open=close - Decimal("0.005"),
                high=close + Decimal("0.015"),
                low=close - Decimal("0.020"),
                close=close,
                volume=Decimal(500000 + position * 1000),
                turnover=Decimal(500000 + position * 1000) * close,
                completed_at=item.close_at,
                received_at=item.close_at + timedelta(seconds=1),
                raw_hash=digest(
                    ["synthetic-category-bar", identity.id, item.trading_date.isoformat()]
                ),
            )
        )
    # This is the existing immutable seal, not a newly granted research capability.
    # The public quote-only projection must never disclose this internal MA anchor.
    commit_observation(
        session,
        prepare_batch(
            ObservationBatch(
                instrument_id=identity.id,
                data_mode="fixture",
                decision_date=bars[-1].trading_date,
                cutoff=now,
                kind=kind,
                source=source,
                calendar=calendar,
                bars=tuple(bars),
            )
        ),
        run_id=str(uuid4()),
        attempt=1,
        observed_at=now,
    )


def install_catalog(configured, retired_gold):
    gold, normal, first, second, candidate = configured
    selected = [item for item in configured if not (retired_gold and item.id == gold.id)]
    gold_ids = [] if retired_gold else [gold.id]
    # Test-only process injection; no fixture switch exists in the application package.
    catalog.configured_instruments = lambda: selected
    routes.configured_instruments = lambda: selected
    categories.configured_categories = lambda: [
        categories.MarketCategory(
            id="a-shares",
            label="A股",
            description="合成上市分类，非真实市场接入。",
            instrument_ids=(*gold_ids, normal.id, first.id, candidate.id),
        ),
        categories.MarketCategory(
            id="hong-kong", label="港股", description="合成场所身份。", instrument_ids=(second.id,)
        ),
        categories.MarketCategory(id="us", label="美股", description="尚未接入。"),
        categories.MarketCategory(
            id="metals",
            label="贵金属",
            description="同一黄金 ETF 的第二入口。",
            instrument_ids=tuple(gold_ids),
        ),
        categories.MarketCategory(
            id="test-quotes",
            label="测试行情",
            description="仅行情分类验收。",
            instrument_ids=tuple(gold_ids),
        ),
        categories.MarketCategory(
            id="test-hidden",
            label="隐藏测试",
            description="不可访问。",
            instrument_ids=tuple(gold_ids),
            visible=False,
        ),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", action="store_true")
    parser.add_argument("--retire-gold", action="store_true")
    args = parser.parse_args()
    directory = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    settings = Settings(static_dir=None if args.audit else directory)
    if args.audit:
        engine = isolated_engine(settings)
        try:
            print(json.dumps(audit(engine)))
        finally:
            engine.dispose()
        return
    if not (directory / "index.html").is_file():
        raise RuntimeError("build frontend/dist before acceptance")
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", PORT))
        listener.listen(128)
        listener.setblocking(False)
        configured, manifest = seed(settings)
        install_catalog(configured, args.retire_gold)
        print("LAICAI_CATEGORY_FIXTURE=" + json.dumps(manifest), flush=True)
        uvicorn.Server(
            uvicorn.Config(create_app(settings), host="127.0.0.1", port=PORT, access_log=False)
        ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Category acceptance failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
