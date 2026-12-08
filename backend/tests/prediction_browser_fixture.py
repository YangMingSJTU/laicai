"""Opt-in prediction browser acceptance; synthetic data never represents real performance.

The server reserves port 8015 before appending unique TEST history. The internal
--revise command appends one test-owned price correction, never a public import.
No clock monkeypatch, precomputed evaluation, or production source approval is used.
"""

import argparse
import json
import os
import re
import socket
import sys
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import uvicorn
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from laicai.main import create_app
from laicai.market import catalog, routes
from laicai.market.models import (
    BarRevision,
    CalendarSnapshot,
    DataSnapshot,
    Instrument,
    SnapshotBar,
)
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
from laicai.research.predictions.service import issue_prediction
from laicai.research.strategies import service as strategies
from laicai.research.strategies.schemas import CreateDraft, RevisionCommand, StrategyConfig

DATABASE = "laicai_test_pipeline20260916"
MARKER = "synthetic:prediction-browser-acceptance/no-external-data"


def checked_engine(settings):
    engine = create_database_engine(settings)
    try:
        if engine.url.database != DATABASE:
            raise RuntimeError("the exact dedicated prediction acceptance database is required")
        with engine.connect() as connection:
            if connection.scalar(text("SELECT current_database()")) != DATABASE:
                raise RuntimeError("connected database did not match the isolation declaration")
        if database_health(engine).status != "ready":
            raise RuntimeError("migrate the isolated test database before prediction acceptance")
        return engine
    except Exception:
        engine.dispose()
        raise


def seed(settings):
    engine = checked_engine(settings)
    try:
        suffix = uuid4().hex.upper()
        identity = InstrumentSummary(
            id=f"TEST:{suffix}",
            symbol=suffix,
            venue="TEST",
            name="预测验收 ETF（合成数据）",
            asset_type="etf",
            currency="CNY",
            timezone="UTC",
            verification_status="fixture",
            capabilities={
                key: Capability(
                    status="available" if key == "research" else "disabled",
                    reason_code="SYNTHETIC_PREDICTION_ACCEPTANCE",
                    reason="独立测试库中的合成预测夹具，不是真实市场数据或预测业绩。",
                )
                for key in ("daily_bars", "research", "profile", "distributions", "simulation")
            },
        )
        now = datetime.now(UTC)
        first_close = now - timedelta(days=47, minutes=45)
        sessions = tuple(
            CalendarSession(
                trading_date=(first_close + timedelta(days=index)).date(),
                close_at=first_close + timedelta(days=index),
            )
            for index in range(53)
        )
        calendar = CalendarInput(
            calendar_id=f"prediction-browser-{suffix}",
            evidence_hash=digest(["calendar", suffix]),
            venue="TEST",
            timezone="UTC",
            covered_start=sessions[0].trading_date,
            covered_end=sessions[-1].trading_date,
            as_of=first_close - timedelta(days=1),
            verified=True,
            sessions=sessions,
            evidence_refs=(MARKER, "synthetic:every-day-session-not-exchange-calendar"),
        )
        source = SourceEvidence(
            source_id=f"prediction-browser-{suffix}",
            evidence_hash=digest(["source", suffix]),
            reviewed_at=first_close - timedelta(days=1),
            covered_start=calendar.covered_start,
            covered_end=calendar.covered_end,
            normalization_version="prediction-browser-v1",
            currency="CNY",
            evidence_refs=(MARKER,),
        )
        bars = []
        for index, item in enumerate(sessions[:41]):
            close = Decimal("10") + Decimal(index) / 10
            bars.append(
                BarInput(
                    trading_date=item.trading_date,
                    open=close,
                    high=close + Decimal("0.1"),
                    low=close - Decimal("0.1"),
                    close=close,
                    volume=Decimal("1000000"),
                    turnover=close * 1000000,
                    completed_at=item.close_at,
                    received_at=item.close_at + timedelta(minutes=1),
                    raw_hash=digest(["synthetic-bar", suffix, index]),
                )
            )
        with Session(engine) as session, session.begin():
            session.add(Instrument(**identity.model_dump(mode="json")))
            session.flush()
            config = StrategyConfig.model_validate(
                {
                    **strategies.templates()[0]["default_config"],
                    "name": f"预测真实链路验收 {suffix[-8:]}",
                    "hypothesis": (
                        "仅用合成历史价格检验预测、到期评价与修订链，不推断真实投资收益。"
                    ),
                    "instrument_ids": [identity.id],
                    "prediction_target": {
                        "kind": "direction",
                        "horizon_sessions": 5,
                        "return_basis": "close_to_close_price",
                        "price_basis": "unadjusted",
                        "up_threshold": "0.01",
                        "down_threshold": "-0.01",
                    },
                }
            )
            draft = strategies.create_draft(
                session,
                CreateDraft(
                    config=config,
                    idempotency_key=str(uuid4()),
                ),
            )
            strategies.validate_draft(
                session,
                draft["id"],
                RevisionCommand(
                    expected_revision=1,
                    idempotency_key=str(uuid4()),
                ),
            )
            release = strategies.publish_draft(
                session,
                draft["id"],
                RevisionCommand(
                    expected_revision=1,
                    idempotency_key=str(uuid4()),
                ),
            )
            predictions = []
            for index in range(19, 41):
                batch = ObservationBatch(
                    instrument_id=identity.id,
                    data_mode="fixture",
                    kind="backfill",
                    decision_date=bars[index].trading_date,
                    cutoff=bars[index].completed_at + timedelta(minutes=30),
                    source=source,
                    calendar=calendar,
                    bars=tuple(bars[: index + 1]),
                )
                observation = commit_observation(
                    session,
                    prepare_batch(batch),
                    run_id=str(uuid4()),
                    attempt=1,
                    observed_at=datetime.now(UTC),
                )
                predictions.append(
                    issue_prediction(
                        session,
                        release["id"],
                        observation.snapshot_id,
                        kind="backfill",
                    )
                )
            manifest = {
                "instrument_id": identity.id,
                "draft_id": draft["id"],
                "release_id": release["id"],
                "strategy_name": config.name,
                "prediction_count": len(predictions),
                "expected_valid": 17,
                "expected_missing": 5,
                "revised_prediction_id": predictions[16].id,
                "first_prediction_id": predictions[0].id,
                "data_mode": "fixture",
            }
        return identity, manifest
    finally:
        engine.dispose()


