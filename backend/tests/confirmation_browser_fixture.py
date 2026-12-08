"""Opt-in real-API acceptance with two explicitly synthetic forward accounts.

Only this private test helper controls historical creation/submission clocks. It
restores those clocks before serving the unmodified application; the separately
launched ``python -m laicai.worker --once`` uses actual system UTC to confirm due
orders, including while no browser is open. There are no seed, price, approval or
clock-control HTTP endpoints. Immutable TEST history remains in the test database.
"""

import argparse
import json
import os
import socket
import sys
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

import uvicorn
from sqlalchemy import text
from sqlalchemy.orm import Session

from laicai.execution import accounts, evidence, kernel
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
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

DATABASE = "laicai_test_pipeline20260916"
DEVELOPMENT_DATABASE = "laicai_test_confirmation_work20260920"
PORT = 8017
MARKER = "synthetic:confirmation-browser-acceptance/no-external-data"
ISOLATION_FLAGS = ("LAICAI_CONFIRMATION_LIVE_E2E", "LAICAI_E2E_DATABASE_ISOLATED")


def checked_engine(settings: Settings, *, development: bool = False):
    if any(os.environ.get(name) != "1" for name in ISOLATION_FLAGS):
        raise RuntimeError("both explicit confirmation acceptance isolation flags are required")
    expected = DEVELOPMENT_DATABASE if development else DATABASE
    engine = create_database_engine(settings)
    try:
        if engine.url.database != expected:
            raise RuntimeError("the exact dedicated confirmation acceptance database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != expected:
                raise RuntimeError("connected database did not match the isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate the isolated test database before confirmation acceptance")
        return engine
    except Exception:
        engine.dispose()
        raise


def _rules() -> kernel.Rules:
    return kernel.Rules(
        currency="CNY",
        lot_size=Decimal("100"),
        tick_size=Decimal("0.01"),
        buy_fee_rate=Decimal("0.001"),
        sell_fee_rate=Decimal("0.001"),
        minimum_fee=Decimal("0"),
        buy_tax_rate=Decimal("0"),
        sell_tax_rate=Decimal("0"),
        slippage_bps=Decimal("0"),
        money_quantum=Decimal("0.01"),
        participation=Decimal("0.1"),
        cash_buffer=Decimal("0"),
    )


def _seed_one(session: Session, *, label: str, partial: bool, decision_close: datetime):
    suffix = uuid4().hex.upper()
    identity = InstrumentSummary(
        id=f"TEST:{suffix}",
        symbol=suffix,
        venue="TEST",
        name=f"{label} ETF（合成数据）",
        asset_type="etf",
        currency="CNY",
        timezone="UTC",
        verification_status="fixture",
        capabilities={
            category: Capability(
                status="available" if category == "research" else "disabled",
                reason_code="SYNTHETIC_CONFIRMATION_ACCEPTANCE",
                reason="专用测试库中的合成账户机制验收，不是真实交易或投资收益。",
            )
            for category in ("daily_bars", "research", "profile", "distributions", "simulation")
        },
    )
    session.add(Instrument(**identity.model_dump(mode="json")))
    session.flush()
    first_close = decision_close - timedelta(days=19)
    sessions = tuple(
        CalendarSession(
            trading_date=(first_close + timedelta(days=index)).date(),
            close_at=first_close + timedelta(days=index),
        )
        for index in range(22)
    )
    calendar = CalendarInput(
        calendar_id=f"confirmation-browser-{suffix}",
        evidence_hash=digest(["synthetic-calendar", suffix]),
        venue="TEST",
        timezone="UTC",
        covered_start=sessions[0].trading_date,
        covered_end=sessions[-1].trading_date,
        as_of=first_close - timedelta(days=1),
        verified=True,
        sessions=sessions,
        evidence_refs=(MARKER, "synthetic:every-day-session-not-exchange-calendar"),
    )
    supplied = kernel.Calendar(
        tuple(
            kernel.Session(item.close_at - timedelta(hours=1), item.close_at) for item in sessions
        ),
        datetime.combine(calendar.covered_start, time.min, UTC),
        datetime.combine(calendar.covered_end, time.max, UTC),
        calendar.as_of,
    )
    source = SourceEvidence(
        source_id=f"confirmation-browser-{suffix}",
        evidence_hash=digest(["synthetic-source", suffix]),
        reviewed_at=calendar.as_of,
        covered_start=calendar.covered_start,
        covered_end=calendar.covered_end,
        normalization_version="confirmation-browser-v1",
        currency="CNY",
        evidence_refs=(MARKER,),
    )
    bars = tuple(
        BarInput(
            trading_date=item.trading_date,
            open=Decimal(100 + index),
            high=Decimal(102 + index),
            low=Decimal(99 + index),
            close=Decimal(101 + index),
            volume=Decimal("2000"),
            turnover=Decimal(101 + index) * 2000,
            completed_at=item.close_at,
            received_at=item.close_at + timedelta(minutes=1),
            raw_hash=digest(["synthetic-bar", suffix, index]),
        )
        for index, item in enumerate(sessions[:20])
    )
    config = StrategyConfig.model_validate(
        {
            **strategies.templates()[0]["default_config"],
            "name": f"{label} · 合成账户 {suffix[-8:]}",
            "hypothesis": "只检验持久账户、独立确认任务与同页展示，不推断市场收益。",
            "instrument_ids": [identity.id],
        }
    )
    controlled = {"now": decision_close + timedelta(minutes=5)}

    class HistoricalTestDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            value = controlled["now"]
            return value.replace(tzinfo=None) if tz is None else value.astimezone(tz)

    # This patch is private, local to seeding, and never changes a source file or
    # production approval. The emitted manifest explicitly declares the test clock.
    with (
        patch.object(strategies, "datetime", HistoricalTestDateTime),
        patch.object(accounts, "utc_now", lambda: controlled["now"]),
    ):
        draft = strategies.create_draft(
            session, CreateDraft(config=config, idempotency_key=str(uuid4()))
        )
        strategies.validate_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=str(uuid4()))
        )
        release = strategies.publish_draft(
            session, draft["id"], RevisionCommand(expected_revision=1, idempotency_key=str(uuid4()))
        )
        controlled["now"] = decision_close + timedelta(minutes=10)
        opened = accounts.open_account(
            session,
            release_id=release["id"],
            initial_cash=Decimal("100000"),
            rules=_rules(),
            key=str(uuid4()),
            test_scope=True,
        )
        batch = ObservationBatch(
            instrument_id=identity.id,
            data_mode="fixture",
            kind="formal",
            decision_date=decision_close.date(),
            cutoff=decision_close + timedelta(minutes=30),
            source=source,
            calendar=calendar,
            bars=bars,
        )
        observation = commit_observation(
            session,
            prepare_batch(batch),
            run_id=str(uuid4()),
            attempt=1,
            observed_at=decision_close + timedelta(minutes=30, seconds=1),
        )
        controlled["now"] = decision_close + timedelta(minutes=31)
        accepted = accounts.submit_snapshot(
            session,
            opened["id"],
            snapshot_id=observation.snapshot_id,
            calendar=supplied,
            expected_revision=0,
            key=str(uuid4()),
            test_scope=True,
        )
    order = accepted["orders"][0]
    if order["quantity"] != "700" or accepted["frozen_cash"] != "90000":
        raise RuntimeError("synthetic account planning contract changed")
    receipt_id = None
    if partial:
        # Receipt registration and all later worker execution use actual system UTC.
        receipt_id = evidence.register_evidence(
            session,
            kernel.OpenEvidence(
                f"synthetic-open-{suffix}",
                identity.id,
                datetime.fromisoformat(order["opens_at"]),
                datetime.fromisoformat(order["confirmation_due_at"]),
                "tradable",
                Decimal("100"),
            ),
            test_scope=True,
        ).id
    return identity, {
        "account_id": opened["id"],
        "order_id": order["id"],
        "release_id": release["id"],
        "instrument_id": identity.id,
        "receipt_id": receipt_id,
        "created_at": opened["created_at"],
        "due_at": order["confirmation_due_at"],
    }


