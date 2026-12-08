"""Synthetic fixed-issuer evidence only; no artifacts, source IO or database."""

import json
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from test_moutai_cash_evidence_collection import NOW, bundle

from laicai.market import stock_cash_evidence_contract as contract
from laicai.market import stock_cash_evidence_read as reader


@pytest.fixture
def batch():
    return contract.assemble(bundle())


def read_values(batch):
    return dict(
        checked_at=(NOW + timedelta(seconds=2)).isoformat(),
        state="stored",
        snapshot_id=batch.semantic_digest,
        receipt_id=batch.receipt_digest,
        receipt_ordinal=1,
        recorded_at=(NOW + timedelta(seconds=1)).isoformat(),
        started_at=batch.bundle.started_at,
        completed_at=batch.bundle.completed_at,
        evidence=contract.public_evidence(batch),
    )


def test_complete_raw_bundle_and_public_projection_have_separate_meanings(batch):
    assert contract.validate_frozen(batch) == batch
    assert contract.validate_frozen(batch.model_dump(mode="json")) == batch
    assert contract.validate_frozen(batch.model_dump_json().encode()) == batch
    value = contract.StockCashEvidenceRead(**read_values(batch)).model_dump(mode="json")
    evidence = value["evidence"]
    assert evidence["interim_notice"]["implementation_status"] == "unverified"
    assert evidence["annual_notice"]["implementation_status"] == "unverified"
    assert evidence["confirmation"]["implementation_status"] == "reported_completed"
    assert evidence["confirmation"]["document_published_on"] is None
    assert evidence["purpose"] == "display_only"
    assert evidence["economic_coverage"] == "unverified" and evidence["yield_ttm"] is None
    assert all(
        evidence[key]["payment_status"] == "unverified"
        for key in (
            "interim_notice",
            "annual_notice",
            "revision",
            "confirmation",
        )
    )
    assert "raw_pdf_base64" not in json.dumps(value) and '"text"' not in json.dumps(value)


def test_same_documents_new_receipt_and_a_b_a_keep_semantic_facts():
    a = contract.assemble(bundle())
    again = contract.assemble(bundle(start=NOW + timedelta(seconds=60)))
    b = contract.assemble(bundle(start=NOW + timedelta(seconds=120), tag="B"))
    back = contract.assemble(bundle(start=NOW + timedelta(seconds=180)))
    assert a.semantic_digest == again.semantic_digest == back.semantic_digest
    assert a.semantic_digest != b.semantic_digest
    assert len({x.receipt_digest for x in (a, again, b, back)}) == 4


@pytest.mark.parametrize("where", ["outer", "bundle", "document", "page"])
def test_copy_extra_fields_do_not_become_trusted_payloads(batch, where):
    if where == "outer":
        changed = batch.model_copy(update={"permission": True})
    else:
        raw = deepcopy(batch)
        if where == "bundle":
            raw.bundle.__dict__["permission"] = True
        elif where == "document":
            raw.bundle.documents[0].__dict__["permission"] = True
        else:
            raw.bundle.documents[0].pages[0].__dict__["permission"] = True
        changed = raw
    with pytest.raises(contract.StockCashEvidenceRejected):
        contract.validate_frozen(changed)


@pytest.mark.parametrize("key", ["semantic_digest", "receipt_digest", "instrument_id", "contract"])
def test_every_read_recomputes_frozen_identity(batch, key):
    raw = batch.model_dump(mode="json")
    raw[key] = "0" * 64 if key.endswith("digest") else "unsupported"
    with pytest.raises(contract.StockCashEvidenceRejected):
        contract.validate_frozen(raw)


def test_nested_text_mutation_cannot_use_an_earlier_validated_instance(batch):
    changed = deepcopy(batch)
    changed.bundle.documents[0].pages[0].__dict__["text"] = "unsupported"
    with pytest.raises(contract.StockCashEvidenceRejected):
        contract.validate_frozen(changed)
    assert contract.validate_frozen(batch) == batch


def test_duplicate_json_keys_and_float_fields_fail_closed(batch):
    raw = batch.model_dump_json()
    for invalid in (
        '{"contract":"x",' + raw[1:],
        raw.replace('"document_size":', '"document_size":1.0,"unused":', 1),
    ):
        with pytest.raises(contract.StockCashEvidenceRejected):
            contract.validate_frozen(invalid)


def test_registration_window_is_original_not_current_age(batch):
    end = datetime.fromisoformat(batch.bundle.completed_at)
    assert contract.admit(batch, now=end + timedelta(seconds=300)) == batch
    with pytest.raises(contract.StockCashEvidenceRejected, match="EXPIRED"):
        contract.admit(batch, now=end + timedelta(seconds=300, microseconds=1))
    with pytest.raises(contract.StockCashEvidenceRejected, match="TIME_INVALID"):
        contract.admit(batch, now=end - timedelta(microseconds=1))
    assert contract.validate_frozen(batch) == batch


@pytest.mark.parametrize(
    "value",
    [
        None,
        True,
        0,
        "2026-02-30T00:00:00Z",
        "2026-10-24T00:00:00+08:00",
        "2026-10-24T00:00:00.12345678Z",
    ],
)
def test_invalid_source_time_is_never_coerced(value):
    with pytest.raises(contract.StockCashEvidenceRejected, match="TIME_INVALID"):
        contract.received_ticks(value)


