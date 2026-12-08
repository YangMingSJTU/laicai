"""Pure mode-branch inputs, never a real source approval or resource acceptance."""

from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

import pytest

from laicai.execution import evidence, kernel, readiness, replay, subjects
from laicai.execution.models import SimulationOpenEvidence
from laicai.market.models import Instrument

NOW = datetime(2026, 10, 25, 8, tzinfo=UTC)


class Session:
    def __init__(self, mode="fixture", database=None):
        self.mode = mode
        self.database = database or (
            "laicai_test_v8_subject" if mode == "fixture" else "laicai_personal"
        )
        self.actual = self.database
        self.identity = SimpleNamespace(
            id="TEST:v8" if mode == "fixture" else "XSHG:510300",
            venue="TEST" if mode == "fixture" else "XSHG",
            verification_status="fixture" if mode == "fixture" else "verified",
            currency="CNY",
            timezone="Asia/Shanghai",
        )
        self.records, self.latest, self.operations = {}, None, []

    def get_bind(self):
        return SimpleNamespace(engine=SimpleNamespace(url=SimpleNamespace(database=self.database)))

    def scalar(self, statement):
        self.operations.append("select")
        return self.actual if "current_database()" in str(statement) else self.latest

    def get(self, model, identifier):
        self.operations.append("get")
        return self.identity if model is Instrument else self.records.get(identifier)

    def execute(self, statement, parameters):
        assert "pg_advisory_xact_lock" in str(statement) and parameters["key"]
        self.operations.append("lock")

    def add(self, row):
        self.operations.append("add")
        self.records[row.id] = row

    def flush(self):
        self.operations.append("flush")


@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_identity_admission_is_independent_of_unavailable_sources(mode):
    session = Session(mode)
    row = SimpleNamespace(
        instrument_id=session.identity.id,
        currency="CNY",
        data_mode=mode,
        binding={"instrument_id": session.identity.id, "currency": "CNY", "data_mode": mode},
    )
    assert subjects.require_account_subject(session, row) is session.identity
    assert subjects.mode_for(row.instrument_id) == mode
    assert set(session.operations) <= {"select", "get"}


@pytest.mark.parametrize(
    "instrument,mode",
    [
        ("TEST:v8", "real"),
        ("XSHG:510300", "fixture"),
        ("TEST:", "fixture"),
        ("XSHG:510300", None),
        ("XSHG:510300", True),
        (" bad", "real"),
    ],
)
def test_mode_cannot_be_inferred_from_a_caller_claim(instrument, mode):
    with pytest.raises(subjects.SubjectRejected):
        subjects.require_mode(instrument, mode)


@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_actual_database_must_match_configured_target_in_both_modes(mode):
    session = Session(mode)
    session.actual = "another_database"
    with pytest.raises(subjects.SubjectRejected):
        subjects.require_subject(session, session.identity.id, mode)
    assert session.operations == ["select"]


@pytest.mark.parametrize("mode", ["fixture", "real"])
@pytest.mark.parametrize("key", ["data_mode", "instrument_id", "currency"])
def test_account_mode_is_frozen_into_original_binding(mode, key):
    session = Session(mode)
    row = SimpleNamespace(
        instrument_id=session.identity.id,
        currency="CNY",
        data_mode=mode,
        binding={"instrument_id": session.identity.id, "currency": "CNY", "data_mode": mode},
    )
    row.binding.pop(key)
    with pytest.raises(subjects.SubjectRejected, match="MODE_BINDING_MISMATCH"):
        subjects.require_account_subject(session, row)
    assert session.operations == []


@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_readiness_flags_cannot_cross_modes(mode):
    report = SimpleNamespace(
        data_mode=mode,
        status="fixture_ready" if mode == "fixture" else "data_ready",
        formal_data_ready=mode == "real",
        fixture_data_ready=mode == "fixture",
    )
    assert subjects.ready_report(report, mode)
    assert not subjects.ready_report(report, "real" if mode == "fixture" else "fixture")


def real_input():
    return kernel.OpenEvidence(
        "synthetic-branch-only",
        "XSHG:510300",
        NOW - timedelta(hours=7),
        NOW - timedelta(seconds=10),
        "tradable",
        Decimal("10.125"),
    )


