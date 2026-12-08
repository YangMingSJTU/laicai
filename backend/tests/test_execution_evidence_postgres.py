"""Actual database receipts use UUID TEST identities and transaction rollback."""

import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from threading import Barrier
from uuid import uuid4

import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from laicai.execution import evidence, kernel
from laicai.execution.models import SimulationOpenEvidence
from laicai.market.models import Instrument
from laicai.platform.config import Settings
from laicai.platform.database import create_database_engine

pytestmark = pytest.mark.integration
OPEN = datetime(2026, 9, 14, 1, 30, tzinfo=UTC)
AVAILABLE = OPEN + timedelta(hours=6)
RECORDED = AVAILABLE + timedelta(seconds=10)


@pytest.fixture
def database():
    url = os.environ.get("LAICAI_TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set LAICAI_TEST_DATABASE_URL to a migrated dedicated PostgreSQL test database")
    engine = create_database_engine(Settings(database_url=SecretStr(url)))
    assert "test" in engine.url.database.lower().split("_")
    with engine.connect() as connection:
        assert connection.scalar(text("SELECT current_database()")) == engine.url.database
        assert connection.scalar(text("SELECT to_regclass('simulation_open_evidence')"))
    try:
        yield engine
    finally:
        engine.dispose()


@pytest.fixture
def workspace(database):
    with database.connect() as connection, connection.begin():
        with Session(connection, expire_on_commit=False) as session:
            try:
                yield session
            finally:
                connection.rollback()


def seed(session, *, verification="fixture"):
    token = uuid4().hex
    instrument_id = "TEST:" + token
    session.add(
        Instrument(
            id=instrument_id,
            symbol=token,
            venue="TEST",
            name="合成开盘收据验收",
            asset_type="etf",
            currency="CNY",
            timezone="UTC",
            verification_status=verification,
            capabilities={},
        )
    )
    session.flush()
    return kernel.OpenEvidence(
        "TEST:" + uuid4().hex, instrument_id, OPEN, AVAILABLE, "tradable", Decimal("10.01")
    )


def test_receipt_dedup_keeps_original_server_time_and_precise_open(workspace, monkeypatch):
    proof = seed(workspace)
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED)
    first = evidence.register_evidence(workspace, proof, test_scope=True)
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED + timedelta(days=1))
    second = evidence.register_evidence(workspace, proof, test_scope=True)
    assert first.id == second.id and second.recorded_at == RECORDED
    assert evidence.payload_for(second)["evidence"]["open_price"] == "10.01"
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationOpenEvidence)
            .where(SimulationOpenEvidence.instrument_id == proof.instrument_id)
        )
        == 1
    )


def test_latest_requires_both_availability_and_actual_receipt_before_now(workspace, monkeypatch):
    proof = seed(workspace)
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED)
    original = evidence.register_evidence(workspace, proof, test_scope=True)
    later_at = RECORDED + timedelta(minutes=1)
    monkeypatch.setattr(evidence, "utc_now", lambda: later_at)
    corrected = evidence.register_evidence(
        workspace, replace(proof, open_price=Decimal("11")), test_scope=True
    )
    args = {"instrument_id": proof.instrument_id, "opens_at": OPEN}
    assert evidence.latest_evidence(workspace, **args, now=AVAILABLE) is None
    assert evidence.latest_evidence(workspace, **args, now=RECORDED).id == original.id
    assert evidence.latest_evidence(workspace, **args, now=later_at).id == corrected.id
    assert (
        evidence.latest_evidence(
            workspace,
            instrument_id=proof.instrument_id,
            opens_at=OPEN + timedelta(days=1),
            now=later_at,
        )
        is None
    )
    assert original.payload["open_price"] == "10.01"


def test_equal_receipt_times_use_deterministic_content_id_tiebreak(workspace, monkeypatch):
    proof = seed(workspace)
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED)
    records = [
        evidence.register_evidence(
            workspace, replace(proof, open_price=Decimal(value)), test_scope=True
        )
        for value in ("10", "11")
    ]
    result = evidence.latest_evidence(
        workspace, instrument_id=proof.instrument_id, opens_at=OPEN, now=RECORDED
    )
    assert result.id == max(row.id for row in records)


def test_registration_rollback_leaves_no_receipt(workspace, monkeypatch):
    proof = seed(workspace)
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED)
    nested = workspace.begin_nested()
    receipt_id = evidence.register_evidence(workspace, proof, test_scope=True).id
    nested.rollback()
    assert workspace.get(SimulationOpenEvidence, receipt_id) is None


def test_unapproved_identity_scope_and_future_receipt_reject_without_writes(workspace, monkeypatch):
    proof = seed(workspace, verification="unverified")
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED)
    with pytest.raises(evidence.EvidenceRejected, match="IDENTITY"):
        evidence.register_evidence(workspace, proof, test_scope=True)
    approved = seed(workspace)
    with pytest.raises(evidence.EvidenceRejected, match="TEST_DATABASE"):
        evidence.register_evidence(workspace, approved)
    monkeypatch.setattr(evidence, "utc_now", lambda: AVAILABLE - timedelta(seconds=1))
    with pytest.raises(evidence.EvidenceRejected, match="NOT_YET_AVAILABLE"):
        evidence.register_evidence(workspace, approved, test_scope=True)
    assert (
        workspace.scalar(
            select(func.count())
            .select_from(SimulationOpenEvidence)
            .where(
                SimulationOpenEvidence.instrument_id.in_(
                    [proof.instrument_id, approved.instrument_id]
                )
            )
        )
        == 0
    )


def test_concurrent_duplicate_receipts_share_one_immutable_record(database, monkeypatch):
    # Only this UUID-owned fixture is committed for the two-connection test.
    with Session(database) as session, session.begin():
        proof = seed(session)
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED)
    barrier = Barrier(2)

    def register():
        with Session(database) as session, session.begin():
            barrier.wait(timeout=5)
            row = evidence.register_evidence(session, proof, test_scope=True)
            return row.id, row.recorded_at

    with ThreadPoolExecutor(max_workers=2) as pool:
        left, right = list(pool.map(lambda _: register(), range(2)))
    assert left == right
    with Session(database) as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(SimulationOpenEvidence)
                .where(SimulationOpenEvidence.instrument_id == proof.instrument_id)
            )
            == 1
        )