def revise(settings, instrument_id):
    if re.fullmatch(r"TEST:[A-F0-9]{32}", instrument_id) is None:
        raise RuntimeError("an exact synthetic browser identity is required")
    engine = checked_engine(settings)
    try:
        with Session(engine) as session, session.begin():
            identity = session.get(Instrument, instrument_id)
            snapshot = session.scalar(
                select(DataSnapshot)
                .where(
                    DataSnapshot.instrument_id == instrument_id,
                    DataSnapshot.data_mode == "fixture",
                )
                .order_by(DataSnapshot.decision_date.desc(), DataSnapshot.cutoff.desc())
                .limit(1)
            )
            if identity is None or identity.name != "预测验收 ETF（合成数据）" or snapshot is None:
                raise RuntimeError("only this harness's test identity can be revised")
            stored = list(
                session.scalars(
                    select(BarRevision)
                    .join(
                        SnapshotBar,
                        SnapshotBar.bar_id == BarRevision.id,
                    )
                    .where(SnapshotBar.snapshot_id == snapshot.id)
                    .order_by(SnapshotBar.position)
                )
            )
            calendar = session.get(CalendarSnapshot, snapshot.calendar_id)
            if not stored or MARKER not in stored[-1].source_evidence.get("evidence_refs", []):
                raise RuntimeError("test ownership evidence is required")
            source = SourceEvidence.model_validate(stored[-1].source_evidence)
            calendar_input = CalendarInput.model_validate(
                {
                    **calendar.evidence,
                    "sessions": calendar.sessions,
                }
            )
            now = datetime.now(UTC)
            bars = [
                BarInput(
                    **{
                        key: getattr(bar, key)
                        for key in (
                            "trading_date",
                            "open",
                            "high",
                            "low",
                            "close",
                            "volume",
                            "turnover",
                            "completed_at",
                            "received_at",
                            "raw_hash",
                            "source_published_at",
                        )
                    }
                )
                for bar in stored
            ]
            revised_close = Decimal("8")
            bars[-1] = bars[-1].model_copy(
                update={
                    "open": revised_close,
                    "close": revised_close,
                    "high": revised_close + 1,
                    "low": revised_close - 1,
                    "turnover": revised_close * bars[-1].volume,
                    "received_at": now,
                    "raw_hash": digest(["synthetic-correction", uuid4().hex]),
                }
            )
            batch = ObservationBatch(
                instrument_id=instrument_id,
                data_mode="fixture",
                kind="revision",
                decision_date=snapshot.decision_date,
                cutoff=now,
                source=source,
                calendar=calendar_input,
                bars=tuple(bars),
            )
            result = commit_observation(
                session,
                prepare_batch(batch),
                run_id=str(uuid4()),
                attempt=1,
                observed_at=now,
            )
        return {
            "instrument_id": instrument_id,
            "snapshot_id": result.snapshot_id,
            "revised_close": str(revised_close),
        }
    finally:
        engine.dispose()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, choices=[8015], default=8015)
    parser.add_argument("--revise", metavar="TEST_INSTRUMENT_ID")
    args = parser.parse_args()
    if any(
        os.environ.get(name) != "1"
        for name in (
            "LAICAI_PREDICTION_LIVE_E2E",
            "LAICAI_E2E_DATABASE_ISOLATED",
        )
    ):
        raise RuntimeError("both prediction acceptance isolation flags are required")
    if args.revise:
        print(
            "LAICAI_PREDICTION_REVISION=" + json.dumps(revise(Settings(), args.revise)), flush=True
        )
        return
    static_dir = Path(__file__).resolve().parents[2] / "frontend" / "dist"
    if not (static_dir / "index.html").is_file():
        raise RuntimeError("build frontend/dist before prediction acceptance")
    settings = Settings(static_dir=static_dir)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        listener.bind(("127.0.0.1", args.port))
        listener.listen(128)
        listener.setblocking(False)
        identity, manifest = seed(settings)
        original_catalog = catalog.configured_instruments

        def fixture_catalog():
            return [identity, *original_catalog()]

        catalog.configured_instruments = fixture_catalog
        routes.configured_instruments = fixture_catalog
        application = create_app(settings)
        print("LAICAI_PREDICTION_FIXTURE=" + json.dumps(manifest), flush=True)
        uvicorn.Server(
            uvicorn.Config(
                application,
                host="127.0.0.1",
                port=args.port,
                access_log=False,
            )
        ).run(sockets=[listener])


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(f"Prediction fixture failed ({type(error).__name__}).", file=sys.stderr)
        sys.exit(1)