def policy(value=None):
    value = value or real_input()
    return evidence.OpenApproval(
        "synthetic-mode-contract/v1",
        value.instrument_id,
        "real",
        replay.digest(replay.encode(value)),
        NOW - timedelta(days=1),
        NOW - timedelta(days=2),
        NOW + timedelta(days=1),
        timedelta(hours=1),
    )


def test_real_opening_registration_stays_denied_without_explicit_trusted_policy(monkeypatch):
    session = Session("real")
    monkeypatch.setattr(evidence, "utc_now", lambda: NOW)
    monkeypatch.setattr(evidence, "TRUSTED_REGISTRY", ())
    with pytest.raises(evidence.EvidenceRejected, match="OPEN_EVIDENCE_NOT_APPROVED"):
        evidence.register_evidence(
            session, real_input(), data_mode="real", source_id=policy().source_id
        )
    assert not session.records and "lock" not in session.operations


def registered(monkeypatch):
    session = Session("real")
    monkeypatch.setattr(evidence, "utc_now", lambda: NOW)
    monkeypatch.setattr(evidence, "TRUSTED_REGISTRY", (policy(),))
    record = evidence.register_evidence(
        session, real_input(), data_mode="real", source_id=policy().source_id
    )
    return session, record


def test_synthetic_real_mode_wrapper_binds_policy_and_preserves_fixture_source_identity(
    monkeypatch,
):
    session, record = registered(monkeypatch)
    assert isinstance(record, SimulationOpenEvidence) and record.data_mode == "real"
    assert record.payload["contract"] == "simulation-open-evidence/v2"
    assert record.source_id != evidence.SOURCE_ID == "fixture-open/v1"
    outer = evidence.payload_for(record)
    assert set(outer["receipt"]) == {
        "contract",
        "data_mode",
        "id",
        "source_id",
        "recorded_at",
        "input_hash",
        "approval",
    }
    assert (
        evidence.verify_payload(outer, expected_mode="real", expected_instrument_id="XSHG:510300")
        == real_input()
    )
    assert (
        evidence.register_evidence(
            session, real_input(), data_mode="real", source_id=policy().source_id
        )
        is record
    )


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"expected_mode": "real"},
        {"expected_mode": "real", "expected_instrument_id": "XSHG:600519"},
    ],
)
def test_frozen_real_receipt_requires_original_expected_mode_and_instrument(monkeypatch, kwargs):
    _session, record = registered(monkeypatch)
    with pytest.raises(evidence.EvidenceRejected):
        evidence.verify_payload(evidence.payload_for(record), **kwargs)


@pytest.mark.parametrize(
    "key",
    [
        "source_id",
        "instrument_id",
        "data_mode",
        "input_hash",
        "approved_at",
        "valid_from",
        "valid_through",
        "max_age_microseconds",
    ],
)
def test_frozen_policy_cannot_be_changed_without_rejecting_original_receipt(monkeypatch, key):
    _session, record = registered(monkeypatch)
    outer = deepcopy(evidence.payload_for(record))
    outer["receipt"]["approval"][key] = "bad" if key != "max_age_microseconds" else 0
    with pytest.raises(evidence.EvidenceRejected):
        evidence.verify_payload(outer, expected_mode="real", expected_instrument_id="XSHG:510300")


def test_current_policy_withdrawal_does_not_rewrite_or_reject_frozen_history(monkeypatch):
    session, record = registered(monkeypatch)
    outer = evidence.payload_for(record)
    session.latest = record
    monkeypatch.setattr(evidence, "TRUSTED_REGISTRY", ())
    assert (
        evidence.verify_payload(outer, expected_mode="real", expected_instrument_id="XSHG:510300")
        == real_input()
    )
    with pytest.raises(evidence.EvidenceRejected, match="OPEN_EVIDENCE_NOT_APPROVED"):
        evidence.latest_evidence(
            session,
            instrument_id="XSHG:510300",
            opens_at=real_input().opens_at,
            now=NOW,
            expected_mode="real",
        )
    assert evidence.payload_for(record) == outer


def test_duplicate_or_expired_current_policies_never_select_a_permissive_fallback(monkeypatch):
    for policies in [(policy(), policy()), (replace(policy(), valid_through=NOW),)]:
        session = Session("real")
        monkeypatch.setattr(evidence, "TRUSTED_REGISTRY", policies)
        monkeypatch.setattr(evidence, "utc_now", lambda: NOW)
        with pytest.raises(evidence.EvidenceRejected):
            evidence.register_evidence(
                session, real_input(), data_mode="real", source_id=policy().source_id
            )
        assert not session.records and "lock" not in session.operations


