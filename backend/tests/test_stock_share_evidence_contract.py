"""Independent share batch hashes, precise registration window and passive facts."""

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timedelta

import pytest
from test_moutai_share_evidence_collection import NOW, bundle

from laicai.market import stock_share_evidence_contract as contract


@pytest.fixture
def batch():
    return contract.make(bundle())


def test_complete_frozen_batch_and_display_projection_have_distinct_contracts(batch):
    assert contract.assemble(bundle()) == batch
    for value in (
        batch,
        batch.model_dump(mode="json"),
        batch.model_dump_json(),
        batch.model_dump_json().encode(),
    ):
        assert contract.validate_frozen(value) == batch
    value = contract.public_evidence(batch)
    assert set(value) == {
        "contract",
        "purpose",
        "cancellation",
        "report",
        "share_history_coverage",
        "holder_conversion_coverage",
    }
    assert value["contract"] == "stock-share-evidence-projection/v1"
    assert value["purpose"] == "display_only"
    assert value["report"]["period_end_total_shares"] == "1250081601"
    assert value["report"]["cancelled_on"] is value["report"]["document_published_on"] is None
    assert value["cancellation"]["received_at"] == batch.bundle.documents[0].received_at
    assert value["report"]["received_at"] == batch.bundle.documents[1].received_at
    encoded = json.dumps(value)
    assert "raw_pdf_base64" not in encoded and '"text"' not in encoded
    assert "market_cap_cny" not in encoded and "yield_ttm" not in encoded


def test_semantic_hash_excludes_only_receipt_clocks_and_binds_original_source_identity():
    first = contract.make(bundle())
    again = contract.make(bundle(start=NOW + timedelta(minutes=1)))
    different = contract.make(bundle(start=NOW + timedelta(minutes=2), tag="B"))
    back = contract.make(bundle(start=NOW + timedelta(minutes=3)))
    assert first.semantic_digest == again.semantic_digest == back.semantic_digest
    assert different.semantic_digest != first.semantic_digest
    assert len({value.receipt_digest for value in (first, again, different, back)}) == 4
    assert (
        contract.public_evidence(first)["report"]["received_at"]
        != contract.public_evidence(again)["report"]["received_at"]
    )


