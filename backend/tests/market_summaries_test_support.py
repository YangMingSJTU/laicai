"""Synthetic detached summaries only; no captured source or database resources."""

import http.client
import socket
import subprocess
from contextlib import nullcontext
from datetime import timedelta
from types import SimpleNamespace

import psycopg
import pytest
import sqlalchemy
from stock_daily_test_support import STARTED, collection
from test_snapshot_pipeline import make_batch

from laicai.market import stock_dailies
from laicai.market.catalog import candidate_instrument, stock_candidate_instrument
from laicai.market.models import CalendarSnapshot, DataSnapshot, Instrument, Observation
from laicai.market.stock_daily_contract import admit, fact_digest, fact_payload, receipt_digest
from laicai.platform import database
from laicai.platform.health import SCHEMA_REVISION
from laicai.research.pipeline import (
    STRATEGY_CODE_HASH,
    STRATEGY_ID,
    digest,
    prepare_batch,
    utc_string,
)


@pytest.fixture(autouse=True)
def no_external_resources(monkeypatch):
    def forbidden(*_args, **_kwargs):
        pytest.fail("MARKET_SUMMARIES_EXTERNAL_RESOURCE_FORBIDDEN", pytrace=False)

    for owner, names in (
        (database, ("create_database_engine",)),
        (sqlalchemy, ("create_engine",)),
        (psycopg, ("connect",)),
        (socket, ("create_connection",)),
        (http.client.HTTPConnection, ("request",)),
        (http.client.HTTPSConnection, ("request",)),
        (subprocess, ("Popen", "run")),
    ):
        for name in names:
            monkeypatch.setattr(owner, name, forbidden)