def test_source_registries_remain_empty_in_production_default():
    from laicai.execution import (
        benchmark_sources,
        corporate_sources,
        resume_gate,
        valuation_sources,
    )

    assert not readiness.TrustedRegistry().approvals
    assert not benchmark_sources.PROVIDERS and not benchmark_sources.TRUSTED_REGISTRY.approvals
    assert not corporate_sources.PROVIDERS and not corporate_sources.TRUSTED_REGISTRY.approvals
    assert not resume_gate.PROVIDERS and not resume_gate.TRUSTED_REGISTRY.approvals
    assert not valuation_sources.PROVIDERS and not valuation_sources.TRUSTED_REGISTRY
    assert not evidence.TRUSTED_REGISTRY


def bound_row(session):
    value = session.identity
    frozen = {
        "id": value.id,
        "venue": value.venue,
        "currency": value.currency,
        "timezone": value.timezone,
        "data_mode": session.mode,
    }
    return SimpleNamespace(
        instrument_id=value.id,
        currency=value.currency,
        data_mode=session.mode,
        binding={
            "instrument_id": value.id,
            "currency": value.currency,
            "data_mode": session.mode,
            "subject": frozen,
            "creation": {"instrument": dict(frozen)},
        },
    )


@pytest.mark.parametrize("mode", ["fixture", "real"])
def test_current_source_identity_does_not_reinterpret_frozen_timezone_or_block_passive_history(
    mode,
):
    session = Session(mode)
    row = bound_row(session)
    original = subjects.frozen_subject(row)
    assert subjects.source_subject(session, row) is session.identity
    session.identity.timezone = "UTC"
    assert subjects.require_account_subject(session, row) is session.identity
    assert subjects.frozen_subject(row) == original
    with pytest.raises(subjects.SubjectRejected, match="SOURCE_SUBJECT_MISMATCH"):
        subjects.source_subject(session, row)
    assert set(session.operations) <= {"select", "get"}


@pytest.mark.parametrize("mode", ["fixture", "real"])
@pytest.mark.parametrize(
    "change", ["missing", "extra", "venue", "timezone", "mode", "id", "currency", "creation"]
)
def test_frozen_subject_rejects_partial_or_mixed_identity_before_new_evidence(mode, change):
    session = Session(mode)
    row = bound_row(session)
    if change == "missing":
        row.binding.pop("subject")
    elif change == "extra":
        row.binding["subject"]["permission"] = "approved"
    elif change == "creation":
        row.binding["creation"]["instrument"]["timezone"] = "UTC"
    else:
        key = "data_mode" if change == "mode" else change
        row.binding["subject"][key] = "Unknown/Invalid" if change == "timezone" else "changed"
    with pytest.raises(subjects.SubjectRejected, match="SOURCE_SUBJECT_MISMATCH"):
        subjects.frozen_subject(row)
    assert session.operations == []


def test_frozen_subject_result_cannot_mutate_original_account_binding():
    session = Session("real")
    row = bound_row(session)
    result = subjects.frozen_subject(row)
    result["timezone"] = "UTC"
    assert row.binding["subject"]["timezone"] == "Asia/Shanghai"


@pytest.mark.parametrize(
    "capabilities",
    [
        None,
        {},
        {"simulation": None},
        {"simulation": {}},
        {"simulation": {"status": "disabled"}},
        {"simulation": {"status": "not_connected"}},
    ],
)
def test_real_execution_capability_withdrawal_does_not_block_historical_identity(capabilities):
    session = Session("real")
    row = bound_row(session)
    session.identity.capabilities = capabilities
    assert subjects.require_account_subject(session, row) is session.identity
    assert subjects.source_subject(session, row) is session.identity
    with pytest.raises(subjects.SubjectRejected, match="REAL_SIMULATION_DISABLED"):
        subjects.require_execution(session.identity, "real")


def test_fixture_execution_is_unchanged_and_real_capability_is_not_source_approval():
    session = Session("fixture")
    assert subjects.require_execution(session.identity, "fixture") is session.identity
    session = Session("real")
    session.identity.capabilities = {"simulation": {"status": "available"}}
    assert subjects.require_execution(session.identity, "real") is session.identity
    assert evidence.TRUSTED_REGISTRY == ()