def test_public_facts_allow_independent_semantic_hash_recomputation(batch):
    public = contract.public_evidence(batch)
    facts = {key: public[key] for key in ("cancellation", "report")}
    for value in facts.values():
        value.pop("received_at")
    raw = json.dumps(
        {
            "contract": "stock-share-evidence-semantic/v1",
            "instrument_id": "XSHG:600519",
            "facts": facts,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode()
    assert hashlib.sha256(raw).hexdigest() == batch.semantic_digest


@pytest.mark.parametrize("where", ["batch", "bundle", "document", "page"])
@pytest.mark.parametrize("change", ["extra", "missing", "private", "dirty"])
def test_actual_nested_instance_fields_are_revalidated_instead_of_model_dump(batch, where, change):
    altered = deepcopy(batch)
    target = altered if where == "batch" else altered.bundle
    if where in ("document", "page"):
        target = altered.bundle.documents[0]
    if where == "page":
        target = altered.bundle.documents[0].pages[0]
    if change == "extra":
        target.__dict__["permission"] = True
    elif change == "missing":
        del target.__dict__[next(iter(type(target).model_fields))]
    elif change == "private":
        object.__setattr__(target, "__pydantic_private__", {})
    else:
        key = (
            "receipt_digest"
            if where == "batch"
            else "completed_at"
            if where == "bundle"
            else ("document_size" if where == "document" else "text")
        )
        target.__dict__[key] = True
    with pytest.raises(contract.StockShareEvidenceRejected):
        contract.validate_frozen(altered)


@pytest.mark.parametrize(
    "field", ["contract", "instrument_id", "semantic_digest", "receipt_digest"]
)
def test_frozen_identity_is_recomputed_on_every_read(batch, field):
    raw = batch.model_dump(mode="json")
    raw[field] = "0" * 64 if field.endswith("digest") else "unknown"
    with pytest.raises(contract.StockShareEvidenceRejected):
        contract.validate_frozen(raw)


@pytest.mark.parametrize("malformed", ["duplicate", "float", "constant", "invalid-utf8", "array"])
def test_closed_json_rejects_duplicates_numbers_or_nonobjects(batch, malformed):
    if malformed == "duplicate":
        raw = '{"contract":"unknown",' + batch.model_dump_json()[1:]
    elif malformed == "float":
        raw = batch.model_dump_json().replace(
            '"document_size":', '"unused":1.0,"document_size":', 1
        )
    elif malformed == "constant":
        raw = '{"value":Infinity}'
    elif malformed == "invalid-utf8":
        raw = b"\xff"
    else:
        raw = "[]"
    with pytest.raises(contract.StockShareEvidenceRejected):
        contract.validate_frozen(raw)


def test_persistent_envelope_limit_is_independent_of_protocol_capacity(monkeypatch, batch):
    monkeypatch.setattr(contract, "MAX_PAYLOAD_BYTES", len(batch.model_dump_json().encode()) - 1)
    with pytest.raises(contract.StockShareEvidenceRejected):
        contract.validate_frozen(batch)


def test_registration_window_is_original300_seconds_not_current_age(batch):
    end = datetime.fromisoformat(batch.bundle.completed_at)
    assert contract.admit(batch, now=end + timedelta(seconds=300)) == batch
    with pytest.raises(contract.StockShareEvidenceRejected, match="EXPIRED$"):
        contract.admit(batch, now=end + timedelta(seconds=300, microseconds=1))
    with pytest.raises(contract.StockShareEvidenceRejected, match="TIME_INVALID$"):
        contract.admit(batch, now=end - timedelta(microseconds=1))
    assert contract.validate_frozen(batch) == batch
    # A historical reader supplies the original confirmed registration clock.
    assert contract.admit(batch, now=end + timedelta(seconds=1)) == batch


def test_registration_edge_uses100ns_instead_of_coercing_seven_digit_strings():
    raw = bundle().model_dump(mode="json")
    raw["started_at"] = "2026-10-26T14:00:00.0000001Z"
    for index, document in enumerate(raw["documents"], 2):
        document["received_at"] = f"2026-10-26T14:00:00.000000{index}Z"
    raw["completed_at"] = "2026-10-26T14:00:00.0000004Z"
    value = contract.make(raw)
    assert contract.admit(value, now="2026-10-26T14:05:00.0000004Z") == value
    with pytest.raises(contract.StockShareEvidenceRejected, match="EXPIRED$"):
        contract.admit(value, now="2026-10-26T14:05:00.0000005Z")
    assert value.bundle.completed_at == raw["completed_at"]


@pytest.mark.parametrize(
    "clock",
    [
        None,
        True,
        0,
        "2026-02-30T00:00:00Z",
        "2026-10-26T14:00:00+08:00",
        "2026-10-26T14:00:00.12345678Z",
    ],
)
def test_invalid_clocks_never_become_registration_or_source_time(clock):
    with pytest.raises(contract.StockShareEvidenceRejected, match="TIME_INVALID$"):
        contract.received_ticks(clock)


def test_database_stamp_only_serializes_real_utc_datetimes_and_retains_source_strings():
    assert contract.database_stamp(NOW) == NOW.isoformat()
    assert (
        contract.received_ticks("2026-10-26T14:00:00.1234567Z")
        - contract.received_ticks("2026-10-26T14:00:00.1234566+00:00")
        == 1
    )
    with pytest.raises(contract.StockShareEvidenceRejected):
        contract.database_stamp(datetime(2026, 10, 26))
    with pytest.raises(contract.StockShareEvidenceRejected):
        contract.database_stamp("2026-10-26T14:00:00Z")


@pytest.mark.parametrize("suffix", [None, True, {}, [], "PRIVATE"])
def test_rejection_codes_are_closed_even_for_arbitrary_input(suffix):
    assert str(contract.StockShareEvidenceRejected(suffix)) == "STOCK_SHARE_EVIDENCE_INPUT_INVALID"
