"""Detached first/latest source clocks and complete public semantic commitment."""

import hashlib
import json
from copy import deepcopy
from datetime import timedelta

import pytest
from test_moutai_share_evidence_collection import NOW
from test_stock_share_evidence_store import Session, batch, publish

from laicai.market import stock_share_evidence_read as reader
from laicai.market import stock_share_evidence_store as storage


@pytest.fixture
def saved(monkeypatch):
    session = Session()
    monkeypatch.setattr(storage, "utc_now", lambda: session.observed)
    monkeypatch.setattr(reader, "utc_now", lambda: session.observed)
    return session


def test_not_collected_has_closed_null_anchors_without_false_zero(saved):
    value = reader.load_evidence(saved, storage.INSTRUMENT_ID)
    assert set(value) == reader._KEYS
    assert value["contract"] == "stock-share-evidence-read/v1"
    assert value["state"] == "not_collected" and value["source_clock_basis"] == "latest_receipt"
    assert all(
        value[key] is None
        for key in ("snapshot_id", "first_receipt", "latest_receipt", "evidence", "semantic_input")
    )
    assert all(sql.startswith(("SELECT", "GET")) and "FOR UPDATE" not in sql for sql in saved.calls)


def test_latest_projection_keeps_independent_first_receipt_and_complete_public_hash_input(saved):
    first, latest = batch(), batch(seconds=10)
    publish(saved, first)
    original_snapshot = deepcopy(vars(saved.rows[storage.Snapshot, first.semantic_digest]))
    first_result = reader.load_evidence(saved, storage.INSTRUMENT_ID)
    publish(saved, latest)
    saved.calls.clear()
    value = reader.load_evidence(saved, storage.INSTRUMENT_ID)
    assert value["snapshot_id"] == first.semantic_digest == latest.semantic_digest
    assert value["first_receipt"] == first_result["first_receipt"]
    assert value["first_receipt"]["id"] == first.receipt_digest
    assert value["latest_receipt"]["id"] == latest.receipt_digest
    assert value["latest_receipt"]["ordinal"] == 2
    for fact, kind in (("cancellation", "board"), ("report", "interim")):
        assert (
            value["evidence"][fact]["received_at"]
            == value["latest_receipt"]["document_received_at"][kind]
        )
        assert (
            value["evidence"][fact]["received_at"]
            != value["first_receipt"]["document_received_at"][kind]
        )
        assert "received_at" not in value["semantic_input"]["facts"][fact]
    raw = json.dumps(
        value["semantic_input"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    assert hashlib.sha256(raw).hexdigest() == value["snapshot_id"]
    assert vars(saved.rows[storage.Snapshot, first.semantic_digest]) == original_snapshot
    assert all(sql.startswith(("SELECT", "GET")) and "FOR UPDATE" not in sql for sql in saved.calls)
    text = json.dumps(value)
    assert "raw_pdf_base64" not in text and '"pages"' not in text and '"database"' not in text


def test_historical_read_uses_original_registration_and_first_head_not_today_ttl(saved):
    publish(saved, batch())
    saved.observed += timedelta(days=100)
    before = deepcopy(saved.rows)
    value = reader.load_evidence(saved, storage.INSTRUMENT_ID)
    assert value["state"] == "stored" and saved.rows == before
    assert value["latest_receipt"]["recorded_at"] < value["checked_at"]
    assert value["evidence"]["report"]["report_period_end"] == "2026-06-30"


def test_shared_profile_not_connected_allows_saved_evidence_but_explicit_disabled_withdraws(saved):
    publish(saved, batch())
    assert saved.instrument.capabilities["profile"]["status"] == "not_connected"
    assert reader.load_evidence(saved, storage.INSTRUMENT_ID)["state"] == "stored"
    saved.instrument.capabilities["profile"]["status"] = "disabled"
    with pytest.raises(storage.StockShareEvidenceStorageRejected, match="DISABLED"):
        reader.load_evidence(saved, storage.INSTRUMENT_ID)


def test_check_clock_is_sampled_only_after_identity_read_established_rr_snapshot(
    saved, monkeypatch
):
    def clock():
        assert any("FROM instruments" in sql for sql in saved.calls)
        return NOW + timedelta(seconds=1)

    monkeypatch.setattr(reader, "utc_now", clock)
    value = reader.load_evidence(saved, storage.INSTRUMENT_ID)
    assert value["checked_at"].startswith("2026-10-26T14:00:01")


@pytest.mark.parametrize(
    "fault",
    [
        "extra",
        "bad_state",
        "other_instrument",
        "bad_hash",
        "basis",
        "first_missing",
        "latest_missing",
        "future_recorded",
        "bool_ordinal",
        "first_after_latest",
        "same_ordinal_other_receipt",
        "latest_source_clock",
        "evidence_source_clock",
        "semantic_extra",
        "semantic_received",
        "semantic_fact",
        "raw_pdf",
        "coverage",
    ],
)
def test_public_dto_rejects_forged_clock_anchor_semantics_or_extra_fields(saved, fault):
    publish(saved, batch())
    publish(saved, batch(seconds=10))
    value = reader.load_evidence(saved, storage.INSTRUMENT_ID)
    if fault == "extra":
        value["market_cap_cny"] = "100"
    elif fault == "bad_state":
        value["state"] = "ready_for_research"
    elif fault == "other_instrument":
        value["instrument_id"] = "XSHG:510300"
    elif fault == "bad_hash":
        value["snapshot_id"] = "a" * 64
    elif fault == "basis":
        value["source_clock_basis"] = "first_receipt"
    elif fault == "first_missing":
        value["first_receipt"] = None
    elif fault == "latest_missing":
        value["latest_receipt"] = None
    elif fault == "future_recorded":
        value["latest_receipt"]["recorded_at"] = "2099-01-01T00:00:00+00:00"
    elif fault == "bool_ordinal":
        value["latest_receipt"]["ordinal"] = True
    elif fault == "first_after_latest":
        value["first_receipt"]["ordinal"] = 3
    elif fault == "same_ordinal_other_receipt":
        value["latest_receipt"]["ordinal"] = 1
    elif fault == "latest_source_clock":
        value["latest_receipt"]["document_received_at"]["board"] = value["latest_receipt"][
            "completed_at"
        ]
    elif fault == "evidence_source_clock":
        value["evidence"]["report"]["received_at"] = value["latest_receipt"]["completed_at"]
    elif fault == "semantic_extra":
        value["semantic_input"]["approval"] = True
    elif fault == "semantic_received":
        value["semantic_input"]["facts"]["report"]["received_at"] = value["evidence"]["report"][
            "received_at"
        ]
    elif fault == "semantic_fact":
        value["semantic_input"]["facts"]["report"]["period_end_total_shares"] = "1"
    elif fault == "raw_pdf":
        value["evidence"]["raw_pdf_base64"] = "private"
    else:
        value["evidence"]["share_history_coverage"] = "complete"
    with pytest.raises(storage.StockShareEvidenceStorageRejected):
        reader.admit_read(value)


def test_bad_latest_never_hides_behind_still_valid_first_receipt(saved):
    first, latest = batch(), batch(seconds=10)
    publish(saved, first)
    publish(saved, latest)
    saved.rows[storage.Receipt, latest.receipt_digest].payload = {}
    with pytest.raises(storage.StockShareEvidenceStorageRejected):
        reader.load_evidence(saved, storage.INSTRUMENT_ID)


@pytest.mark.parametrize("number", ["float", "bool"])
def test_actual_semantic_input_canonical_bytes_and_types_are_bound(saved, number):
    publish(saved, batch())
    value = reader.load_evidence(saved, storage.INSTRUMENT_ID)
    report = value["semantic_input"]["facts"]["report"]
    if number == "float":
        report["document_size"] = float(report["document_size"])
    else:
        # An original integer 1 must never be silently equated with True.
        value["semantic_input"]["facts"]["cancellation"]["document_size"] = True
    actual = json.dumps(
        value["semantic_input"], ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    assert hashlib.sha256(actual).hexdigest() != value["snapshot_id"]
    with pytest.raises(storage.StockShareEvidenceStorageRejected):
        reader.admit_read(value)