def test_seven_digit_clock_retains_ticks_without_manufacturing_precision():
    a, b = "2026-10-24T01:00:00.0000001Z", "2026-10-24T01:00:00.0000002+00:00"
    assert contract.received_ticks(b) - contract.received_ticks(a) == 1
    assert contract.received_ticks("2026-10-24T01:00:00Z") == contract.received_ticks(NOW)
    assert contract.database_stamp(datetime(2026, 10, 24, tzinfo=UTC)).endswith("+00:00")


@pytest.mark.parametrize("ordinal", [True, 0, -1, "1", 1.0, 9007199254740992])
def test_public_ordinal_is_a_safe_exact_json_integer(batch, ordinal):
    values = read_values(batch)
    values["receipt_ordinal"] = ordinal
    with pytest.raises(ValueError):
        contract.StockCashEvidenceRead(**values)


@pytest.mark.parametrize(
    "key", ["snapshot_id", "receipt_id", "recorded_at", "started_at", "completed_at", "evidence"]
)
def test_public_stored_state_cannot_be_partial(batch, key):
    values = read_values(batch)
    values[key] = None
    with pytest.raises(ValueError):
        contract.StockCashEvidenceRead(**values)


def test_public_semantic_hash_and_exact_recording_bounds_are_rechecked(batch):
    values = read_values(batch)
    values["snapshot_id"] = "0" * 64
    with pytest.raises(ValueError):
        contract.StockCashEvidenceRead(**values)
    values = read_values(batch)
    values["recorded_at"] = "2026-10-24T01:00:00Z"
    with pytest.raises(ValueError):
        contract.StockCashEvidenceRead(**values)


def test_private_reader_projects_selected_receipt_not_first_snapshot(monkeypatch, batch):
    from contextlib import nullcontext

    latest = contract.assemble(bundle(start=NOW + timedelta(seconds=60)))
    loaded = SimpleNamespace(
        snapshot=SimpleNamespace(id=batch.semantic_digest, payload=batch.model_dump(mode="json")),
        receipt=SimpleNamespace(
            id=latest.receipt_digest, ordinal=2, recorded_at=NOW + timedelta(seconds=61)
        ),
        batch=latest,
    )
    monkeypatch.setattr(reader.storage, "load_evidence", lambda *_a, **_kw: loaded)
    result = reader.load_evidence(
        SimpleNamespace(no_autoflush=nullcontext()),
        contract.INSTRUMENT_ID,
        now=NOW + timedelta(seconds=62),
    )
    assert (
        result["evidence"]["confirmation"]["received_at"] == latest.bundle.documents[-1].received_at
    )
    assert (
        result["evidence"]["confirmation"]["received_at"] != batch.bundle.documents[-1].received_at
    )
    assert (
        result["snapshot_id"] == batch.semantic_digest
        and result["receipt_id"] == latest.receipt_digest
    )


def test_private_reader_empty_is_explicit_unknown(monkeypatch):
    from contextlib import nullcontext

    monkeypatch.setattr(reader.storage, "load_evidence", lambda *_a, **_kw: None)
    result = reader.load_evidence(
        SimpleNamespace(no_autoflush=nullcontext()), contract.INSTRUMENT_ID, now=NOW
    )
    assert result["state"] == "not_collected"
    assert result["evidence"] is result["snapshot_id"] is result["receipt_id"] is None


@pytest.mark.parametrize("model", ["projection", "read"])
def test_public_model_copy_cannot_hide_unknown_fields(batch, model):
    value = (
        contract.StockCashEvidenceProjection.model_validate(contract.public_evidence(batch))
        if model == "projection"
        else contract.StockCashEvidenceRead(**read_values(batch))
    )
    changed = value.model_copy(update={"permission": True})
    with pytest.raises(ValueError):
        type(value).model_validate(changed)


PUBLIC_FACTS = ("interim_notice", "annual_notice", "revision", "confirmation")


def test_public_receipt_order_accepts_equal_instants_with_original_clock_spellings(batch):
    values = read_values(batch)
    clocks = (
        "2026-10-24T01:00:00.000002Z",
        "2026-10-24T01:00:00.0000020+00:00",
        "2026-10-24T01:00:00.000002Z",
        "2026-10-24T01:00:00.0000020+00:00",
    )
    for key, clock in zip(PUBLIC_FACTS, clocks, strict=True):
        values["evidence"][key]["received_at"] = clock
    read = contract.StockCashEvidenceRead(**values)
    assert tuple(getattr(read.evidence, key).received_at for key in PUBLIC_FACTS) == clocks


@pytest.mark.parametrize("pair", range(3))
def test_public_receipts_reject_each_adjacent_one_tick_inversion(batch, pair):
    values = read_values(batch)
    for key in PUBLIC_FACTS:
        values["evidence"][key]["received_at"] = "2026-10-24T01:00:00.0000020Z"
    values["evidence"][PUBLIC_FACTS[pair]]["received_at"] = "2026-10-24T01:00:00.0000021Z"
    with pytest.raises(ValueError):
        contract.StockCashEvidenceRead(**values)


@pytest.mark.parametrize("extra", [0, 1])
def test_public_declared_pdf_sizes_enforce_the_same_four_mib_aggregate(batch, extra):
    values = read_values(batch)
    for key in PUBLIC_FACTS:
        values["evidence"][key]["document_size"] = 1024 * 1024
    values["evidence"]["confirmation"]["document_size"] += extra
    values["snapshot_id"] = contract._semantic_facts(
        {key: deepcopy(values["evidence"][key]) for key in PUBLIC_FACTS}
    )
    if extra:
        with pytest.raises(ValueError):
            contract.StockCashEvidenceRead(**values)
    else:
        assert contract.StockCashEvidenceRead(**values).snapshot_id == values["snapshot_id"]