def seed(settings: Settings, *, development: bool = False):
    engine = checked_engine(settings, development=development)
    try:
        prepared_at = datetime.now(UTC)
        decision_close = (prepared_at - timedelta(days=3)).replace(
            hour=10, minute=0, second=0, microsecond=0
        )
        with Session(engine) as session, session.begin():
            partial_identity, partial = _seed_one(
                session, label="部分成交验收", partial=True, decision_close=decision_close
            )
            pending_identity, pending = _seed_one(
                session, label="待证据验收", partial=False, decision_close=decision_close
            )
        return [partial_identity, pending_identity], {
            "data_mode": "fixture",
            "partial_account_id": partial["account_id"],
            "pending_account_id": pending["account_id"],
            "control_account_id": partial["account_id"],
            "partial_order_id": partial["order_id"],
            "pending_order_id": pending["order_id"],
            "partial_release_id": partial["release_id"],
            "pending_release_id": pending["release_id"],
            "instrument_ids": [partial_identity.id, pending_identity.id],
            "historical_fixture_clock": True,
            "fixture_clock_note": (
                "TEST-only historical account/submit clock; live API and independent worker "
                "use system UTC"
            ),
            "fixture_created_at_utc": partial["created_at"],
            "prepared_at_utc": prepared_at.isoformat(),
            "due_at": partial["due_at"],
            "expected": {
                "partial_cash": "79980",
                "partial_frozen": "0",
                "partial_available": "79980",
                "partial_fees": "20",
                "filled_quantity": "200",
                "cancelled_quantity": "500",
                "pending_cash": "100000",
                "pending_frozen": "90000",
                "pending_available": "10000",
            },
        }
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
        raise RuntimeError("both explicit confirmation acceptance isolation flags are required")
    static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (static_dir / "index.html").is_file():
        raise RuntimeError("build frontend/dist before confirmation acceptance")
    settings = Settings(static_dir=static_dir)
    # Exclusive pre-bind precedes every database read/write; never kill or reuse
    # someone else's listener. The browser test owns this process and socket.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        identities, manifest = seed(settings, development=args.development)
        original_catalog = catalog.configured_instruments

        def fixture_catalog():
            return [*identities, *original_catalog()]

        catalog.configured_instruments = fixture_catalog
        routes.configured_instruments = fixture_catalog
        application = create_app(settings)
        print("LAICAI_CONFIRMATION_FIXTURE=" + json.dumps(manifest), flush=True)
        uvicorn.Server(
            uvicorn.Config(application, host="127.0.0.1", port=args.port, access_log=False)
        ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        # Do not emit driver exceptions, database URLs or inherited environment values.
        print(f"Confirmation fixture failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