def example(*, count=2, stock=True):
    batch = make_batch("TEST:SUMMARY", count=count)
    prepared = prepare_batch(batch)
    configured = candidate_instrument().model_copy(
        update={"id": batch.instrument_id, "symbol": "SUMMARY", "venue": "TEST"}
    )
    identity = configured.model_copy(
        update={
            "verification_status": "fixture",
            "capabilities": {
                **configured.capabilities,
                "daily_bars": configured.capabilities["daily_bars"].model_copy(
                    update={"status": "available"}
                ),
            },
        }
    )
    bars = [
        SimpleNamespace(
            **bar.model_dump(),
            id=digest({"instrument": identity.id, "bar": hashed}),
            content_hash=hashed,
            instrument_id=identity.id,
            data_mode="fixture",
            source_id=batch.source.source_id,
            source_evidence=batch.source.model_dump(mode="json"),
            normalization_version=batch.source.normalization_version,
            volume_unit="share",
            currency="CNY",
            price_basis="unadjusted",
        )
        for bar, hashed in zip(batch.bars, prepared.bar_hashes, strict=True)
    ]
    calendar = SimpleNamespace(
        **batch.calendar.model_dump(
            exclude={"calendar_id", "evidence_hash", "sessions", "evidence_refs"}
        ),
        id=prepared.calendar_hash,
        data_mode="fixture",
        evidence=batch.calendar.model_dump(mode="json", exclude={"sessions"}),
        sessions=[item.model_dump(mode="json") for item in batch.calendar.sessions],
    )
    original = digest(
        {
            "bars": [bar.id for bar in bars],
            "calendar": calendar.id,
            "strategy": STRATEGY_ID,
            "strategy_code": STRATEGY_CODE_HASH,
            "decision_date": batch.decision_date.isoformat(),
        }
    )
    snapshot = SimpleNamespace(
        id=digest({"input_hash": original, "cutoff": utc_string(batch.cutoff)}),
        instrument_id=identity.id,
        calendar_id=calendar.id,
        data_mode="fixture",
        cutoff=batch.cutoff,
        decision_date=batch.decision_date,
        input_hash=original,
        quality={"status": "valid", "sample_count": count, "price_basis": "unadjusted"},
    )
    observation = SimpleNamespace(
        id=digest({"input_hash": original, "instrument": identity.id, "kind": "formal"}),
        instrument_id=identity.id,
        strategy_version_id=STRATEGY_ID,
        snapshot_id=snapshot.id,
        input_hash=original,
        decision_date=batch.decision_date,
        kind="formal",
        status=prepared.result.status,
        reason_code=prepared.result.reason_code,
        observed_at=batch.cutoff + timedelta(seconds=1),
        sequence=1,
    )
    stock_identity = stock_candidate_instrument()
    receipt = daily = None
    if stock:
        raw = collection()
        admitted = admit(raw, now=STARTED + timedelta(seconds=3))
        raw = admitted.model_dump(mode="json")
        payload = fact_payload(admitted)
        rid, sid = receipt_digest(admitted), fact_digest(payload)
        clocks = dict(
            started_at=admitted.started_at,
            completed_at=admitted.completed_at,
            recorded_at=STARTED + timedelta(seconds=3),
        )
        receipt = SimpleNamespace(
            id=rid,
            snapshot_id=sid,
            instrument_id=stock_identity.id,
            ordinal=1,
            payload=raw,
            **clocks,
        )
        daily = SimpleNamespace(
            id=sid, first_receipt_id=rid, instrument_id=stock_identity.id, payload=payload, **clocks
        )
        stock_identity = stock_identity.model_copy(
            update={
                "verification_status": "verified",
                "capabilities": {
                    **stock_identity.capabilities,
                    "daily_bars": stock_identity.capabilities["daily_bars"].model_copy(
                        update={
                            "status": "available",
                            "reason_code": stock_dailies.AVAILABLE_CODE,
                        }
                    ),
                },
            }
        )
    case = SimpleNamespace(
        configured=[configured, stock_candidate_instrument()],
        identities=[identity, stock_identity],
        snapshot=snapshot,
        calendar=calendar,
        observation=observation,
        members=list(enumerate(bars)),
        receipt=receipt,
        daily=daily,
        orphan=False,
        stock_orphan=False,
        now=STARTED + timedelta(seconds=4),
        queries=[],
        database="laicai_test_summaries",
        revision=SCHEMA_REVISION,
    )

    class Session:
        no_autoflush = nullcontext()

        def get_bind(self):
            return SimpleNamespace(
                engine=SimpleNamespace(url=SimpleNamespace(database="laicai_test_summaries"))
            )

        def get(self, model, identifier):
            case.queries.append(("get", model, identifier))
            if model is Instrument:
                return next((item for item in case.identities if item.id == identifier), None)
            if model is DataSnapshot:
                return case.snapshot if case.snapshot and case.snapshot.id == identifier else None
            if model is CalendarSnapshot:
                return case.calendar if case.calendar and case.calendar.id == identifier else None
            if model is stock_dailies.Receipt:
                return case.receipt if case.receipt and case.receipt.id == identifier else None
            if model is stock_dailies.Snapshot:
                return case.daily if case.daily and case.daily.id == identifier else None
            raise AssertionError("UNEXPECTED_SUMMARY_GET")

        def scalar(self, query):
            case.queries.append(("scalar", str(query)))
            if str(query) == "SELECT current_database()":
                return case.database
            entity = query.column_descriptions[0]["entity"]
            if entity is Observation:
                return case.observation
            if entity is DataSnapshot:
                return "orphan" if case.orphan else None
            if entity is stock_dailies.Receipt:
                return case.receipt
            if entity is stock_dailies.Snapshot:
                return "orphan" if case.stock_orphan else None
            raise AssertionError("UNEXPECTED_SUMMARY_SCALAR")

        def scalars(self, query):
            case.queries.append(("scalars", str(query)))
            if str(query) == "SELECT version_num FROM alembic_version":
                return [case.revision]
            assert query.column_descriptions[0]["entity"] is Instrument
            return case.identities

        def execute(self, query):
            case.queries.append(("execute", str(query)))
            return case.members

        def __getattr__(self, name):
            if name in {"flush", "commit", "add", "add_all", "delete", "merge", "begin"}:
                raise AssertionError("SUMMARY_MUTATION_FORBIDDEN")
            raise AttributeError(name)

    case.session = Session()
    return case
