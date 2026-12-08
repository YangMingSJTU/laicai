"""Independent fixed policy facts, not live source or formal-issuance evidence."""

import hashlib
import json
from dataclasses import FrozenInstanceError
from datetime import date, datetime
from types import SimpleNamespace

import pytest

from laicai.execution import corporate_sources, readiness_service, resume_gate, valuation_sources
from laicai.market import baostock_prediction_review as review
from laicai.market import baostock_review, source_policy
from laicai.research.predictions import input_preview, read_projection, service


def digest(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()
    ).hexdigest()


def test_independent_review_hash_binds_all_original_receipts_scope_and_old_source_seal():
    assert (
        review.REVIEW_EVIDENCE_HASH
        == "a578f1a17285842c2ef292c90b7c84da4386c3d682cd0e0cc87f9facf620cf9c"
    )
    assert digest(review.review_payload()) == review.REVIEW_EVIDENCE_HASH
    assert review.SOURCE_ID == baostock_review.SOURCE_ID == "baostock-etf-daily-v1"
    assert (
        review.SOURCE_EVIDENCE_HASH
        == baostock_review.SOURCE_EVIDENCE_HASH
        == "184768e419254b98ab964616f2b4f29fae3acb2d638d66091baded00d7c2cee3"
    )
    assert review.REVIEW_EVIDENCE_HASH != review.SOURCE_EVIDENCE_HASH
    assert [d.byte_length for d in review.DOCUMENTS] == [10167, 15120, 17011, 2542]
    assert [d.method for d in review.DOCUMENTS] == ["POST", "POST", "GET", "GET"]
    clocks = [datetime.fromisoformat(d.received_at) for d in review.DOCUMENTS]
    assert clocks == sorted(clocks) and clocks[-1] <= datetime.fromisoformat(review.REVIEWED_AT)
    assert all(d.url.startswith("https://www.baostock.com/") for d in review.DOCUMENTS)
    # The independently re-received home page did not rewrite old stored bar evidence.
    assert review.DOCUMENTS[0].sha256 != baostock_review.DOCUMENT_HASHES["home.md"]
    with pytest.raises(FrozenInstanceError):
        review.DOCUMENTS[0].sha256 = "f" * 64


@pytest.mark.parametrize("part", ["receipt", "scope", "clock", "source", "instrument", "year"])
def test_review_digest_changes_if_any_bound_fact_or_scope_changes(part):
    value = review.review_payload()
    if part == "receipt":
        value["documents"][0]["sha256"] = "f" * 64
    elif part == "scope":
        value["scope"]["public_hosting"] = True
    elif part == "clock":
        value["reviewed_at"] = "2026-10-24T06:01:02.601608+00:00"
    elif part == "source":
        value["source_evidence_hash"] = "f" * 64
    elif part == "instrument":
        value["instrument_id"] = "XSHG:600519"
    elif part == "year":
        value["calendar_year"] = 2027
    assert digest(value) != review.REVIEW_EVIDENCE_HASH
    assert digest(review.review_payload()) == review.REVIEW_EVIDENCE_HASH


def test_default_scope_does_not_grant_another_source_export_or_financial_capability():
    assert source_policy.REAL_PREDICTION_APPROVALS == {
        review.SOURCE_ID: review.SOURCE_EVIDENCE_HASH
    }
    assert review.INSTRUMENT_ID == "XSHG:510300" and review.COVERED_YEAR == 2026
    scope = review.review_payload()["scope"]
    assert scope == {
        "personal_local_only": True,
        "direction_research": True,
        "public_hosting": False,
        "redistribution": False,
        "derived_export": False,
        "commercial_use": False,
        "order_submission": False,
        "simulation": False,
    }
    assert service.REAL_DERIVED_EXPORT_APPROVALS == set()
    assert dict(readiness_service.READINESS_PROVIDERS) == dict(resume_gate.PROVIDERS) == {}
    assert dict(valuation_sources.PROVIDERS) == dict(corporate_sources.PROVIDERS) == {}
    assert readiness_service.TRUSTED_REGISTRY.approvals == ()
    assert corporate_sources.FINALIZATION_APPROVALS == ()


def test_default_review_only_passes_the_use_item_never_claims_ready_or_running():
    inputs = SimpleNamespace(
        fact=SimpleNamespace(data_mode="real"), identity=SimpleNamespace(id=review.INSTRUMENT_ID)
    )
    calendar = SimpleNamespace(covered_start=date(2026, 1, 1), covered_end=date(2026, 12, 31))
    bars = [
        SimpleNamespace(
            source_id=review.SOURCE_ID,
            source_evidence={"evidence_hash": review.SOURCE_EVIDENCE_HASH},
            instrument_id=review.INSTRUMENT_ID,
            data_mode="real",
            trading_date=date(2026, 10, 23),
        )
    ]
    assert input_preview._usage(
        inputs, bars, calendar=calendar, checked_at=datetime.fromisoformat(review.REVIEWED_AT)
    ) == {
        "category": "prediction_use",
        "status": "verified",
        "reason_code": None,
    }
    value = read_projection.issuance_dict(
        SimpleNamespace(config={"prediction_target": {"kind": "direction"}}),
        SimpleNamespace(capabilities={}),
        SimpleNamespace(desired_state="running"),
        mode="real",
        scope="formal",
        checked_at=datetime.fromisoformat(review.REVIEWED_AT),
    )
    assert value["status"] == "not_checked" and value["reason_code"] == "SEALED_INPUT_NOT_CHECKED"


@pytest.mark.parametrize(
    "fault", ["withdrawn", "wrong-source", "wrong-hash", "extra-unapproved-source"]
)
def test_default_review_keeps_revocation_and_every_exact_source_pair_fail_closed(
    monkeypatch, fault
):
    inputs = SimpleNamespace(
        fact=SimpleNamespace(data_mode="real"), identity=SimpleNamespace(id=review.INSTRUMENT_ID)
    )
    calendar = SimpleNamespace(covered_start=date(2026, 1, 1), covered_end=date(2026, 12, 31))
    bars = [
        SimpleNamespace(
            source_id=review.SOURCE_ID,
            source_evidence={"evidence_hash": review.SOURCE_EVIDENCE_HASH},
            instrument_id=review.INSTRUMENT_ID,
            data_mode="real",
            trading_date=date(2026, 10, 23),
        )
    ]
    if fault == "withdrawn":
        monkeypatch.setattr(source_policy, "REAL_PREDICTION_APPROVALS", {})
    elif fault == "wrong-source":
        bars[0].source_id = "another-source"
    elif fault == "wrong-hash":
        bars[0].source_evidence["evidence_hash"] = "f" * 64
    elif fault == "extra-unapproved-source":
        bars.append(SimpleNamespace(source_id="other", source_evidence={"evidence_hash": "f" * 64}))
    assert (
        input_preview._usage(
            inputs, bars, calendar=calendar, checked_at=datetime.fromisoformat(review.REVIEWED_AT)
        )["reason_code"]
        == "REAL_PREDICTION_NOT_APPROVED"
    )
