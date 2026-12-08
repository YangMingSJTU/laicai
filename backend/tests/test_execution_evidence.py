"""Strict fixture receipt decoding and source isolation without database writes."""

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from laicai.execution import evidence, kernel, replay
from laicai.execution.models import SimulationOpenEvidence
from laicai.market.models import Instrument

OPEN = datetime(2026, 9, 14, 1, 30, tzinfo=UTC)
AVAILABLE = OPEN + timedelta(hours=6)
RECORDED = AVAILABLE + timedelta(seconds=10)


def proof(**changes):
    original = kernel.OpenEvidence(
        "TEST:proof", "TEST:asset", OPEN, AVAILABLE, "tradable", Decimal("10.123456789012")
    )
    return replace(original, **changes)


def record(**changes):
    payload = replay.encode(proof())
    return SimulationOpenEvidence(
        **{
            "id": replay.digest({"source_id": evidence.SOURCE_ID, "evidence": payload}),
            "instrument_id": "TEST:asset",
            "data_mode": "fixture",
            "source_id": evidence.SOURCE_ID,
            "opens_at": OPEN,
            "available_at": AVAILABLE,
            "recorded_at": RECORDED,
            "input_hash": replay.digest(payload),
            "payload": payload,
            **changes,
        }
    )


class StubSession:
    def __init__(self, *, configured="laicai_test_evidence", connected=None, status="fixture"):
        self.configured = configured
        self.connected = configured if connected is None else connected
        self.identity = (
            SimpleNamespace(
                id="TEST:asset", venue="TEST", currency="CNY", verification_status=status
            )
            if status
            else None
        )
        self.records = {}
        self.latest = None
        self.flushes = 0
        self.locked = False

    def get_bind(self):
        return SimpleNamespace(
            engine=SimpleNamespace(url=SimpleNamespace(database=self.configured))
        )

    def scalar(self, statement):
        return self.connected if "current_database()" in str(statement) else self.latest

    def get(self, model, key):
        return self.identity if model is Instrument else self.records.get(key)

    def execute(self, statement, parameters):
        assert "pg_advisory_xact_lock" in str(statement)
        assert parameters["key"]
        self.locked = True

    def add(self, row):
        assert self.locked
        self.records[row.id] = row

    def flush(self):
        self.flushes += 1


def test_payload_is_lossless_and_has_only_frozen_opening_fields():
    payload = evidence.payload_for(record())
    assert payload["evidence"]["open_price"] == "10.123456789012"
    assert set(payload) == {"evidence", "receipt"}
    assert set(payload["receipt"]) == {"id", "source_id", "recorded_at", "input_hash"}
    assert replay.decode_open_evidence(payload["evidence"]) == proof()


@pytest.mark.parametrize(
    "changes",
    [
        {"id": "0" * 64},
        {"input_hash": "0" * 64},
        {"data_mode": "real"},
        {"source_id": "unapproved-source"},
        {"instrument_id": "XSHG:510300"},
        {"instrument_id": "TEST:another"},
        {"opens_at": OPEN + timedelta(days=1)},
        {"available_at": AVAILABLE + timedelta(seconds=1)},
        {"recorded_at": AVAILABLE - timedelta(seconds=1)},
        {"recorded_at": datetime(2026, 1, 1)},
        {"payload": {**replay.encode(proof()), "high": "12"}},
        {"payload": {**replay.encode(proof()), "open_price": 10.123}},
        {"payload": {**replay.encode(proof()), "open_price": "10.1234567890120"}},
    ],
)
def test_payload_rejects_corrupt_unapproved_and_noncanonical_receipts(changes):
    with pytest.raises(evidence.EvidenceRejected):
        evidence.payload_for(record(**changes))


def test_register_uses_server_receipt_time_and_exact_content_id(monkeypatch):
    session = StubSession()
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED)
    result = evidence.register_evidence(session, proof(), test_scope=True)
    assert result.recorded_at == RECORDED
    assert result.id == record().id
    assert session.flushes == 1
    monkeypatch.setattr(evidence, "utc_now", lambda: RECORDED + timedelta(days=1))
    assert evidence.register_evidence(session, proof(), test_scope=True) is result
    assert result.recorded_at == RECORDED
    assert session.flushes == 1


@pytest.mark.parametrize("scope", [False, None, 1, "true"])
def test_registration_requires_explicit_boolean_test_scope(scope):
    with pytest.raises(evidence.EvidenceRejected, match="TEST_DATABASE"):
        evidence.register_evidence(StubSession(), proof(), test_scope=scope)


@pytest.mark.parametrize(
    "configured,connected",
    [
        ("laicai_preview", None),
        ("laicai_testing", None),
        ("laicai_test_evidence", "laicai_preview"),
        (None, "laicai_test_evidence"),
    ],
)
def test_reads_and_writes_both_require_actual_dedicated_database(configured, connected):
    session = StubSession(configured=configured, connected=connected)
    with pytest.raises(evidence.EvidenceRejected, match="TEST_DATABASE"):
        evidence.register_evidence(session, proof(), test_scope=True)
    with pytest.raises(evidence.EvidenceRejected, match="TEST_DATABASE"):
        evidence.latest_evidence(session, instrument_id="TEST:asset", opens_at=OPEN, now=RECORDED)


@pytest.mark.parametrize("status", [None, "verified", "unverified"])
def test_identity_must_be_registered_fixture(status):
    with pytest.raises(evidence.EvidenceRejected, match="IDENTITY"):
        evidence.register_evidence(StubSession(status=status), proof(), test_scope=True)


def test_real_instrument_cannot_enter_fixture_receipts():
    with pytest.raises(evidence.EvidenceRejected, match="SIMULATION_MODE_IDENTITY_MISMATCH"):
        evidence.register_evidence(
            StubSession(), proof(instrument_id="XSHG:510300"), test_scope=True
        )


@pytest.mark.parametrize("now", [AVAILABLE - timedelta(seconds=1), datetime(2026, 1, 1)])
def test_future_available_evidence_and_naive_server_clock_rejected(monkeypatch, now):
    session = StubSession()
    monkeypatch.setattr(evidence, "utc_now", lambda: now)
    with pytest.raises(evidence.EvidenceRejected):
        evidence.register_evidence(session, proof(), test_scope=True)
    assert not session.records


def test_existing_corrupt_receipt_cannot_bypass_integrity_validation():
    session = StubSession()
    bad = record(input_hash="0" * 64)
    session.records[bad.id] = bad
    with pytest.raises(evidence.EvidenceRejected, match="INTEGRITY"):
        evidence.register_evidence(session, proof(), test_scope=True)


def test_no_latest_evidence_is_none_not_a_price_or_synthetic_proof():
    assert (
        evidence.latest_evidence(
            StubSession(), instrument_id="TEST:asset", opens_at=OPEN, now=RECORDED
        )
        is None
    )


def test_latest_return_is_revalidated_against_query():
    session = StubSession()
    session.latest = record()
    assert (
        evidence.latest_evidence(session, instrument_id="TEST:asset", opens_at=OPEN, now=RECORDED)
        is session.latest
    )
    for values in (
        {"instrument_id": "TEST:another", "opens_at": OPEN, "now": RECORDED},
        {"instrument_id": "TEST:asset", "opens_at": OPEN + timedelta(days=1), "now": RECORDED},
        {"instrument_id": "TEST:asset", "opens_at": OPEN, "now": AVAILABLE},
    ):
        session.identity.id = values["instrument_id"]
        with pytest.raises(evidence.EvidenceRejected, match="QUERY_MISMATCH"):
            evidence.latest_evidence(session, **values)
