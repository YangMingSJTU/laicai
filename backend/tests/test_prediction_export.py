"""Derived output needs both the input and maturity source permissions."""

from types import SimpleNamespace

import pytest
from test_prediction_read_projection import AS_OF, projection_case

from laicai.market import source_policy
from laicai.research.predictions import routes, service
from laicai.research.strategies.schemas import RiskLimits


def test_small_risk_ratios_round_trip_as_plain_decimal_strings():
    risk = RiskLimits(max_position_weight="0.9999999999", min_cash_weight="0.0000000001")
    assert risk.model_dump(mode="json")["min_cash_weight"] == "0.0000000001"


@pytest.mark.parametrize("end_permission", [False, True])
def test_export_requires_maturity_source_permission_too(monkeypatch, end_permission):
    # Permission-only real metadata: no synthetic prices under a real identity.
    session, record, latest, *_ = projection_case(mode="real")
    monkeypatch.setattr(
        service,
        "REAL_DERIVED_EXPORT_APPROVALS",
        {"a" * 64, *(("b" * 64,) if end_permission else ())},
    )
    if end_permission:
        routes.check_export_permissions(session, record, latest, as_of=AS_OF)
    else:
        with pytest.raises(service.PredictionConflict, match="DERIVED_EXPORT_NOT_ALLOWED"):
            routes.check_export_permissions(session, record, latest, as_of=AS_OF)


def test_export_fails_closed_when_maturity_evidence_is_missing(monkeypatch):
    session, record, latest, *_ = projection_case(mode="real")
    session.scalars.return_value = []
    monkeypatch.setattr(service, "REAL_DERIVED_EXPORT_APPROVALS", {"a" * 64})
    with pytest.raises(service.PredictionConflict, match="DERIVED_EXPORT_NOT_ALLOWED"):
        routes.check_export_permissions(session, record, latest, as_of=AS_OF)


@pytest.mark.parametrize("value", ["!", "W10", "bnVsbA", "a" * 2049, "////"])
def test_malformed_contexts_are_stable_client_errors(value):
    with pytest.raises(service.PredictionConflict, match="INVALID_CONTEXT") as error:
        service.decode(value)
    assert error.value.status == 422


@pytest.mark.parametrize("source_hash", [None, "", "not-a-hash", "f" * 63])
def test_missing_or_malformed_source_proof_never_matches_empty_approval(monkeypatch, source_hash):
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {})
    bar = SimpleNamespace(
        data_mode="real",
        source_id="unknown",
        source_evidence={
            "evidence_hash": source_hash,
            "identity_verified": True,
            "usage_verified": True,
            "units_verified": True,
            "completion_verified": True,
        },
    )
    with pytest.raises(service.PredictionConflict, match="SOURCE_NOT_VERIFIED"):
        service.source_gate(bar, SimpleNamespace(data_mode="real", evidence={}), "real")


@pytest.mark.parametrize(
    "calendar", [{}, {"calendar_id": "unknown"}, {"calendar_id": "unknown", "evidence_hash": ""}]
)
def test_absent_calendar_proof_never_matches_empty_approval(monkeypatch, calendar):
    monkeypatch.setattr(source_policy, "REAL_SOURCE_APPROVALS", {"reviewed": "a" * 64})
    monkeypatch.setattr(source_policy, "REAL_CALENDAR_APPROVALS", {})
    bar = SimpleNamespace(
        data_mode="real",
        source_id="reviewed",
        source_evidence={
            "evidence_hash": "a" * 64,
            "identity_verified": True,
            "usage_verified": True,
            "units_verified": True,
            "completion_verified": True,
        },
    )
    with pytest.raises(service.PredictionConflict, match="CALENDAR_NOT_APPROVED"):
        service.source_gate(bar, SimpleNamespace(data_mode="real", evidence=calendar), "real")
